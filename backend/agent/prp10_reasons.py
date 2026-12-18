"""Hand-written, reviewer-friendly reasoning for the PRP10 walkthrough.

Why this exists
---------------
The engine auto-generates a rationale like "Took 'X' because Pend Codes = ['PRP10'],
Region = MAS, Lob = Commercial." — a raw dump of the fields it checked. That reads like
engineer output. A claims reviewer is not technical; they want a plain sentence that says
*why* a step was taken, without sacrificing the actual reasoning.

These entries REPLACE the generated rationale for the specific nodes on the PRP10 path.
They are keyed by node id (which is unique to the PRP10 flow, so nothing here can affect
AUH12/DUP01/CLH27 or any other DLP). Decisions are further keyed by the branch actually
taken, so a different branch on another PRP10 claim safely falls back to the generated text.

Rules for the text:
  - Plain English. Say what was decided and the reason a reviewer would give.
  - Keep the real "why" (the facts that drove it) — do NOT reduce it to "rule applied".
  - No file names, sheet codes, hierarchy numbers, sentinel dates, or raw variable dumps.
  - Live dollar figures stay in the pricing/benefit handlers (they have the numbers in
    scope); these self-contained sentences are for the categorical routing/gate steps.
"""
from __future__ import annotations

from typing import Callable, Optional, Union

# A reason entry is either a fixed "because" clause, or a callable(ctx)->clause that reads the
# claim's live values so the clause can state claim-specific facts (e.g. Choice-Products / tier).


def _r_is_encounter_external(c: dict) -> str:
    """decision_is_encounter / External — name the vendor AND the Choice-Products conclusion."""
    vendor = str(c.get("vendor") or "")
    is_cp  = bool(c.get("is_choice_product"))
    who = ("the billing provider is SHP" if vendor.lower() == "kaiser"
           else "the billing provider is an outside vendor, not SHP")
    cp  = ("the member's plan is a Choice Products plan" if is_cp
           else "the member's plan is not a Choice Products plan")
    return (f"{who}, and {cp}, so it isn't a SHP encounter override and continues on the "
            "external-provider path")


def _r_claimsxten(c: dict) -> str:
    """decision_claimsxten_eligible — decided by the Code Edit activity's Send option."""
    opt = str(c.get("code_edit_send_option") or "Send to Manual")
    if opt.strip().lower() == "send to automatic":
        return ("the Code Edit activity shows 'Send to Automatic', so the claim is resent to "
                "ClaimsXten for code-edit review")
    return ("the Code Edit activity offers only 'Send to Manual', so the claim is not resent to "
            "ClaimsXten")


def _r_external_dispatch(c: dict) -> str:
    """decision_external_dispatch / external — state Choice-Products (KPIC) AND Tier-1-HMO status,
    read from the source fields CH_KPIC_Bit / CH_TIER_Bit."""
    is_cp = bool(c.get("is_choice_product"))
    tier  = str(c.get("tier_bit") or "")
    lob   = str(c.get("lob") or "").lower()
    if not is_cp:
        return ("this isn't a Choice Products (KPIC) claim, so it takes the standard "
                "external-provider pricing path")
    if tier == "1" and "hmo" in lob:
        return ("this is a Choice Products Tier 1 HMO claim with no dedicated pricing scenario, "
                "so it takes the standard external-provider pricing path")
    return ("this Choice Products claim has no dedicated pricing scenario, so it takes the "
            "standard external-provider pricing path")


