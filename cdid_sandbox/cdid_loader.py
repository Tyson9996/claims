# -*- coding: utf-8 -*-
"""
Adaptive CDID loader (sandbox).

A real CDID won't always be the exact Plan workbook layout — tabs, field names, and language vary, and
sometimes it's a PDF instead of Excel. This loader keeps ONE canonical schema (what cdid_reviewer
consumes) and puts tiered adapters in front of it — deterministic where possible, LLM where necessary:

  Excel:  Tier 1  known Plan format            (cdid_reader.read_cdid — fast, free, exact)
          Tier 2  synonym / content-signature (_read_excel_flexible — different names/tabs, no LLM)
          Tier 3  LLM header-mapping fallback  (_read_excel_llm — truly novel layout/language)
  PDF:    text (born-digital) or vision transcription (scanned) → LLM "structure the CDID" (_read_pdf)

Every path returns the same dict (case_info / vendor_locations / pricing[LOB]={sheet,rules}) plus
`parse_mode` and `confidence`, so cdid_reviewer never changes. The LLM/PDF tiers reuse the backend's
pdf_parser helpers (_call_azure_raw / _parse_json_object / _pdf_to_images / _call_azure_vision_text).
"""
from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

import openpyxl

from cdid_reader import read_cdid, _norm, _s, _to_int, _to_float   # reuse known parser + helpers

# Resolve the backend dir portably (local checkout + deployed container). This file lives at
# <root>/cdid_sandbox/, so backend is one level up + "backend". APP_ROOT overrides if set.
_BACKEND = os.path.join(
    os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "backend")


def _pp():
    """Lazily import the backend's pdf_parser for the LLM / vision helpers (reuse, not duplication)."""
    if _BACKEND not in sys.path:
        sys.path.insert(0, _BACKEND)
    from agent import pdf_parser
    return pdf_parser


# ── synonyms (Tier 2) ───────────────────────────────────────────────────────────
_COL_SYN: Dict[str, List[str]] = {
    "code":                ["code", "procedure code", "cpt", "hcpcs", "cpt/hcpcs", "service code", "proc code", "billing code"],
    "code_type":           ["code type", "type", "code category"],
    "payment_methodology": ["payment methodology", "pricing method", "pricing methodology", "reimbursement", "reimbursement basis", "payment method", "methodology"],
    "amount":              ["amount", "rate", "allowed", "allowed amount", "fee", "price", "percent", "percentage", "contract rate", "unit price"],
    "lesser_of":           ["lesser of language", "lesser of", "lesser-of"],
    "hierarchy":           ["payment hiearchy", "payment hierarchy", "hierarchy", "priority", "order"],
    "default_reimbursement": ["default reimbursement", "defaultreimbursement", "default"],
    "effective_date":      ["effective date", "eff date", "start date"],
    "service_name":        ["service name", "service", "description", "service description"],
    "patient_type":        ["patient type", "place of service", "pos", "setting", "claim type"],
}
_CASE_SYN: Dict[str, List[str]] = {
    "vendor_name":      ["vendor name", "provider name", "contract name", "payee name"],
    "ftin":             ["ftin", "tin", "tax id", "federal tax id"],
    "effective_date":   ["effective date", "contract effective date"],
    "renewal_date":     ["renewal date", "expiration date", "term date", "end date", "termination date"],
    "primary_specialty": ["primary vendor specialty", "specialty", "provider specialty"],
    "agreement_type":   ["agreement type", "contract type"],
    "cdid_number":      ["cdid number", "cdid", "cdid #"],
}
_VENDOR_SYN = {"vendor_name": ["vendor name", "provider name"], "vendor_id": ["vendor id", "id"],
               "tin": ["tin", "ftin", "tax id"], "npi": ["npi"], "mira_id": ["mira id"], "analyst": ["analyst"]}

# Normalize a pricing sheet/LOB label to the canonical LOB code the reviewer reasons with (matches the
# known reader's _SHEET_LOB), so synonym/LLM-tier pricing keys line up with COM/MCR/HMV/HMM. Order
# matters — more specific (VA/MD Medicaid) before the generic 'medicaid'.
_LOB_NORM: List[Tuple[Tuple[str, ...], str]] = [
    (("va medicaid", "hmv", "medi-cal", "medical (hmv)"), "HMV"),
    (("md medicaid", "hmm", "maryland medicaid"), "HMM"),
    (("medicare", "mcr", "sra", "medicare adv", "advantage"), "MCR"),
    (("commercial", "com", "ppo", "hmo", "tpn"), "COM"),
    (("medicaid", "mcd"), "MCD"),
]


