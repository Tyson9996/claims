"""Supplemental business-requirement (BR) document reader.

Reads the FR-by-pend-code workbook (e.g. "PCA Requirements.xlsx") and returns compact text the
extractor can apply to a DLP flow. Only the sheets for the DLP's pend code are used:
  - "FR General"            rows whose Pend Code column is the code or "All"
  - "FR <CODE>"             every requirement row
  - "<CODE> Clarity Mapping" field -> Clarity table/field -> data-model table/field
OLD / archive sheets are ignored. A PDF supplement is also accepted (plain text extract).
"""
from __future__ import annotations

import io
import re
from typing import Dict, List, Optional, Tuple

_CELL_MAX = 1200         # per-cell cap so one long cell can't swamp the prompt


def pend_code_from_name(name: str) -> str:
    """'PRP10 Encounter' -> 'PRP10'; 'Duplicate Claims [DUP01]' -> 'DUP01' (first code-like word)."""
    m = re.search(r"\b([A-Za-z]{2,6}\d{2,3})\b", name or "")
    return m.group(1).upper() if m else ""


def _clean(v) -> str:
    s = "" if v is None else str(v)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:_CELL_MAX] + ("…" if len(s) > _CELL_MAX else "")


def _norm(h) -> str:
    return re.sub(r"[^a-z]", "", str(h or "").split("\n")[0].lower())


def _header_index(rows: List[tuple], must: Tuple) -> int:
    """First row (within the top 10) whose cells include every name in `must`
    (an entry may be a tuple of alternatives)."""
    for i, r in enumerate(rows[:10]):
        names = {_norm(c) for c in r if c not in (None, "")}
        if all((m in names) if isinstance(m, str) else any(a in names for a in m) for m in must):
            return i
    return -1


def _col(header: tuple, *names: str) -> Optional[int]:
    """Exact header match first, then prefix match."""
    hn = [_norm(c) for c in header]
    for n in names:
        if n in hn:
            return hn.index(n)
    for n in names:
        for i, h in enumerate(hn):
            if h.startswith(n):
                return i
    return None


def _is_old(title: str) -> bool:
    t = title.strip().lower()
    return t.startswith("old") or "archive" in t


def _find_sheet(wb, title: str):
    want = title.strip().lower()
    for ws in wb.worksheets:
        if not _is_old(ws.title) and ws.title.strip().lower() == want:
            return ws
    return None


# Header names are normalised to lowercase letters only ("L1 Process Step" -> "lprocessstep").
_FR_FIELDS = (
    ("ID",       ("id",)),
    ("Step",     ("processstep",)),
    ("Subprocess", ("subprocess",)),
    ("Source",   ("source",)),
    ("DLP ref",  ("dlpstepreference",)),
    ("Type",     ("requirementtype",)),
    ("Note on DLP", ("noteondlp",)),
    ("Requirement", ("requirement",)),
    ("Business rules", ("businessrules",)),
    ("Failure path", ("failure",)),
)
_ID_RE = re.compile(r"^[A-Z][A-Z0-9]*(?:-[A-Z0-9]+)+$")     # PRP10-01-01, GEN-01-01


def _read_fr_sheet(ws, code: str, filter_pend: bool) -> Tuple[List[str], List[str]]:
    """filter_pend: keep rows whose Pend Code column has `code` or "All"."""
    rows = list(ws.iter_rows(values_only=True))
    h = _header_index(rows, ("id", "requirement"))
    if h < 0:
        return [], []
    header = rows[h]
    cols = {label: _col(header, *keys) for label, keys in _FR_FIELDS}
    pend_col = _col(header, "pendcode") if filter_pend else None

    lines, ids = [], []
    for r in rows[h + 1:]:
        get = lambda k: _clean(r[cols[k]]) if cols.get(k) is not None and cols[k] < len(r) else ""
        rid = get("ID")
        if not rid or not _ID_RE.match(rid) or not re.search(r"\d", rid):
            continue
        if pend_col is not None:
            pc = _clean(r[pend_col] if pend_col < len(r) else "").upper()
            if code not in pc and "ALL" not in pc:
                continue
        parts = [f"{label}: {get(label)}" for label, _ in _FR_FIELDS if label != "ID" and get(label)
                 and get(label).upper() != "N/A"]
        lines.append(f"[{rid}] " + " | ".join(parts))
        ids.append(rid)
    return lines, ids


