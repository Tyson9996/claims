# -*- coding: utf-8 -*-
r"""
Deterministic data layer for the Fee Schedule Pricing sandbox.

This module knows the CMS fee-schedule release(s) present on disk (the `dme26b` folder = the
DMEPOS April-2026 / Q2-2026 public-use release), classifies the files inside each release, and
provides EXACT lookups used by the agent:

  - discover_releases()           : find release folders + classify their files by role
  - pick_release(family, dos)     : choose the release whose effective window contains the DOS
  - dme_is_mail_order_dts(...)    : is this a mail-order diabetic-testing-supply code?
  - dme_check_competitive_bid(...): is the HCPCS in the Former CBA fee file (competitively bid)?
  - is_rural_zip(...)             : is the beneficiary ZIP in the quarterly rural-ZIP file?
  - is_former_cba_zip(...)        : is the ZIP inside a former competitive-bidding area?
  - find_dmepos_row(...)          : locate the HCPCS row in the main DMEPOS file
  - read_state_rate(...)          : read the per-unit fee for a state + rural/non-rural

There is NO LLM here. Every number is read straight from the CMS files so the price is auditable.
The column geometry is taken verbatim from the release's DMEREAD record-layout (Attachment A-1).
"""
from __future__ import annotations

import csv
import os
import re
from typing import Any, Dict, List, Optional, Tuple

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# ---------------------------------------------------------------------------- families
FEE_FAMILIES: Dict[str, str] = {
    "DME":      "CMS DMEPOS Fee Schedule (Durable Medical Equipment, Prosthetics, Orthotics & Supplies)",
    "PEN":      "CMS Parenteral & Enteral Nutrition (PEN) Fee Schedule",
    "ASC":      "Medicare Ambulatory Surgical Center (ASC) Fee Schedule",
    "CLAB":     "Medicare Clinical Laboratory Fee Schedule",
    "PFS":      "Medicare Physician Fee Schedule (RBRVS)",
    "MEDICAID": "State Medicaid (e.g. Medi-Cal) Fee Schedule",
}

# ------------------------------------------------------- DMEPOS state -> column (1-indexed)
# Verbatim from DMEREAD Attachment A-1 (EXCEL/CSV layout). Each state has a Non-Rural then a
# Rural column. NR shown; Rural = NR + 1. Used to read the right per-unit fee for the locality.
DME_STATE_COL_NR: Dict[str, int] = {
    "AL": 8,  "AR": 10, "AZ": 12, "CA": 14, "CO": 16, "CT": 18, "DC": 20, "DE": 22,
    "FL": 24, "GA": 26, "IA": 28, "ID": 30, "IL": 32, "IN": 34, "KS": 36, "KY": 38,
    "LA": 40, "MA": 42, "MD": 44, "ME": 46, "MI": 48, "MN": 50, "MO": 52, "MS": 54,
    "MT": 56, "NC": 58, "ND": 60, "NE": 62, "NH": 64, "NJ": 66, "NM": 68, "NV": 70,
    "NY": 72, "OH": 74, "OK": 76, "OR": 78, "PA": 80, "RI": 82, "SC": 84, "SD": 86,
    "TN": 88, "TX": 90, "UT": 92, "VA": 94, "VT": 96, "WA": 98, "WI": 100, "WV": 102,
    "WY": 104, "AK": 106, "HI": 108, "PR": 110, "VI": 112,
}
# DMEPOS CSV fixed columns (0-indexed): 0 HCPCS, 1 mod1, 2 mod2, 3 juris, 4 category,
# 5 ceiling, 6 floor, then states from col 7 (=1-indexed col 8). Short desc = 1-indexed 114.
_DME_COL_SHORTDESC = 114

STATE_NAME_TO_ABBR = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL",
    "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA",
    "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI", "MINNESOTA": "MN",
    "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT", "NEBRASKA": "NE", "NEVADA": "NV",
    "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ", "NEW MEXICO": "NM", "NEW YORK": "NY",
    "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND", "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR",
    "PENNSYLVANIA": "PA", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA",
    "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
    "PUERTO RICO": "PR", "VIRGIN ISLANDS": "VI",
}