def _lob_key(title: str) -> str:
    t = _norm(title)
    for keys, code in _LOB_NORM:
        if any(k in t for k in keys):
            return code
    return (title or "").strip() or "LOB"


def _hdr_map(header: List[Any], syn: Dict[str, List[str]]) -> Dict[str, int]:
    hm: Dict[str, int] = {}
    for ci, cell in enumerate(header):
        t = _norm(cell)
        for canon, syns in syn.items():
            if canon not in hm and t in syns:
                hm[canon] = ci
    return hm


def _read_excel_flexible(path: str) -> Tuple[Dict[str, Any], int]:
    """Tier 2: parse by column SYNONYMS + content signature (pricing sheet = has code + methodology),
    independent of exact sheet/field names. Returns (canonical, confidence)."""
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    case_info: Dict[str, Any] = {}
    vendor_locations: List[Dict[str, Any]] = []
    pricing: Dict[str, Dict[str, Any]] = {}
    case_best, case_best_hits = None, 0

    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        if not rows:
            continue
        # (a) pricing sheet? a header row (first 6) that maps code + payment_methodology
        hdr_idx, hm = None, {}
        for i in range(min(6, len(rows))):
            m = _hdr_map(rows[i], _COL_SYN)
            if "code" in m and "payment_methodology" in m:
                hdr_idx, hm = i, m
                break
        if hdr_idx is not None:
            last = max(hm.values(), default=0)
            rules = []
            for row in rows[hdr_idx + 1:]:
                g = lambda k: (_s(row[hm[k]]) if k in hm and hm[k] < len(row) else "")
                if not g("code") and not g("service_name"):
                    continue
                comments = " | ".join(_s(row[c]) for c in range(last + 1, len(row)) if _s(row[c]))
                rules.append({"effective_date": g("effective_date"), "service_name": g("service_name"),
                              "patient_type": g("patient_type"), "code": g("code"), "code_type": g("code_type"),
                              "payment_methodology": g("payment_methodology"), "amount": _to_float(g("amount")),
                              "lesser_of": g("lesser_of"), "hierarchy": _to_int(g("hierarchy")),
                              "default_reimbursement": g("default_reimbursement"), "comments": comments})
            if rules:
                pricing[_lob_key(ws.title)] = {"sheet": ws.title.strip(), "rules": rules}
            continue
        # (b) vendor sheet? header row has tin/npi
        h0 = _hdr_map(rows[0], _VENDOR_SYN)
        if "tin" in h0 and "npi" in h0:
            for row in rows[1:]:
                rec = {k: (_s(row[i]) if i < len(row) else "") for k, i in h0.items()}
                if rec.get("tin") or rec.get("npi"):
                    vendor_locations.append(rec)
            continue
        # (c) candidate case-info sheet — count key/value label hits
        hits = 0
        for r in rows:
            for c in r:
                if _norm(c) in {s for syns in _CASE_SYN.values() for s in syns}:
                    hits += 1
        if hits > case_best_hits:
            case_best, case_best_hits = rows, hits
    wb.close()                                           # read_only handle — release the file lock

    # parse case info from the best key/value sheet (label cell → immediate next non-empty cell)
    if case_best:
        labels = {s: k for k, syns in _CASE_SYN.items() for s in syns}
        all_lbls = set(labels)
        lob_rows: List[Dict[str, Any]] = []
        lob_at = None
        for ri, row in enumerate(case_best):
            for ci, cell in enumerate(row):
                t = _norm(cell)
                if t in labels and labels[t] not in case_info:
                    for cj in range(ci + 1, min(ci + 3, len(row))):
                        v = _s(row[cj])
                        if v and _norm(v) not in all_lbls:
                            case_info[labels[t]] = v
                            break
                if "lines of business" in t or t == "lob":
                    lob_at = (ri, ci)
        if lob_at:
            hr, hc = lob_at
            for ri in range(hr + 1, len(case_best)):
                lob = _s(case_best[ri][hc]) if hc < len(case_best[ri]) else ""
                if not lob:
                    break
                days = _s(case_best[ri][hc + 1]) if hc + 1 < len(case_best[ri]) else ""
                lob_rows.append({"lob": lob, "timely_filing_days": _to_int(days)})
        case_info["lines_of_business"] = lob_rows

    canonical = {"file": os.path.basename(path), "parse_mode": "excel-synonym",
                 "case_info": case_info, "vendor_locations": vendor_locations, "pricing": pricing}
    confidence = (2 if pricing else 0) + (1 if case_info.get("vendor_name") or case_info.get("ftin") else 0)
    return canonical, confidence


