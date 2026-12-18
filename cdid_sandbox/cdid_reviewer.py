# -*- coding: utf-8 -*-
"""
CDID reviewer (sandbox) — given a parsed CDID (from cdid_reader.read_cdid) and a claim, perform the
"Reviewing CDID" checks:
  1. Right CDID?  — does the claim's provider TIN/NPI match this contract/vendor?
  2. In effect?   — is the claim DOS within [effective_date, renewal_date]?
  3. LOB covered? — is the claim's line of business priced in this CDID? (+ timely-filing days)
  4. Classify/price each claim code (procedure / HCPCS / rev / diagnosis) against the LOB's pricing
     rules — exact code rule > catch-all (All HCPCS/DME/All Procedures) > default-reimbursement row,
     ties broken by payment hierarchy — and render the pricing verbiage in plain language.

"Finding the right CDID" (which workbook applies to a claim) is a SEPARATE future tool; here the CDID
is supplied.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

# claim LOB text -> CDID pricing LOB key used by cdid_reader
_LOB_ALIASES = {
    "com": "COM", "commercial": "COM", "commercial (com)": "COM",
    "mcr": "MCR", "medicare": "MCR", "medicare advantage": "MCR", "medicare adv": "MCR", "sra": "MCR",
    "hmv": "HMV", "va medicaid": "HMV", "virginia medicaid": "HMV", "hmv - va medicaid": "HMV",
    "hmm": "HMM", "md medicaid": "HMM", "maryland medicaid": "HMM", "hmm - md medicaid": "HMM",
}


def _norm(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip()).lower()


def _digits(s: Any) -> str:
    return re.sub(r"\D", "", str(s or ""))


def _resolve_lob(claim_lob: str, pricing: Dict[str, Any]) -> Optional[str]:
    key = _LOB_ALIASES.get(_norm(claim_lob))
    if key and key in pricing:
        return key
    for k in pricing:                      # direct sheet-key / sheet-name match
        if _norm(k) == _norm(claim_lob) or _norm(pricing[k].get("sheet")) == _norm(claim_lob):
            return k
    return key


def _is_diagnosis(code_type: str) -> bool:
    t = _norm(code_type)
    return "icd dx" in t or "icd px" in t or t in ("dx", "diagnosis", "icd")


def _code_type_match(rule_type: str, claim_type: str) -> bool:
    rt, ct = _norm(rule_type), _norm(claim_type)
    if not rt or not ct:
        return True
    if rt == ct:
        return True
    if "cpt/hcpcs" in rt and ct in ("cpt", "hcpcs", "cpt/hcpcs"):
        return True
    if rt == "hcpcs" and ct in ("hcpcs", "cpt/hcpcs"):
        return True
    if rt == "cpt" and ct in ("cpt", "cpt/hcpcs"):
        return True
    return False


def _is_generic_rule(rule: Dict[str, Any]) -> bool:
    code = _norm(rule.get("code"))
    svc = _norm(rule.get("service_name"))
    return (code in ("dme", "all procedures", "all other procedures", "all hcpcs")
            or svc in ("all hcpcs", "default", "all procedures"))


def classify_code(code: str, code_type: str, rules: List[Dict[str, Any]]) -> Tuple[Optional[Dict], str]:
    """Applicable pricing rule for one claim code. Priority: exact code > catch-all > default row;
    ties broken by lowest payment hierarchy. Returns (rule_or_None, match_kind)."""
    code_n = _norm(code)
    h = lambda r: (r.get("hierarchy") if r.get("hierarchy") is not None else 999)

    exact = [r for r in rules if _norm(r.get("code")) == code_n and _code_type_match(r.get("code_type"), code_type)]
    if exact:
        return min(exact, key=h), "exact"
    generic = [r for r in rules if _is_generic_rule(r) and _code_type_match(r.get("code_type"), code_type)]
    if generic:
        return min(generic, key=h), "catch-all"
    dflt = [r for r in rules if _norm(r.get("default_reimbursement")) == "yes"]
    if dflt:
        return min(dflt, key=h), "default"
    return None, "none"


def _candidates(kind: str, rule: Optional[Dict[str, Any]], rules: List[Dict[str, Any]],
                code: str, code_type: str) -> List[Dict[str, Any]]:
    """The competing rules considered at the chosen tier (so the hierarchy tiebreak can be SHOWN, not just
    asserted) — sorted by hierarchy, with the chosen one flagged."""
    cn = _norm(code)
    if kind == "exact":
        cs = [r for r in rules if _norm(r.get("code")) == cn and _code_type_match(r.get("code_type"), code_type)]
    elif kind == "catch-all":
        cs = [r for r in rules if _is_generic_rule(r) and _code_type_match(r.get("code_type"), code_type)]
    elif kind == "default":
        cs = [r for r in rules if _norm(r.get("default_reimbursement")) == "yes"]
    else:
        cs = []
    out = [{"code": r.get("code"), "service_name": r.get("service_name"), "hierarchy": r.get("hierarchy"),
            "payment_methodology": r.get("payment_methodology"), "chosen": r is rule} for r in cs]
    return sorted(out, key=lambda x: x["hierarchy"] if isinstance(x["hierarchy"], (int, float)) else 999)


def render_verbiage(rule: Optional[Dict[str, Any]]) -> str:
    """Plain-language reading of a pricing rule's payment methodology + amount + qualifiers."""
    if not rule:
        return "no matching rule — not covered by this CDID / route to manual pricing"
    m = _norm(rule.get("payment_methodology"))
    amt = rule.get("amount")
    if "percent of billed" in m:
        price = f"{amt * 100:.0f}% of billed charges" if amt is not None else "% of billed charges"
        if "apply modifiers" in m:
            price += " (modifiers applied)"
    elif "custom fee schedule" in m:
        price = f"custom fee schedule ${amt:g}" if amt is not None else "custom fee schedule"
    elif "fee schedule" in m or "cms" in m:
        pct = f"{amt * 100:.0f}% of " if (amt is not None and amt != 1) else ""
        price = f"{pct}{rule.get('payment_methodology')}"
    else:
        price = rule.get("payment_methodology") or "see contract"
        if amt is not None:
            price += f" (amount {amt:g})"
    extras = []
    if _norm(rule.get("lesser_of")) == "yes":
        extras.append("lesser of this or billed")
    if _norm(rule.get("default_reimbursement")) == "yes":
        extras.append("DEFAULT reimbursement")
    if rule.get("comments"):
        extras.append(rule["comments"])
    tail = f" — {'; '.join(extras)}" if extras else ""
    return f"{price} [hierarchy {rule.get('hierarchy')}]{tail}"


