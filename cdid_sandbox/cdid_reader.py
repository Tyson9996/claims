# -*- coding: utf-8 -*-
"""
CDID reader (sandbox) — parse a CDID contract-pricing Excel into a structured dict.

This is the piece that will eventually REPLACE the mock CDID json lookup in the PoC
(backend/agent/mock_systems.py -> Mockdata/PRP10/mock_cdid.json): instead of canned
contract data, we read the real CDID workbook the contract team maintains.

A CDID workbook (e.g. "CDID_Master _ <Vendor>_<date>.xlsx") has:
  - "MIRA Case Info"  : header key/values (vendor, contract name, effective/renewal dates,
                        CDID number, FTIN, specialty) + a Lines-of-Business table.
  - "Vendor Info"     : one row per vendor location (Vendor ID, TIN, NPI, MIRA ID).
  - per-LOB sheets    : "COM", "VA Medicaid (HMV)", "MD Medicaid (HMM)", "Medicare Adv (SRA)" …
                        each a pricing table: Effective Date | Service Name | Patient Type |
                        Code | Code Type | Payment Methodology | Amount | Lesser of | Hierarchy |
                        Default Reimbursement | comments…
  - "Sheet1"          : controlled vocab (code types, payment methodologies) — ignored here.

Pure read-only; no dependency on the PoC backend. Requires `openpyxl`.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

import openpyxl

# Sheets that are NOT per-LOB pricing tables.
_NON_PRICING = {"mira case info", "vendor info", "sheet1"}

# Map a pricing-sheet title -> a normalized LOB key the rest of the tool reasons with.
_SHEET_LOB = {
    "com": "COM",
    "medicare adv (sra)": "MCR",
    "va medicaid (hmv)": "HMV",
    "md medicaid (hmm)": "HMM",
}

# Canonical pricing columns -> the header text variants seen in the workbook.
_PRICING_COLS = {
    "effective_date":       ["effective date"],
    "service_name":         ["service name"],
    "patient_type":         ["patient type"],
    "code":                 ["code"],
    "code_type":            ["code type"],
    "payment_methodology":  ["payment methodology"],
    "amount":               ["amount"],
    "lesser_of":            ["lesser of language", "lesser of"],
    "hierarchy":            ["payment hiearchy", "payment hierarchy", "hierarchy"],
    "default_reimbursement": ["default reimbursement", "defaultreimbursement"],
}


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _norm(v: Any) -> str:
    return re.sub(r"\s+", " ", _s(v)).lower()


# ── MIRA Case Info (key/value header + LOB table) ───────────────────────────────

_MIRA_LABELS = {
    "vendor_name":            ["vendor name"],
    "contract_name":          ["contract name"],
    "effective_date":         ["effective date"],
    "renewal_date":           ["renewal date"],
    "contract_received_date": ["contract received date"],
    "primary_specialty":      ["primary vendor specialty"],
    "cdid_number":            ["cdid number"],
    "ftin":                   ["ftin"],
    "agreement_type":         ["agreement type"],
    "contract_type":          ["contract type"],
    "package_number":         ["package number"],
    "assigned_to":            ["assigned to"],
    "cdid_analyst":           ["cdid analyst"],
}


def _parse_mira(ws) -> Dict[str, Any]:
    """Scan the key/value sheet: when a cell equals a known label, the value is the next
    non-empty cell to its right. Also extracts the Lines-of-Business table."""
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    info: Dict[str, Any] = {}
    label_lookup = {alias: key for key, aliases in _MIRA_LABELS.items() for alias in aliases}
    all_labels = set(label_lookup) | {"lines of business", "cdid number", "ftin", "npi", "load",
                                      "test environments", "renewal date", "package number"}

    def _value_right(ri: int, ci: int) -> str:
        # value is the IMMEDIATE next cell (the sheet is label-in-even-col, value-in-odd-col);
        # if that cell is itself another label, the value is genuinely blank — don't grab the label.
        if ci + 1 < len(rows[ri]):
            v = _s(rows[ri][ci + 1])
            if v and _norm(v) not in all_labels:
                return v
        return ""
    lob_table: List[Dict[str, Any]] = []
    lob_header_at: Optional[tuple] = None

    for ri, row in enumerate(rows):
        for ci, cell in enumerate(row):
            t = _norm(cell)
            if not t:
                continue
            if t in label_lookup and label_lookup[t] not in info:
                v = _value_right(ri, ci)
                if v:
                    info[label_lookup[t]] = v
            if t == "lines of business":
                lob_header_at = (ri, ci)

    # Lines-of-Business table: rows under the "Lines Of Business" header (lob name in that col,
    # timely-filing days in the next column) until a blank lob cell.
    if lob_header_at:
        hr, hc = lob_header_at
        for ri in range(hr + 1, len(rows)):
            lob = _s(rows[ri][hc]) if hc < len(rows[ri]) else ""
            if not lob:
                break
            days = _s(rows[ri][hc + 1]) if hc + 1 < len(rows[ri]) else ""
            lob_table.append({"lob": lob, "timely_filing_days": _to_int(days)})
    info["lines_of_business"] = lob_table
    return info


def _parse_vendor_info(ws) -> List[Dict[str, Any]]:
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    if not rows:
        return []
    header = [_norm(c) for c in rows[0]]

    def col(*names):
        for n in names:
            if n in header:
                return header.index(n)
        return None
    ci = {k: col(*n) for k, n in {
        "vendor_name": ["vendor name"], "vendor_id": ["vendor id"], "tin": ["tin"],
        "npi": ["npi"], "mira_id": ["mira id"], "analyst": ["analyst"],
    }.items()}
    out = []
    for row in rows[1:]:
        if not any(_s(c) for c in row):
            continue
        out.append({k: (_s(row[i]) if i is not None and i < len(row) else "") for k, i in ci.items()})
    return [r for r in out if r.get("tin") or r.get("npi") or r.get("vendor_id")]


def _parse_pricing_sheet(ws) -> List[Dict[str, Any]]:
    rows = [list(r) for r in ws.iter_rows(values_only=True)]
    # find the header row (the one that contains "payment methodology")
    hdr_idx = next((i for i, r in enumerate(rows[:5])
                    if any("payment methodolog" in _norm(c) for c in r)), None)
    if hdr_idx is None:
        return []
    header = [_norm(c) for c in rows[hdr_idx]]

    def col(aliases):
        for a in aliases:
            if a in header:
                return header.index(a)
        return None
    idx = {k: col(aliases) for k, aliases in _PRICING_COLS.items()}
    last_known = max([i for i in idx.values() if i is not None], default=0)

    rules: List[Dict[str, Any]] = []
    for row in rows[hdr_idx + 1:]:
        get = lambda k: (_s(row[idx[k]]) if idx[k] is not None and idx[k] < len(row) else "")
        code, svc = get("code"), get("service_name")
        if not code and not svc:
            continue
        # trailing cells beyond the known columns = free-text comments/notes (termed, cross-ref, auth…)
        comments = " | ".join(_s(row[c]) for c in range(last_known + 1, len(row)) if _s(row[c]))
        rules.append({
            "effective_date":      get("effective_date"),
            "service_name":        svc,
            "patient_type":        get("patient_type"),
            "code":                code,
            "code_type":           get("code_type"),
            "payment_methodology": get("payment_methodology"),
            "amount":              _to_float(get("amount")),
            "lesser_of":           get("lesser_of"),
            "hierarchy":           _to_int(get("hierarchy")),
            "default_reimbursement": get("default_reimbursement"),
            "comments":            comments,
        })
    return rules


def _to_int(v: Any) -> Optional[int]:
    try:
        return int(float(_s(v)))
    except (ValueError, TypeError):
        return None


def _to_float(v: Any) -> Optional[float]:
    try:
        return float(_s(v))
    except (ValueError, TypeError):
        return None


def read_cdid(path: str) -> Dict[str, Any]:
    """Parse a CDID workbook into a structured dict."""
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    case_info: Dict[str, Any] = {}
    vendor_locations: List[Dict[str, Any]] = []
    pricing: Dict[str, Dict[str, Any]] = {}   # lob_key -> {sheet, rules:[...]}

    for ws in wb.worksheets:
        t = _norm(ws.title)
        if t == "mira case info":
            case_info = _parse_mira(ws)
        elif t == "vendor info":
            vendor_locations = _parse_vendor_info(ws)
        elif t in _NON_PRICING:
            continue
        else:
            rules = _parse_pricing_sheet(ws)
            if rules:
                lob_key = _SHEET_LOB.get(t, ws.title.strip())
                pricing[lob_key] = {"sheet": ws.title.strip(), "rules": rules}
    wb.close()                                   # release the read_only file handle (Windows lock)

    return {
        "file": os.path.basename(path),
        "case_info": case_info,
        "vendor_locations": vendor_locations,
        "pricing": pricing,
    }


if __name__ == "__main__":
    import json
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(__file__), "cdids",
        "CDID_Master _ KAISER_010122  v1.xlsx")
    cdid = read_cdid(p)
    cdid_preview = {**cdid, "pricing": {k: {"sheet": v["sheet"], "rules": f"{len(v['rules'])} rules"}
                                        for k, v in cdid["pricing"].items()}}
    print(json.dumps(cdid_preview, indent=2, default=str))
