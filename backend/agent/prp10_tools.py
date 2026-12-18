"""
PRP10 Pricing Claims — Tool Layer

Deterministic mock lookups for all external data sources the PRP10 flow needs.
In production each function becomes a real API/database call. In the PoC every
lookup hits a JSON file in Mockdata/PRP10/.

Called once at flow-start via load_prp10_context() which pre-populates the eval
context so all decision-node validation expressions can resolve correctly.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

_HERE = os.path.dirname(os.path.abspath(__file__))
_MOCK_DIR = os.path.normpath(os.path.join(_HERE, "..", "..", "Mockdata", "PRP10"))

_cache: Dict[str, Any] = {}


def _load(name: str) -> Any:
    if name not in _cache:
        path = os.path.join(_MOCK_DIR, f"{name}.json")
        with open(path, encoding="utf-8") as f:
            _cache[name] = json.load(f)
    return _cache[name]


# ---------------------------------------------------------------------------
# CDID / Contract lookup
# ---------------------------------------------------------------------------

def lookup_cdid(vendor_id: str, lob: str, dos: str = "") -> Dict:
    """
    Lookup the contract (CDID) for a vendor + LOB, validating the claim's DOS against the
    contract's effective/expiration window.

    Per the DLP (line 52-54): "Review the CDID that matches the claim, including details such
    as LOB, type of service, DOS, and effective date." So a CDID only applies when the claim's
    DOS falls inside the contract's effective..expiration window. Production key:
    TIN + market + LOB + DOS. PoC proxy: vendor_id + lob (+ the DOS window).

    A genuinely NON-CONTRACTED provider has no contract → no CDID (`cdid_found: false`,
    `contracted: false`); such claims follow the market's non-contracted process, not the CDID
    pricing path. Returns cdid_found / cdid_active / contracted + all contract terms.
    """
    data = _load("mock_cdid")
    contracts = data.get("contracts", {})
    hit = None
    for suffix in [lob, lob.replace("-", "_"), lob.replace(" ", "_")]:
        hit = contracts.get(f"{vendor_id}_{suffix}")
        if hit:
            break
    if not hit:
        return {"cdid_found": False, "cdid_active": False, "contracted": False,
                "vendor_id": vendor_id, "lob": lob}

    rec = dict(hit)
    rec.setdefault("contracted", bool(rec.get("cdid_found", True)))
    # DOS / effective-date validation. If the claim DOS is outside the contract window the
    # contract does not apply for this claim → not a usable CDID for pricing.
    eff, exp = rec.get("effective_date"), rec.get("expiration_date")
    active = True
    if dos and eff and str(dos) < str(eff):
        active = False
    if dos and exp and str(dos) > str(exp):
        active = False
    rec["cdid_active"] = active
    if not active:
        rec["cdid_found"] = False
        rec["cdid_inactive_reason"] = f"DOS {dos} outside contract window {eff}..{exp}"
    return rec


# ---------------------------------------------------------------------------
# QUEST Integration (QI) memo lookup — Hawaii Medicaid only
# ---------------------------------------------------------------------------

def lookup_qi_memo(lob: str, region: str, dos: str = "") -> Dict:
    """
    Return QI memo fields (qi_-prefixed) for Hawaii Medicaid claims whose DOS falls
    inside a memo period.  Returns qi_memo_required=False for all other claims.
    DLP lines 52-54: "For QUEST claims, review the QI memo for the DOS of the claim."
    """
    rk = _region_key(region)
    if rk != "HI" or "medicaid" not in lob.lower():
        return {"qi_memo_required": False, "qi_memo_found": False}
    data = _load("mock_qi_memo")
    for memo in data.get("memos", {}).values():
        eff = memo.get("effective_date", "")
        exp = memo.get("expiration_date", "9999-12-31")
        if dos and eff <= dos <= exp:
            return {
                "qi_memo_required":       True,
                "qi_memo_found":          True,
                "qi_memo_id":             memo["memo_id"],
                "qi_memo_effective":      eff,
                "qi_memo_expiration":     exp,
                "qi_pricing_method":      memo.get("pricing_method"),
                "qi_rate_percent":        memo.get("rate_percent", 1.0),
                "qi_triage_fee_included": memo.get("triage_fee_included", False),
                "qi_triage_fee_pos":      memo.get("triage_fee_pos", []),
                "qi_triage_fee_amount":   memo.get("triage_fee_amount", 0.0),
                "qi_jcode_routing":       memo.get("jcode_routing"),
                "qi_modifier_25_policy":  memo.get("modifier_25_policy"),
                "qi_modifier_jz_policy":  memo.get("modifier_jz_policy"),
                "qi_cost_share":          memo.get("cost_share"),
            }
    return {"qi_memo_required": True, "qi_memo_found": False}


def derive_qi_pricing_instruction(qi_data: Dict, claim: Dict) -> str:
    """
    Determine the QI memo pricing instruction for a QUEST claim.
    Uses service-line POS codes (not header POS) per PM guidance.
    Returns: "triage_er" | "jcodes_clh27_only" | "fee_schedule" | "pending"
    """
    lines = claim.get("lines", [])
    line_pos = {str(ln.get("pos", "")) for ln in lines}
    triage_pos = set(qi_data.get("qi_triage_fee_pos") or [])
    has_triage = qi_data.get("qi_triage_fee_included") and bool(triage_pos & line_pos)
    has_jcodes = any(str(ln.get("cpt", "")).startswith("J") for ln in lines)
    if has_triage:
        return "triage_er"
    if has_jcodes and qi_data.get("qi_jcode_routing") == "clh27":
        return "jcodes_clh27_only"
    if qi_data.get("qi_pricing_method") == "medicare_fee_schedule":
        return "fee_schedule"
    return "pending"


# ---------------------------------------------------------------------------
# Coordination of Benefits (COB) — primary-payer payment lookup
# ---------------------------------------------------------------------------

def lookup_cob(claim_number: str) -> Dict:
    """
    Return the primary payer's payment for a claim, as a secondary payer would read it from the
    primary's EOB/835. Used at adjudication for payer-of-last-resort coordination: Plan pays only
    the residual after the primary payment. Absence of a record means Plan is primary
    (primary_paid = 0). Production key: claim + member + primary carrier; PoC proxy: claim_number.
    """
    if not claim_number:
        return {"cob_on_file": False, "primary_paid": 0.0}
    try:
        data = _load("mock_cob")
    except FileNotFoundError:
        return {"cob_on_file": False, "primary_paid": 0.0}
    rec = (data.get("cob_records", {}) or {}).get(claim_number)
    if not rec:
        return {"cob_on_file": False, "primary_paid": 0.0}
    return {
        "cob_on_file":   True,
        "primary_paid":  float(rec.get("primary_paid") or 0.0),
        "primary_payer": rec.get("primary_payer"),
        "cob_sequence":  rec.get("cob_sequence"),
    }


# ---------------------------------------------------------------------------
# Fee schedule lookup
# ---------------------------------------------------------------------------

def lookup_fee_schedule(cpt: str, region: str, lob: str = "Medicare",
                        pricing_method: str = "") -> Dict:
    """
    Return the allowed amount and GPCI factor for a CPT + region.

    The fee schedule is chosen by the CONTRACT PRICING METHOD, NOT the claim's LOB. Per the DLP,
    "Pay Per Medicare Fee Schedule" prices off the CMS/Medicare fee schedule based on DOS — so a
    Medicaid-LOB claim whose contract says ``medicare_fee_schedule`` MUST use the Medicare FS and
    MUST NOT fall back to any other schedule based on LOB.

    If the Medicare FS has no rate for the CPT, no price is returned (``price_returned=False``) so
    the claim escalates/routes for a pricing source/directive rather than being mis-priced off the
    wrong schedule. (Previously this keyed off LOB and silently returned a Medi-Cal rate for any
    Medicaid claim even when the contract said Medicare FS.)
    """
    data = _load("mock_fee_schedule")
    rk = _region_key(region)

    # "Pay Per Medicare Fee Schedule" → CMS / Medicare fee schedule for the region only.
    rates = data.get("medicare_fs", {}).get(cpt, {}).get(rk)
    if rates:
        return {**rates, "schedule": "Medicare", "price_returned": True}

    return {"allowed_amount": None, "gpci_factor": 1.0, "schedule": None, "price_returned": False}


def lookup_asc_rate(cpt: str, region: str) -> Dict:
    """Return the ASC base rate and wage index for a CPT + region."""
    data = _load("mock_fee_schedule")
    rk = _region_key(region)
    rates = data.get("asc_rates", {}).get(cpt, {}).get(rk)
    return dict(rates) if rates else {"base_rate": None, "wage_index": 1.0}


# ---------------------------------------------------------------------------
# Modifier rate lookup
# ---------------------------------------------------------------------------

def lookup_modifier_rate(modifier_code: str, region: str) -> Optional[float]:
    """
    Return the reduction multiplier for a modifier + region.
    e.g. 0.50 means pay 50% of allowed. None means not applicable / pend.
    """
    data = _load("mock_modifier_rates")
    rk = _modifier_region_key(region)
    rate_map = data.get("modifier_rates", {}).get(str(modifier_code).upper(), {})
    return rate_map.get(rk)


def lookup_all_modifier_rates(modifier_codes: List[str], region: str) -> Dict[str, Optional[float]]:
    """Return {modifier_code: multiplier} for a list of modifiers."""
    return {mod: lookup_modifier_rate(mod, region) for mod in modifier_codes}


def _fmt_modifier_cell(v: Any) -> str:
    """Render one modifier-table cell for the reviewer reference popup.
    Numbers → '% of allowed'; PEND/N/A verbatim; the 'varies by …' dicts → a best-effort
    percent with a '*' so the footnote can explain it varies."""
    if v is None:
        return "—"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        return f"{float(v) * 100:.0f}%"
    if isinstance(v, str):
        return "PEND" if v == "PEND" else ("N/A" if v == "N/A" else v)
    if isinstance(v, dict):
        if "rate" in v:                       # co-surgery (may carry a split)
            return f"{float(v['rate']) * float(v.get('split', 1.0)) * 100:.0f}%*"
        if "rate_if_true" in v:               # conditional on CDID
            return f"{float(v['rate_if_true']) * 100:.0f}% / {float(v['rate_if_false']) * 100:.0f}%*"
        if "first_code" in v:                 # first vs subsequent
            return f"{float(v['first_code']) * 100:.0f}% / {float(v['subsequent_codes']) * 100:.0f}%*"
        if "conditional_by_code_range" in v or "default" in v:  # varies by CPT range
            return f"{float(v.get('default', 1.0)) * 100:.0f}%*"
    return "*"


def build_modifier_rate_reference(region: str,
                                  modifier_codes: Optional[List[str]] = None,
                                  resolved: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build the modifier × region reduction-rate reference for the walkthrough popup.

    Reads the authoritative mock_modifier_rates.json (the same table the flow prices from) and
    returns a display-ready payload: the full table, the 'not listed → 100%' rule note, and a
    plain 'what this means for this claim' line. Purely for display — no pricing logic here."""
    data     = _load("mock_modifier_rates")
    rates    = data.get("modifier_rates", {}) or {}
    meta     = data.get("metadata", {}) or {}
    regions  = meta.get("regions") or ["HI", "NW", "MAS", "CA", "CO", "GA"]
    rk       = _modifier_region_key(region)
    note     = ((((data.get("special_rules") or {}).get("default_if_not_listed") or {})
                 .get("description"))
                or "If a modifier is not listed in this table, pay at 100% of the allowed amount.")

    rows = []
    for mod in sorted(rates.keys(), key=lambda m: (len(m), m)):
        row = {"Modifier": mod}
        for rg in regions:
            row[rg] = _fmt_modifier_cell(rates[mod].get(rg))
        rows.append(row)

    ref: Dict[str, Any] = {
        "kind": "table",
        "title": "Modifier reduction rates by region",
        "subtitle": f"Source: {meta.get('source', 'PRP10 DLP (DIN 01-400-109)')}",
        "note": note,
        "columns": ["Modifier"] + list(regions),
        "highlight_column": rk if rk in regions else None,
        "rows": rows,
        "footnotes": [
            "Each rate is the percentage of the allowed amount paid when that modifier applies.",
            "*  rate varies by CPT range, modifier position, or CDID terms — see the DLP.",
        ],
    }

    # Plain-language "for this claim" line so the reviewer sees why this step landed where it did.
    if modifier_codes:
        parts = []
        for m in modifier_codes:
            mm = str(m).upper()
            rv = (resolved or {}).get(m, (resolved or {}).get(mm))
            if mm not in rates:
                parts.append(f"modifier {mm} isn't listed for {rk}, so it pays at 100%")
            elif isinstance(rv, (int, float)):
                parts.append(f"modifier {mm} pays at {float(rv) * 100:.0f}%")
            elif rv == "PEND":
                parts.append(f"modifier {mm} pends for manual review")
            else:
                parts.append(f"modifier {mm}: see the {rk} column")
        if parts:
            ref["applies"] = "This claim — " + "; ".join(parts) + "."
    return ref