def _to_num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _route_class(methodology: str) -> str:
    """Bucket a payment methodology into the PRP10 pricing ROUTE the examiner takes."""
    m = _norm(methodology)
    if not m:
        return "not_covered"
    if "percent of billed" in m:
        return "percent_of_billed"
    if "custom fee" in m:
        return "custom_fee_schedule"
    if "cms dme" in m:
        return "cms_dme_fee_schedule"
    if "cms fee" in m or "medicare fee" in m:
        return "cms_fee_schedule"
    if "fee schedule" in m or "medi-cal" in m or " va " in f" {m} " or "md fee" in m:
        return "other_fee_schedule"
    if "manual" in m:
        return "manual"
    return "other"


def pricing_route(rule: Optional[Dict[str, Any]], billed: Any = None, units: Any = None) -> Dict[str, Any]:
    """The actionable PRP10 pricing decision for ONE line: which route, whether an external fee-schedule
    lookup is needed, the lesser-of rule, the computed allowed amount where it can be derived
    deterministically, and a plain instruction the examiner/automation can act on."""
    if not rule:
        return {"route_class": "not_covered", "methodology": None, "amount": None, "lesser_of": False,
                "requires_external_lookup": False, "computed_allowed": None,
                "action": "No contract rule for this code — route to manual pricing per PRP10."}
    meth = rule.get("payment_methodology")
    rc = _route_class(meth)
    amt = _to_num(rule.get("amount"))
    lesser = _norm(rule.get("lesser_of")) == "yes"
    u = _to_num(units) or 1.0
    b = _to_num(billed)
    external = rc in ("cms_dme_fee_schedule", "cms_fee_schedule", "other_fee_schedule")
    computed: Optional[float] = None

    if rc == "percent_of_billed" and amt is not None and b is not None:
        computed = round(amt * b, 2)
        action = f"Pay {amt * 100:.0f}% of billed ${b:.2f} = ${computed:.2f}"
        if "modifier" in _norm(meth):
            action += " (apply modifier reductions)"
    elif rc == "custom_fee_schedule" and amt is not None:
        fee = round(amt * u, 2)
        computed = round(min(fee, b), 2) if (lesser and b is not None) else fee
        action = f"Pay custom fee ${amt:g}/unit × {u:g} = ${fee:.2f}"
        if lesser and b is not None:
            action += f"; lesser of that or billed ${b:.2f} → ${computed:.2f}"
    elif external:
        sched = rule.get("payment_methodology")
        pct = f"{amt * 100:.0f}% of " if (amt is not None and amt != 1.0) else ""
        action = f"Look up this code on the {sched}; pay {pct}the fee-schedule amount"
        if lesser and b is not None:
            action += f", lesser of that or billed ${b:.2f}"
        action += " — EXTERNAL fee-schedule lookup required."
    elif rc == "manual":
        action = "Manual pricing required per contract terms."
    else:
        action = rule.get("payment_methodology") or "See contract."
        if amt is not None:
            action += f" (amount {amt:g})"

    return {"route_class": rc, "methodology": meth, "amount": amt, "lesser_of": lesser,
            "requires_external_lookup": external, "computed_allowed": computed, "action": action}