# ZIP3 prefix -> state (advisory cross-check only; the member's state field is authoritative).
# Range-based; covers the contiguous US + the Mid-Atlantic region precisely. Returns None when a
# prefix is not in the table so the caller can fall back to the member record and flag it.
_ZIP3_RANGES: List[Tuple[int, int, str]] = [
    (6, 9, "PR"), (10, 27, "MA"), (28, 29, "RI"), (30, 38, "NH"), (39, 49, "ME"),
    (50, 54, "VT"), (55, 69, "MA"), (70, 89, "NJ"), (100, 149, "NY"), (150, 196, "PA"),
    (197, 199, "DE"), (200, 205, "DC"), (206, 219, "MD"), (220, 246, "VA"), (247, 268, "WV"),
    (270, 289, "NC"), (290, 299, "SC"), (300, 319, "GA"), (320, 349, "FL"), (350, 369, "AL"),
    (370, 385, "TN"), (386, 397, "MS"), (398, 399, "GA"), (400, 427, "KY"), (430, 459, "OH"),
    (460, 479, "IN"), (480, 499, "MI"), (500, 528, "IA"), (530, 549, "WI"), (550, 567, "MN"),
    (570, 577, "SD"), (580, 588, "ND"), (590, 599, "MT"), (600, 629, "IL"), (630, 658, "MO"),
    (660, 679, "KS"), (680, 693, "NE"), (700, 714, "LA"), (716, 729, "AR"), (730, 749, "OK"),
    (750, 799, "TX"), (800, 816, "CO"), (820, 831, "WY"), (832, 838, "ID"), (840, 847, "UT"),
    (850, 865, "AZ"), (870, 884, "NM"), (889, 898, "NV"), (900, 961, "CA"), (967, 968, "HI"),
    (970, 979, "OR"), (980, 994, "WA"), (995, 999, "AK"),
]


def state_from_zip(zip5: str) -> Optional[str]:
    z = re.sub(r"\D", "", str(zip5 or ""))[:5]
    if len(z) < 3:
        return None
    p = int(z[:3])
    for lo, hi, st in _ZIP3_RANGES:
        if lo <= p <= hi:
            return st
    return None


# ----------------------------------------------------------------------------- csv io
def _read_rows(path: str) -> List[List[str]]:
    rows: List[List[str]] = []
    with open(path, newline="", encoding="utf-8", errors="replace") as f:
        for r in csv.reader(f):
            rows.append(r)
    return rows


# --------------------------------------------------------------- release discovery
_MONTH_WINDOW = {  # CMS quarterly token -> (start m, start d, end m, end d)
    "JAN": (1, 1, 3, 31), "APR": (4, 1, 6, 30), "JUL": (7, 1, 9, 30), "OCT": (10, 1, 12, 31),
}


def _classify_release_files(folder: str) -> Dict[str, str]:
    """Map each file in a release folder to its role (prefer .csv for data, .pdf for docs)."""
    roles: Dict[str, str] = {}
    for fn in os.listdir(folder):
        low = fn.lower()
        path = os.path.join(folder, fn)
        ext = os.path.splitext(low)[1]
        def take(role: str, want_ext: str) -> None:
            if ext == want_ext and role not in roles:
                roles[role] = path
        if low.startswith("dmepos") and "pen" not in low:
            take("dmepos_main", ".csv")
        elif low.startswith("pen"):
            take("pen_main", ".csv")
        elif "rural" in low and "zip" in low:
            take("rural_zip", ".csv")
        elif "former cba" in low and "fee schedule" in low and "mail" not in low:
            take("cba_fee", ".csv")
        elif "cba" in low and ("mail-order" in low or "mail order" in low or "dts" in low):
            take("cba_mailorder", ".csv")
        elif "former cba" in low and "zip" in low:
            take("cba_zip", ".csv")
        elif "dmeread" in low:
            take("readme", ".pdf")
        elif "dmeback" in low:
            take("policy", ".pdf")
    return roles


def _release_window(folder: str, roles: Dict[str, str]) -> Optional[Tuple[str, str, str, int]]:
    """Derive (start_iso, end_iso, quarter_token, year) from the data filenames in the folder."""
    blob = " ".join(os.listdir(folder)).upper()
    m = re.search(r"(JAN|APR|JUL|OCT)\w*\s*(\d{4})", blob) or re.search(r"(JAN|APR|JUL|OCT)(\d{4})", blob)
    if not m:
        return None
    tok, year = m.group(1), int(m.group(2))
    sm, sd, em, ed = _MONTH_WINDOW[tok]
    return (f"{year:04d}-{sm:02d}-{sd:02d}", f"{year:04d}-{em:02d}-{ed:02d}", tok, year)


def discover_releases(root: Optional[str] = None) -> List[Dict[str, Any]]:
    """Scan the project root for fee-schedule release folders and classify their contents."""
    root = root or _PROJECT_ROOT
    out: List[Dict[str, Any]] = []
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        if not os.path.isdir(folder):
            continue
        roles = _classify_release_files(folder)
        if "dmepos_main" not in roles and "pen_main" not in roles:
            continue
        family = "DME" if "dmepos_main" in roles else "PEN"
        win = _release_window(folder, roles)
        out.append({
            "folder": name, "path": folder, "family": family, "files": roles,
            "effective_start": win[0] if win else None, "effective_end": win[1] if win else None,
            "quarter": win[2] if win else None, "year": win[3] if win else None,
        })
    return out