# ---------------------------------------------------------------------------
# PSI (Optum rate manager)
# ---------------------------------------------------------------------------

def lookup_psi(vendor_id: str, cpt: str) -> Dict:
    """
    Check Optum PSI rate manager for a vendor + CPT.
    Returns: vendor_in_rate_manager, price_returned, psi_price, sp1_cms_rate_found.
    """
    data = _load("mock_psi")
    vendor = data.get("vendors", {}).get(vendor_id, {})
    if not vendor.get("vendor_in_rate_manager"):
        return {"vendor_in_rate_manager": False, "price_returned": False,
                "psi_price": None, "sp1_cms_rate_found": False}
    cpt_rate = vendor.get("rates", {}).get(cpt)
    if cpt_rate:
        return {"vendor_in_rate_manager": True, **cpt_rate}
    return {"vendor_in_rate_manager": True, "price_returned": False,
            "psi_price": None, "sp1_cms_rate_found": False}


# ---------------------------------------------------------------------------
# Prior authorization (PRP10 — distinct from AUH12 auth check)
# ---------------------------------------------------------------------------

def lookup_prior_auth(member_id: str, vendor_id: str, cpt: str) -> Dict:
    """
    Return prior auth match for member + vendor + CPT.
    Returns: prior_auth_found, prior_auth_amount, auth_id.
    """
    data = _load("mock_auth")
    for auth in data.get("authorizations", []):
        if (auth.get("member_id") == member_id
                and auth.get("vendor_id") == vendor_id
                and cpt in auth.get("authorized_cpts", [])):
            return {
                "prior_auth_found": True,
                "prior_auth_amount": float(auth.get("prior_auth_amount") or 0),
                "auth_id": auth["auth_id"],
            }
    return {"prior_auth_found": False, "prior_auth_amount": None, "auth_id": None}


# ---------------------------------------------------------------------------
# Member eligibility
# ---------------------------------------------------------------------------

def lookup_member_eligibility(member_id: str) -> Dict:
    """
    Return eligibility details: moop_met, deductible_balance, coinsurance_rate, loa_on_file.
    """
    data = _load("mock_member")
    member = data.get("members", {}).get(member_id)
    if member:
        return {k: v for k, v in member.items() if not k.startswith("_")}
    return {"moop_met": False, "deductible_balance": 0.0,
            "coinsurance_rate": 0.20, "loa_on_file": False}


# ---------------------------------------------------------------------------
# Human-in-the-loop responses
# ---------------------------------------------------------------------------

def lookup_human_response(response_type: str) -> Dict:
    """Return the pre-set human response for a given pause type."""
    data = _load("mock_human_responses")
    resp = data.get("responses", {}).get(response_type, {})
    return {k: v for k, v in resp.items() if not k.startswith("_")} if resp else {f"{response_type}_received": False}


# ---------------------------------------------------------------------------
# Reference misc tables
# ---------------------------------------------------------------------------

def lookup_reference_misc(table_name: str, key: Any = None) -> Any:
    """Generic lookup into mock_reference_misc for any reference table."""
    data = _load("mock_reference_misc")
    table = data.get(table_name)
    if table is None:
        return None
    if key is None:
        return {k: v for k, v in table.items() if not k.startswith("_")}
    return table.get(str(key))


# ---------------------------------------------------------------------------
# Region-specific scenario classification (tight gating)
# ---------------------------------------------------------------------------