def _auth_status(rule: Optional[Dict[str, Any]], claim: Dict[str, Any]) -> Dict[str, Any]:
    """Auth check: does the matched contract rule require authorization, and is one on the claim?"""
    cmt = _norm((rule or {}).get("comments"))
    required = "auth" in cmt
    prior = claim.get("prior_auth") or claim.get("CH_Prior_Auth") or claim.get("prior_authorization")
    status = ("present" if (required and prior) else
              "required_missing" if (required and not prior) else "not_required")
    return {"required": required, "prior_auth_on_claim": prior, "status": status}


def _is_revenue(code_type: str) -> bool:
    t = _norm(code_type)
    return "rev" in t and ("code" in t or t in ("rev", "revenue", "rev code"))


def _cross_ref_hits(code: str, rules: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rules whose comments cross-reference this code (Plan contracts list termed L-codes that 'Cross Ref'
    to A-codes — if the claim code appears in a comment, a specific line may apply over the catch-all)."""
    cn = _norm(code)
    return [r for r in rules if cn and cn in _norm(r.get("comments"))] if cn else []


def _classification_confidence(kind: str, rule: Optional[Dict[str, Any]], rules: List[Dict[str, Any]],
                               code: str, type_inferred: bool,
                               candidates: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """A transparent confidence for one code→rule classification: HIGH for an exact contract line,
    MEDIUM for a generic catch-all, LOW for the default row, NONE when nothing matched. Lowered when a
    cross-reference suggests a more specific line, or the code type had to be inferred. Returns
    {score (0-1), label, reasons[]}."""
    reasons: List[str] = []
    if kind == "exact":
        score = 0.95
        reasons.append(f"'{code}' is an explicit contract line — exact match.")
    elif kind == "catch-all":
        score = 0.6
        reasons.append(f"No explicit line for '{code}'; matched the catch-all "
                       f"'{(rule or {}).get('service_name') or (rule or {}).get('code')}' rule.")
        cands = candidates or []
        if len(cands) > 1:                       # a real tiebreak was needed — and it's an ASSUMPTION
            score = 0.45
            others = ", ".join(f"h{c.get('hierarchy')} {c.get('payment_methodology')}"
                               for c in cands if not c.get("chosen"))
            reasons.append(f"⚠ TIEBREAK ASSUMPTION: {len(cands)} catch-all rules matched; chose the LOWEST "
                           f"'Payment Hierarchy' number (h{(rule or {}).get('hierarchy')}) over [{others}]. "
                           f"The CDID does NOT state that a lower number is applied first — verify with Plan "
                           f"pricing rules.")
        else:
            reasons.append(f"Single catch-all rule at hierarchy {(rule or {}).get('hierarchy')} (no tiebreak).")
    elif kind == "default":
        score = 0.4
        reasons.append(f"No specific or catch-all rule; fell to the DEFAULT reimbursement row "
                       f"(hierarchy {(rule or {}).get('hierarchy')}).")
    else:
        score = 0.1
        reasons.append(f"No matching rule for '{code}' in this sheet — route to manual pricing.")
    xref = _cross_ref_hits(code, rules)
    if xref:
        score = min(score, 0.5)
        names = ", ".join((x.get("code") or x.get("service_name") or "?") for x in xref[:3])
        reasons.append(f"'{code}' appears as a CROSS-REFERENCE on rule(s) [{names}] (often termed codes) — "
                       f"verify whether that specific line should price this code instead of the catch-all.")
    if type_inferred:
        reasons.append("Code type was inferred from the code format (no explicit type on the claim line).")
    label = "High" if score >= 0.85 else "Medium" if score >= 0.55 else "Low" if score >= 0.3 else "None"
    return {"score": round(score, 2), "label": label, "reasons": reasons}


def _explain_match(code: str, kind: str, rule: Optional[Dict[str, Any]], lob_key: str) -> str:
    """Plain-language WHY this code resolved to its rule — so the route is never a black box."""
    lk = lob_key or "this"
    if kind == "exact":
        return f"'{code}' is listed explicitly in the {lk} pricing sheet — its own contract line."
    if kind == "catch-all":
        return (f"'{code}' is NOT listed explicitly in the {lk} sheet, so it matched the CATCH-ALL rule "
                f"'{(rule or {}).get('code')}' ({(rule or {}).get('code_type')}, hierarchy "
                f"{(rule or {}).get('hierarchy')}) → {(rule or {}).get('payment_methodology')}.")
    if kind == "default":
        return (f"'{code}' has no specific or catch-all rule, so it fell to the DEFAULT reimbursement row "
                f"(hierarchy {(rule or {}).get('hierarchy')}) → {(rule or {}).get('payment_methodology')}.")
    return f"'{code}' has no matching rule in the {lk} sheet — route to manual pricing."


def review(cdid: Dict[str, Any], claim: Dict[str, Any]) -> Dict[str, Any]:
    ci = cdid.get("case_info", {})
    locs = cdid.get("vendor_locations", [])
    pricing = cdid.get("pricing", {})
    res: Dict[str, Any] = {"cdid_file": cdid.get("file"), "vendor": ci.get("vendor_name"), "checks": {}, "codes": []}

    # 1. Right CDID? — provider TIN / NPI vs this contract's FTIN and vendor locations.
    ctin, cnpi = _digits(claim.get("provider_tin")), _digits(claim.get("provider_npi"))
    tin_ok = (any(_digits(l.get("tin")) == ctin for l in locs) or _digits(ci.get("ftin")) == ctin) if ctin else None
    npi_ok = any(_digits(l.get("npi")) == cnpi for l in locs) if cnpi else None
    matched = next((l for l in locs if (ctin and _digits(l.get("tin")) == ctin)
                    or (cnpi and _digits(l.get("npi")) == cnpi)), None)
    res["checks"]["right_cdid"] = {
        "contract_vendor": ci.get("vendor_name"), "cdid_number": ci.get("cdid_number") or "(not populated in workbook)",
        "ftin": ci.get("ftin"), "tin_match": tin_ok, "npi_match": npi_ok,
        "matched_location": (matched or {}).get("mira_id"), "ok": bool(tin_ok or npi_ok),
    }

    # 2. In effect for the DOS?
    dos, eff, ren = _digits(claim.get("dos")), _digits(ci.get("effective_date")), _digits(ci.get("renewal_date"))
    in_effect = bool(eff and dos and eff <= dos and (not ren or dos <= ren))
    res["checks"]["validity"] = {"dos": dos, "effective_date": eff, "renewal_date": ren, "ok": in_effect}

    # 3. LOB covered?
    lob_key = _resolve_lob(claim.get("lob"), pricing)
    lob_row = next((x for x in ci.get("lines_of_business", [])
                    if lob_key and lob_key.lower() in _norm(x.get("lob"))), None)
    res["checks"]["lob"] = {
        "requested": claim.get("lob"), "resolved_key": lob_key, "covered": lob_key in pricing,
        "pricing_sheet": pricing.get(lob_key, {}).get("sheet"),
        "timely_filing_days": (lob_row or {}).get("timely_filing_days"),
    }

    # Claim intake — what the hold actually scopes (header vs line, which lines to price). Echoed so the
    # output shows the tool consumed the real claim structure, not a hand-built list.
    _hc = claim.get("hold_code") or "hold"
    _hl = claim.get("hold_level")
    _lh = claim.get("lines_held") or []
    _tgt = [h for h in (claim.get("holds") or []) if (h.get("code") or "").upper() == str(_hc).upper()]
    if _hl == "header":
        _hr = (f"{_hc} is recorded at HEADER level (applies to the whole claim) → ALL lines are in scope "
               f"for pricing.")
    elif _hl == "line":
        _recs = "; ".join(f"line {int(h['line_number'])} (level={h.get('level')})"
                          for h in _tgt if h.get("line_number"))
        _hr = (f"{_hc} is recorded at LINE level on {_recs or _lh} → pricing is scoped to ONLY held "
               f"line(s) {_lh}. Other lines on this claim are not held by {_hc}, so they are not priced here.")
    else:
        _hr = f"No {_hc} hold found on this claim."
    res["claim_intake"] = {
        "claim_number": claim.get("claim_number"), "new_claim_id": claim.get("new_claim_id"),
        "region": claim.get("region"), "hold_code": claim.get("hold_code"),
        "hold_level": claim.get("hold_level"), "lines_held": claim.get("lines_held"),
        "lines_to_price": claim.get("lines_to_price"), "header_dos": claim.get("header_dos_begin"),
        "holds": claim.get("holds"), "hold_reasoning": _hr,
    }

    # 4. Classify / price each claim code.
    rules = pricing.get(lob_key, {}).get("rules", [])
    patient_type = claim.get("patient_type")
    for c in claim.get("codes", []):
        code, ctype = c.get("code"), c.get("type")
        if _is_diagnosis(ctype):
            res["codes"].append({"code": code, "type": ctype, "category": "diagnosis", "priced": False,
                                 "match": "n/a", "verbiage": "diagnosis code — not separately priced under this "
                                 "DME pricing contract (informational; drives coverage/medical-necessity, not $)",
                                 "flags": []})
            continue
        rule, kind = classify_code(code, ctype, rules)
        comments = _norm((rule or {}).get("comments"))
        route = pricing_route(rule, c.get("billed"), c.get("units"))
        auth = _auth_status(rule, claim)
        flags = []
        # Per-LINE in-effect check (each line carries its own DOS) against the contract window.
        line_dos = _digits(c.get("dos_begin")) or dos
        line_in_effect = bool(eff and line_dos and eff <= line_dos and (not ren or line_dos <= ren))
        if line_dos and not line_in_effect:
            flags.append(f"line DOS {line_dos} outside contract {eff}–{ren}")
        if "term" in comments:
            flags.append("TERMED — verify cross-reference code")
        if rule and _norm(rule.get("default_reimbursement")) == "yes":
            flags.append("priced via DEFAULT row (no specific contract line)")
        if auth["status"] == "present":
            flags.append(f"AUTH required by rule — prior auth {auth['prior_auth_on_claim']} on claim (OK)")
        elif auth["status"] == "required_missing":
            flags.append("AUTH REQUIRED by rule — NO prior auth on claim")
        if "manual" in comments:
            flags.append("pend for manual pricing")
        if route["requires_external_lookup"]:
            flags.append(f"external lookup: {route['methodology']}")
        if patient_type and rule and _norm(rule.get("patient_type")) and _norm(rule.get("patient_type")) != _norm(patient_type):
            flags.append(f"patient-type mismatch (rule={rule.get('patient_type')}, claim={patient_type})")
        matched_rule = ({"code": rule.get("code"), "service_name": rule.get("service_name"),
                         "code_type": rule.get("code_type"), "hierarchy": rule.get("hierarchy"),
                         "payment_methodology": rule.get("payment_methodology"), "amount": rule.get("amount"),
                         "lesser_of": rule.get("lesser_of"), "comments": rule.get("comments")} if rule else None)
        candidates = _candidates(kind, rule, rules, code, ctype)
        confidence = _classification_confidence(kind, rule, rules, code, bool(c.get("type_inferred")), candidates)
        if kind == "catch-all" and len(candidates) > 1:
            flags.append("hierarchy tiebreak ASSUMPTION (chose h{} over {}) — not stated in the CDID, verify".format(
                (rule or {}).get("hierarchy"),
                ", ".join("h{}".format(x.get("hierarchy")) for x in candidates if not x.get("chosen"))))
        res["codes"].append({
            "confidence": confidence, "candidates": candidates,
            "code": code, "type": ctype, "line": c.get("line"), "units": c.get("units"),
            "billed": c.get("billed"), "modifier": c.get("modifier"),
            "dos_begin": c.get("dos_begin"), "in_effect": line_in_effect if line_dos else None,
            "diagnosis_code": c.get("diagnosis_code"), "pos": c.get("pos"),
            "category": "revenue" if _is_revenue(ctype) else "procedure/HCPCS", "match": kind,
            "priced": rule is not None, "service_name": (rule or {}).get("service_name"),
            "payment_methodology": (rule or {}).get("payment_methodology"), "amount": (rule or {}).get("amount"),
            "matched_rule": matched_rule, "why": _explain_match(code, kind, rule, lob_key),
            "verbiage": render_verbiage(rule), "pricing_route": route, "auth": auth, "flags": flags,
        })

    # PRP10 downstream plan: for each line to be priced, the chosen route + the action to apply.
    res["pricing_plan"] = [{
        "line": c.get("line"), "code": c["code"], "units": c.get("units"), "billed": c.get("billed"),
        "match": c["match"], "route": c["pricing_route"]["route_class"],
        "computed_allowed": c["pricing_route"]["computed_allowed"],
        "external_lookup": c["pricing_route"]["requires_external_lookup"],
        "auth": c["auth"]["status"], "action": c["pricing_route"]["action"],
        "why": c.get("why"), "matched_rule": c.get("matched_rule"),
    } for c in res["codes"] if c.get("category") != "diagnosis"]

    res["summary"] = {
        "right_cdid": res["checks"]["right_cdid"]["ok"],
        "in_effect_for_dos": res["checks"]["validity"]["ok"],
        "effective_date": res["checks"]["validity"]["effective_date"],
        "lob_covered": res["checks"]["lob"]["covered"],
        "codes_priced": sum(1 for c in res["codes"] if c.get("priced")),
        "codes_total": len(res["codes"]),
        "lines_to_price": len(res["pricing_plan"]),
        "external_lookups": sum(1 for p in res["pricing_plan"] if p["external_lookup"]),
        "auth_required_missing": sum(1 for c in res["codes"] if c.get("auth", {}).get("status") == "required_missing"),
        "needs_attention": sorted({f for c in res["codes"] for f in c.get("flags", [])}),
    }
    return res