def _norm_dos(dos: str) -> str:
    s = re.sub(r"\D", "", str(dos or ""))
    if len(s) == 8:
        return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return str(dos or "")


def pick_release(family: str, dos: str, root: Optional[str] = None) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """Choose the release whose effective window contains the DOS. Returns (chosen, all_of_family)."""
    iso = _norm_dos(dos)
    fam = [r for r in discover_releases(root) if r["family"] == family]
    for r in fam:
        if r["effective_start"] and r["effective_end"] and r["effective_start"] <= iso <= r["effective_end"]:
            return r, fam
    return (fam[0] if len(fam) == 1 else None), fam


# --------------------------------------------------------------- DME lookups (exact)
# Mail-order diabetic-testing-supply codes priced from the National Mail-Order DTS file (KL = mail).
_DTS_CODES = {"A4233", "A4234", "A4235", "A4236", "A4253", "A4256", "A4258", "A4259", "A4250", "E0607"}


def dme_is_mail_order_dts(hcpcs: str, modifiers: Optional[List[str]]) -> bool:
    mods = {str(m).upper() for m in (modifiers or [])}
    return str(hcpcs).upper() in _DTS_CODES and "KL" in mods


def dme_check_competitive_bid(cba_fee_path: Optional[str], hcpcs: str) -> Dict[str, Any]:
    """Is the HCPCS competitively bid? -> present in the Former CBA fee-schedule file."""
    if not cba_fee_path or not os.path.exists(cba_fee_path):
        return {"competitively_bid": False, "checked": False}
    code = str(hcpcs).upper()
    for r in _read_rows(cba_fee_path):
        if r and r[0].strip().upper() == code:
            return {"competitively_bid": True, "checked": True, "row": r[:6]}
    return {"competitively_bid": False, "checked": True}


def _zip_in_file(path: Optional[str], zip5: str) -> Dict[str, Any]:
    if not path or not os.path.exists(path):
        return {"present": False, "checked": False}
    z = re.sub(r"\D", "", str(zip5 or ""))[:5]
    if not z:
        return {"present": False, "checked": True, "note": "no ZIP supplied"}
    for r in _read_rows(path):
        if any(re.sub(r"\D", "", str(c))[:5] == z for c in r if c):
            return {"present": True, "checked": True, "row": r}
    return {"present": False, "checked": True}


def is_rural_zip(rural_path: Optional[str], zip5: str) -> Dict[str, Any]:
    return _zip_in_file(rural_path, zip5)


def is_former_cba_zip(cba_zip_path: Optional[str], zip5: str) -> Dict[str, Any]:
    return _zip_in_file(cba_zip_path, zip5)


def find_dmepos_row(dmepos_path: str, hcpcs: str, claim_modifiers: Optional[List[str]] = None) -> Dict[str, Any]:
    """Locate the HCPCS row. If several rows exist for the code (modifier-specific pricing, e.g.
    NU/RR/UE), pick the one matching a pricing modifier on the claim; anatomical modifiers (RT/LT)
    are ignored for row matching. Returns the row + parsed fixed fields."""
    code = str(hcpcs).upper()
    pricing_mods = {str(m).upper() for m in (claim_modifiers or [])} & {
        "NU", "RR", "UE", "KM", "KN", "AU", "AV", "AW", "KE", "KF", "KL", "KC", "KU", "QB", "QF"}
    matches: List[List[str]] = [r for r in _read_rows(dmepos_path) if r and r[0].strip().upper() == code]
    if not matches:
        return {"found": False, "candidates": 0}
    chosen = matches[0]
    if len(matches) > 1 and pricing_mods:
        for r in matches:
            if (r[1].strip().upper() in pricing_mods) or (len(r) > 2 and r[2].strip().upper() in pricing_mods):
                chosen = r
                break
    return {
        "found": True, "candidates": len(matches), "row": chosen,
        "hcpcs": chosen[0].strip(), "modifier_1": chosen[1].strip(), "modifier_2": chosen[2].strip(),
        "jurisdiction": chosen[3].strip(), "category": chosen[4].strip(),
        "ceiling": chosen[5].strip(), "floor": chosen[6].strip(),
        "short_desc": chosen[_DME_COL_SHORTDESC - 1].strip() if len(chosen) >= _DME_COL_SHORTDESC else "",
        "all_modifiers": sorted({r[1].strip() for r in matches if r[1].strip()}),
    }


