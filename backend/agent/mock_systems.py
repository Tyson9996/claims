"""
Mock systems — CSV-backed lookups simulating four source systems:
  1. Tapestry — Claims          (Mockdata/claims.csv)
  2. Tapestry — Authorizations  (Mockdata/authorizations.csv)
  3. Auth Exception List        (Mockdata/auth_exception_list.csv)
  4. Provider Master            (Mockdata/providers.csv)

For the PoC, every "system call" is a pandas filter over a CSV. In a real build
each of these becomes an API client.
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional

import pandas as pd


_HERE = os.path.dirname(os.path.abspath(__file__))
_MOCK_DIR = os.path.normpath(os.path.join(_HERE, "..", "..", "Mockdata"))

# In-memory demo claims (created at runtime, not persisted to CSV).
_demo_claims: List[Dict] = []


# --- Loaders (cached on first read) -------------------------------------------

_cache: Dict[str, pd.DataFrame] = {}
_json_cache: Dict[str, Any] = {}


def _load(name: str) -> pd.DataFrame:
    if name not in _cache:
        path = os.path.join(_MOCK_DIR, f"{name}.csv")
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        _cache[name] = df
    return _cache[name]


def _load_json(path: str) -> Any:
    if path not in _json_cache:
        with open(path, encoding="utf-8") as f:
            _json_cache[path] = json.load(f)
    return _json_cache[path]


def _df_claims() -> Dict:
    """DataFile1 multi-line PRP10 claims keyed by claim_number (e.g. 'Claim010')."""
    return _load_json(os.path.join(_HERE, "datafile1_claims.json"))


def _member_data() -> Dict:
    """Mock member demographics + eligibility keyed by member_id."""
    data = _load_json(os.path.join(_MOCK_DIR, "PRP10", "mock_member.json"))
    return data.get("members", {})


def _cdid_data() -> Dict:
    """Mock CDID contracts keyed by 'vendor_id_lob'."""
    data = _load_json(os.path.join(_MOCK_DIR, "PRP10", "mock_cdid.json"))
    return data.get("contracts", {})


def reload_mock_data() -> None:
    """Force a re-read of all CSVs and JSON files (handy for the FastAPI dev loop)."""
    _cache.clear()
    _json_cache.clear()


# --- Claim enrichment helper --------------------------------------------------

def _enrich_claim(claim: Dict) -> Dict:
    """Additively merge member demographics, CDID TIN/NPI, and lines[] into a claim dict."""
    # Merge lines[], pend_lines[], num_lines from datafile1 (by claim_number)
    claim_number = claim.get("claim_number", "")
    if claim_number:
        df_entry = _df_claims().get(claim_number, {})
        if df_entry:
            for k in ("lines", "pend_lines", "num_lines", "vendor_specialty",
                      "prp10_line_number", "claim_trait"):
                if k in df_entry and k not in claim:
                    claim[k] = df_entry[k]
            # Ensure hold_codes reflects pend_codes from the JSON when CSV is empty
            if not claim.get("hold_codes") and df_entry.get("pend_codes"):
                claim["hold_codes"] = df_entry["pend_codes"]

    # Merge member demographics
    member_id = claim.get("member_id", "")
    if member_id:
        mem = _member_data().get(member_id, {})
        for k in ("member_name", "member_dob", "member_state", "relationship",
                  "plan_start", "plan_end"):
            if k in mem and not claim.get(k):
                claim[k] = mem[k]

        # Fallback to the DataFile1 MemberDemographic table (scenarios._DEMO) for members that
        # aren't in mock_member.json — e.g. the live-CDID MAS7012 member (KP56789MAS). This is the
        # SAME real demographic record the scenario builder uses; it surfaces the actual
        # name/DOB/state/relationship/ZIP so the Member tab renders instead of blanks. No values
        # are invented — fields absent from the source (e.g. plan_start/plan_end) stay blank.
        try:
            from agent.scenarios import _DEMO
        except Exception:
            _DEMO = {}
        demo = _DEMO.get(member_id) or {}
        if demo:
            for claim_key, demo_key in (("member_name", "name"), ("member_dob", "dob"),
                                        ("member_state", "state"), ("relationship", "rel")):
                if not claim.get(claim_key) and demo.get(demo_key):
                    claim[claim_key] = demo[demo_key]
            if not claim.get("member_zip") and demo.get("zip"):
                claim["member_zip"] = demo["zip"]
            if not claim.get("member_address") and demo.get("addr"):
                claim["member_address"] = demo["addr"]
            claim.setdefault("demographics", {
                "gender": demo.get("gender"), "city": demo.get("city"),
                "state": demo.get("state"), "zip": demo.get("zip"),
                "address_line1": demo.get("addr"),
                "subscriber_relationship": demo.get("rel"),
                "language_preference": demo.get("lang"),
            })

        # Member benefit / eligibility parameters — surfaced for the Member tab so the reasoning
        # tiles' "Member eligibility" source link lands on the values it references. Same lookup the
        # cost-share node uses; for a member absent from mock_member.json these are the DEFAULT
        # benefit assumptions (mocked to demonstrate the cost-share calc), NOT the claim source file.
        # Nested under `eligibility` so they never collide with flow eval-context variables.
        if "eligibility" not in claim:
            try:
                from agent import prp10_tools
                _el = prp10_tools.lookup_member_eligibility(member_id)
            except Exception:
                _el = {}
            _cr = _el.get("coinsurance_rate")
            claim["eligibility"] = {
                "moop_met": bool(_el.get("moop_met", False)),
                "deductible_balance": float(_el.get("deductible_balance") or 0.0),
                "coinsurance_rate": float(0.20 if _cr is None else _cr),
                "loa_on_file": bool(_el.get("loa_on_file", False)),
            }

    # Merge provider TIN and NPI from CDID
    vendor_id = claim.get("vendor_id", "")
    lob = claim.get("lob", "")
    if vendor_id and lob:
        contracts = _cdid_data()
        cdid = None
        for suffix in (lob, lob.replace("-", "_"), lob.replace(" ", "_")):
            cdid = contracts.get(f"{vendor_id}_{suffix}")
            if cdid:
                break
        if cdid:
            if not claim.get("tin"):
                claim["tin"] = cdid.get("tin", "")
            if not claim.get("npi"):
                claim["npi"] = cdid.get("npi", "")
            if not claim.get("vendor_specialty") and cdid.get("vendor_specialty"):
                claim["vendor_specialty"] = cdid["vendor_specialty"]

    # Surface the record's own provider TIN/NPI when the CDID mock has no entry for this vendor
    # (e.g. MAS7012, whose contract is the LIVE CDID, not the mock). Real values from datafile1.
    if not claim.get("tin") and claim.get("provider_tin"):
        claim["tin"] = claim["provider_tin"]
    if not claim.get("npi") and claim.get("provider_npi"):
        claim["npi"] = claim["provider_npi"]

    return claim


# --- Tapestry: Claims ---------------------------------------------------------

def list_claims() -> List[Dict]:
    """Return all claims as a list of dicts (used by the frontend picker)."""
    df = _load("claims")
    csv_rows = df.to_dict(orient="records")

    # Also surface DataFile1 multi-line PRP10 claims as DF-<claim_number> entries.
    # Skip claim_numbers already covered by the CSV to avoid duplicates in the list.
    covered_numbers = {r.get("claim_number", "") for r in csv_rows}
    df_rows: List[Dict] = []
    for claim_number, data in _df_claims().items():
        if claim_number in covered_numbers:
            continue
        pend_codes = data.get("pend_codes", [])
        df_rows.append({
            "claim_id":      f"DF-{claim_number}",
            "claim_number":  claim_number,
            "new_claim_id":  data.get("new_claim_id", ""),
            "claim_form":    data.get("claim_form", "CMS-1500"),
            "dos_from":      data.get("dos_from", ""),
            "dos_to":        data.get("dos_to", ""),
            "billed_amount": data.get("billed_amount", ""),
            "region":        data.get("region", ""),
            "lob":           data.get("lob", ""),
            "member_id":     data.get("member_id", ""),
            "member_name":   data.get("member_name", ""),
            "vendor_id":     data.get("vendor_id", ""),
            "vendor_name":   data.get("provider_name", ""),
            "provider_id":   data.get("provider_id", ""),
            "provider_name": data.get("provider_name", ""),
            "pos_code":      data.get("pos_code", ""),
            "hold_codes":    pend_codes,
            "info_codes":    [],
            "claim_trait":   data.get("claim_trait", "E"),
            "scenario":      "prp10",
        })

    # Dedup by claim_id — an injected demo claim can duplicate a base (CSV/datafile) claim of the
    # same id (e.g. MAS7012 opened from the playground is both a datafile row AND an inject). Keep the
    # FIRST occurrence (the base row, which carries the scenario tag) so the list has exactly one row
    # per claim and counts like "Awaiting review" are correct.
    seen: set = set()
    deduped: List[Dict] = []
    for c in csv_rows + df_rows + list(_demo_claims):
        cid = c.get("claim_id")
        if cid in seen:
            continue
        seen.add(cid)
        deduped.append(c)
    return deduped


def get_claim(claim_id: str) -> Optional[Dict]:
    # ── PLAY- prefix: playground scenario claims (auto-resolve after server restart) ──
    if claim_id.startswith("PLAY-"):
        from agent.scenarios import SCENARIOS
        for s in SCENARIOS:
            if s.get("claim", {}).get("claim_id") == claim_id:
                claim = dict(s["claim"])
                try:
                    claim["billed_amount"] = float(claim.get("billed_amount") or 0)
                except (ValueError, TypeError):
                    pass
                for field in ("info_codes", "hold_codes"):
                    if not isinstance(claim.get(field), list):
                        claim[field] = []
                return claim
        return None

    # ── DF- prefix: load directly from datafile1_claims.json ──────────────────
    if claim_id.startswith("DF-"):
        claim_number = claim_id[3:]  # "DF-Claim010" → "Claim010"
        data = _df_claims().get(claim_number)
        if not data:
            return None
        claim: Dict = dict(data)
        claim["claim_id"]    = claim_id
        claim["claim_form"]  = claim.get("claim_form", "CMS-1500")
        claim["scenario"]    = "prp10"
        pend_codes = claim.get("pend_codes", [])
        claim.setdefault("hold_codes", pend_codes)
        claim.setdefault("info_codes", [])
        try:
            claim["billed_amount"] = float(claim.get("billed_amount") or 0)
        except (ValueError, TypeError):
            pass
        return _enrich_claim(claim)

    # ── In-memory demo claims ──────────────────────────────────────────────────
    for c in _demo_claims:
        if c["claim_id"] == claim_id:
            return _enrich_claim(dict(c))

    # ── CSV claims ────────────────────────────────────────────────────────────
    df = _load("claims")
    hit = df[df["claim_id"] == claim_id]
    if hit.empty:
        return None
    row = hit.iloc[0].to_dict()

    # Normalize semicolon-separated code fields into lists
    row["info_codes"] = [c for c in str(row.get("info_codes", "")).split(";") if c]
    row["hold_codes"] = [c for c in str(row.get("hold_codes", "")).split(";") if c]

    # Normalize numerics
    try:
        row["billed_amount"] = float(row.get("billed_amount") or 0)
        row["line_units"]    = float(row.get("line_units") or 0)
        row["line_charge"]   = float(row.get("line_charge") or 0)
    except ValueError:
        pass

    return _enrich_claim(row)


# --- Tapestry: Authorizations -------------------------------------------------

def get_member_authorizations(member_id: str) -> List[Dict]:
    """All auths for a member — supervisor's lookup tool."""
    df = _load("authorizations")
    hits = df[df["member_id"] == member_id]
    auths: List[Dict] = []
    for _, r in hits.iterrows():
        rec = r.to_dict()
        rec["counters_authorized"] = int(rec.get("counters_authorized") or 0)
        rec["counters_remaining"]  = int(rec.get("counters_remaining") or 0)
        rec["managed_by_kppa_flag"] = str(rec.get("managed_by_kppa_flag", "")).strip().upper() == "TRUE"
        rec["authorized_cpts"] = [c for c in str(rec.get("authorized_cpts", "")).split(";") if c]
        auths.append(rec)
    return auths