# Decisions: {node_id: {branch_condition: clause}}. A clause is a plain "because" string OR a
# callable(ctx)->string (for claim-specific facts). The engine wraps the result as
# "Took '<branch label>' because <clause>." — write clauses lowercase with no trailing period.
DECISION_REASONS = {
    "decision_has_clp23": {
        "No": "there's no CLP23 pend code on this claim — only the PRP10 manual-pricing hold — "
              "so the CLP23 step doesn't apply and we move on to pricing",
    },
    "decision_has_auh09": {
        "No": "this isn't a California Medi-Cal CalAIM claim and there's no AUH09 pend code, so "
              "that special rule doesn't apply and we continue to pricing",
    },
    "decision_is_encounter": {
        "External": _r_is_encounter_external,
    },
    "decision_external_dispatch": {
        "external": _r_external_dispatch,
    },
    "decision_cdid_available": {
        "Yes": "the provider's contract is on file and applies here — the tax ID and NPI on the "
               "claim match the contract on record, it covers this line of business, and it was "
               "in effect on the date of service, so the claim can be priced from the contract",
        "No": "no contract is on file for this provider, so the claim can't be priced from a "
              "contract and instead follows the non-contracted market process",
    },
    "decision_is_quest_hawaii": {
        "other": "this isn't a Hawaii Medicaid (QUEST) claim, so the Hawaii-specific pricing "
                 "rules don't apply",
    },
    "decision_prp10_header_scope": {
        "line": "the manual-pricing hold is on a specific service line rather than the whole "
                "claim, so we price just that held line",
    },
    # decision_service_in_cdid is intentionally NOT overridden here: its rationale is driven
    # by the per-claim CDID review (cdid_live.py), so each claim shows its own accurate story
    # (e.g. MAS7012 → "covered by the contract's general DME rule, priced from the CMS fee
    # schedule") rather than one hard-coded sentence.
    "decision_contract_language": {
        "medicare_fee_schedule": "the contract prices this item off the Medicare (CMS) fee "
                                 "schedule, so that's the method we use",
        "prior_auth_required": "the CDID requires prior authorization for this service, so we verify "
                               "the authorization first",
        "default_language_pricing": "the CDID's required checks are satisfied, so we price this item "
                        "per the contract's default language",
        "prior_auth": "the authorization is verified, so we price the service at the authorized amount "
                      "as the CDID directs",
    },
    "decision_prior_auth_found": {
        "Yes": "a matching prior authorization is on file, so the CDID's required auth check is "
               "satisfied — we return to the pricing-method step to price per the CDID",
        "No": "no matching prior authorization is on file, so the affected service line(s) are "
              "denied with PRD08",
    },
    "decision_b_price_returned": {
        "Yes": "the Medicare Professional Fee Schedule returned a price for this MAS Home Health "
               "TOB 34x line, so pricing continues normally",
        "No": "the Medicare Professional Fee Schedule returned no price for this MAS Home Health "
              "TOB 34x line, so we fall back to the contract's default rate (and deny with CED11 "
              "if the contract has no default)",
    },
    "decision_mas_homehealth_tob34x": {
        "Yes": "this is a Mid-Atlantic Home Health claim billed under type of bill 34x on Medicare — "
               "the one case with a special 'fee schedule returned no price' rule — so we verify the "
               "Medicare Professional Fee Schedule actually returned a price",
        "No": "this isn't a Mid-Atlantic Home Health claim billed under type of bill 34x on Medicare, "
              "so the special 'no price returned' rule doesn't apply and standard Medicare fee-schedule "
              "pricing continues to the modifier-reduction check",
    },
    "decision_b_modifiers": {
        "Yes": "the line has modifiers that haven't been evaluated yet, so we check whether any "
               "of them reduce the payment",
    },
    "decision_d_modifiers": {
        "Yes": "the held line(s) carry modifier(s) that Tapestry does not auto-reduce on a PRP10 "
               "line, so the modifier reductions are reviewed manually for each held line (shown "
               "per line below)",
        "No": "the held line(s) carry no modifiers, so there are no manual modifier reductions to "
              "apply and pricing continues",
    },
    "decision_sp1_cms_pricer_available": {
        "No": "the CMS pricer didn't provide a modifier reduction rate, so the reduction is "
              "taken from the regional modifier table instead",
    },
    "decision_sp1_mas_82_as": {
        "No": "no held line carries both the 82 and AS modifiers together, so the special "
              "Mid-Atlantic assistant-surgeon rule doesn't apply",
    },
    "decision_claimsxten_eligible": {
        "No": _r_claimsxten,
        "Yes": _r_claimsxten,
    },
    "decision_beh10_applicable": {
        "No": "this SNF/ICF per-diem claim doesn't also carry a BEH10 hold, so there's no BEH10 "
              "to resolve and we continue to adjudication",
        "Yes": "this SNF/ICF per-diem claim also carries a BEH10 hold, so it's resolved under "
               "Processing SNF/ICF Claims with Medicare Part B Services [BEH10]",
    },
    "decision_ga_med_carveout": {
        "No": "this isn't a Georgia case-rate or per-diem claim with medication (drug) lines, so "
              "the Georgia medication carve-out doesn't apply and we continue with pricing",
    },
    "decision_nw_cp137_universal": {
        "No": "there's no CP137 hold on this claim, so this Northwest-specific check doesn't apply",
    },
    "decision_clp23_pending": {
        "No": "no CLP23 pend code remains on the claim, so nothing further is needed here",
    },
}

# Actions: {node_id: plain sentence}. Only the steps whose generated text reads as
# boilerplate or a DLP quote are overridden here; pricing/benefit/adjudication handlers
# already produce plain sentences with the live dollar figures and are left untouched.
ACTION_REASONS = {
    "action_default_language_pricing":
        "The CDID prices this item under its default language rule (percent of billed), so we "
        "calculate the payment from that rule and continue to the modifier check.",
    "decision_sp1_return_path":
        "Modifier processing is complete, so we return to the pricing path and continue to the "
        "benefit review step.",
    "action_review_claim_info":
        "First we read the claim's key details — date of service, procedure codes, "
        "modifiers, and line of business. Nothing is priced yet; these facts feed the "
        "pricing and benefit steps that follow.",
    "action_sp1_regional_table_lookup":
        "We look up each held line's modifier(s) in the regional modifier table. A modifier that "
        "doesn't reduce payment (or isn't listed) pays at 100%, so there's no reduction.",
    "action_remove_prp10":
        "The held line is now priced and adjudicated, so the PRP10 manual-pricing hold is "
        "cleared. Any other holds on the claim are worked separately under their own procedures.",
}


def decision_reason(node_id: str, condition: str, ctx: Optional[dict] = None) -> Optional[str]:
    """Hand-written rationale for a decision branch, or None to keep the generated text.

    A stored clause may be a fixed string OR a callable(ctx)->string that reads the claim's live
    values (so it can state claim-specific facts like Choice-Products / tier). `ctx` is the eval
    context the engine built for this claim; a callable that errors falls back to the generated text."""
    v: Union[str, Callable[[dict], str], None] = (DECISION_REASONS.get(node_id) or {}).get(condition)
    if callable(v):
        try:
            return v(ctx or {})
        except Exception:
            return None
    return v


def action_reason(node_id: str) -> Optional[str]:
    """Hand-written rationale for an action node, or None to keep the generated text."""
    return ACTION_REASONS.get(node_id)