def _read_clarity(ws) -> List[str]:
    rows = list(ws.iter_rows(values_only=True))
    h = _header_index(rows, ("identifiedfield", "claritytable"))
    if h < 0:
        return []
    header = rows[h]
    c_f, c_t, c_cf = _col(header, "identifiedfield"), _col(header, "claritytable"), _col(header, "clarityfield")
    c_dt, c_df = _col(header, "datamodeltable"), _col(header, "datamodelfield")
    out = []
    for r in rows[h + 1:]:
        g = lambda i: _clean(r[i]) if i is not None and i < len(r) else ""
        if not g(c_f):
            continue
        out.append(f"{g(c_f)} -> Clarity {g(c_t)}.{g(c_cf)} -> {g(c_dt)}.{g(c_df)}")
    return out


def read_supplement(file_bytes: bytes, filename: str, pend_code: str) -> Dict:
    """Return {"sections", "text", "pend_code", "sheets", "fr_ids", "row_counts", "kind"}.
    sections = [{"title", "kind": "fr" | "mapping" | "text", "lines": [...]}].
    Nothing found for the pend code -> sections == [] (caller then skips the FR pass)."""
    code = (pend_code or "").strip().upper()
    name = (filename or "").lower()
    sections: List[Dict] = []
    fr_ids: List[str] = []

    if name.endswith(".pdf"):
        from agent.pdf_parser import extract_pdf_text
        raw = extract_pdf_text(file_bytes)
        # Paragraph-ish lines so the caller can batch them like FR rows.
        lines = [p.strip() for p in re.split(r"\n\s*\n", raw) if p.strip()]
        if lines:
            sections.append({"title": filename or "Supplement (PDF)", "kind": "text", "lines": lines})
    else:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        if code:
            ws = _find_sheet(wb, f"FR {code}")
            if ws is not None:
                lines, ids = _read_fr_sheet(ws, code, filter_pend=False)
                if lines:
                    sections.append({"title": ws.title, "kind": "fr", "lines": lines}); fr_ids += ids
            ws = _find_sheet(wb, "FR General")
            if ws is not None:
                lines, ids = _read_fr_sheet(ws, code, filter_pend=True)
                if lines:
                    sections.append({"title": f"{ws.title} (rows for {code} / All)", "kind": "fr",
                                     "lines": lines}); fr_ids += ids
            ws = _find_sheet(wb, f"{code} Clarity Mapping")
            if ws is not None:
                lines = _read_clarity(ws)
                if lines:
                    sections.append({"title": ws.title, "kind": "mapping", "lines": lines})
        wb.close()

    text = "\n\n".join(f"### {s['title']}\n" + "\n".join(s["lines"]) for s in sections)
    return {"sections": sections, "text": text, "pend_code": code,
            "sheets": [s["title"] for s in sections], "fr_ids": fr_ids,
            "row_counts": {s["title"]: len(s["lines"]) for s in sections},
            "kind": "pdf" if name.endswith(".pdf") else "xlsx"}


def batch_lines(lines: List[str], max_chars: int = 20000) -> List[List[str]]:
    """Split requirement rows into batches of at most ~max_chars (a row is never split)."""
    out, cur, size = [], [], 0
    for ln in lines:
        if cur and size + len(ln) > max_chars:
            out.append(cur); cur, size = [], 0
        cur.append(ln); size += len(ln) + 1
    if cur:
        out.append(cur)
    return out
