# -*- coding: utf-8 -*-
"""
LLM reviewer-summary for a CDID review.

The reviewer (cdid_reviewer.review) is fully deterministic — it produces the FACTS: gate checks, hold
scope, per-line classification (exact / catch-all / default), the matched rule, the competing rules +
payment-hierarchy tiebreak, the pricing route + action, auth, confidence. This module adds the HYBRID
layer: an LLM reads that structured result and writes a plain-language SUMMARY a claims examiner can read
to understand and trust the decision — explaining HOW the pricing action was derived and WHY the
hierarchy tiebreak picked the rule it did, in general terms (not hard-coded to one claim).

Reuses the backend's pdf_parser Azure helper. Fail-safe: returns None if the LLM is unavailable, so the
deterministic output always stands on its own.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Optional

# Resolve the backend dir portably (local checkout + deployed container). This file lives at
# <root>/cdid_sandbox/, so backend is one level up + "backend". APP_ROOT overrides if set.
_BACKEND = os.path.join(
    os.environ.get("APP_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "backend")


def _pp():
    if _BACKEND not in sys.path:
        sys.path.insert(0, _BACKEND)
    from agent import pdf_parser
    return pdf_parser


_EXPLAIN_SYSTEM = (
    "You are a claims-pricing reviewer assistant. You are given a STRUCTURED CDID review result — a claim "
    "held for manual pricing, reviewed against a contract pricing document (CDID). Write a concise, "
    "plain-language SUMMARY a claims examiner can read to understand and TRUST the decision. Cover:\n"
    "1. Gate checks in one line: right CDID (TIN/NPI), in effect for the DOS, LOB covered.\n"
    "2. Hold scope: why these specific line(s) are being priced (line-level vs header-level hold).\n"
    "3. For EACH priced line, explain HOW it was priced and WHY:\n"
    "   - which CDID rule it matched and the tier — EXACT (its own contract line) vs CATCH-ALL (a generic "
    "'All HCPCS / DME / All Procedures' line) vs DEFAULT (the fallback reimbursement row);\n"
    "   - what the rule's payment methodology MEANS, and how the pricing ACTION/amount was derived: "
    "percent-of-billed = amount × billed; custom fee = $amount × units; a FEE SCHEDULE (CMS DME / CMS / "
    "VA / MD) requires an EXTERNAL lookup (the $ is not in the CDID) and is taken as the lesser of the "
    "schedule amount vs billed when the rule says lesser-of;\n"
    "   - when a CATCH-ALL was used, EXPLAIN THE HIERARCHY TIEBREAK in general terms: the contract assigns "
    "each rule a payment-hierarchy number and the LOWEST number wins (highest priority); name the competing "
    "rules and their hierarchies and why the chosen one won.\n"
    "4. Auth status, and anything to VERIFY (cross-references to termed codes, external fee-schedule "
    "lookups, inferred code types, low/medium confidence).\n"
    "5. One-line recommended next action.\n"
    "Be faithful to the data — never invent amounts, rules, or hierarchies. Keep it tight. Output PLAIN "
    "TEXT (short paragraphs or bullet lines), no JSON, no markdown headers."
)


def _digest(review: Dict[str, Any]) -> str:
    ck = review.get("checks", {})
    rc, va, lo = ck.get("right_cdid", {}), ck.get("validity", {}), ck.get("lob", {})
    intk = review.get("claim_intake", {})
    L: List[str] = []
    L.append(f"CDID: {review.get('cdid_file')} | vendor: {review.get('vendor')}")
    L.append(f"Right CDID: ok={rc.get('ok')} tin_match={rc.get('tin_match')} npi_match={rc.get('npi_match')} "
             f"matched_location={rc.get('matched_location')} cdid#={rc.get('cdid_number')}")
    L.append(f"In effect: dos={va.get('dos')} window={va.get('effective_date')}..{va.get('renewal_date')} ok={va.get('ok')}")
    L.append(f"LOB: requested={lo.get('requested')} -> {lo.get('resolved_key')} covered={lo.get('covered')} "
             f"timely_filing_days={lo.get('timely_filing_days')}")
    if intk:
        L.append(f"Hold: code={intk.get('hold_code')} level={intk.get('hold_level')} "
                 f"lines_held={intk.get('lines_held')} lines_to_price={intk.get('lines_to_price')}")
        if intk.get("hold_reasoning"):
            L.append(f"Hold reasoning: {intk['hold_reasoning']}")
    L.append("LINES:")
    for c in review.get("codes", []):
        if c.get("category") == "diagnosis":
            L.append(f"  - DIAGNOSIS {c.get('code')} ({c.get('type')}): not priced (medical necessity).")
            continue
        pr = c.get("pricing_route", {}); au = c.get("auth", {}); cf = c.get("confidence", {}); mr = c.get("matched_rule")
        L.append(f"  - line {c.get('line')} code {c.get('code')} ({c.get('type')}) "
                 f"modifier={c.get('modifier')} units={c.get('units')} billed={c.get('billed')} dos={c.get('dos_begin')}")
        L.append(f"      match={c.get('match')} confidence={cf.get('label')}({cf.get('score')}) reasons={cf.get('reasons')}")
        if mr:
            L.append(f"      matched_rule: code={mr.get('code')} service={mr.get('service_name')} "
                     f"type={mr.get('code_type')} hierarchy={mr.get('hierarchy')} methodology={mr.get('payment_methodology')} "
                     f"amount={mr.get('amount')} lesser_of={mr.get('lesser_of')} comments={mr.get('comments')}")
        cands = c.get("candidates") or []
        if len(cands) > 1:
            L.append("      competing rules (hierarchy tiebreak): " + "; ".join(
                f"{x.get('service_name') or x.get('code')} h{x.get('hierarchy')} [{x.get('payment_methodology')}]"
                f"{' <-CHOSEN' if x.get('chosen') else ''}" for x in cands))
        L.append(f"      route={pr.get('route_class')} external_lookup={pr.get('requires_external_lookup')} "
                 f"lesser_of={pr.get('lesser_of')} computed_allowed={pr.get('computed_allowed')} action={pr.get('action')}")
        L.append(f"      auth: required={au.get('required')} prior_auth_on_claim={au.get('prior_auth_on_claim')} status={au.get('status')}")
    return "\n".join(L)


async def explain_review(review: Dict[str, Any]) -> Optional[str]:
    """LLM plain-language summary of a deterministic review result. None if the LLM is unavailable."""
    try:
        pp = _pp()
        raw, err, _ = await pp._call_azure_raw(_EXPLAIN_SYSTEM,
                                               f"REVIEW RESULT:\n{_digest(review)}\n\nWrite the examiner summary.")
        return (raw or "").strip() or None
    except Exception:
        return None