def _line_rev_codes(claim: Dict) -> set:
    """All rev codes on the claim (held line + lines[]), with and without leading zeros."""
    out: set = set()
    def _add(rc):
        rc = str(rc or "").strip()
        if rc:
            out.add(rc)
            out.add(rc.lstrip("0") or "0")
    for ln in (claim.get("lines") or []):
        _add(ln.get("rev_code"))
    _add(claim.get("line_rev_code"))
    return out


def _line_cpts(claim: Dict) -> set:
    """All CPT/HCPCS on the claim (held line + lines[]), upper-cased."""
    out = {str(ln.get("cpt") or "").strip().upper() for ln in (claim.get("lines") or []) if ln.get("cpt")}
    hc = str(claim.get("line_cpt") or "").strip().upper()
    if hc:
        out.add(hc)
    out.discard("")
    return out


def _pos_state(claim: Dict) -> str:
    """Service-facility state (CMS box 32) for NW OR/WA pricing — explicit claim field only."""
    return str(claim.get("pos_state") or claim.get("provider_state") or "").strip().upper()


def classify_prp10_scenario(claim: Dict, cdid: Dict, ctx: Dict) -> Dict[str, Any]:
    """
    Derive the region-specific scenario code from the claim's OWN facts, gated TIGHTLY to the DLP's
    stated scope. Returns {<region>_scenario_code: code|None, 'multiple_surgeries': bool}.

    A code is set ONLY on an exact match; otherwise None -> the region default (escalate) branch.
    The region scenario trees are reached only on the contract-language DEFAULT path (a CDID with no
    standard pricing method), so claims priced by a contract method (prior auth / Medicare FS / case
    rate / per diem / timed anesthesia / status-T / NDC) are never classified here. Gates use the
    claim's region / provider TIN / vendor name / rev codes / HCPCS / DOS / LOB plus the DLP-exact
    reference tables — no fabricated code lists.
    """
    region = _region_key(claim.get("region", ""))
    lob    = (claim.get("lob") or "").lower()
    tin    = str(claim.get("provider_tin") or "").replace("-", "")
    vname  = (claim.get("vendor_name") or claim.get("provider_name") or "").lower()
    dos    = str(ctx.get("dos") or claim.get("dos_from") or "")
    revs   = _line_rev_codes(claim)
    cpts   = _line_cpts(claim)
    state  = (str(claim.get("state") or "").strip().upper() or _pos_state(claim))

    codes: Dict[str, Any] = {
        "ca_scenario_code": None, "co_scenario_code": None, "nw_scenario_code": None,
        "mas_scenario_code": None, "hi_scenario_code": None, "cp_scenario_code": None,
        "multiple_surgeries": False,
    }

    def _ref(name):
        return lookup_reference_misc(name) or {}

    # ── Choice Products (orthogonal to region; routed via is_choice_product) ──
    # CP claims reach decision_cp_scenario (not the region trees), so classify them first and return.
    if bool(claim.get("is_choice_product")):
        pos = str(claim.get("place_of_service") or claim.get("pos_code") or "")
        if (claim.get("is_vmie") or "vmie" in vname) and region in ("NCAL", "SCAL", "GA", "HI", "MAS"):
            codes["cp_scenario_code"] = "cp_1_vmie"                  # KPIC VMIE — 100% billed (DLP 1477-1488)
        elif claim.get("is_ground_ambulance"):
            codes["cp_scenario_code"] = "cp_2_ground_amb"           # GA handoff / CA-MAS 2T-3T+TPN COD08 (DLP 1489-1508)
        elif region == "NW" and tin in ("260381897", "834352493"):
            codes["cp_scenario_code"] = "cp_3_dual_choice"          # NW dual non-config — 100% billed (DLP 1509-1515)
        elif claim.get("is_non_par") and pos in (
                "20", "21", "22", "23", "24", "31", "51", "52", "53", "55", "56", "57", "61", "62"):
            codes["cp_scenario_code"] = "cp_4_hb1251"               # Virginia HB1251 — schedule/FairHealth/100% (DLP 1516-1539)
        return codes

    # ── Northwest ────────────────────────────────────────────────────────────
    if region == "NW":
        sb  = _ref("sb6127_6228")
        dxs = {str(d).upper() for d in (claim.get("diagnosis_codes") or [])}
        pep_jc, od_jc = set(sb.get("pep_jcodes", [])), set(sb.get("od_jcodes", []))
        pep_dx = {str(d).upper() for d in sb.get("pep_dx", [])}
        # PEP J-codes require a PEP diagnosis (DLP 586-588); OD J-codes need no dx validation.
        sb_ok = ((cpts & pep_jc and dxs & pep_dx) or (cpts & od_jc))
        if cpts & {"R0070", "R0075"}:
            codes["nw_scenario_code"] = "nw_5_portable_xray"
        elif "253" in revs:
            codes["nw_scenario_code"] = "nw_4_rc253"
        elif (state == "WA" and dos >= str(sb.get("effective_date", "9999-99-99"))
              and lob in {l.lower() for l in sb.get("lobs", [])}
              and vname in {f.lower() for f in sb.get("facilities", [])} and sb_ok):
            codes["nw_scenario_code"] = "nw_7_hiv_pep"
        elif "salem emergency" in vname and "commercial" in lob:
            codes["nw_scenario_code"] = "nw_3_salem_ep"
        elif revs & {"651", "652", "655", "656", "657", "658", "659"}:   # hospice -> OHP CLH33/CLP54 (handoff)
            codes["nw_scenario_code"] = "nw_1_hospice"
        elif claim.get("is_dhs"):                                        # DHS OR/WA cover-letter (lesser-of; escalate)
            codes["nw_scenario_code"] = "nw_2_dhs"
        elif claim.get("is_outlier"):                                    # outlier -> NW Outlier Guide (escalate)
            codes["nw_scenario_code"] = "nw_6_outlier"

    # ── Mid-Atlantic States ──────────────────────────────────────────────────
    elif region == "MAS":
        oe = _ref("mas_obs_er")
        if {str(oe.get("obs_rev_code", "762")), str(oe.get("er_rev_code", "450"))} & revs:
            codes["mas_scenario_code"] = "mas_3_obs_er"
        elif cpts & {"98940", "98941", "98942", "98943"}:
            codes["mas_scenario_code"] = "mas_6_chiro"
        elif (revs & {"250", "636"}) or ("A0999" in cpts):
            codes["mas_scenario_code"] = "mas_2_invoice"
        elif any(rc.startswith("19") and len(rc) == 3 for rc in revs):     # SNF level-of-care Rev 19x
            codes["mas_scenario_code"] = "mas_4_snf"
        elif {str(m).upper() for m in (claim.get("modifier_codes") or [])} & {"L1A", "L2A", "L3A"}:
            codes["mas_scenario_code"] = "mas_1_aba"                        # ABA non-standard modifiers -> UM CLH52 (handoff)
        elif any(rc.startswith("082") or rc.startswith("083") for rc in revs):
            codes["mas_scenario_code"] = "mas_5_dialysis"                   # dialysis/ESRD -> CH223/PRP03 (handoff)

    # ── California (NCAL / SCAL) ──────────────────────────────────────────────
    elif region in ("NCAL", "SCAL"):
        ims = _ref("ims_pcr"); wb = _ref("ca_well_baby"); imp = _ref("ca_sw_implant")
        if tin and tin in set(ims.get("tins", [])) and (cpts & set(ims.get("cpts", []))):
            codes["ca_scenario_code"] = "ca_3_ims_pcr"
        elif (tin and tin == str(wb.get("tin", "")) and (revs & set(wb.get("rev_codes", [])))
              and dos >= str(wb.get("dos_on_or_after", "9999-99-99"))):
            codes["ca_scenario_code"] = "ca_8_well_baby"
        elif tin and tin == str(imp.get("tin", "")) and (revs & set(imp.get("rev_codes", []))):
            codes["ca_scenario_code"] = "ca_12_implants"
        elif cpts & {"H2016", "H0043", "S5170", "T2040", "T2041"}:
            codes["ca_scenario_code"] = "ca_2_calaim"
        elif revs & {"651", "652", "655", "656", "657", "658", "659"}:
            codes["ca_scenario_code"] = "ca_10_hospice"
        elif claim.get("is_sdhhd"):
            codes["ca_scenario_code"] = "ca_4_sdhhd"
        elif tin in ("621323090", "953529889"):                          # DaVita / Haemo Stat bedside dialysis
            codes["ca_scenario_code"] = "ca_5_bedside_dialysis"
        elif cpts & {"01967", "01968"}:                                  # OB epidural -> CAT (handoff)
            codes["ca_scenario_code"] = "ca_11_ob_epidural"
        elif {str(m).upper() for m in (claim.get("modifier_codes") or [])} & {"P3", "P4", "P5", "P6"}:
            codes["ca_scenario_code"] = "ca_6_p3_p6"                      # non-standard P3-P6 -> UM (handoff)
        elif any(rc.startswith("042") or rc.startswith("044") for rc in revs):
            codes["ca_scenario_code"] = "ca_9_home_health"               # home health -> external spreadsheet rate
        elif claim.get("is_asc") or cdid.get("asc_required"):
            codes["ca_scenario_code"] = "ca_7_2006_grouper"              # 2006 ASC grouper -> external tool + CDID
        elif ("medicaid" in lob or "medi-cal" in lob) and any(
                bt for bt in [str(claim.get("bill_type") or "")] if bt[:3] in (
                    "131","132","133","134","135","136","137","141","142","143","144","145","146","147")):
            codes["ca_scenario_code"] = "ca_1_medi_cal"                  # Medi-Cal FS selection -> external rate

    # ── Colorado ─────────────────────────────────────────────────────────────
    elif region == "CO":
        if "columbine" in vname and (cpts & {"98940", "98941", "98942", "98943"}):
            codes["co_scenario_code"] = "co_2_columbine"
        elif (any(rc.startswith("19") and len(rc) == 3 for rc in revs)
              or "snf" in (claim.get("service_type") or "").lower()):
            codes["co_scenario_code"] = "co_1_snf"

    # ── Hawaii ───────────────────────────────────────────────────────────────
    elif region == "HI":
        hi = _ref("hi_scenarios")
        kap_lobs = {l.lower() for l in hi.get("kapiolani_lobs", [])}
        if tin and tin in set(hi.get("cardiology_tins", [])):
            codes["hi_scenario_code"] = "hi_1"                       # cardiology — Emi Lee directive (handoff)
        elif tin and tin == str(hi.get("kapiolani_tin", "")) and lob in kap_lobs:
            codes["hi_scenario_code"] = "hi_2_kapiolani"            # Kapiolani stop loss -> CLP18 (handoff)
        elif tin and tin in set(hi.get("ivf_tins", [])):
            codes["hi_scenario_code"] = "hi_3_ivf"                   # IVF — injectables require specific auth
            codes["is_hi_ivf_vendor"] = True                        # consumed by decision_hi_3_ivf_tin

    # ── Georgia (Emory multiple surgery — a claim flag, not a scenario code) ──
    elif region == "GA":
        surg = [ln for ln in (claim.get("lines") or [])
                if str(ln.get("cpt") or "")[:1] in ("1", "2", "3", "4", "5", "6")]
        if "emory" in vname and len(surg) > 1:
            codes["multiple_surgeries"] = True

    return codes