# ── Tier 3: LLM header-mapping ───────────────────────────────────────────────────
def _workbook_outline(path: str, sample_rows: int = 3) -> str:
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    out = []
    for ws in wb.worksheets:
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        head = [_s(c) for c in (rows[0] if rows else [])][:14]
        samples = [" | ".join(_s(c) for c in r[:14] if _s(c)) for r in rows[1:1 + sample_rows]]
        out.append(f"SHEET '{ws.title}' ({len(rows)} rows): headers={head}\n   sample: " + " || ".join(samples)[:300])
    wb.close()
    return "\n".join(out)


_LLM_MAP_SYSTEM = (
    "You map a contract-pricing (CDID) workbook to a canonical schema. Given each sheet's name, headers, "
    "and sample rows, output STRICT JSON: {\"case_info_sheet\":\"<name|null>\","
    "\"vendor_sheet\":\"<name|null>\",\"pricing_sheets\":[{\"sheet\":\"<name>\",\"lob\":\"<LOB code/label>\","
    "\"columns\":{\"code\":<col#>,\"code_type\":<col#|null>,\"payment_methodology\":<col#>,\"amount\":<col#|null>,"
    "\"lesser_of\":<col#|null>,\"hierarchy\":<col#|null>,\"default_reimbursement\":<col#|null>,"
    "\"effective_date\":<col#|null>,\"service_name\":<col#|null>,\"patient_type\":<col#|null>},"
    "\"header_row\":<0-based row index of the header>}]}. Columns are 0-based indices into the header. "
    "A pricing sheet lists per-code reimbursement; case_info holds vendor/dates/TIN; vendor holds TIN/NPI rows."
)


async def _read_excel_llm(path: str) -> Tuple[Dict[str, Any], int]:
    pp = _pp()
    outline = _workbook_outline(path)
    raw, err, _ = await pp._call_azure_raw(_LLM_MAP_SYSTEM, f"WORKBOOK:\n{outline}\n\nReturn ONLY the JSON map.")
    m = pp._parse_json_object(raw or "")
    if not m:
        return {"file": os.path.basename(path), "parse_mode": "excel-llm", "case_info": {},
                "vendor_locations": [], "pricing": {}, "error": err or "unparseable map"}, 0
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    sheets = {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets}
    wb.close()
    pricing: Dict[str, Dict[str, Any]] = {}
    for ps in (m.get("pricing_sheets") or []):
        rows = sheets.get(ps.get("sheet")) or []
        cols = ps.get("columns") or {}
        hr = ps.get("header_row") or 0
        rules = []
        for row in rows[hr + 1:]:
            g = lambda k: (_s(row[cols[k]]) if cols.get(k) is not None and cols[k] < len(row) else "")
            if not g("code") and not g("service_name"):
                continue
            rules.append({"effective_date": g("effective_date"), "service_name": g("service_name"),
                          "patient_type": g("patient_type"), "code": g("code"), "code_type": g("code_type"),
                          "payment_methodology": g("payment_methodology"), "amount": _to_float(g("amount")),
                          "lesser_of": g("lesser_of"), "hierarchy": _to_int(g("hierarchy")),
                          "default_reimbursement": g("default_reimbursement"), "comments": ""})
        if rules:
            pricing[_lob_key(ps.get("lob") or ps.get("sheet") or "")] = {"sheet": ps.get("sheet"), "rules": rules}
    # case info via the known parser's key/value scan on the named sheet (best-effort)
    case_info: Dict[str, Any] = {}
    return ({"file": os.path.basename(path), "parse_mode": "excel-llm", "case_info": case_info,
             "vendor_locations": [], "pricing": pricing}, 2 if pricing else 0)