def read_state_rate(row: List[str], state_abbr: str, rural: bool) -> Dict[str, Any]:
    """Read the per-unit fee for the state + rural/non-rural from a DMEPOS data row."""
    st = (state_abbr or "").upper()
    nr_col = DME_STATE_COL_NR.get(st)
    if not nr_col:
        return {"ok": False, "error": f"state '{state_abbr}' not in DMEPOS layout"}
    col = (nr_col + 1) if rural else nr_col           # 1-indexed
    raw = row[col - 1].strip() if len(row) >= col else ""
    nr_raw = row[nr_col - 1].strip() if len(row) >= nr_col else ""
    try:
        amount = float(raw) if raw not in ("", None) else 0.0
    except ValueError:
        amount = 0.0
    try:
        nr_amount = float(nr_raw) if nr_raw not in ("", None) else 0.0
    except ValueError:
        nr_amount = 0.0
    return {
        "ok": True, "state": st, "rural": rural, "column": col, "column_name":
        f"{st} {'RURAL' if rural else 'NON-RURAL'}", "amount": amount, "nr_amount": nr_amount,
        "raw": raw,
    }


# ------------------------------------------ CMS Physician Fee Schedule (hierarchy 5 / rvu26b)
# CMS PFS "procedure status" codes that actually yield a Physician-Fee-Schedule payment. Anything
# else — X (statutory exclusion), I (not valid for Medicare), N (non-covered), E (excluded by
# regulation), B/P (bundled), etc. — is LISTED but NOT payable under the PFS. The CDID hierarchy
# walk must treat those as a miss and fall through to the next level (a code being PRESENT in the
# file is NOT the same as being PAYABLE).
_PFS_PAYABLE_STATUS = {"A", "R", "T"}
# PPRRVU CSV columns (0-indexed): 0 HCPCS · 3 STATUS CODE · 11 NON-FACILITY TOTAL · 12 FACILITY TOTAL.
_PFS_COL_STATUS, _PFS_COL_NONFAC_TOTAL, _PFS_COL_FAC_TOTAL = 3, 11, 12


def _num(v: Any) -> float:
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0


def pfs_file(root: Optional[str] = None) -> Optional[str]:
    """The CMS Physician Fee Schedule RVU file (rvu26b/PPRRVU…) — prefer the non-QPP national file."""
    root = root or _PROJECT_ROOT
    folder = os.path.join(root, "rvu26b")
    if not os.path.isdir(folder):
        return None
    cands = [f for f in os.listdir(folder) if f.lower().startswith("pprrvu") and f.lower().endswith(".csv")]
    if not cands:
        return None
    cands.sort(key=lambda f: (0 if "nonqpp" in f.lower() else 1, f.lower()))
    return os.path.join(folder, cands[0])


def pfs_lookup(hcpcs: str, root: Optional[str] = None) -> Dict[str, Any]:
    """Hierarchy-5 (CMS Physician Fee Schedule) payability check.

    Returns found / payable + the STATUS CODE and RVU totals. `payable` is True only when the
    procedure status is A/R/T AND a non-zero RVU total exists. A code that is listed but carries a
    non-payable status (e.g. DME code A6593 → status 'X', 0.00 totals) returns found=True,
    payable=False so the hierarchy walk keeps going to h6 instead of stopping at a phantom match.
    """
    code = str(hcpcs or "").upper().strip()
    path = pfs_file(root)
    if not path or not os.path.exists(path):
        return {"found": False, "payable": False, "checked": False, "note": "PFS (rvu26b) file not present"}
    for r in _read_rows(path):
        if r and str(r[0]).strip().upper() == code:
            status = (str(r[_PFS_COL_STATUS]).strip().upper() if len(r) > _PFS_COL_STATUS else "")
            nonfac = _num(r[_PFS_COL_NONFAC_TOTAL]) if len(r) > _PFS_COL_NONFAC_TOTAL else 0.0
            fac    = _num(r[_PFS_COL_FAC_TOTAL]) if len(r) > _PFS_COL_FAC_TOTAL else 0.0
            total  = max(nonfac, fac)
            payable = (status in _PFS_PAYABLE_STATUS) and total > 0
            if payable:
                note = f"listed with payable status '{status}' (RVU total {total:.2f})"
            elif status not in _PFS_PAYABLE_STATUS:
                note = f"listed but NOT payable under the PFS — procedure status '{status}'"
            else:
                note = f"listed with status '{status}' but 0.00 RVU total — no PFS price"
            return {"found": True, "payable": payable, "checked": True, "status_code": status,
                    "nonfac_total_rvu": nonfac, "fac_total_rvu": fac, "note": note}
    return {"found": False, "payable": False, "checked": True,
            "note": f"{code} is not on the CMS Physician Fee Schedule for this release"}
