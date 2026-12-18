# -*- coding: utf-8 -*-
"""
Claim loader (sandbox) — ingest the extracted Plan claim data (Header / Hold / Line sheets) and build a
PRP10-scoped, review-ready claim for the CDID reviewer.

The reviewer prices the lines that the PRP10 hold actually covers, using each line's own data. So this
loader:
  - reads the three sheets (Header = CH_*, Hold = CHL_*, Line = CL_*), keyed by the "New Claim #" column;
  - finds the target hold (default PRP10) and resolves its SCOPE — header-level (price all lines) vs
    line-level (price only the held line numbers);
  - assembles each line's pricing inputs (procedure code, diagnosis code, DOS begin/end, units, modifier,
    billed/allowed/paid amounts, place of service);
  - emits the normalized claim {case header fields, holds, lines, lines_to_price, codes[]} the reviewer
    consumes — codes = the held procedure lines (+ their diagnoses), so ONLY what PRP10 holds is priced.

Column lookups are alias-based (tolerant of minor header drift), matching the adaptive philosophy of the
CDID loader. Read-only; requires openpyxl.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

import openpyxl

NEW_ID_COL = 1            # the "New Claim #" column (e.g. MAS7012) — col index 1 across all 3 sheets


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _n(v: Any) -> str:
    return re.sub(r"\s+", " ", _s(v)).lower()


def _num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _date8(v: Any) -> Optional[str]:
    """Any date-ish value -> YYYYMMDD."""
    if v in (None, ""):
        return None
    if hasattr(v, "strftime"):
        return v.strftime("%Y%m%d")
    d = re.sub(r"\D", "", _s(v))
    return d[:8] if len(d) >= 8 else (d or None)


def _lob_keyword(raw: Any) -> str:
    """Plan LOB label (e.g. 'HMO - HMO COMMERCIAL') -> the keyword the CDID reviewer maps to COM/MCR/…"""
    t = _n(raw)
    if "commercial" in t:
        return "Commercial"
    if "medicare" in t:
        return "Medicare"
    if "medicaid" in t:
        return "Medicaid"
    return _s(raw)


def _code_type(code: str) -> str:
    c = _s(code).upper()
    if re.match(r"^\d{5}$", c):
        return "CPT"
    if re.match(r"^[A-Z]\d{4}$", c):
        return "HCPCS"
    return "HCPCS"


def _rows(wb, name: str) -> List[List[Any]]:
    ws = next((w for w in wb.worksheets if _n(w.title) == name), None)
    return [list(r) for r in ws.iter_rows(values_only=True)] if ws else []


def _hdrmap(rows: List[List[Any]]) -> Dict[str, int]:
    return {_n(h): i for i, h in enumerate(rows[0]) if _s(h)} if rows else {}


def _get(row: List[Any], hm: Dict[str, int], *aliases: str) -> Any:
    for a in aliases:
        i = hm.get(a)
        if i is not None and i < len(row) and row[i] not in (None, ""):
            return row[i]
    return None


def list_claims(path: str, hold_code: str = "PRP10") -> List[Dict[str, Any]]:
    """Available 'New Claim #' ids in the workbook, flagged with whether they carry the target hold."""
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    H, HO, L = _rows(wb, "header"), _rows(wb, "hold"), _rows(wb, "line")
    wb.close()
    ids, seen = [], set()
    for sh in (H, L, HO):
        for r in sh[1:]:
            cid = _s(r[NEW_ID_COL]) if len(r) > NEW_ID_COL else ""
            if cid and cid not in seen:
                seen.add(cid)
                ids.append(cid)
    hm = _hdrmap(HO)
    held = {_s(r[NEW_ID_COL]) for r in HO[1:]
            if len(r) > NEW_ID_COL and _n(_get(r, hm, "chl_hold_code")) == hold_code.lower()}
    return [{"claim": i, "has_hold": i in held} for i in sorted(ids)]


def load_claim(path: str, claim_id: str, hold_code: str = "PRP10") -> Dict[str, Any]:
    """Build the PRP10-scoped, review-ready claim for `claim_id` from the Header/Hold/Line sheets."""
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    H, HO, L = _rows(wb, "header"), _rows(wb, "hold"), _rows(wb, "line")
    wb.close()
    cid = _s(claim_id)
    hm_h, hm_ho, hm_l = _hdrmap(H), _hdrmap(HO), _hdrmap(L)

    def match(rws):
        return [r for r in rws[1:] if len(r) > NEW_ID_COL and _s(r[NEW_ID_COL]) == cid]

    hrow = (match(H) or [None])[0]
    g = lambda *a: _get(hrow or [], hm_h, *a)

    claim: Dict[str, Any] = {
        "claim_number": _s(g("ch_claim_number")) or None,
        "new_claim_id": cid,
        "region": _s(g("ch_region_code", "region_original")) or None,
        "lob": _lob_keyword(g("ch_lob_name")),
        "lob_raw": _s(g("ch_lob_name")) or None,
        "patient_type": _s(g("ch_professional_or_institutional")) or None,
        "vendor_name": _s(g("ch_vendor_name")) or None,
        "provider_tin": _s(g("ch_provider_tax_id", "ch_vendor_tax_id")) or None,
        "provider_npi": _s(g("ch_provider_npi_number", "ch_vendor_npi_number")) or None,
        "prior_auth": _s(g("ch_prior_auth")) or None,
        "header_dos_begin": _date8(g("ch_date_of_service_begin")),
        "header_dos_end": _date8(g("ch_date_of_service_end")),
    }

    # Holds — resolve the target hold's scope (header vs line, which lines).
    holds = []
    for r in match(HO):
        gg = lambda *a: _get(r, hm_ho, *a)
        lvl = _s(gg("chl_header_level")) or ("Line" if _s(gg("chl_isline")) in ("1", "True") else "Header")
        holds.append({"code": _s(gg("chl_hold_code")), "name": _s(gg("chl_hold_name")),
                      "level": lvl, "line_number": _num(gg("chl_line_number")),
                      "informational": _s(gg("chl_hold_informational_indicator"))})
    claim["holds"] = holds
    target = [h for h in holds if h["code"].upper() == hold_code.upper()]
    header_level = any(_n(h["level"]) == "header" for h in target)
    held_lines = sorted({int(h["line_number"]) for h in target
                         if h["line_number"] and _n(h["level"]) != "header"})
    claim["hold_code"] = hold_code
    claim["hold_present"] = bool(target)
    claim["hold_level"] = "header" if header_level else ("line" if held_lines else "none")
    claim["lines_held"] = held_lines

    # Lines — full pricing inputs per line.
    lines = []
    for r in match(L):
        gg = lambda *a: _get(r, hm_l, *a)
        ln = _num(gg("cl_line_number"))
        lines.append({
            "line": int(ln) if ln else None,
            "procedure_code": _s(gg("cl_procedure_code")),
            "procedure_desc": _s(gg("cl_procedure_description")),
            "rev_code": _s(gg("rev code", "cl_revenue_code", "cl_rev_code", "revenue code")),
            "diagnosis_code": _s(gg("cl_diagnosis_code")),
            "diagnosis_desc": _s(gg("cl_diagnosis_description")),
            "dos_begin": _date8(gg("cl_date_of_service_begin")),
            "dos_end": _date8(gg("cl_date_of_service_end")),
            "units": _num(gg("cl_days_or_units")),
            "modifier": _s(gg("cl_modifier")),
            "billed": _num(gg("cl_billed_amount")),
            "allowed": _num(gg("cl_allowed_amount")),
            "paid": _num(gg("cl_paid_amount")),
            "denied": _num(gg("cl_denied_amount")),
            "pos": _s(gg("cl_place_of_service")),
        })
    claim["lines"] = lines

    # Lines to price = the PRP10-held lines (line-level) or ALL lines (header-level hold).
    if header_level:
        to_price = [l for l in lines if l["procedure_code"]]
    else:
        to_price = [l for l in lines if l["line"] in held_lines and l["procedure_code"]]
    claim["lines_to_price"] = [l["line"] for l in to_price]

    # Reviewer input: the held procedure lines (+ their diagnoses, informational).
    codes: List[Dict[str, Any]] = []
    diags: List[str] = []
    for l in to_price:
        if l["procedure_code"]:
            codes.append({"line": l["line"], "code": l["procedure_code"], "type": _code_type(l["procedure_code"]),
                          "type_inferred": True, "units": l["units"], "billed": l["billed"], "modifier": l["modifier"],
                          "dos_begin": l["dos_begin"], "dos_end": l["dos_end"], "rev_code": l["rev_code"],
                          "diagnosis_code": l["diagnosis_code"], "pos": l["pos"], "allowed": l["allowed"]})
        # Institutional lines also carry a REVENUE code — classify it against the CDID too.
        if l["rev_code"]:
            codes.append({"line": l["line"], "code": l["rev_code"], "type": "REV CODE",
                          "units": l["units"], "billed": l["billed"], "modifier": l["modifier"],
                          "dos_begin": l["dos_begin"], "dos_end": l["dos_end"], "pos": l["pos"]})
        if l["diagnosis_code"] and l["diagnosis_code"] not in diags:
            diags.append(l["diagnosis_code"])
    for d in diags:
        codes.append({"code": d, "type": "ICD DX"})
    claim["codes"] = codes
    claim["dos"] = claim["header_dos_begin"] or (to_price[0]["dos_begin"] if to_price else None)
    return claim


if __name__ == "__main__":
    import sys, json, io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    p = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.expanduser("~"), "Downloads",
                                                           "Claims with PRP10 Hold Code - 2026JUNE23.xlsx")
    cid = sys.argv[2] if len(sys.argv) > 2 else "MAS7012"
    c = load_claim(p, cid)
    print(json.dumps({k: c[k] for k in ("new_claim_id", "claim_number", "lob", "provider_tin", "provider_npi",
                                        "prior_auth", "hold_code", "hold_level", "lines_held", "lines_to_price",
                                        "dos")}, indent=2, default=str))
    print("codes:", json.dumps(c["codes"], indent=2, default=str))