def get_auth(auth_id: str) -> Optional[Dict]:
    df = _load("authorizations")
    hit = df[df["auth_id"] == auth_id]
    if hit.empty:
        return None
    rec = hit.iloc[0].to_dict()
    rec["counters_authorized"]  = int(rec.get("counters_authorized") or 0)
    rec["counters_remaining"]   = int(rec.get("counters_remaining") or 0)
    rec["managed_by_kppa_flag"] = str(rec.get("managed_by_kppa_flag", "")).strip().upper() == "TRUE"
    rec["authorized_cpts"]      = [c for c in str(rec.get("authorized_cpts", "")).split(";") if c]
    return rec


# --- Auth Exception List ------------------------------------------------------

def lookup_auth_exception(vendor_name: str, region: str) -> Optional[Dict]:
    """
    Vendor + region match against the Auth Exception List.
    Returns the matching row or None.
    """
    if not vendor_name:
        return None
    df = _load("auth_exception_list")
    today = date.today().isoformat()
    hits = df[
        (df["vendor_name"].str.lower() == vendor_name.lower())
        & (df["region"] == region)
        & (df["effective_from"] <= today)
        & (df["effective_to"] >= today)
    ]
    if hits.empty:
        return None
    return hits.iloc[0].to_dict()


# --- Provider Master ----------------------------------------------------------