# ---------------------------------------------------------------------------
# Context pre-loader — called once at the start of every PRP10 flow walk
# ---------------------------------------------------------------------------

def select_prp10_line(claim: Dict) -> Dict[str, Any]:
    """
    Service-line resolution (PRP10 holds a specific line). If the claim carries a
    multi-line structure (`lines[]` + `pend_lines[]`), find the line that the PRP10
    pend sits on and PROMOTE its values into the claim's top-level line_* fields, so
    the existing single-line pricing flow prices THAT held line. Header-level holds
    (CHL_IsLine=0, e.g. Claim012/013) price the indicated line but are flagged
    `prp10_is_header` so the disposition reflects claim/header-level handling.

    Returns a dict of service-line context fields (prp10_is_header, prp10_line_number,
    other_pend_codes, total_line_count). Back-compatible: a claim with no `lines[]` is
    untouched and behaves exactly as before.
    """
    info: Dict[str, Any] = {
        "prp10_is_header": bool(claim.get("prp10_is_header", False)),
        "prp10_line_number": claim.get("prp10_line_number"),
        "other_pend_codes": list(claim.get("other_pend_codes") or []),
        "total_line_count": 1,
    }
    lines = claim.get("lines")
    if not lines:
        return info
    # Real line count comes from the claim header (CH_Number_of_Lines) when provided; the
    # fixture only carries the held line + a representative sibling, so fall back to len(lines).
    info["total_line_count"] = int(claim.get("num_lines") or len(lines))

    pend_lines = claim.get("pend_lines") or []
    prp10_pend = next((p for p in pend_lines if str(p.get("hold_code")) == "PRP10"), None)
    held_no = (prp10_pend.get("line_number") if prp10_pend else None) or claim.get("prp10_line_number")
    if prp10_pend is not None:
        info["prp10_is_header"] = not bool(prp10_pend.get("is_line", True))
    info["prp10_line_number"] = held_no

    held = next((ln for ln in lines if str(ln.get("line_number")) == str(held_no)), None)
    if held is None:
        held = lines[0]
    # Promote the held line into the claim's single-line fields the engine reads.
    if held.get("cpt"):
        claim["line_cpt"] = held.get("cpt")
    claim["line_rev_code"] = held.get("rev_code")
    claim["modifier_codes"] = list(held.get("modifiers") or [])
    if held.get("pos"):
        claim["pos_code"] = held.get("pos")
    if held.get("billed") is not None:
        claim["line_charge"] = held.get("billed")
    claim["line_units"] = held.get("units", 1)

    # Remaining pend codes (other than PRP10 / its NW twin CP137) continue per their own
    # DLPs once PRP10 is resolved — captured here for the "continue other codes" depiction.
    if not info["other_pend_codes"]:
        codes = []
        for p in pend_lines:
            hc = str(p.get("hold_code") or "")
            if hc and hc not in ("PRP10", "CP137") and hc not in codes:
                codes.append(hc)
        # also any header-level pend codes carried on the claim
        for hc in (claim.get("pend_codes") or claim.get("hold_codes") or []):
            if hc and hc not in ("PRP10", "CP137") and hc not in codes:
                codes.append(hc)
        info["other_pend_codes"] = codes
    return info