# ── PDF adapter ─────────────────────────────────────────────────────────────────
_PDF_CDID_SYSTEM = (
    "You read a contract-pricing (CDID) document and output STRICT JSON in this canonical schema: "
    "{\"case_info\":{\"vendor_name\":\"...\",\"ftin\":\"...\",\"effective_date\":\"YYYYMMDD\","
    "\"renewal_date\":\"YYYYMMDD\",\"primary_specialty\":\"...\",\"lines_of_business\":[{\"lob\":\"...\","
    "\"timely_filing_days\":<int|null>}]},\"vendor_locations\":[{\"vendor_name\":\"...\",\"tin\":\"...\","
    "\"npi\":\"...\"}],\"pricing\":{\"<LOB>\":[{\"code\":\"...\",\"code_type\":\"...\","
    "\"payment_methodology\":\"...\",\"amount\":<number|null>,\"lesser_of\":\"Yes|No\",\"hierarchy\":<int|null>,"
    "\"default_reimbursement\":\"Yes|No\",\"service_name\":\"...\",\"patient_type\":\"...\",\"comments\":\"...\"}]}}. "
    "Capture EVERY per-code pricing rule per line of business. Output ONLY the JSON."
)


async def _read_pdf(path: str) -> Tuple[Dict[str, Any], int]:
    pp = _pp()
    import pypdf
    data = open(path, "rb").read()
    text = "\n".join((p.extract_text() or "") for p in pypdf.PdfReader(path).pages)
    if len(text.strip()) < 200:                       # scanned → vision transcription
        imgs = pp._pdf_to_images(data, max_pages=12, dpi=150)
        text, _, _ = await pp._call_azure_vision_text(imgs, "Transcribe this contract pricing document faithfully to text (all tables row by row).", max_tokens=16000)
        text = text or ""
    raw, err, _ = await pp._call_azure_raw(_PDF_CDID_SYSTEM, f"--- CDID DOCUMENT ---\n{text[:40000]}\n--- END ---\n\nReturn ONLY the canonical JSON.")
    obj = pp._parse_json_object(raw or "")
    if not obj:
        return {"file": os.path.basename(path), "parse_mode": "pdf-llm", "case_info": {},
                "vendor_locations": [], "pricing": {}, "error": err or "unparseable"}, 0
    pricing = {lob: {"sheet": lob, "rules": rules} for lob, rules in (obj.get("pricing") or {}).items()}
    return ({"file": os.path.basename(path), "parse_mode": "pdf-llm", "case_info": obj.get("case_info") or {},
             "vendor_locations": obj.get("vendor_locations") or [], "pricing": pricing}, 2 if pricing else 0)


# ── dispatcher ──────────────────────────────────────────────────────────────────
async def load_cdid(path: str) -> Dict[str, Any]:
    """Adaptive entry point. Detects Excel vs PDF and runs the tiered adapters until one yields a
    confident canonical CDID. Returns the canonical dict with `parse_mode` (+ `confidence`)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        cdid, conf = await _read_pdf(path)
        cdid["confidence"] = conf
        return cdid
    # Excel — Tier 1 known
    try:
        known = read_cdid(path)
        if known.get("pricing") and (known.get("case_info", {}).get("vendor_name") or known.get("case_info", {}).get("ftin")):
            known["parse_mode"] = "excel-known"; known["confidence"] = 3
            return known
    except Exception:
        pass
    # Tier 2 synonym
    flex, conf = _read_excel_flexible(path)
    if conf >= 2:
        flex["confidence"] = conf
        return flex
    # Tier 3 LLM header-mapping
    llm, conf = await _read_excel_llm(path)
    llm["confidence"] = conf
    return llm


def load_cdid_sync(path: str) -> Dict[str, Any]:
    import asyncio
    return asyncio.run(load_cdid(path))


if __name__ == "__main__":
    import json
    p = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(__file__), "cdids", "CDID_Master _ KAISER_010122  v1.xlsx")
    c = load_cdid_sync(p)
    print("parse_mode:", c.get("parse_mode"), "| confidence:", c.get("confidence"),
          "| LOBs:", list(c.get("pricing", {}).keys()), "| vendor:", c.get("case_info", {}).get("vendor_name"))