def get_provider(provider_id: str) -> Optional[Dict]:
    df = _load("providers")
    hit = df[df["provider_id"] == provider_id]
    if hit.empty:
        return None
    rec = hit.iloc[0].to_dict()
    try:
        rec["network_level"] = int(rec.get("network_level") or 0)
    except ValueError:
        pass
    return rec


# --- Helpers ------------------------------------------------------------------

def parse_date(s: str) -> Optional[date]:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


# --- Demo claim helpers --------------------------------------------------------

def create_demo_claim(dlp_id: str, dlp_name: str = "") -> Dict:
    """Generate a synthetic claim for the given DLP and store it in-memory."""
    code = (dlp_name or dlp_id).split()[0]          # e.g. "AUH12", "DUP01"
    ts   = str(int(time.time() * 1000))[-7:]         # 7-char suffix for uniqueness
    claim_id = f"DEMO-{code}-{ts}"
    claim: Dict = {
        "claim_id":     claim_id,
        "claim_number": f"CLM-DEMO-{ts}",
        "claim_form":   "UB-04",
        "dos_from":     "2024-10-01",
        "dos_to":       "2024-10-01",
        "billed_amount":"12500.00",
        "region":       "NCAL",
        "lob":          "Commercial",
        "member_id":    f"MBR-DM-{ts}",
        "member_name":  f"Demo Patient ({code})",
        "member_dob":   "1978-06-15",
        "vendor_id":    "VND-9001",
        "vendor_name":  "Plan Demo Surgical Center",
        "provider_id":  "PRV-DM-001",
        "provider_name":"Demo Provider MD",
        "pos_code":     "21",
        "pos_zip":      "94105",
        "claim_trait":  "I",
        "group_number": "GRP-DEMO",
        "info_codes":   "",
        "hold_codes":   code if "AUH" in code.upper() else "",
        "line_cpt":     "27447",
        "line_rev_code":"0360",
        "line_units":   "1",
        "line_charge":  "12500.00",
        "scenario":     dlp_id,   # marks claim as a demo tied to this DLP
    }
    _demo_claims.append(claim)
    return claim


def delete_demo_claim(claim_id: str) -> bool:
    """Remove an in-memory demo claim. Returns True if found and removed."""
    global _demo_claims
    before = len(_demo_claims)
    _demo_claims = [c for c in _demo_claims if c["claim_id"] != claim_id]
    return len(_demo_claims) < before


def reset_demo_claims() -> List[str]:
    """Clear all in-memory demo claims. Returns the IDs that were removed."""
    global _demo_claims
    removed = [c["claim_id"] for c in _demo_claims]
    _demo_claims = []
    return removed