def load_prp10_context(claim: Dict) -> Dict:
    """
    Pre-fetch ALL external data for a PRP10 claim and return as a flat context dict.
    The flow engine merges this into `state` before the walk starts so every
    decision-node validation expression can resolve correctly without mid-walk calls.
    """
    # Service-line resolution first: promote the PRP10-held line into line_* fields.
    sl_info = select_prp10_line(claim)

    vendor_id    = claim.get("vendor_id", "")
    lob          = claim.get("lob", "")
    region       = claim.get("region", "")
    cpt          = claim.get("line_cpt", "")
    member_id    = claim.get("member_id", "")
    pend_codes   = list(claim.get("pend_codes") or claim.get("hold_codes") or [])
    modifier_codes = list(claim.get("modifier_codes") or [])
    billed       = float(claim.get("billed_amount") or claim.get("line_charge") or 0)

    ctx: Dict[str, Any] = {}

    # ── Service date ──────────────────────────────────────────────────────────
    # Fixtures only carry dos_from / dos_to; there is no standalone `dos`. Expose a
    # single service-date value so date-dependent logic (fee-schedule rate year,
    # CDID effective-date validation, auth date-range, anesthesia rate period) can
    # read it. Per the DLP ("price based on DOS"), use the start of service.
    ctx["dos"] = claim.get("dos_from")

    # ── CDID / Contract ──────────────────────────────────────────────────────
    # Match the CDID by vendor + LOB + the claim's DOS (effective-date window), per the DLP.
    cdid = lookup_cdid(vendor_id, lob, ctx.get("dos") or "")
    # Contracted determination (DLP line 293-295). A non-contracted provider has no usable
    # CDID; the claim's own `contracted` flag (from DataFile1) is authoritative when present.
    _contracted = claim.get("contracted")
    if _contracted is None:
        _contracted = cdid.get("contracted", cdid.get("cdid_found", False))
    ctx.update({
        "cdid_found":              cdid.get("cdid_found", False),
        "cdid_active":             cdid.get("cdid_active", True),
        "contracted":              bool(_contracted),
        "non_contracted":          not bool(_contracted),
        "contract_pricing_method": cdid.get("contract_pricing_method"),
        "asc_required":            cdid.get("asc_required", False),
        "contract_has_default":    cdid.get("contract_has_default", False),
        "default_rate":            cdid.get("default_rate"),
        "contract_rate_pct":       cdid.get("contract_rate_pct", 1.0),
        "modifier_26_stated":      cdid.get("modifier_26_stated", False),
        "case_rate_has_period":    cdid.get("case_rate_has_period"),
        "case_rate_amount":        cdid.get("case_rate_amount"),
        "per_diem_rate":           cdid.get("per_diem_rate"),
        "per_diem_inclusions":     cdid.get("per_diem_inclusions"),
        "per_diem_therapy_inclusions": cdid.get("per_diem_therapy_inclusions"),
        "excess_therapy_rate":     cdid.get("excess_therapy_rate", 21.0),
        "implant_cost_threshold":  cdid.get("implant_cost_threshold"),
        "bedside_dialysis_terms":  cdid.get("bedside_dialysis_terms"),
        "service_coverage":        cdid.get("service_coverage"),
    })

    # Auth is a CHECK the CDID may require, NOT a pricing method (point 8). The legacy mock value
    # "prior_auth_required" conflated the two; split it into an auth_required flag + the real pricing
    # method that applies AFTER the auth check ("prior_auth" = price the authorized amount). auth_required
    # is defaulted here for every PRP10 claim so the pricing-method decision always evaluates (no
    # NameError). The pricing-method node runs the auth check first when auth_required, then loops back
    # to price per the method — re-entry routing is generic now (branch_of('decision_prior_auth_found')),
    # so no bespoke "done" flag is needed here.
    _cpm0 = str(ctx.get("contract_pricing_method") or "").lower().strip().replace(" ", "_")
    ctx["auth_required"]   = (_cpm0 == "prior_auth_required")
    if _cpm0 == "prior_auth_required":
        ctx["contract_pricing_method"] = "prior_auth"

    # Service-coverage gate: None/{} => all services covered. A dict restricts by
    # cpt_ranges and/or pos_codes; the line is covered only if it falls inside every
    # restriction present. Computed here in Python because the flow's eval() runs with
    # no builtins and can't do range membership itself.
    _sc  = cdid.get("service_coverage")
    _pos = str(claim.get("pos_code") or "")
    if not _sc:
        ctx["service_covered"] = True
    else:
        covered = True
        _ranges = _sc.get("cpt_ranges")
        if _ranges:
            covered = any(str(lo) <= str(cpt) <= str(hi) for lo, hi in _ranges)
        _codes = _sc.get("pos_codes")
        if covered and _codes:
            covered = _pos in _codes
        ctx["service_covered"] = covered

    # Default pricing language gate (DLP page 2, Step 2):
    #   "If the claim has services not included in the CDID and there is no default
    #    language, follow the non-contracted process for your market to price these lines."
    # Non-contracted routing therefore requires service_covered == False AND no default
    # language — it must NOT be inferred from service_covered alone. A CDID may declare
    # default language explicitly (has_default_language) or via the contract default rate
    # mechanism (contract_has_default).
    ctx["cdid_has_default_language"] = bool(
        cdid.get("has_default_language") or cdid.get("contract_has_default")
    )

    # ── PSI rate manager ──────────────────────────────────────────────────────
    psi = lookup_psi(vendor_id, cpt)
    ctx["vendor_in_rate_manager"] = psi.get("vendor_in_rate_manager", False)
    ctx["psi_price"]              = psi.get("psi_price")
    ctx["sp1_cms_rate_found"]     = psi.get("sp1_cms_rate_found", False)

    # ── Fee schedule ──────────────────────────────────────────────────────────
    # Schedule selection follows the contract pricing method (medicare_fee_schedule → Medicare FS
    # only), NOT the LOB — a Medicaid claim on a Medicare-FS contract must not use the Medi-Cal FS.
    fs = lookup_fee_schedule(cpt, region, lob, cdid.get("contract_pricing_method"))
    ctx.update({
        "medicare_fs_rate": fs.get("allowed_amount"),
        "gpci_factor":      fs.get("gpci_factor", 1.0),
        "fee_schedule_name": fs.get("schedule"),     # "Medicare" — for the walkthrough label
    })

    # price_returned: True when either PSI priced it OR the CMS fee schedule has a rate.
    # This allows decision_b_price_returned to resolve correctly on the manual CMS path.
    ctx["price_returned"] = bool(
        psi.get("price_returned") or (fs.get("allowed_amount") is not None)
    )
    asc = lookup_asc_rate(cpt, region)
    ctx.update({
        "asc_base_rate": asc.get("base_rate"),
        "wage_index":    asc.get("wage_index", 1.0),
    })

    # ── Member eligibility ────────────────────────────────────────────────────
    member = lookup_member_eligibility(member_id)
    ctx.update({
        "moop_met":          member.get("moop_met", False),
        "deductible_balance": member.get("deductible_balance", 0.0),
        "coinsurance_rate":  member.get("coinsurance_rate", 0.20),
        "loa_on_file":       member.get("loa_on_file", False),
        # Per-service copay benefit (CPT -> flat copay $). When a held line has a copay
        # benefit, the copay is the member's cost share for that line (it replaces
        # coinsurance/deductible); the copay assessment itself is the [BEH10] procedure.
        "copay_schedule":    dict(member.get("copay_schedule") or {}),
    })

    # ── QUEST Integration (QI) memo — Hawaii Medicaid only ───────────────────
    # DLP lines 52-54: "For QUEST claims, review the QI memo for the DOS of the claim."
    # Must be placed after member eligibility so the cost-share override takes effect.
    qi = lookup_qi_memo(lob, region, ctx.get("dos") or "")
    if qi.get("qi_memo_found"):
        qi["qi_pricing_instruction"] = derive_qi_pricing_instruction(qi, claim)
    ctx.update(qi)
    # Non-QUEST claims (and QUEST claims with no memo) carry no QI pricing instruction.
    # Default to "standard" so the universal header-scope path can fall through to normal
    # contract-language pricing instead of escalating.
    ctx.setdefault("qi_pricing_instruction", "standard")
    if qi.get("qi_cost_share") == "zero":
        ctx["coinsurance_rate"]    = 0.0
        ctx["deductible_balance"]  = 0.0

    # ── Coordination of Benefits (COB) — primary-payer payment ───────────────
    # Read the primary payer's payment (as a secondary payer would from the primary EOB/835).
    # Applied at adjudication for payer-of-last-resort coordination. No record -> Plan is primary.
    cob = lookup_cob(claim.get("claim_number") or claim.get("claim_id") or "")
    ctx.update({
        "cob_on_file":       cob.get("cob_on_file", False),
        "primary_paid":      cob.get("primary_paid", 0.0),
        "cob_primary_payer": cob.get("primary_payer"),
    })

    # ── Prior auth (for prior_auth_required branch) ────────────────────────
    auth = lookup_prior_auth(member_id, vendor_id, cpt)
    ctx.update({
        "prior_auth_found":  auth.get("prior_auth_found", False),
        "prior_auth_amount": auth.get("prior_auth_amount"),
    })

    # ── GA Children's anesthesia ─────────────────────────────────────────────
    ga_ref = lookup_reference_misc("ga_anesthesia") or {}
    ctx["ga_eligible_vendor_ids"] = ga_ref.get("eligible_vendor_ids", [])
    ctx["ga_anesthesia_rates"]    = ga_ref
    ctx["physical_status"]        = claim.get("physical_status", "")
    ctx["anesthesia_time_minutes"] = int(claim.get("anesthesia_time_minutes") or 0)

    # ── Modifier rates ────────────────────────────────────────────────────────
    ctx["has_modifiers"]          = len(modifier_codes) > 0
    ctx["modifier_codes"]         = modifier_codes
    ctx["modifiers_already_applied"] = False
    ctx["modifier_rates_fetched"] = lookup_all_modifier_rates(modifier_codes, region)

    # ── Medication (drug / J-code) service lines ──────────────────────────────
    # Used by the Georgia case-rate/per-diem medication carve-out gate (DLP p4, Georgia Manual
    # Pricing Scenarios): a J-code drug line is what makes the 70%-if->=$1200 carve-out applicable.
    _line_codes = [str(ln.get("cpt") or "").strip().upper() for ln in (claim.get("lines") or [])]
    _line_codes.append(str(claim.get("line_cpt") or "").strip().upper())
    ctx["has_medication_lines"] = any(c.startswith("J") for c in _line_codes if c)

    # ── California ASC sub-region ─────────────────────────────────────────────
    sub_map = lookup_reference_misc("california_subregion_map") or {}
    ctx["ca_sub_region"] = sub_map.get(region, sub_map.get(region.upper(), "other"))

    # ── SDHHD monthly max table ───────────────────────────────────────────────
    ctx["sdhhd_monthly_max_table"] = lookup_reference_misc("sdhhd_monthly_max")

    # ── Human-in-the-loop (pre-set for PoC) ──────────────────────────────────
    ctx.update(lookup_human_response("emi_lee_hi_cardiology"))
    ctx.update(lookup_human_response("um_aba"))
    ctx.update(lookup_human_response("um_p3p6"))

    # ── Pend / hold codes ─────────────────────────────────────────────────────
    ctx["pend_codes"]  = pend_codes
    ctx["hold_codes"]  = pend_codes  # alias — flow uses both names

    # ── Derived flags (sensible defaults; overridden by computed logic) ────────
    ctx.setdefault("case_rate_previously_paid",    False)
    # Scenario decision flags: source from the claim when provided (a demo/real claim drives them),
    # else fall back to the safe default. (These are merged into `state`, which overrides claim
    # fields in the eval context, so they MUST read the claim here or the claim value is ignored.)
    ctx["service_authorized"]   = bool(claim.get("service_authorized", True))
    # Choice Products (KPIC) + tier come straight from the source columns CH_KPIC_Bit / CH_TIER_Bit.
    # CH_KPIC_Bit == 1 == a Sample Health Plan Insurance Company (Choice Products) claim.
    ctx["kpic_bit"]  = "" if claim.get("kpic_bit") in (None, "") else str(claim.get("kpic_bit"))
    ctx["tier_bit"]  = "" if claim.get("tier_bit") in (None, "") else str(claim.get("tier_bit"))
    ctx["is_choice_product"] = ctx["kpic_bit"] in ("1", "1.0")
    ctx["within_monthly_limit"] = bool(claim.get("within_monthly_limit", True))
    ctx.setdefault("has_payment_reduction_question", False)
    ctx["has_injectable_services"]      = bool(claim.get("has_injectable_services", False))
    ctx["has_specific_injectable_auth"] = bool(claim.get("has_specific_injectable_auth", False))
    ctx.setdefault("qualifying_info_found",         False)
    ctx["referral_matches"]     = bool(claim.get("referral_matches", True))
    ctx["invoice_present"]      = bool(claim.get("invoice_present", False))
    ctx["invoice_amount"]       = claim.get("invoice_amount")
    ctx.setdefault("multiple_surgeries",            False)
    ctx.setdefault("within_timely_filing",          True)
    ctx.setdefault("prd03_denials_present",         False)
    # ClaimsXten (DLP Warning, pp.4/7/10/11): the decision reads the Code Edit activity's option —
    # "Send to Automatic" (eligible → resend) vs "Send to Manual" only (not eligible). There is no
    # live Code Edit integration in the PoC, so this is a hardcoded placeholder. `claimsxten_eligible`
    # is derived from it so anything still referencing the old flag keeps working.
    ctx.setdefault("code_edit_send_option",         "Send to Manual")
    ctx["claimsxten_eligible"] = (str(ctx.get("code_edit_send_option")).strip().lower()
                                  == "send to automatic")

    # ── Region-specific scenario classification (tight gating) ────────────────
    # Set <region>_scenario_code from the claim's own facts so the region dispatch (reached only on
    # the contract-language DEFAULT path) routes to the correct manual-pricing scenario. Every code
    # key is always present (None -> the region's default branch) so the decision eval never hits a
    # NameError. Existing contract-method claims never reach the region dispatch, so this is inert
    # for them.
    ctx.update(classify_prp10_scenario(claim, cdid, ctx))

    # ── Computed pricing output placeholders ─────────────────────────────────
    ctx["allowed_amount"]    = None
    ctx["cost_share"]        = None
    ctx["denial_code"]       = None

    # ── Service-line resolution context (held line + remaining codes) ─────────
    ctx["prp10_is_header"]   = sl_info["prp10_is_header"]
    ctx["prp10_line_number"] = sl_info["prp10_line_number"]
    ctx["other_pend_codes"]  = sl_info["other_pend_codes"]
    ctx["total_line_count"]  = sl_info["total_line_count"]

    # ── Decision derivations (provenance for the trace) ───────────────────────
    # Capture WHAT each computed decision-flag was matched against — the fields compared, their
    # live values, the matching criteria, and a matched-values "because". The flow_engine surfaces
    # these on the corresponding decision node so its rationale shows the real logic instead of
    # "<flag> = True". Keyed by the variable the decision node consumes.
    dos_s = ctx.get("dos") or ""

    def _win(eff, exp):
        return f"{eff} – {exp}" if (eff or exp) else "(no window stated)"

    derivs: Dict[str, Any] = {}

    # Type of service (TOS) — the DLP matches the CDID on LOB, TOS, DOS and effective date.
    _svc_type = str(claim.get("service_type") or "").strip()
    _tos_val = (f"{cpt} · {_svc_type}" if (cpt and _svc_type) else (cpt or _svc_type)) or "(not specified)"
    _cdid_inputs = [
        {"field": "Provider / vendor",     "value": str(vendor_id), "source": "Claim data"},
        {"field": "LOB",                   "value": str(lob),       "source": "Claim data"},
        {"field": "Type of service (TOS)", "value": _tos_val,       "source": "Claim service lines"},
        {"field": "Date of service",       "value": str(dos_s),     "source": "Claim data"},
    ]
    if ctx["cdid_found"]:
        _cw = _win(cdid.get("effective_date"), cdid.get("expiration_date"))
        _cdid_inputs.append({"field": "Contract effective window", "value": _cw, "source": "CDID (contract)"})
        _cdid_sum = f"a contract for {vendor_id} / {lob} effective {_cw} covers DOS {dos_s}"
    else:
        _cdid_sum = cdid.get("cdid_inactive_reason") or f"no contract matched vendor {vendor_id} / LOB {lob}"
    derivs["cdid_found"] = {
        "criteria": "Match the provider's vendor + LOB to a contract (CDID) whose effective window covers the claim's date of service.",
        "inputs": _cdid_inputs, "summary": _cdid_sum}

    derivs["contracted"] = {
        "criteria": "Determine whether the provider has a usable contract on file (vs. non-contracted).",
        "inputs": [
            {"field": "Provider / vendor", "value": str(vendor_id), "source": "Claim data"},
            {"field": "LOB",               "value": str(lob),       "source": "Claim data"},
            {"field": "Contract on file",  "value": ("yes" if ctx["contracted"] else "no"), "source": "CDID (contract)"},
        ],
        "summary": (f"a contract for {vendor_id} / {lob} is on file" if ctx["contracted"]
                    else f"no contract is on file for {vendor_id} / {lob} — provider is non-contracted")}

    derivs["qi_memo_required"] = {
        "criteria": "QUEST applies only when the claim's region is Hawaii AND the LOB is Medicaid.",
        "inputs": [
            {"field": "Region", "value": str(region), "source": "Claim data"},
            {"field": "LOB",    "value": str(lob),    "source": "Claim data"},
        ],
        "summary": (f"region {region} + LOB {lob} is a Hawaii QUEST (Medicaid) claim, so a QI memo must be reviewed"
                    if ctx.get("qi_memo_required") else
                    f"region {region} / LOB {lob} is not a Hawaii Medicaid (QUEST) claim, so no QI memo applies")}

    if ctx.get("qi_memo_required"):
        _qw = _win(qi.get("qi_memo_effective"), qi.get("qi_memo_expiration"))
        derivs["qi_memo_found"] = {
            "criteria": "Find a QUEST Integration (QI) memo whose effective period covers the claim's date of service.",
            "inputs": [
                {"field": "Region", "value": str(region), "source": "Claim data"},
                {"field": "LOB",    "value": str(lob),    "source": "Claim data"},
                {"field": "Date of service", "value": str(dos_s), "source": "Claim data"},
                {"field": "QI memo period", "value": (_qw if ctx.get("qi_memo_found") else "(none covering DOS)"), "source": "QI memo"},
            ],
            "summary": (f"QI memo {qi.get('qi_memo_id')} ({_qw}) covers DOS {dos_s}"
                        if ctx.get("qi_memo_found") else f"no QI memo period covers DOS {dos_s}")}

    if not _sc:
        _sc_inputs = [{"field": "CDID service coverage", "value": "no restriction", "source": "CDID (contract)"}]
        _sc_sum = "the CDID places no service-coverage restriction, so all billed lines are covered"
    else:
        _sc_inputs = [
            {"field": "Billed CPT", "value": str(cpt), "source": "Claim service lines"},
            {"field": "POS",        "value": _pos,     "source": "Claim service lines"},
            {"field": "Covered CPT ranges", "value": str(_sc.get("cpt_ranges") or "any"), "source": "CDID (contract)"},
        ]
        _sc_sum = (f"CPT {cpt} / POS {_pos} falls within the CDID's covered scope" if ctx.get("service_covered")
                   else f"CPT {cpt} / POS {_pos} is outside the CDID's covered scope")
    # This node does BOTH checks: a line is "included in the CDID" if a hierarchy level
    # lists/prices it OR the CDID carries default pricing language. Only when BOTH fail
    # (not listed AND no default) does the line fall through to the regional manual-pricing
    # scenarios — so surface the default-language check alongside the coverage check.
    _dl_val = "yes" if ctx["cdid_has_default_language"] else "no"
    _sc_inputs = _sc_inputs + [{"field": "CDID default language", "value": _dl_val, "source": "CDID (contract)"}]
    if not ctx.get("service_covered"):
        if ctx["cdid_has_default_language"]:
            _sc_sum = _sc_sum + ", but the CDID's default pricing language still covers it"
        else:
            _sc_sum = _sc_sum + " and the CDID has no default pricing language either, so it is not addressed by this CDID -> regional manual-pricing scenarios"
    derivs["service_covered"] = {
        "criteria": "Check the billed CPT/POS against the CDID's covered ranges AND whether the CDID carries default pricing language (either path keeps the line in the CDID).",
        "inputs": _sc_inputs, "summary": _sc_sum}

    derivs["cdid_has_default_language"] = {
        "criteria": "Does the CDID include default pricing language for services not explicitly listed?",
        "inputs": [{"field": "CDID default language", "value": ("yes" if ctx["cdid_has_default_language"] else "no"), "source": "CDID (contract)"}],
        "summary": ("the CDID includes default pricing language" if ctx["cdid_has_default_language"]
                    else "the CDID has no default pricing language")}

    derivs["prior_auth_found"] = {
        "criteria": "Match a prior authorization on member + vendor + the billed CPT.",
        "inputs": [
            {"field": "Member", "value": str(member_id), "source": "Claim data"},
            {"field": "Vendor", "value": str(vendor_id), "source": "Claim data"},
            {"field": "CPT",    "value": str(cpt),       "source": "Claim service lines"},
        ] + ([{"field": "Auth ID", "value": str(auth.get("auth_id")), "source": "Prior auth"}] if auth.get("prior_auth_found") else []),
        "summary": (f"authorization {auth.get('auth_id')} matches member {member_id} / vendor {vendor_id} / CPT {cpt}"
                    if auth.get("prior_auth_found") else
                    f"no authorization matches member {member_id} / vendor {vendor_id} / CPT {cpt}")}

    _fs_priced = fs.get("allowed_amount") is not None
    # decision_b_price_returned is now scoped to the MAS Home Health TOB 34x Medicare exception, which
    # is priced off the Medicare Professional Fee Schedule. That schedule is the only relevant signal
    # here — Optum PSI is a different pricer (Status T Hospital / External Medicare Pricers) and never
    # applies to this branch, so it is deliberately not shown.
    derivs["price_returned"] = {
        "criteria": "For a MAS Home Health TOB 34x Medicare claim, a price is available only if the "
                    "Medicare Professional Fee Schedule returned an amount for the CPT.",
        "inputs": [
            {"field": "Medicare Professional Fee Schedule rate",
             "value": (f"${fs.get('allowed_amount'):,.2f}" if _fs_priced else "none"),
             "source": "Medicare Professional Fee Schedule"},
        ],
        "summary": ("the Medicare Professional Fee Schedule returned a price" if _fs_priced
                    else "the Medicare Professional Fee Schedule returned no price")}

    derivs["vendor_in_rate_manager"] = {
        "criteria": "Is the vendor set up in the Optum PSI rate manager?",
        "inputs": [
            {"field": "Vendor", "value": str(vendor_id), "source": "Claim data"},
            {"field": "In PSI rate manager", "value": ("yes" if ctx["vendor_in_rate_manager"] else "no"), "source": "Optum PSI"},
        ],
        "summary": (f"vendor {vendor_id} is in the Optum PSI rate manager" if ctx["vendor_in_rate_manager"]
                    else f"vendor {vendor_id} is not in the Optum PSI rate manager")}

    # Node "Apply modifier reductions?" — answer WHY we know the reductions are not yet applied:
    # Tapestry does not calculate modifier reductions on a line that has [PRP10] (DLP p3). Scoped to
    # the held (PRP10) line only — that is the one line being priced here.
    _held_mods_str = ", ".join(modifier_codes) if modifier_codes else "none"
    derivs["has_modifiers"] = {
        "criteria": "Apply modifier reductions manually when the line pending [PRP10] carries modifier(s) — Tapestry does not calculate modifier reductions on a [PRP10] line.",
        "inputs": [
            {"field": "Held line (pending PRP10)",        "value": (str(cpt) or "(held line)"),  "source": "Claim service lines"},
            {"field": "Modifier(s) on the held line",     "value": _held_mods_str,                "source": "Claim service lines"},
            {"field": "Already reduced by Tapestry?",     "value": "No — Tapestry does not calculate modifier reductions when the line has [PRP10]", "source": "PRP10 rule (DLP p3)"},
        ],
        "summary": (f"the held line {cpt} carries modifier(s) {_held_mods_str} and is pending [PRP10], so Tapestry did not apply modifier reductions — they are applied manually"
                    if ctx["has_modifiers"] else
                    f"the held line {cpt} has no modifiers, so no modifier reduction is needed")}

    # Node "Did the pricer already apply the modifier reduction?" — the DLP warning is about the
    # CMS / third-party pricer, NOT Optum PSI specifically (Optum PSI is only the ASC/831 pricer path).
    derivs["sp1_cms_rate_found"] = {
        "criteria": "Did the CMS / third-party pricer already apply the modifier reduction? If it did, do not apply it again; if it did not, use the modifier x region table.",
        "inputs": [{"field": "Reduction already applied by the pricer", "value": ("yes" if ctx["sp1_cms_rate_found"] else "no"), "source": "CMS / third-party pricer"}],
        "summary": ("the CMS / third-party pricer already applied the modifier reduction — do not apply it again" if ctx["sp1_cms_rate_found"]
                    else "the CMS / third-party pricer did not apply a modifier reduction — apply it from the modifier x region table (100% if the modifier is not listed)")}

    derivs["cob_on_file"] = {
        "criteria": "Look up the primary payer's EOB for this claim (Medicaid is payer of last resort).",
        "inputs": [
            {"field": "Claim", "value": str(claim.get("claim_number") or claim.get("claim_id") or ""), "source": "Claim data"},
        ] + ([{"field": "Primary payer", "value": str(cob.get("primary_payer")), "source": "COB / primary EOB"},
              {"field": "Primary paid",  "value": f"${float(ctx.get('primary_paid') or 0):,.2f}", "source": "COB / primary EOB"}]
             if ctx.get("cob_on_file") else []),
        "summary": (f"a primary-payer EOB is on file ({cob.get('primary_payer')} paid ${float(ctx.get('primary_paid') or 0):,.2f})"
                    if ctx.get("cob_on_file") else "no primary-payer EOB on file — Plan is the primary payer")}

    # Node "Header-level or line-level PRP10?" — surface the REAL claim facts (the PRP10 pend
    # record), not just the derived boolean, and name WHICH line is held so the reviewer can see it.
    _hdr       = bool(sl_info["prp10_is_header"])
    _held_ln   = sl_info["prp10_line_number"]
    _held_mods = ", ".join(modifier_codes) if modifier_codes else ""
    # Describe EVERY PRP10-held line (a claim can pend several — e.g. bilateral RT/LT), not just the
    # first, so the "Held line(s)" field lists all of them.
    _held_all = sorted({int(p.get("line_number")) for p in (claim.get("pend_lines") or [])
                        if str(p.get("hold_code")) == "PRP10" and p.get("line_number") is not None})
    _lines_by_no = {int(l.get("line_number", -1)): l for l in (claim.get("lines") or [])}
    def _held_desc_for(n: int) -> str:
        _l = _lines_by_no.get(n) or {}
        _c = _l.get("cpt") or ""
        _m = ", ".join(_l.get("modifiers") or [])
        return f"line {n}" + (f" ({_c}{', ' + _m if _m else ''})" if _c else "")
    if _held_all:
        _held_line_desc = "; ".join(_held_desc_for(n) for n in _held_all)
    elif _held_ln is not None:
        _held_line_desc = f"line {_held_ln}" + (f" ({cpt}{', ' + _held_mods if _held_mods else ''})" if cpt else "")
    else:
        _held_line_desc = "(not identified)"
    # Node "What pricing method does the CDID specify?" — the 9-way pricing dispatch. Show the
    # CDID's stated pricing language as the input (not the internal route key) and the route it
    # maps to; the outcome branch is the route itself (e.g. medicare_fee_schedule).
    _METHOD_LABELS = {
        "prior_auth": "Authorized-amount pricing (per CDID)",
        "default_language_pricing": "Default language pricing",
        "medicare_fee_schedule": "Medicare (CMS) fee schedule",
        "different_rates": "Different contracted rates",
        "case_rate": "Case-rate pricing",
        "timed_anesthesia": "Timed anesthesia pricing",
        "status_t_hospital": "Status-T hospital pricing (Optum PSI)",
        "ndc_awp_j_codes": "NDC / AWP (J-code) pricing",
        "per_diem": "Per diem pricing",
        "regional_default_scenarios": "Regional default scenarios",
    }
    _cpm     = ctx.get("contract_pricing_method")
    _cpm_key = (str(_cpm).lower().strip().replace(" ", "_") if _cpm else "regional_default_scenarios")
    _cpm_route = _METHOD_LABELS.get(_cpm_key, _cpm_key.replace("_", " "))
    # Prefer a human contract label; never surface the raw route key (and never "prior_auth_required",
    # which is a check, not a method — the real method is in _cpm_route after the split above).
    _cdid_lang = (cdid.get("payment_methodology") or cdid.get("pricing_method") or _cpm_route)
    _auth_req = bool(ctx.get("auth_required"))
    derivs["contract_pricing_method"] = {
        "criteria": "Determine the CDID's pricing method, and whether the CDID requires a prior-auth check first.",
        "inputs": [
            {"field": "CDID pricing method",           "value": str(_cdid_lang), "source": "CDID (contract)"},
            {"field": "Prior authorization required",  "value": ("Yes — verify the authorization before pricing" if _auth_req else "No"), "source": "CDID (contract)"},
        ],
        "summary": (f"the CDID requires prior authorization (verified first), then prices this item using {_cpm_route.lower()}"
                    if _auth_req else
                    f"the CDID prices this item using {_cpm_route.lower()}")}

    # Node "Claim eligible for ClaimsXten review?" — decided by the Code Edit activity's option
    # (Send to Automatic → resend; Send to Manual only → don't). Hardcoded placeholder in the PoC.
    _ce_opt = str(ctx.get("code_edit_send_option") or "Send to Manual")
    _ce_auto = _ce_opt.strip().lower() == "send to automatic"
    derivs["code_edit_send_option"] = {
        "criteria": "Per the DLP, open the Code Edit activity: if 'Send to Automatic' is available the claim is resent to ClaimsXten; if only 'Send to Manual' is available, it is not.",
        "inputs": [
            {"field": "Code Edit — Send option", "value": _ce_opt, "source": "Code Edit activity (Tapestry) — hardcoded (PoC)"},
        ],
        "summary": ("the Code Edit activity shows 'Send to Automatic', so the claim is resent to ClaimsXten for code-edit review"
                    if _ce_auto else
                    "the Code Edit activity offers only 'Send to Manual', so the claim is not resent to ClaimsXten")}

    derivs["prp10_is_header"] = {
        "criteria": "Determine whether the PRP10 hold is at the claim (header) level or on a specific service line — and, if a line, which one.",
        "inputs": [
            {"field": "Hold level",           "value": ("Header-level" if _hdr else "Line-level"),          "source": "Claim pend record (PRP10)"},
            {"field": "Held line(s)",         "value": ("— (whole claim)" if _hdr else _held_line_desc),    "source": "Claim service lines"},
            {"field": "Total lines on claim", "value": str(sl_info["total_line_count"]),                     "source": "Claim header"},
        ],
        "summary": ("the PRP10 hold is at the claim (header) level, so header-level pricing applies" if _hdr
                    else f"the PRP10 hold is on {_held_line_desc}, so we price just that held line"),
    }

    ctx["_derivations"] = derivs

    # ── LIVE CDID override (gated — MAS7012 only) ─────────────────────────────────
    # Replace the mock CDID lookup/extraction with the REAL find → extract → review pipeline (sandbox
    # cdid tools) and surface the real values + reasoning on the CDID decision/pricing nodes. The other
    # claims are untouched (is_live_claim gate). Fail-safe: any error leaves the mock context in place.
    # NOTE: the LIVE CDID review + coverage payment-hierarchy walk are NO LONGER run here (eagerly at
    # load). They now fire LAZILY in the flow engine the moment the walk REACHES "Is a CDID on file?"
    # (flow_engine._PRP10_LAZY_TOOLS), so the real tools are never called for a claim/path that never
    # reaches the CDID section. Non-live claims keep the mock context loaded above.

    return ctx


# ---------------------------------------------------------------------------
# Coinsurance formula (F-61 fix)
# ---------------------------------------------------------------------------

def compute_cost_share(allowed_amount: float, moop_met: bool,
                       deductible_balance: float, coinsurance_rate: float) -> float:
    """
    Correct coinsurance formula per DLP:
      IF moop_met: cost_share = 0
      ELSE: cost_share = (allowed_amount - deductible_balance) * coinsurance_rate
    """
    if moop_met:
        return 0.0
    net = max(0.0, allowed_amount - deductible_balance)
    return round(net * coinsurance_rate, 2)


# ---------------------------------------------------------------------------
# Region normalisation helpers
# ---------------------------------------------------------------------------

def _region_key(region: str) -> str:
    r = (region or "").upper()
    if "NCAL" in r or "NORCAL" in r:   return "NCAL"
    if "SCAL" in r or "SOCAL" in r:   return "SCAL"
    if "NW"   in r or "NORTHWEST" in r: return "NW"
    if "HI"   in r or "HAWAII" in r:   return "HI"
    if "MAS"  in r or "MID" in r:      return "MAS"
    if "CO"   in r or "COLORADO" in r: return "CO"
    if "GA"   in r or "GEORGIA" in r:  return "GA"
    return r


def _modifier_region_key(region: str) -> str:
    r = (region or "").upper()
    if "CAL" in r or r == "CA":        return "CA"   # NCAL / SCAL are California sub-regions
    if "NW"  in r or "NORTHWEST" in r: return "NW"
    if "HI"  in r or "HAWAII" in r:    return "HI"
    if "MAS" in r or "MID" in r:       return "MAS"
    if "CO"  in r or "COLORADO" in r:  return "CO"
    if "GA"  in r or "GEORGIA" in r:   return "GA"
    # chg-003 fix: the DLP modifier-reduction table defines ONLY HI/NW/MAS/CA/CO/GA. Do NOT
    # silently default an unrecognized region to California — that could apply the wrong
    # reduction. Return the region unchanged so the table lookup misses and the DLP
    # "modifier not listed -> pay 100% of allowed" default applies (no spurious reduction).
    return r
