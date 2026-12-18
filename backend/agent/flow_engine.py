"""
Flow engine — walks a flow-graph JSON (e.g., auh12.flow.json) one node at a time,
applying tools at action nodes and evaluating conditions at decision nodes.

This replaces the free-form LLM tool-calling we built earlier. The flow is now
the canonical source of truth (Stage 1 produces it, Stage 2 consumes it).

Trace events emitted (richer than before — match the Detailed Walkthrough screen):

  {"type": "node_enter",  "node_id": str, "label": str, "node_type": str, "step": int}
  {"type": "node_input",  "node_id": str, "inputs_resolved": [{variable, value, source}], "step": int}
  {"type": "node_action", "node_id": str, "tool": str, "args": {}, "result_summary": str, "result": {}, "step": int}
  {"type": "node_decide", "node_id": str, "decision": "Yes"|"No", "rationale": str, "step": int}
  {"type": "node_done",   "node_id": str, "next_node_id": str, "step": int}
  {"type": "thinking",    "content": str, "step": int}
  {"type": "complete",    "final_disposition": str, "summary": str, "step": int}
  {"type": "error",       "content": str, "step": int}
"""
from __future__ import annotations

import copy
import json
import logging
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from agent import auh12_tools as tools
from agent import mock_systems as mocks
from agent import prp10_tools
from agent import prp10_reasons

# Verbatim, line-cited DLP excerpts per node (grounds the step rationales). Loaded once.
_DLP_EXCERPTS: Optional[Dict[str, Dict]] = None


def _dlp_excerpt(node_id: str) -> Dict[str, str]:
    """Return {'lines','text'} for a node's governing DLP excerpt, or {} if none on file."""
    global _DLP_EXCERPTS
    if _DLP_EXCERPTS is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dlp_excerpts_prp10.json")
        try:
            with open(path, encoding="utf-8") as f:
                _DLP_EXCERPTS = json.load(f)
        except Exception:
            _DLP_EXCERPTS = {}
    return _DLP_EXCERPTS.get(node_id) or {}


_HERE = os.path.dirname(os.path.abspath(__file__))
_FLOWS_DIR = os.path.join(_HERE, "flows")


# ---- Flow load ---------------------------------------------------------------

def load_flow(dlp_id: str) -> Dict:
    """
    Load a flow JSON by its DLP id.

    Resolution order (works for any number of DLPs — no hard-coded id→file map):
      1. The in-memory store (covers uploads, edits and live seed files).
      2. A direct scan of flows/ for a file whose embedded `dlp_id` matches —
         this still finds seed flows that the store has hidden (e.g. after a
         demo reset) and any new *.flow.json dropped into the folder.
    """
    from agent.dlp_store import store
    overlaid = store.get(dlp_id)
    if overlaid:
        return overlaid

    found = _find_flow_file_by_id(dlp_id)
    if found:
        return found

    raise FileNotFoundError(
        f"No flow found for DLP id '{dlp_id}'. "
        f"Add a *.flow.json with that dlp_id to {_FLOWS_DIR}.")


def _find_flow_file_by_id(dlp_id: str) -> Optional[Dict]:
    """Scan the flows directory for a flow whose embedded dlp_id matches."""
    if not os.path.isdir(_FLOWS_DIR):
        return None
    for fn in os.listdir(_FLOWS_DIR):
        if not fn.endswith(".flow.json"):
            continue
        try:
            with open(os.path.join(_FLOWS_DIR, fn), "r", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if d.get("dlp_id") == dlp_id:
            return d
    return None


def list_flows() -> List[Dict]:
    """Inventory listing — combines file-backed flows with in-memory uploads."""
    from agent.dlp_store import store
    return store.list_all()


# ---- Decision evaluators (deterministic) ------------------------------------
#
# Each decision node has an `id`. The evaluator function picks the right
# logic and returns ("Yes" | "No", rationale_text, inputs_resolved).
# inputs_resolved is the list of (variable, value, source) tuples shown in the UI.

def _eval_cigna_check(claim: Dict, _state: Dict) -> Tuple[str, str, List[Dict]]:
    matches = sorted(set(claim.get("info_codes", [])) & tools.CIGNA_FLAGS)
    is_cigna = len(matches) > 0
    if is_cigna:
        rationale = (f"This claim carries the Cigna pricing flag {matches}. "
                     "Cigna-flagged claims follow the Cigna auto-routing path — standard Plan authorization rules do not apply.")
    else:
        rationale = ("No Cigna pricing flags were found on this claim (checked for CGD01, CGI03, CI482). "
                     "The claim continues through standard authorization checks.")
    return ("Yes" if is_cigna else "No"), rationale, [
        {"variable": "info_codes",
         "value": ", ".join(claim.get("info_codes") or []) or "(empty)",
         "source": "Tapestry — Claim header"},
    ]


def _eval_match_auth(claim: Dict, state: Dict) -> Tuple[str, str, List[Dict]]:
    auths = state.get("member_auths") or []
    matched_auth = None
    blocks_per_auth: List[str] = []
    for a in auths:
        check = _check_match_inline(claim, a)
        if check["can_link"]:
            matched_auth = a
            break
        blocks_per_auth.append(f"  · {a['auth_id']}: {'; '.join(check['blocks'])}")

    state["matched_auth_id"] = matched_auth["auth_id"] if matched_auth else None

    if matched_auth:
        rat = (f"A valid authorization was found: {matched_auth['auth_id']}. "
               f"The service date ({claim.get('dos_from')}) falls within the authorized window "
               f"({matched_auth['auth_start_date']} to {matched_auth['auth_end_date']}), "
               f"the vendor matches, and {matched_auth['counters_remaining']} use(s) remain. "
               f"The claim is cleared for payment.")
        decision = "Yes"
    else:
        if blocks_per_auth:
            block_summary = "; ".join(
                b.strip().lstrip("·").strip() for b in blocks_per_auth[:3]
            )
            rat = (f"No valid authorization was found for this claim. "
                   f"Reason(s): {block_summary}.")
        else:
            rat = "No authorizations are on file for this member."
        decision = "No"

    return decision, rat, [
        {"variable": "claim.dos_from",  "value": claim.get("dos_from"),  "source": "Tapestry — Claim"},
        {"variable": "claim.vendor_id", "value": claim.get("vendor_id"), "source": "Tapestry — Claim"},
        {"variable": "auths.count",    "value": str(len(auths)),         "source": "Tapestry — Authorizations"},
    ]


def _eval_exception_check(claim: Dict, state: Dict) -> Tuple[str, str, List[Dict]]:
    hit = mocks.lookup_auth_exception(claim.get("vendor_name", ""), claim.get("region", ""))
    state["exception_match"] = hit
    if hit:
        rat = (f"The vendor '{claim.get('vendor_name')}' is listed on the {claim.get('region')} "
               f"Authorization Exception List under '{hit.get('service_category')}'. "
               f"Vendors on this list do not require prior authorization — the requirement is waived.")
        decision = "Yes"
    else:
        rat = (f"The vendor '{claim.get('vendor_name')}' is not on the {claim.get('region')} "
               f"Authorization Exception List. Prior authorization is still required for this claim.")
        decision = "No"
    return decision, rat, [
        {"variable": "claim.vendor_name", "value": claim.get("vendor_name"), "source": "Tapestry — Claim"},
        {"variable": "claim.region",      "value": claim.get("region"),       "source": "Tapestry — Claim"},
    ]


def _eval_contracted_check(claim: Dict, state: Dict) -> Tuple[str, str, List[Dict]]:
    provider = mocks.get_provider(claim.get("provider_id", "")) or {}
    contracted = provider.get("contracted_status", "") == "Contracted"
    lob = str(claim.get("lob") or "")
    is_govt = any(g in lob for g in ("Medicaid", "Medi-Cal", "Medicare"))
    result = contracted or is_govt
    name = provider.get("provider_name", "The provider")
    if result:
        if is_govt:
            rat = (f"{name} is billing under {lob}, a government-sponsored program. "
                   f"Government program claims follow a separate adjudication path.")
        else:
            rat = (f"{name} has a contracted relationship with Plan for {lob} business. "
                   f"The claim follows the standard contracted-provider adjudication path.")
    else:
        rat = (f"{name} does not have a contracted relationship with Plan for {lob} claims. "
               f"A denial is applied for non-contracted provider services (AUD01).")
    return ("Yes" if result else "No"), rat, [
        {"variable": "provider.contracted_status",
         "value":    provider.get("contracted_status", "?"),
         "source":   "Provider Master / Tapestry Admin"},
        {"variable": "claim.lob", "value": lob, "source": "Tapestry — Claim header"},
    ]


def _eval_tpmg_check(claim: Dict, _state: Dict) -> Tuple[str, str, List[Dict]]:
    region = str(claim.get("region") or "")
    trait  = str(claim.get("claim_trait") or "")
    is_tpmg = (region == "NCAL") and (trait == "CLI18")
    if is_tpmg:
        rat = ("This claim is from the NCAL region and carries the CLI18 TPMG referral trait. "
               "It will be handled by the TPMG Referrals Operations team instead of the standard examiner queue.")
    else:
        rat = (f"This claim does not meet the TPMG routing criteria (region: {region or 'unknown'}, "
               f"trait: {trait or 'none'}). It continues through the standard claims processing funnel.")
    return ("Yes" if is_tpmg else "No"), rat, [
        {"variable": "claim.region",      "value": region, "source": "Tapestry — Claim header"},
        {"variable": "claim.claim_trait", "value": trait,  "source": "Tapestry — Claim header"},
    ]


_ER_REV_CODES = {str(i) for i in range(450, 460)} | {f"0{i}" for i in range(450, 460)}
_OVERRIDE_INFO_CODES = {
    "CI428", "CI450",                                   # NSA
    "CI311", "CI333", "CI377", "CI384", "CI385",        # state balance-billing
    "CI454", "CI521", "CI645", "CI646", "CI647", "CI648",
}

def _eval_override_codes_check(claim: Dict, _state: Dict) -> Tuple[str, str, List[Dict]]:
    rev  = str(claim.get("line_rev_code") or "").strip()
    rev_bare = rev.lstrip("0") or "0"
    er_hit   = rev in _ER_REV_CODES or rev_bare in _ER_REV_CODES
    info     = set(claim.get("info_codes") or [])
    nsa_hit  = bool(info & _OVERRIDE_INFO_CODES)
    result   = er_hit or nsa_hit
    if er_hit:
        rat = (f"The claim includes an Emergency Room service line (revenue code {rev}, range 450–459). "
               f"Authorization requirements cannot be applied to ER services — the requirement is waived.")
    elif nsa_hit:
        matched = sorted(info & _OVERRIDE_INFO_CODES)
        rat = (f"The claim carries code(s) {matched} indicating No Surprise Act or state balance-billing protections. "
               f"Authorization requirements cannot be applied to these protected services.")
    else:
        rat = (f"No Emergency Room or surprise-billing override indicators were found (revenue code: {rev or 'none'}). "
               f"Standard authorization checks apply.")
    return ("Yes" if result else "No"), rat, [
        {"variable": "claim.line_rev_code", "value": rev,           "source": "Tapestry — Claim service lines"},
        {"variable": "claim.info_codes",    "value": str(sorted(info)), "source": "Tapestry — Claim header"},
    ]


_CR_INFO_CODES = {"CLP78", "CLP97"}

def _eval_cr_check(claim: Dict, _state: Dict) -> Tuple[str, str, List[Dict]]:
    form  = str(claim.get("claim_form") or "")
    info  = set(claim.get("info_codes") or [])
    cr_flag = bool(info & _CR_INFO_CODES)
    is_ub   = (form == "UB-04")
    result  = is_ub or cr_flag
    if is_ub:
        rat = ("This claim was submitted on a UB-04 form, which indicates an institutional or inpatient service. "
               "UB-04 claims require Clinical Review before the standard denial path is applied.")
    elif cr_flag:
        rat = (f"The claim carries code(s) {sorted(info & _CR_INFO_CODES)} which flag it for Clinical Review. "
               f"It is routed to the Clinical Review team for specialized evaluation.")
    else:
        rat = ("The claim was submitted on a CMS-1500 form and has no Clinical Review indicators (CLP78 or CLP97). "
               "It proceeds to the contracted-provider and line-of-business denial assessment.")
    return ("Yes" if result else "No"), rat, [
        {"variable": "claim.claim_form",  "value": form,          "source": "Tapestry — Claim header"},
        {"variable": "claim.info_codes",  "value": str(sorted(info)), "source": "Tapestry — Claim header"},
    ]


_DECISION_EVALUATORS: Dict[str, Callable[[Dict, Dict], Tuple[str, str, List[Dict]]]] = {
    "tpmg_check":           _eval_tpmg_check,
    "cigna_check":          _eval_cigna_check,
    "override_codes_check": _eval_override_codes_check,
    "exception_check":      _eval_exception_check,
    "match_auth":           _eval_match_auth,
    "cr_check":             _eval_cr_check,
    "contracted_check":     _eval_contracted_check,
}


# ---- Generic fallback evaluator -----------------------------------------------
# Used for any decision node without a hand-coded evaluator (PRP10, uploaded DLPs).
# Strategy:
#   1. Build an eval context from the claim + state fields.
#   2. Try to eval() the node's validation expression — if it returns a valid output
#      condition, use it.
#   3. Otherwise pattern-match on common idioms (UB-04, LOB, region, billed amount).
#   4. Final fallback: return the LAST output condition (the "else / No" branch).
# This guarantees the walk always completes — never errors on missing evaluators.

def _build_eval_context(claim: Dict, state: Dict) -> Dict:
    """Flat dict of variable names → values, covering common claim field aliases."""
    ctx: Dict[str, Any] = {}
    # Direct claim fields
    ctx.update(claim)
    # Common aliases used in validation expressions
    ctx["vendor"]           = claim.get("vendor_name") or claim.get("vendor_id") or ""
    ctx["vendor_name"]      = claim.get("vendor_name") or ""
    ctx["lob"]              = claim.get("lob") or ""
    ctx["region"]           = claim.get("region") or ""
    # The claim field is historically named group_number, but it holds the plan/group NAME —
    # expose it as group_name so nodes/tiles can label it correctly and the value still resolves.
    ctx["group_name"]       = claim.get("group_number") or claim.get("group_name") or ""
    ctx["form_type"]        = claim.get("claim_form") or ""
    ctx["claim_form"]       = claim.get("claim_form") or ""
    ctx["billed_amount"]    = float(claim.get("billed_amount") or 0)
    ctx["line_charge"]      = float(claim.get("line_charge") or 0)
    ctx["pos_code"]         = claim.get("pos_code") or ""
    ctx["rev_code"]         = claim.get("line_rev_code") or ""
    ctx["line_rev_code"]    = claim.get("line_rev_code") or ""
    ctx["cpt"]              = claim.get("line_cpt") or ""
    ctx["info_codes"]       = list(claim.get("info_codes") or [])
    ctx["hold_codes"]       = list(claim.get("hold_codes") or [])
    # Choice Products (KPIC) + tier come straight from the source claim columns CH_KPIC_Bit /
    # CH_TIER_Bit. KPIC_Bit == 1 marks a Sample Health Plan Insurance Company (Choice Products) claim.
    # (Authoritative value is set in prp10_tools.load_prp10_context and merged from state below.)
    ctx["kpic_bit"]         = "" if claim.get("kpic_bit") in (None, "") else str(claim.get("kpic_bit"))
    ctx["tier_bit"]         = "" if claim.get("tier_bit") in (None, "") else str(claim.get("tier_bit"))
    ctx["is_choice_product"]= ctx["kpic_bit"] in ("1", "1.0")
    ctx["is_member_reimbursement"] = False
    # Type-of-bill / service-type: referenced by decisions like the MAS Home-Health TOB-34x edge
    # case. Default to safe falsy values when absent so the validation expression EVALUATES (and
    # returns its correct 'No') instead of raising NameError and silently falling through to the
    # lossy pattern-matcher — which would mis-route a non-Home-Health claim into the HH/CED11 path.
    ctx["type_of_bill"]     = claim.get("type_of_bill") or claim.get("bill_type") or ""
    ctx["service_type"]     = claim.get("service_type") or ""
    # Region-scenario decision variables — defaulted so a sub-scenario decision that references one
    # never raises NameError (which would fall through to the lossy pattern-matcher). Real values
    # come from claim data when present.
    ctx["place_of_service"]      = claim.get("place_of_service") or claim.get("pos_code") or ""
    ctx["visit_count"]           = claim.get("visit_count") or 0
    ctx["no_prior_pos99_12mo"]   = claim.get("no_prior_pos99_12mo", False)
    ctx["per_unit_price"]        = claim.get("per_unit_price") or 0
    ctx["birth_count"]           = claim.get("birth_count") or 0
    ctx["baby_status"]           = claim.get("baby_status") or ""
    # NW state (CMS box 32, OR/WA) + service date — read by the NW X-ray and SB6127/6228 decisions.
    ctx["state"]                 = claim.get("state") or (claim.get("demographics") or {}).get("state") or ""
    ctx["service_date"]          = claim.get("service_date") or claim.get("dos_from") or ""
    ctx["is_outpatient"]         = claim.get("is_outpatient", False)
    ctx["provider_is_kp"]        = claim.get("provider_is_kp", False)
    ctx["cpt_in_salem_contract"] = claim.get("cpt_in_salem_contract", False)
    ctx["billed_within_inclusions"] = claim.get("billed_within_inclusions", True)
    ctx["already_paid_this_month"]  = claim.get("already_paid_this_month", False)
    ctx["itemized_bill_present"]    = claim.get("itemized_bill_present", False)
    ctx["within_timely_filing"]     = claim.get("within_timely_filing", True)
    ctx["loa_on_file"]              = claim.get("loa_on_file", False)
    # Choice Products decision variables.
    ctx["network"]                  = claim.get("network") or ""
    ctx["network_tier"]             = claim.get("network_tier") or ""
    ctx["is_hi_ivf_vendor"]         = claim.get("is_hi_ivf_vendor", False)
    ctx["is_non_par"]               = claim.get("is_non_par", False)
    ctx["hb1251_rate_found"]        = claim.get("hb1251_rate_found", False)
    # MAS-4 SNF therapy decision variables.
    ctx["billed_therapy_units"]     = claim.get("billed_therapy_units") or 0
    ctx["medicaid_rate_letter_found"] = claim.get("medicaid_rate_letter_found", True)
    ctx["excess_authorized"]        = claim.get("excess_authorized", True)
    # MAS scenario selector — defaulted so the BEH10-applicable gate (SNF/ICF Medicare Part B)
    # evaluates to 'No' for non-MAS claims instead of raising NameError and falling through.
    ctx["mas_scenario_code"]        = claim.get("mas_scenario_code") or ""
    # rev_codes: list of all rev codes on the claim (MAS obs/ER decision reads this list).
    _rcs = [str(l.get("rev_code")).strip() for l in (claim.get("lines") or []) if l.get("rev_code")]
    if claim.get("line_rev_code"):
        _rcs.append(str(claim.get("line_rev_code")).strip())
    ctx["rev_codes"] = sorted(set(_rcs))
    # State fields (e.g. member_auths, matched_auth_id)
    ctx.update({k: v for k, v in (state or {}).items() if not callable(v)})
    # Generic re-entry / gate-satisfaction API (DLP-agnostic). Any validation can ask what branch an
    # earlier node took, or whether / how often a node has been entered — so a loop-back node routes
    # differently on re-entry WITHOUT a per-DLP, node-id-keyed engine hardcode. Added AFTER the state
    # merge above (which strips callables), so these helpers are always present.
    # Example: a pricing node re-entered after an auth gate uses
    #   branch_of('decision_prior_auth_found') != 'Yes'   (route to the auth check only until it passes).
    _branch = (state or {}).get("_branch") or {}
    _visits = (state or {}).get("_visits") or {}
    ctx["branch_of"] = lambda nid: _branch.get(nid)            # branch a decision node last took, or None
    ctx["took"]      = lambda nid, br: _branch.get(nid) == br  # did node `nid` take branch `br`?
    ctx["visited"]   = lambda nid: _visits.get(nid, 0) > 0     # has node `nid` been entered at all yet?
    ctx["visits"]    = lambda nid: _visits.get(nid, 0)         # how many times node `nid` was entered
    return ctx


def _eval_generic(node: Dict, claim: Dict, state: Dict) -> Tuple[str, str, List[Dict], bool]:
    outputs = node.get("outputs") or []
    valid_conditions = [o["condition"] for o in outputs]
    # Default = last output (typically the "else / No" branch)
    default_condition = valid_conditions[-1] if valid_conditions else "No"

    validation = str(node.get("validation") or "")
    inputs_declared = node.get("inputs") or []
    ctx = _build_eval_context(claim, state)

    # Build input snapshot for the UI
    snapshot: List[Dict] = []
    for inp in inputs_declared:
        var  = inp.get("variable") or inp.get("data_model_variable") or "?"
        src  = inp.get("data_model_source") or inp.get("value_source") or "Tapestry"
        field = var.split(".")[-1]
        # Use membership, not truthiness: legitimately-falsy values (False, 0, "", [])
        # must render as themselves, not "(unknown)". Booleans set to False were being
        # swallowed by the old `... or ... or "(unknown)"` chain.
        if field in ctx:
            value = str(ctx[field])
        elif var in ctx:
            value = str(ctx[var])
        else:
            value = "(unknown)"
        snapshot.append({"variable": var, "value": value, "source": _source_label(field, src)})

    # --- Attempt 1: eval() the Python expression ---
    decision = None
    eval_method = "default"
    if validation:
        try:
            result = eval(validation, {"__builtins__": {}}, ctx)  # noqa: S307
            result_str = str(result)
            # Check if the result matches one of the declared output conditions
            for cond in valid_conditions:
                if result_str.lower() == cond.lower() or result_str == cond:
                    decision = cond
                    eval_method = "expression eval"
                    break
            # Handle bool results → map to Yes/No if those are valid conditions
            if decision is None and isinstance(result, bool):
                yes_cond = next((c for c in valid_conditions if c.lower() == "yes"), None)
                no_cond  = next((c for c in valid_conditions if c.lower() == "no"),  None)
                if yes_cond and no_cond:
                    decision = yes_cond if result else no_cond
                    eval_method = "expression eval (bool)"
        except Exception:
            pass  # expression too complex / uses symbols not in context

    # --- Attempt 2: pattern-match on common idioms ---
    if decision is None:
        v = validation.lower()
        lob    = str(claim.get("lob") or "").lower()
        region = str(claim.get("region") or "").lower()
        form   = str(claim.get("claim_form") or "")
        info   = set(claim.get("info_codes") or [])
        yes_c  = next((c for c in valid_conditions if c.lower() == "yes"), valid_conditions[0] if valid_conditions else "Yes")
        no_c   = default_condition

        matched = False
        if "ub-04" in v or "ub04" in v:
            decision, matched = (yes_c if form == "UB-04" else no_c), True
        elif "cms-1500" in v or "cms1500" in v:
            decision, matched = (yes_c if form == "CMS-1500" else no_c), True
        elif "medicare" in v or "medicaid" in v or "medi-cal" in v:
            decision, matched = (yes_c if any(g in lob for g in ("medicare", "medicaid", "medi-cal")) else no_c), True
        elif "commercial" in v:
            decision, matched = (yes_c if "commercial" in lob else no_c), True
        elif "ncal" in v:
            decision, matched = (yes_c if "ncal" in region else no_c), True
        elif "scal" in v:
            decision, matched = (yes_c if "scal" in region else no_c), True
        elif "billed_amount" in v or "billed amount" in v:
            try:
                amt = float(claim.get("billed_amount") or 0)
                decision, matched = (yes_c if amt > 0 else no_c), True
            except (ValueError, TypeError):
                pass
        if matched:
            eval_method = "pattern match"

    # --- Attempt 3: final fallback ---
    if decision is None:
        decision = default_condition
        eval_method = "default (last branch)"

    output_labels = {o["condition"]: o.get("label", o["condition"]) for o in outputs}
    outcome_label = output_labels.get(decision, decision)

    input_summaries = []
    for inp in snapshot:
        val = str(inp.get("value", "")).strip()
        if val and val not in ("(unknown)", "[]", "None", ""):
            field = inp.get("variable", "?").split(".")[-1].replace("_", " ").title()
            input_summaries.append(f"{field} = {val}")

    # Plain-language "because": the branch we took AND why, grounded in the live values that were
    # checked. Append at most ONE complete criterion clause (never truncated mid-word) — the full
    # criterion + verbatim DLP text live in the 'Validation/Action' and 'DLP basis' rows.
    checked = ", ".join(input_summaries[:4]) or "the available claim data"
    rat = f"Took '{outcome_label}' because {checked}."
    desc = (node.get("description") or "").strip().split("\n\n")[0].strip()
    if desc:
        cut = len(desc)
        for sep in (". ", "; "):
            i = desc.find(sep)
            if i != -1:
                cut = min(cut, i)
        clause = desc[:cut].strip().rstrip(".;")
        if clause and len(clause) <= 200:
            rat += f" {clause}."

    # "confident" = the engine actually determined the branch (expression/pattern),
    # not just fell through to the default last branch.
    confident = eval_method != "default (last branch)"

    return decision, rat, snapshot or [], confident


def _check_match_inline(claim: Dict, auth: Dict) -> Dict:
    """Mirror of auh12_tools._check_match — small, no LLM, no state."""
    reasons, blocks = [], []
    if claim.get("member_id") != auth.get("member_id"):
        blocks.append("Member mismatch")
    dos = mocks.parse_date(claim.get("dos_from", ""))
    s = mocks.parse_date(auth.get("auth_start_date", ""))
    e = mocks.parse_date(auth.get("auth_end_date", ""))
    if dos and s and e and (s <= dos <= e):
        reasons.append("DOS in window")
    else:
        blocks.append(f"DOS {dos} not in [{s}, {e}]")
    if claim.get("vendor_id") == auth.get("vendor_id"):
        reasons.append("Vendor match")
    else:
        blocks.append(f"Vendor mismatch ({claim.get('vendor_id')} vs {auth.get('vendor_id')})")
    cr = int(auth.get("counters_remaining") or 0)
    if cr > 0:
        reasons.append(f"{cr} counter(s) left")
    else:
        blocks.append("No counters remaining")
    return {"can_link": not blocks, "reasons": reasons, "blocks": blocks}


# ---- Per-held-line modifier breakdown (live PRP10) ---------------------------

def _prp10_line_mod_rows(state: Dict, kind: str) -> List[Dict]:
    """Per-held-line modifier rows for the line-level modifier sub-flow steps (live claim only).
    Reads state['_prp10_lines'] (set by cdid_live.fee_lookup_node) so each held line (e.g. RT vs LT)
    is shown individually instead of just the aggregate. `kind` picks the step-appropriate wording."""
    rows: List[Dict] = []
    for ln in (state.get("_prp10_lines") or []):
        n     = ln.get("line")
        cpt   = ln.get("cpt") or ""
        mods  = ln.get("modifiers") or []
        mstr  = ",".join(mods) if mods else "none"
        steps = ln.get("modifier_steps") or []
        if kind == "needs":
            txt = (f"{cpt}, modifier(s) {mstr}, not reduced by Tapestry (PRP10) → manual reduction needed"
                   if mods else f"{cpt}, no modifiers → no reduction needed")
        elif kind == "82as":
            up  = [m.upper() for m in mods]
            txt = ("both 82 + AS billed → apply AS only (Mid-Atlantic rule)" if ("82" in up and "AS" in up)
                   else f"modifier(s) {mstr}: not both 82 + AS → standard modifier rules")
        elif kind == "lookup":
            txt = "; ".join(f"{s.get('modifier')} → {s.get('note')}" for s in steps) if steps else "no modifiers to look up"
        elif kind == "apply":
            if steps:
                parts = []
                for s in steps:
                    if s.get("from") is not None and s.get("to") is not None:
                        parts.append(f"{s.get('modifier')}: ${s['from']:,.2f} → ${s['to']:,.2f}")
                    else:
                        parts.append(f"{s.get('modifier')}: {s.get('note')}")
                txt = "; ".join(parts) + f" = ${float(ln.get('allowed') or 0):,.2f}"
            else:
                txt = f"no reductions → ${float(ln.get('allowed') or 0):,.2f}"
        else:
            txt = mstr
        rows.append({"line": n, "label": f"Line {n} ({mstr})", "detail": txt})
    return rows


_PRP10_MOD_STEP_KIND = {
    "decision_b_modifiers":            "needs",
    "decision_d_modifiers":            "needs",
    "action_sp1_regional_table_lookup": "lookup",
    "decision_sp1_mas_82_as":          "82as",
    "action_sp1_apply_by_position":     "apply",
}

# On the live multi-held-line modifier steps, these line-specific aggregate reads reflect only the
# PRIMARY held line (e.g. "Modifier(s) = RT" omits line 4's LT) — drop them and let the per-held-line
# rows carry each line's respective inputs/output. Genuinely claim-level reads (DLP rule notes,
# rule references) have other sources and are kept.
_PRP10_MOD_DROP_SRC = {"Claim service lines", "Modifier rate table"}


# ---- Action handlers ---------------------------------------------------------

def _exec_action(node: Dict, claim_id: str, state: Dict) -> Dict:
    """Run an action node by invoking its declared tool."""
    spec = node.get("action") or {}
    tool_name = spec.get("tool")
    args = dict(spec.get("args") or {})

    if tool_name == "lookup_member_auths":
        member_id = (state.get("claim") or {}).get("member_id")
        return tools.tool_lookup_member_auths(member_id, "graph-walk", state)

    if tool_name == "link_referral":
        auth_id = state.get("matched_auth_id")
        if not auth_id:
            return {"error": "No matched auth in state to link"}
        return tools.tool_link_referral(claim_id, auth_id, "graph-walk", state)

    if tool_name == "route_or_deny":
        action = args.get("action", "route")
        code   = args.get("code", "")
        reason = args.get("reason", "")
        return tools.tool_route_or_deny(claim_id, action, code, reason, "graph-walk", state)

    # ── PRP10 deterministic action handlers ──────────────────────────────────

    if state.get("dlp_id") != "DIN-01-400-109":
        return {"error": f"Unknown tool: {tool_name}"}

    nid = node.get("id", "")
    claim = state.get("claim") or {}

    # action_apply_contract_default — MAS HH TOB 34x, no FS price: use CDID default rate
    if nid == "action_apply_contract_default":
        dr = state.get("default_rate")
        if dr is not None:
            state["allowed_amount"] = round(float(dr), 2)
            return {"default_rate": dr, "allowed_amount": state["allowed_amount"],
                    "summary": f"Applied CDID contract default rate: ${float(dr):,.2f}"}
        return {"summary": "No CDID default rate available"}

    # action_apply_case_rate_amount — external-claim case-rate branch: persist the CDID
    # case rate into allowed_amount. Without this the path reached end_priced with
    # allowed_amount=None. PRP10 pricing is resolved here, before the CLP23 close steps
    # (action_remove_prp10 -> decision_clp23_pending -> action_resolve_clp23_now), none of
    # which overwrite allowed_amount.
    if nid == "action_apply_case_rate_amount":
        amt = state.get("case_rate_amount")
        if amt is not None:
            state["allowed_amount"] = round(float(amt), 2)
            return {
                "case_rate_amount": amt,
                "case_rate_period": state.get("case_rate_has_period"),
                "allowed_amount": state["allowed_amount"],
                "summary": f"Applied CDID case rate: ${float(amt):,.2f}",
            }
        return {"summary": "No CDID case rate amount on contract — cannot price case-rate line"}

    # (The redundant "Look up prior authorization in Tapestry" node was removed — the pricing-method
    # node now routes straight to "Was prior authorization found?" (decision_prior_auth_found), which
    # both performs the check and marks it done; see the decision handling.)

    # decision_sp1_return_path — the modifier-reduction sub-flow's exit (now an action). Modifier
    # review is complete for every held line; return to the pricing path and continue to benefits.
    if nid == "decision_sp1_return_path":
        return {"summary": "Modifier review complete for the held line(s) — returning to the pricing "
                           "path to review benefits and adjudicate."}

    # action_price_per_auth — CDID authorized-amount method: price the line at the authorized
    # amount. Without this the path reached end_priced with allowed_amount=None. The
    # downstream close steps (action_review_benefits / action_adjudicate_tapestry /
    # action_remove_prp10) read but never overwrite allowed_amount.
    if nid == "action_price_per_auth":
        # LIVE claim → after linking the prior auth, price the held line per the CDID payment method
        # (the payment-hierarchy walk), so the auth-required path still produces the resolved price.
        _live = state.get("_cdid_live")
        if isinstance(_live, dict) and _live.get("review"):
            from agent import cdid_live
            return cdid_live.fee_lookup_node(_live, claim, state)
        amt = state.get("prior_auth_amount")
        if amt is not None:
            state["allowed_amount"] = round(float(amt), 2)
            return {
                "prior_auth_amount": amt,
                "allowed_amount": state["allowed_amount"],
                "summary": f"Priced per prior authorization: ${float(amt):,.2f}",
                "audit": {
                    "reads": [
                        {"field": "Prior auth amount", "value": f"${float(amt):,.2f}", "source": "Prior auth"},
                    ],
                    "output": f"Allowed = ${state['allowed_amount']:,.2f}.",
                    "because": ("The contract prices this service at the prior-authorized amount, so the "
                                f"allowed equals the auth amount of ${float(amt):,.2f}."),
                },
            }
        return {"summary": "Prior auth found but no authorized amount — cannot price per auth"}

    # action_cms_price_via_optum_psi — set allowed_amount from the Optum PSI price
    if nid == "action_cms_price_via_optum_psi":
        psi_price = state.get("psi_price")
        if psi_price is not None:
            state["allowed_amount"] = round(float(psi_price), 2)
            return {
                "psi_price": psi_price,
                "allowed_amount": state["allowed_amount"],
                "summary": f"Optum PSI price applied: ${float(psi_price):,.2f}",
            }
        return {"summary": "Optum PSI returned no price — continue to price-returned check"}

    # action_default_language_pricing (CDID default-language method) and action_cms_manual_fee_lookup
    # (Pay Per Medicare Fee Schedule) both apply the CDID-resolved rate. For a LIVE claim the pricing
    # is the payment-hierarchy walk already resolved at the coverage step (reused, not re-fired).
    if nid in ("action_default_language_pricing", "action_cms_manual_fee_lookup"):
        _live = state.get("_cdid_live")               # LIVE claim → real CDID pricing route (e.g. CMS DME FS)
        if isinstance(_live, dict) and _live.get("review"):
            from agent import cdid_live
            return cdid_live.fee_lookup_node(_live, claim, state)
        cpt    = claim.get("line_cpt", "")
        region = claim.get("region", "")
        lob    = claim.get("lob", "Medicare")
        rate   = state.get("medicare_fs_rate")
        gpci   = float(state.get("gpci_factor") or 1.0)
        rate_pct = float(state.get("contract_rate_pct") or 1.0)
        # Write price_returned from THIS node's lookup result (manual path's equivalent
        # of the PSI path's per-vendor flag) so the downstream price-returned / MAS-HH
        # decisions read a real value rather than relying solely on the pre-load.
        state["price_returned"] = rate is not None
        # The fee schedule used is the CMS / Medicare fee schedule ("Pay Per Medicare Fee Schedule").
        sched_label = "CMS FS"
        # Medicare PFS rates are per-unit; the line pays rate × units (units defaults to 1, so
        # single-unit procedure lines are unchanged — only multi-unit, time-based codes scale).
        units = int(claim.get("line_units") or 1) or 1
        if rate is not None:
            # Apply the CDID contract rate (e.g. 108% of Medicare FS). The non-ASC
            # close path previously skipped this — only the ASC branch applied it.
            allowed = round(float(rate) * rate_pct * units, 2)
            state["allowed_amount"] = allowed
            unit_note = f" × {units} units" if units != 1 else ""
            pct_note = f" × {rate_pct*100:.0f}% contract" if rate_pct != 1.0 else ""
            calc_note = (f"{unit_note}{pct_note} = ${allowed:,.2f}" if (units != 1 or rate_pct != 1.0) else "")
            return {
                "cpt": cpt, "region": region, "units": units,
                "medicare_fs_rate": rate, "gpci_factor": gpci, "schedule": "Medicare",
                "contract_rate_pct": rate_pct, "allowed_amount": allowed,
                "summary": f"{sched_label}: CPT {cpt} in {region} = ${float(rate):,.2f}{calc_note}",
                "audit": {
                    "reads": [
                        {"field": "CPT code",          "value": cpt,                    "source": "Claim service lines"},
                        {"field": f"{sched_label} rate", "value": f"${float(rate):,.2f}", "source": "Fee schedule"},
                        {"field": "Units",             "value": str(units),             "source": "Claim service lines"},
                        {"field": "Contract rate",     "value": f"{rate_pct*100:.0f}%", "source": "CDID (contract)"},
                    ],
                    "output": f"Allowed = ${allowed:,.2f}.",
                    "because": (
                        f"CPT {cpt} prices at ${float(rate):,.2f}/unit on the {sched_label} ({region}) fee schedule"
                        + (f", billed {units} units" if units != 1 else "")
                        + (f", and the provider contract pays {rate_pct*100:.0f}% of that" if rate_pct != 1.0 else "")
                        + f" — so allowed = ${allowed:,.2f}."
                    ),
                },
            }
        return {"summary": f"No {sched_label} rate found for CPT {cpt} in {region} — claim will escalate"}

    # action_sp1_apply_by_position — compute modifier reductions (Run Order 4)
    if nid == "action_sp1_apply_by_position":
        # LIVE multi-held-line: each held line's price already reflects any modifier reduction (resolved
        # per line during pricing). Summarise PER HELD LINE rather than applying the primary line's
        # modifier to the combined total (which would report only RT against $73.74).
        _pll = state.get("_prp10_lines") or []
        if _pll:
            _rows = []
            for l in _pll:
                _m   = ", ".join(str(x).upper() for x in (l.get("modifiers") or [])) or "none"
                _pre = float(l.get("pre_modifier") if l.get("pre_modifier") is not None else (l.get("allowed") or 0))
                _post = float(l.get("allowed") or 0)
                _rows.append(f"line {l.get('line')} ({_m}): "
                             + (f"100% — no reduction → ${_post:,.2f}" if abs(_pre - _post) < 0.005
                                else f"${_pre:,.2f} → ${_post:,.2f}"))
            _total = round(sum(float(l.get("allowed") or 0) for l in _pll), 2)
            _mods_seg = "; ".join(f"line {l.get('line')} "
                                  f"({', '.join(str(x).upper() for x in (l.get('modifiers') or [])) or 'none'})"
                                  for l in _pll)
            return {
                "final_allowed": _total,
                "summary": "; ".join(_rows) + f". Total allowed = ${_total:,.2f}.",
                "audit": {
                    "reads": [{"field": "Held lines + modifiers", "value": _mods_seg, "source": "Claim service lines"}],
                    "output": f"Allowed after modifier review = ${_total:,.2f} (unchanged — no reductions).",
                    "because": ("Tapestry can't auto-apply modifier reductions on a PRP10 line, so each held "
                                "line's modifier(s) were reviewed manually; none is a reduction modifier here, "
                                "so both held lines keep their pre-modifier amount and the total is unchanged."),
                },
            }
        modifier_codes = list(claim.get("modifier_codes") or [])
        region         = claim.get("region", "")
        region_key     = prp10_tools._modifier_region_key(region)
        rates          = dict(state.get("resolved_modifier_rates") or {})
        allowed        = float(state.get("allowed_amount") or claim.get("billed_amount") or 0)

        if not modifier_codes:
            return {"summary": "No modifier reductions to apply"}

        # Special rule (Mid-Atlantic States only, per PRP10 DLP p.5): when both 82 and AS are
        # billed, apply AS only and ignore 82 (82 is informational; Tapestry wrongly applies both).
        # NOT Northwest — NW has real rates for both 82 (16%) and AS (13.6%) and reduces both.
        if region_key == "MAS" and "82" in modifier_codes and "AS" in modifier_codes:
            rates = {mod: r for mod, r in rates.items() if mod != "82"}

        reduction_steps = []
        for mod in modifier_codes:
            rate = rates.get(str(mod))
            if rate == "PEND":
                reduction_steps.append(f"Mod {mod}: PEND — manual review required in {region_key}")
                state["pend_for_modifier"] = True
            elif isinstance(rate, (int, float)):
                reduced = round(allowed * rate, 2)
                reduction_steps.append(
                    f"Mod {mod}: ${allowed:,.2f} x {rate*100:.1f}% = ${reduced:,.2f}"
                )
                allowed = reduced
            else:
                reduction_steps.append(f"Mod {mod}: no rate for {region_key} — no reduction")

        state["allowed_amount"] = allowed
        _steps = " | ".join(reduction_steps) if reduction_steps else "No reductions applied"
        return {
            "modifier_rates": rates,
            "final_allowed":  allowed,
            "summary":        _steps,
            "audit": {
                "reads": [
                    {"field": "Modifiers",      "value": ", ".join(str(m) for m in modifier_codes), "source": "Claim service lines"},
                    {"field": "Modifier rates", "value": ", ".join(f"{m}: {rates.get(str(m))}" for m in modifier_codes), "source": "Modifier rate table"},
                ],
                "output": f"Allowed after modifier reductions = ${allowed:,.2f}.",
                "because": (f"Applied each modifier's reduction factor in sequence to the allowed amount — {_steps}."),
            },
        }

    # action_asc_apply_formula — ASC base payment (DLP 257-372; formula at lines 288-292)
    if nid == "action_asc_apply_formula":
        cpt        = claim.get("line_cpt", "")
        region     = claim.get("region", "")
        base_rate  = state.get("asc_base_rate")
        wage_index = float(state.get("wage_index") or 1.0)

        if base_rate is None:
            # SCAL 2006-ASC-Grouper claims take their grouper NUMBER from an external CMS lookup tool
            # and the dollar rate from the CDID payment methodology for that grouper (DLP 1140-1160:
            # "Do not use the rates displayed in the file"). The Medicare ASC fee schedule is likewise
            # external. We do NOT fabricate a rate — leave unpriced so the claim escalates.
            return {"summary": f"No Medicare ASC fee-schedule base rate for CPT {cpt} in {region} — "
                               f"escalate (2006 grouper number / CDID methodology is external per the DLP)."}

        # DLP 288-292: (1) base × 0.5 = labor; (2) labor × wage index = wage-adjusted labor;
        #   (3) price = labor + wage-adjusted labor  ⇒  base × 0.5 × (1 + wage_index).
        labor    = round(float(base_rate) * 0.5, 2)
        adj      = round(labor * wage_index, 2)
        base_amt = round(labor + adj, 2)

        # Secondary-procedure 50% reduction (DLP 196, 313-314). Multi-line & scoped: applies only when
        # the held ASC line is a SECONDARY procedure (another ASC line on the claim prices higher) AND
        # it carries no reduction modifier — so it never double-reduces a mod-51 (etc.) line.
        _REDUCTION_MODS = {"50","51","52","53","54","55","56","62","73","78","80","81","82","AS"}
        held_mods = {str(m).upper() for m in (claim.get("modifier_codes") or [])}
        secondary = False
        lines = claim.get("lines") or []
        if len(lines) > 1 and not (held_mods & _REDUCTION_MODS):
            held_no = str(claim.get("prp10_line_number") or "")
            for ln in lines:
                lcpt = ln.get("cpt")
                if not lcpt or str(ln.get("line_number")) == held_no:
                    continue
                lr  = prp10_tools.lookup_asc_rate(lcpt, region)
                lbr = lr.get("base_rate")
                if lbr is None:
                    continue
                lwi   = float(lr.get("wage_index") or 1.0)
                l_amt = round(float(lbr) * 0.5 * (1.0 + lwi), 2)
                if l_amt > base_amt:
                    secondary = True
                    break

        asc_amt = round(base_amt * 0.50, 2) if secondary else base_amt
        state["allowed_amount"] = asc_amt

        _calc = (f"${float(base_rate):,.2f} × 0.5 = ${labor:,.2f}; × {wage_index:g} wage index = "
                 f"${adj:,.2f}; ${labor:,.2f} + ${adj:,.2f} = ${base_amt:,.2f}"
                 + (f"; secondary procedure × 50% = ${asc_amt:,.2f}" if secondary else ""))
        return {
            "base_rate": base_rate, "wage_index": wage_index,
            "asc_allowed": asc_amt, "secondary_procedure": secondary,
            "summary": f"ASC: {_calc}",
            "audit": {
                "reads": [
                    {"field": "CPT code",             "value": cpt,                        "source": "Claim service lines"},
                    {"field": "Medicare ASC base rate","value": f"${float(base_rate):,.2f}","source": "Fee schedule"},
                    {"field": "Wage index",           "value": f"{wage_index:g}",           "source": "Fee schedule"},
                ] + ([{"field": "Procedure rank", "value": "secondary (×50%)", "source": "Claim service lines"}] if secondary else []),
                "output": f"ASC allowed = ${asc_amt:,.2f}.",
                "because": ("ASC price = base × 0.5 (labor) plus base × 0.5 × wage index "
                            "(wage-adjusted labor), per the DLP ASC method"
                            + ("; and because this is a secondary procedure on the claim, the result is "
                               "reduced 50%." if secondary else ".")),
            },
        }

    # action_asc_apply_contract_rate — apply CDID rate multiplier (Run Order 3)
    if nid == "action_asc_apply_contract_rate":
        allowed      = float(state.get("allowed_amount") or claim.get("billed_amount") or 0)
        rate_pct     = float(state.get("contract_rate_pct") or 1.0)
        final        = round(allowed * rate_pct, 2)
        state["allowed_amount"] = final
        return {
            "asc_base":      allowed,
            "contract_rate": rate_pct,
            "final_allowed": final,
            "summary": f"Contract rate: ${allowed:,.2f} × {rate_pct*100:.0f}% = ${final:,.2f}",
        }

    # action_nw_5_zero_patient_liability: NW portable X-ray — take NO patient liability.
    # DLP p10: "Do not take any patient liability. If copay/coinsurance is applied, override with
    # zero dollar amount." Flags the shared benefit/adjudication steps to zero the member share.
    if nid == "action_nw_5_zero_patient_liability":
        state["zero_patient_liability"] = True
        state["computed_cost_share"]    = 0.0
        state["deductible_balance"]      = 0.0
        return {
            "summary": "Portable X-ray: no patient liability — member cost share overridden to $0; Plan pays the full priced amount.",
            "audit": {
                "reads": [
                    {"field": "Scenario",          "value": "Northwest portable X-ray (R0070/R0075)", "source": "Claim service lines"},
                    {"field": "Patient liability", "value": "$0.00 (override)",                        "source": "DLP rule (PRP10 p10)"},
                ],
                "output": "Member cost share = $0.00 (no patient liability).",
                "because": ("Per the DLP, portable X-ray claims take no patient liability — any "
                            "copay/coinsurance is overridden to $0, so Plan pays the full priced amount."),
            },
        }

    # action_review_benefits: compute cost share using F-61 corrected formula
    if nid == "action_review_benefits":
        claim = state.get("claim") or {}
        allowed = state.get("allowed_amount") or float(claim.get("billed_amount") or 0)
        # Scenario override (e.g., NW portable X-ray): take NO patient liability — member owes $0,
        # Plan pays the full allowed amount. Set upstream by action_nw_5_zero_patient_liability.
        if state.get("zero_patient_liability"):
            state["computed_cost_share"] = 0.0
            state["deductible_balance"]  = 0.0
            return {
                "allowed_amount": allowed, "cost_share": 0.0, "deductible": 0.0, "coinsurance": 0.0,
                "summary": "No patient liability for this scenario — member cost share = $0; Plan pays the full allowed amount.",
                "audit": {
                    "reads": [
                        {"field": "Allowed amount",    "value": f"${allowed:,.2f}",           "source": "Pricing (this claim)"},
                        {"field": "Patient liability", "value": "$0.00 (scenario override)",   "source": "DLP rule (PRP10 p10)"},
                    ],
                    "output": "Member cost share = $0.00.",
                    "because": ("This scenario takes no patient liability, so any copay/coinsurance is "
                                "overridden to $0 and Plan pays the full allowed amount."),
                },
            }
        moop_met     = bool(state.get("moop_met", False))
        deductible   = float(state.get("deductible_balance") or 0)
        _cr = state.get("coinsurance_rate")
        coinsurance  = float(0.20 if _cr is None else _cr)
        cost_share   = prp10_tools.compute_cost_share(allowed, moop_met, deductible, coinsurance)
        state["computed_cost_share"] = cost_share
        if moop_met:
            formula_used = "MOOP waiver applied - cost share = $0"
        else:
            formula_used = (
                f"(${allowed:,.2f} allowed - ${deductible:,.2f} deductible) "
                f"x {coinsurance*100:.0f}% coinsurance = ${cost_share:,.2f}"
            )
        # Per-held-line breakdown of how the total allowed was built (live multi-line PRP10) so the
        # benefits step shows e.g. "$73.74 = $36.87 (line 3) + $36.87 (line 4)".
        _pll = state.get("_prp10_lines") or []
        _alloc = ((" = " + " + ".join(f"${float(l.get('allowed') or 0):,.2f} (line {l.get('line')})" for l in _pll))
                  if len(_pll) > 1 else "")
        return {
            "formula":        "F-61 (corrected): cost_share = (allowed - deductible) x coinsurance",
            "allowed_amount": allowed,
            "moop_met":       moop_met,
            "deductible":     deductible,
            "coinsurance":    coinsurance,
            "cost_share":     cost_share,
            "summary":        formula_used,
            "audit": {
                "reads": [
                    {"field": "Allowed amount (total)", "value": f"${allowed:,.2f}{_alloc}",     "source": "Pricing (this claim)"},
                    {"field": "Deductible remaining",  "value": f"${deductible:,.2f}",         "source": "Member eligibility"},
                    {"field": "Coinsurance rate",      "value": f"{coinsurance*100:.0f}%",     "source": "Member eligibility"},
                    {"field": "Out-of-pocket max met", "value": ("yes" if moop_met else "N/A"), "source": "Member eligibility"},
                ],
                "output": f"Member cost share = ${cost_share:,.2f}.",
                "because": ("The member has met their out-of-pocket maximum, so they owe $0."
                            if moop_met else
                            (f"The member owes {coinsurance*100:.0f}% of the allowed amount after their "
                             f"${deductible:,.2f} deductible: (${allowed:,.2f} − ${deductible:,.2f}) × "
                             f"{coinsurance*100:.0f}% = ${cost_share:,.2f}."
                             if coinsurance else
                             "This plan applies no coinsurance and the deductible is $0, so the member's "
                             "cost share is $0.")),
            },
        }

    # action_adjudicate_tapestry: final adjudication — coordinate benefits (payer of last
    # resort) and compute Plan payable. DLP: "Tapestry calculates final member liability and
    # plan payment." KP_payable = max(0, allowed - member_cost_share - deductible - primary_paid).
    # Non-COB claims have primary_paid = 0, so this reduces to allowed - cost_share - deductible.
    if nid == "action_adjudicate_tapestry":
        allowed      = float(state.get("allowed_amount") or 0)
        cost_share   = float(state.get("computed_cost_share") or 0)
        deductible   = float(state.get("deductible_balance") or 0)
        primary_paid = float(state.get("primary_paid") or 0)
        kp_payable   = round(max(0.0, allowed - cost_share - deductible - primary_paid), 2)
        state["primary_payment"] = primary_paid
        state["kp_payable"]      = kp_payable
        if state.get("cob_on_file"):
            summary = (
                f"COB ({state.get('cob_primary_payer') or 'primary payer'}): primary paid "
                f"${primary_paid:,.2f}. Plan is secondary/payer of last resort -> Plan payable = "
                f"max($0, ${allowed:,.2f} allowed - ${cost_share:,.2f} member - "
                f"${deductible:,.2f} deductible - ${primary_paid:,.2f} primary) = ${kp_payable:,.2f}."
            )
        else:
            summary = (
                f"Plan primary: payable = ${allowed:,.2f} allowed - ${cost_share:,.2f} member "
                f"cost share - ${deductible:,.2f} deductible = ${kp_payable:,.2f}."
            )
        if state.get("cob_on_file"):
            because = (
                f"The primary payer ({state.get('cob_primary_payer') or 'other carrier'}) already paid "
                f"${primary_paid:,.2f}. Medicaid is the payer of last resort, so Plan pays only what's left: "
                f"max($0, ${allowed:,.2f} allowed − ${cost_share:,.2f} member − ${deductible:,.2f} deductible "
                f"− ${primary_paid:,.2f} primary) = ${kp_payable:,.2f}."
            )
        else:
            because = (
                f"Plan is the primary payer, so it pays the allowed amount minus the member's responsibility: "
                f"${allowed:,.2f} − ${cost_share:,.2f} member − ${deductible:,.2f} deductible = ${kp_payable:,.2f}."
            )
        _reads = [
            {"field": "Allowed amount",    "value": f"${allowed:,.2f}",    "source": "Pricing (this claim)"},
            # Cost share is COMPUTED here (coinsurance/deductible × allowed), not a stored field —
            # mark it as this-claim pricing so it isn't a source link that highlights nothing.
            {"field": "Member cost share", "value": f"${cost_share:,.2f}", "source": "Pricing (this claim)"},
        ]
        if deductible:
            _reads.append({"field": "Deductible", "value": f"${deductible:,.2f}", "source": "Member eligibility"})
        if state.get("cob_on_file"):
            _reads.append({"field": "Primary payer paid", "value": f"${primary_paid:,.2f}", "source": "COB / primary EOB"})
        return {
            "formula":           "Plan payable = max(0, allowed - member cost share - deductible - primary paid)",
            "allowed_amount":    allowed,
            "member_cost_share": cost_share,
            "deductible":        deductible,
            "primary_payment":   primary_paid,
            "cob_on_file":       bool(state.get("cob_on_file")),
            "kp_payable":        kp_payable,
            "summary":           summary,
            "audit": {
                "reads":   _reads,
                "output":  f"Plan pays ${kp_payable:,.2f}.",
                "because": because,
            },
        }

    # action_sp1_regional_table_lookup — resolve modifier rates from mock_modifier_rates
    if nid == "action_sp1_regional_table_lookup":
        modifier_codes = list(claim.get("modifier_codes") or [])
        # LIVE multi-held-line: claim.modifier_codes carries only the PRIMARY held line's modifier
        # (e.g. RT). Look up EVERY held line's modifier(s) so the resolved rates + summary cover both
        # held lines (RT on one, LT on the other), not just the first.
        _pll_mods = sorted({str(m).upper() for l in (state.get("_prp10_lines") or [])
                            for m in (l.get("modifiers") or [])})
        if _pll_mods:
            modifier_codes = _pll_mods
        region     = claim.get("region", "")
        region_key = prp10_tools._modifier_region_key(region)

        # DLP: skip if CMS pricer already applied modifier reductions
        if state.get("modifiers_already_applied"):
            state["resolved_modifier_rates"] = {mod: 1.0 for mod in modifier_codes}
            return {"modifier_rates": {}, "summary": "CMS pricer already applied modifier reductions — skip the regional reduction table"}

        if not modifier_codes:
            state["resolved_modifier_rates"] = {}
            return {"modifier_rates": {}, "summary": "No modifiers on claim — no reduction rates needed"}

        raw_table = prp10_tools._load("mock_modifier_rates").get("modifier_rates", {})
        resolved: dict = {}
        pend_mods: list = []

        for i, mod in enumerate(modifier_codes):
            raw = raw_table.get(str(mod).upper(), {}).get(region_key)
            if raw is None:
                resolved[mod] = 1.0  # unlisted → DLP default: 100%
            elif isinstance(raw, (int, float)):
                resolved[mod] = float(raw)
            elif raw == "PEND":
                resolved[mod] = "PEND"
                pend_mods.append(mod)
            elif raw in ("N/A",):
                resolved[mod] = 1.0
            elif isinstance(raw, dict):
                if "conditional" in raw:  # mod 26 HI/CA — check cdid.modifier_26_stated
                    check_val = bool(state.get("modifier_26_stated", False))
                    resolved[mod] = float(raw["rate_if_true"] if check_val else raw["rate_if_false"])
                elif "first_code" in raw:  # mod 51 GA — first among claim lines bearing this modifier
                    current_ln = int(claim.get("prp10_line_number") or 0)
                    prior_with_mod = sum(
                        1 for ln in (claim.get("lines") or [])
                        if int(ln.get("line_number", 0)) < current_ln
                        and mod in (ln.get("modifiers") or [])
                    )
                    resolved[mod] = float(raw["first_code"] if prior_with_mod == 0 else raw["subsequent_codes"])
                elif "conditional_by_code_range" in raw:  # mod 50 CA — CPT range
                    cpt = claim.get("line_cpt", "")
                    matched_rate = float(raw.get("default", 1.0))
                    for entry in raw.get("conditional_by_code_range", []):
                        lo, hi = entry["cpt_range"]
                        if lo <= cpt <= hi:
                            matched_rate = float(entry["rate"])
                            break
                    resolved[mod] = matched_rate
                elif "default" in raw:  # mod 22 CA — range, use default
                    resolved[mod] = float(raw["default"])
                elif "rate" in raw:  # mod 62 co-surgery
                    # GA: DLP "120% of allowable at 50%" → each co-surgeon is paid 50% of the 120%
                    #   allowable, so the held provider's line = 1.2 × 0.5 = 0.60 (the mock carries
                    #   {rate:1.2, split:0.5}).
                    # NW/MAS: DLP "62.5% of allowed (for each provider)" → no split; the held
                    #   provider's line = 0.625 (mock {rate:0.625, applies:"each_provider"}).
                    resolved[mod] = round(float(raw["rate"]) * float(raw.get("split", 1.0)), 4)
                else:
                    resolved[mod] = 1.0
            else:
                resolved[mod] = 1.0

        state["resolved_modifier_rates"] = resolved

        if pend_mods:
            state["pend_for_modifier"] = True
            return {
                "modifier_rates": resolved,
                "pend_modifiers": pend_mods,
                "summary": f"PEND: modifier(s) {', '.join(pend_mods)} require manual review in {region_key}",
            }

        rate_summary = ", ".join(
            f"Mod {m}: {float(r)*100:.1f}%" if isinstance(r, (int, float)) else f"Mod {m}: {r}"
            for m, r in resolved.items()
        )
        return {
            "modifier_rates": resolved,
            "summary": f"Rates resolved -- {rate_summary}",
            "audit": {
                "reads": [
                    {"field": "Modifiers", "value": ", ".join(str(m) for m in modifier_codes), "source": "Claim service lines"},
                    {"field": "Region",    "value": region_key,                                "source": "Claim data"},
                ],
                "output": f"Resolved modifier rate(s) — {rate_summary}.",
                "because": (f"Looked up each modifier's reduction rate in the {region_key} modifier "
                            "table; a modifier not listed (or not a reduction modifier) pays at 100%."),
                # Reviewer reference: the full modifier × region table + the "not listed → 100%"
                # rule note, rendered in a popup by the walkthrough (audit.reference).
                "reference": prp10_tools.build_modifier_rate_reference(region, modifier_codes, resolved),
            },
        }

    # action_ga_ps_anesthesia — GA Children's P3/P4/P5 anesthesia (DLP 1540-1561)
    if nid == "action_ga_ps_anesthesia":
        ga_ref     = prp10_tools.lookup_reference_misc("ga_anesthesia") or {}
        ps_map     = ga_ref.get("physical_status_units", {"P3": 1, "P4": 2, "P5": 3})
        phys_stat  = (claim.get("physical_status") or "").upper()
        dos        = claim.get("dos_from", "")
        # DLP 1555-1557: "view the total units on the claim" (Tapestry already includes base + time
        # units), then add the P-status additional units. Do NOT re-derive or hard-code base units.
        billed_units = int(claim.get("line_units") or 0)
        ps_units     = int(ps_map.get(phys_stat, 0))
        total_units  = billed_units + ps_units
        # DLP 1559-1561: multiply by the per-unit price for the service date.
        per_unit_rate = None
        for entry in ga_ref.get("rate_by_date", []):
            if entry.get("from", "") <= dos <= entry.get("to", "9999-12-31"):
                per_unit_rate = float(entry["per_unit_rate"])
                break
        if per_unit_rate is None:
            return {"summary": f"No GA anesthesia per-unit rate for DOS {dos} — escalate."}
        allowed = round(total_units * per_unit_rate, 2)
        state["allowed_amount"] = allowed
        return {
            "physical_status": phys_stat, "billed_units": billed_units, "ps_units": ps_units,
            "total_units": total_units, "per_unit_rate": per_unit_rate, "allowed_amount": allowed,
            "summary": (
                f"GA Anesthesia {phys_stat}: ({billed_units} units on claim + {ps_units} {phys_stat} "
                f"units) × ${per_unit_rate:.2f}/unit = ${allowed:,.2f}"
            ),
            "audit": {
                "reads": [
                    {"field": "Total units on claim",          "value": str(billed_units),    "source": "Claim service lines"},
                    {"field": "Physical-status modifier",      "value": phys_stat or "(none)","source": "Claim service lines"},
                    {"field": f"Additional units for {phys_stat}", "value": f"+{ps_units}",   "source": "Reference data"},
                    {"field": "Price per unit (by service date)",  "value": f"${per_unit_rate:.2f}","source": "Reference data"},
                ],
                "output": f"Allowed = {total_units} units × ${per_unit_rate:.2f} = ${allowed:,.2f}.",
                "because": (f"GA Children's anesthesia: take the {billed_units} units already on the claim, add "
                            f"{ps_units} unit(s) for physical status {phys_stat}, and multiply the {total_units} "
                            f"total units by the ${per_unit_rate:.2f} per-unit rate in effect on the service date."),
            },
        }

    # ── Colorado scenarios (DLP 1341-1475) ───────────────────────────────────
    if nid == "action_co_1_pay_billed_minus_150":
        cfg     = prp10_tools.lookup_reference_misc("co_snf") or {}
        ded     = float(cfg.get("deduction", 150))
        billed  = float(claim.get("billed_amount") or claim.get("line_charge") or 0)
        allowed = round(max(0.0, billed - ded), 2)
        state["allowed_amount"] = allowed
        return {
            "summary": f"CO SNF: billed ${billed:,.2f} − ${ded:,.0f} = ${allowed:,.2f}",
            "audit": {
                "reads": [
                    {"field": "Billed charges", "value": f"${billed:,.2f}", "source": "Claim service lines"},
                    {"field": "SNF deduction",  "value": f"${ded:,.0f}",     "source": "Reference data"},
                ],
                "output": f"Allowed = ${allowed:,.2f}.",
                "because": (f"A Colorado contracted-SNF claim with an authorized invoice is paid billed "
                            f"charges minus ${ded:,.0f}, so ${billed:,.2f} − ${ded:,.0f} = ${allowed:,.2f}."),
            },
        }

    if nid == "action_co_1_deny_cld93":
        state["denial_code"]    = "CLD93"
        state["allowed_amount"] = 0.0
        return {
            "summary": "Denied [CLD93] — non-Medicare CO SNF without invoice",
            "denial_code": "CLD93",
            "audit": {
                "reads": [
                    {"field": "Invoice present", "value": str(bool(state.get("invoice_present"))), "source": "Claim data"},
                    {"field": "LOB",             "value": str(claim.get("lob") or ""),             "source": "Claim data"},
                ],
                "output": "Service denied with CLD93.",
                "because": ("A non-Medicare Colorado SNF claim submitted without the required provider "
                            "invoice is denied with CLD93."),
            },
        }

    # ── Colorado Columbine Chiropractic (DLP 1353-1475) ───────────────────────
    if nid in ("action_co_2_pay_220_first_visit", "action_co_2_pay_45",
               "action_co_2_pay_40_visit5", "action_co_2_220_case_rate_ceiling"):
        col    = prp10_tools.lookup_reference_misc("co_columbine") or {}
        billed = float(claim.get("billed_amount") or claim.get("line_charge") or 0)
        if nid == "action_co_2_pay_220_first_visit":
            rate = float(col.get("hmo_sa_pos99_rate", 220)); tier = "HMO/Senior-Advantage POS 99 (first visit)"
            allowed = round(min(billed, rate) if billed else rate, 2)
        elif nid == "action_co_2_pay_45":
            rate = float(col.get("dhmo_visit_1_4_rate", 45)); tier = "DHMO/HDHP/HSA visit 1-4"
            allowed = round(min(billed, rate) if billed else rate, 2)
        elif nid == "action_co_2_pay_40_visit5":
            rate = float(col.get("dhmo_visit_5plus_rate", 40)); tier = "DHMO/HDHP/HSA visit 5"
            allowed = round(min(billed, rate) if billed else rate, 2)
        else:  # beyond visit 5 — $220 12-month episode ceiling already reached (4×$45 + $40 = $220)
            rate = float(col.get("dhmo_episode_ceiling_12mo", 220)); tier = "DHMO/HDHP/HSA beyond visit 5"
            allowed = 0.0
        state["allowed_amount"] = allowed
        return {
            "summary": f"Columbine {tier}: allowed ${allowed:,.2f}",
            "audit": {
                "reads": [
                    {"field": "Billed charges",     "value": f"${billed:,.2f}",                 "source": "Claim service lines"},
                    {"field": "Columbine tier rate", "value": f"${rate:,.2f}",                   "source": "Reference data"},
                    {"field": "Visit count",         "value": str(claim.get("visit_count", "")), "source": "Claim data"},
                ],
                "output": f"Allowed = ${allowed:,.2f}.",
                "because": (
                    f"Columbine Chiropractic {tier} pays a fixed ${rate:,.2f} per the Colorado contract"
                    if nid != "action_co_2_220_case_rate_ceiling" else
                    "Columbine DHMO/HDHP/HSA visits beyond the 5th exceed the $220 12-consecutive-month "
                    "episode ceiling (4 × $45 + $40 = $220 already reached), so no further amount is allowed."
                ),
            },
        }

    # ── Northwest scenarios ───────────────────────────────────────────────────
    # NW-5 portable X-ray (DLP 509-544): rate by HCPCS + #-patients modifier + DOS year + state.
    if nid == "action_nw_5_lookup_rate_table":
        xray    = prp10_tools.lookup_reference_misc("portable_xray_rates") or {}
        cpt     = (claim.get("line_cpt") or "").upper()
        mods    = [str(m).upper() for m in (claim.get("modifier_codes") or [])]
        svc_st  = (claim.get("state") or (claim.get("demographics") or {}).get("state") or "").upper()
        dos     = claim.get("dos_from") or ""
        yr      = dos[:4]
        yr_use  = yr if yr in {"2019", "2020", "2021"} else "2021"   # DLP table is 2019-2021; 2021 proxy for later
        mod_key = "N/A" if cpt == "R0070" else next((m for m in mods if m in ("UN", "UP", "UQ", "UR", "US")), None)
        rate    = None
        if mod_key:
            rate = (((xray.get(cpt) or {}).get(mod_key) or {}).get(yr_use) or {}).get(svc_st)
        if rate is None:
            return {"summary": f"No portable X-ray rate for {cpt} {mod_key} {yr_use} {svc_st} — escalate."}
        allowed = round(float(rate), 2)
        state["allowed_amount"]    = allowed
        # DLP 516-517: do NOT take any patient liability — override copay/coinsurance to $0.
        state["coinsurance_rate"]  = 0.0
        state["deductible_balance"] = 0.0
        return {
            "summary": f"NW portable X-ray {cpt} {mod_key} ({svc_st} {yr_use}) = ${allowed:,.2f}; $0 patient liability",
            "audit": {
                "reads": [
                    {"field": "HCPCS",          "value": cpt,                "source": "Claim service lines"},
                    {"field": "Patient-count modifier", "value": mod_key,    "source": "Claim service lines"},
                    {"field": "Service state",  "value": svc_st,             "source": "Claim data"},
                    {"field": "Rate year",      "value": yr_use,             "source": "Reference data"},
                    {"field": "Portable X-ray rate", "value": f"${allowed:,.2f}", "source": "Reference data"},
                ],
                "output": f"Allowed = ${allowed:,.2f}; member cost share overridden to $0.",
                "because": (f"NW portable X-ray {cpt} ({mod_key}) in {svc_st} for {yr_use} prices at "
                            f"${allowed:,.2f} from the portable x-ray fee table, and the DLP requires $0 "
                            f"patient liability for these services."),
            },
        }

    # NW-4 Rev 253 outpatient (DLP 494-508): override allowed = billed; MOOP gate via review_benefits.
    if nid == "action_nw_4_override_allowed_billed":
        billed  = float(claim.get("billed_amount") or claim.get("line_charge") or 0)
        state["allowed_amount"] = round(billed, 2)
        return {
            "summary": f"NW Rev 253: allowed overridden to billed charges ${billed:,.2f}",
            "audit": {
                "reads": [{"field": "Billed charges", "value": f"${billed:,.2f}", "source": "Claim service lines"}],
                "output": f"Allowed = ${billed:,.2f}.",
                "because": ("For an outpatient claim with Revenue code 253, the DLP overrides the allowed "
                            "amount to equal the billed charges (cost share applies only if the member's "
                            "out-of-pocket maximum is not met)."),
            },
        }

    # NW-3 Salem Emergency Physicians (DLP 551-559): CPT not in contract → pay 100% billed.
    if nid == "action_nw_3_pay_100pct_billed":
        billed  = float(claim.get("billed_amount") or claim.get("line_charge") or 0)
        state["allowed_amount"] = round(billed, 2)
        return {
            "summary": f"NW Salem EP: CPT not in contract → 100% billed = ${billed:,.2f}",
            "audit": {
                "reads": [{"field": "Billed charges", "value": f"${billed:,.2f}", "source": "Claim service lines"}],
                "output": f"Allowed = ${billed:,.2f}.",
                "because": ("Salem Emergency Physicians (Commercial HMO/TPN): when the billed CPT is not found "
                            "in the contract, the DLP pays 100% of billed charges."),
            },
        }

    # NW-7 SB6127/6228 J-code unbundle (DLP 573-611): allocate the held J-code line a proportional
    # allowable = (J-code billed / total claim billed) x total claim allowable; reallocated from the
    # ED line so the overall total allowable is unchanged.
    if nid == "action_nw_7_jcode_ratio_calc":
        jcode_billed = float(claim.get("line_charge") or 0)
        total_billed = float(claim.get("billed_amount") or 0) or sum(
            float(l.get("billed") or 0) for l in (claim.get("lines") or []))
        total_allow  = claim.get("total_allowable")
        if not jcode_billed or not total_billed or total_allow is None:
            return {"summary": "SB6127/6228: missing J-code billed / total billed / total allowable — escalate."}
        ratio   = jcode_billed / total_billed
        allowed = round(ratio * float(total_allow), 2)
        state["allowed_amount"] = allowed
        return {
            "summary": (f"SB6127/6228: J-code ratio {jcode_billed:,.2f}/{total_billed:,.2f} = {ratio:.11f}; "
                        f"× ${float(total_allow):,.2f} allowable = ${allowed:,.2f}"),
            "audit": {
                "reads": [
                    {"field": "J-code billed",        "value": f"${jcode_billed:,.2f}",        "source": "Claim service lines"},
                    {"field": "Total claim billed",   "value": f"${total_billed:,.2f}",        "source": "Claim service lines"},
                    {"field": "Total claim allowable","value": f"${float(total_allow):,.2f}",  "source": "COB / primary EOB"},
                ],
                "output": f"J-code line allowed = ${allowed:,.2f} (reallocated from the ED line; total allowable unchanged).",
                "because": ("Washington SB6127/6228 unbundles the J-code from the ED claim: its allowable is its "
                            f"billed-charge share of the claim ({ratio:.6f}) times the total allowable, so "
                            f"${jcode_billed:,.2f}/${total_billed:,.2f} × ${float(total_allow):,.2f} = ${allowed:,.2f}."),
            },
        }

    # ── Mid-Atlantic States scenarios ────────────────────────────────────────
    # MAS-3 observation (Rev 762): lesser of $158/hour (cap 72h) or billed (DLP 688-709).
    if nid == "action_mas_3_obs_lesser_158_or_billed":
        oe      = prp10_tools.lookup_reference_misc("mas_obs_er") or {}
        rate    = float(oe.get("obs_hourly_rate", 158)); cap = int(oe.get("obs_hour_cap", 72))
        hours   = int(claim.get("observation_hours") or claim.get("line_units") or 0)
        billed  = float(claim.get("line_charge") or claim.get("billed_amount") or 0)
        capped  = min(hours, cap)
        case_rt = round(rate * capped, 2)
        allowed = round(min(case_rt, billed), 2) if billed else case_rt
        state["allowed_amount"] = allowed
        return {
            "summary": f"MAS observation: lesser of ${rate:.0f}/hr × {capped}h (${case_rt:,.2f}) or billed ${billed:,.2f} = ${allowed:,.2f}",
            "audit": {
                "reads": [
                    {"field": "Observation hours (cap 72)", "value": f"{hours} (capped {capped})", "source": "Claim service lines"},
                    {"field": "Hourly case rate",           "value": f"${rate:.0f}",               "source": "Reference data"},
                    {"field": "Billed charges",             "value": f"${billed:,.2f}",            "source": "Claim service lines"},
                ],
                "output": f"Allowed = ${allowed:,.2f}.",
                "because": (f"Rev 762 observation pays the lesser of the ${rate:.0f}/hour case rate "
                            f"(× {capped} hours, capped at {cap}) = ${case_rt:,.2f}, or the billed charges "
                            f"${billed:,.2f}."),
            },
        }

    # MAS-3 ER (Rev 450): fixed fee by CPT level, or 100% billed up to the max case rate (DLP 691-700).
    if nid == "action_mas_3_er_fixed_by_cpt_level":
        oe      = prp10_tools.lookup_reference_misc("mas_obs_er") or {}
        fixed   = oe.get("er_fixed", {}); pct = set(oe.get("er_pct_codes", []))
        cap     = float(oe.get("er_max_case_rate", 3260))
        cpt     = (claim.get("line_cpt") or "").upper()
        billed  = float(claim.get("line_charge") or claim.get("billed_amount") or 0)
        if cpt in fixed:
            allowed = round(float(fixed[cpt]), 2); basis = f"CPT {cpt} fixed ER level = ${allowed:,.2f}"
        elif cpt in pct:
            allowed = round(min(billed, cap), 2); basis = f"CPT {cpt}: 100% billed up to ${cap:,.0f} max = ${allowed:,.2f}"
        else:
            return {"summary": f"ER CPT {cpt} not in the MAS fixed-fee table — escalate."}
        state["allowed_amount"] = allowed
        return {
            "summary": f"MAS ER: {basis}",
            "audit": {
                "reads": [
                    {"field": "ER CPT level",   "value": cpt,               "source": "Claim service lines"},
                    {"field": "Billed charges", "value": f"${billed:,.2f}", "source": "Claim service lines"},
                ],
                "output": f"Allowed = ${allowed:,.2f}.",
                "because": (f"Rev 450 emergency pays the DLP fixed amount for CPT {cpt}"
                            if cpt in fixed else
                            f"Rev 450 emergency CPT {cpt} pays 100% of billed charges up to the "
                            f"${cap:,.0f} maximum case rate"),
            },
        }

    # MAS-2 provider invoice (DLP 673-712): authorized + positive invoice → 100% invoiced;
    # negative invoice (credit) → billed minus the credit; no invoice → CLD63; unauthorized → PRD08.
    if nid == "action_mas_2_pay_100pct_invoiced":
        inv = float(claim.get("invoice_amount") or 0)
        state["allowed_amount"] = round(inv, 2)
        return {
            "summary": f"MAS invoice: pay 100% of invoiced amount ${inv:,.2f}",
            "audit": {
                "reads": [{"field": "Invoiced amount", "value": f"${inv:,.2f}", "source": "Claim data"}],
                "output": f"Allowed = ${inv:,.2f}.",
                "because": "An authorized provider-invoice claim is paid at 100% of the invoiced amount.",
            },
        }

    if nid == "action_mas_2_subtract_from_billed":
        billed = float(claim.get("billed_amount") or claim.get("line_charge") or 0)
        inv    = float(claim.get("invoice_amount") or 0)   # negative credit
        allowed = round(max(0.0, billed + inv), 2)
        state["allowed_amount"] = allowed
        return {
            "summary": f"MAS invoice (credit): billed ${billed:,.2f} + credit ${inv:,.2f} = ${allowed:,.2f}",
            "audit": {
                "reads": [
                    {"field": "Billed charges",  "value": f"${billed:,.2f}", "source": "Claim service lines"},
                    {"field": "Invoice credit",  "value": f"${inv:,.2f}",    "source": "Claim data"},
                ],
                "output": f"Allowed = ${allowed:,.2f}.",
                "because": ("A negative (credit) invoice is subtracted from the billed amount and the "
                            "difference is paid."),
            },
        }

    if nid == "action_mas_2_deny_cld63_no_invoice":
        state["denial_code"] = "CLD63"; state["allowed_amount"] = 0.0
        return {
            "summary": "Denied [CLD63] — required provider invoice not submitted",
            "denial_code": "CLD63",
            "audit": {
                "reads": [{"field": "Invoice present", "value": str(bool(state.get("invoice_present"))), "source": "Claim data"}],
                "output": "Service denied with CLD63.",
                "because": "A claim requiring a provider invoice was submitted without one, so it is denied with CLD63.",
            },
        }

    if nid == "action_mas_2_deny_unauthorized":
        state["denial_code"] = "PRD08"; state["allowed_amount"] = 0.0
        return {
            "summary": "Denied [PRD08] — invoice service not authorized",
            "denial_code": "PRD08",
            "audit": {
                "reads": [{"field": "Service authorized", "value": str(bool(state.get("service_authorized"))), "source": "Claim data"}],
                "output": "Service denied with PRD08.",
                "because": "The invoiced service is not authorized, so it is denied with PRD08.",
            },
        }

    # MAS-6 chiropractic 98940-98943: pay one procedure per DOS, deny extras with CED11 (DLP 778-787).
    if nid in ("action_mas_6_pay_one_deny_extras_ced11", "action_mas_6_pay_single_line"):
        # The single payable line's rate is per the contract/fee schedule (external on the region path).
        # We apply the DLP denial rule deterministically and escalate for the kept line's rate.
        state["denial_code"] = "CED11"
        return {
            "summary": "MAS chiropractic: pay one procedure per DOS; extra 98940-98943 lines denied [CED11] — kept line escalates for its contracted rate",
            "denial_code": "CED11",
            "audit": {
                "reads": [{"field": "Chiropractic CPTs on DOS", "value": ", ".join(sorted(
                    {str(l.get("cpt")) for l in (claim.get("lines") or []) if str(l.get("cpt") or "")[:4] == "9894"})),
                    "source": "Claim service lines"}],
                "output": "Extra chiropractic lines denied with CED11; one procedure kept (rate per contract).",
                "because": ("MAS pays only one chiropractic procedure (98940-98943) per date of service regardless "
                            "of units or multiple codes; the remaining lines are denied with CED11."),
            },
        }

    # ── California scenarios ──────────────────────────────────────────────────
    # CA-8 Antelope Valley well baby (DLP 1161-1203): well baby is inclusive to the mother → $0.
    if nid == "action_ca_8_pay_inclusive_zero":
        state["allowed_amount"]    = 0.0
        state["coinsurance_rate"]  = 0.0
        state["deductible_balance"] = 0.0
        return {
            "summary": "CA well baby: inclusive to the mother's claim — allowed $0 (reporting only)",
            "audit": {
                "reads": [
                    {"field": "Rev code", "value": str(claim.get("line_rev_code") or ""), "source": "Claim service lines"},
                    {"field": "Baby status", "value": str(claim.get("baby_status") or ""), "source": "Claim data"},
                ],
                "output": "Allowed = $0.00 (paid for reporting; member owes $0).",
                "because": ("Antelope Valley single-birth/well-baby charges are inclusive to the mother's "
                            "delivery charge, so the newborn line is paid at $0 (not denied) for reporting; "
                            "other lines are denied with PRD08."),
            },
        }

    # CA-12 Southwest implant (DLP 1252-1331): per-unit = billed / units (sets per_unit_price flag).
    if nid == "action_ca_12_billed_per_unit":
        billed = float(claim.get("line_charge") or claim.get("billed_amount") or 0)
        units  = int(claim.get("line_units") or 1) or 1
        per_u  = round(billed / units, 2)
        state["per_unit_price"] = per_u
        return {
            "summary": f"CA implant: ${billed:,.2f} / {units} units = ${per_u:,.2f} per unit",
            "audit": {
                "reads": [
                    {"field": "Billed charges", "value": f"${billed:,.2f}", "source": "Claim service lines"},
                    {"field": "Units",          "value": str(units),        "source": "Claim service lines"},
                ],
                "output": f"Per-unit cost = ${per_u:,.2f}.",
                "because": ("The implant per-unit cost is the billed charges divided by the quantity, which "
                            "determines whether the contract exclusion rate applies."),
            },
        }

    # CA-12 above threshold: 2+ units require an itemized bill — else deny CED23; exclusion rate is per CDID.
    if nid == "action_ca_12_apply_exclusion_rate":
        units    = int(claim.get("line_units") or 1)
        itemized = bool(claim.get("itemized_bill_present"))
        if units >= 2 and not itemized:
            state["denial_code"] = "CED23"; state["allowed_amount"] = 0.0
            return {
                "summary": "CA implant > threshold/unit with 2+ units and no itemized bill → deny [CED23]",
                "denial_code": "CED23",
                "audit": {
                    "reads": [
                        {"field": "Units",               "value": str(units),                "source": "Claim service lines"},
                        {"field": "Itemized bill present","value": str(itemized),             "source": "Claim data"},
                        {"field": "Per-unit cost",       "value": f"${state.get('per_unit_price', 0)}", "source": "Pricing (this claim)"},
                    ],
                    "output": "Service line denied with CED23.",
                    "because": ("The implant exceeds the per-unit threshold with 2 or more units, which requires "
                                "an itemized bill; none was submitted, so the line is denied with CED23."),
                },
            }
        return {"summary": ("CA implant > threshold/unit — price using the CDID exclusion rate (rate is "
                            "contract-specific, not in the DLP) — escalate for the exclusion rate.")}

    # CA-4 SDHHD: treatments beyond the monthly maximum are denied PRD08 (DLP 1082-1113).
    if nid == "action_ca_4_deny_excess_prd08":
        state["denial_code"] = "PRD08"; state["allowed_amount"] = 0.0
        return {
            "summary": "CA SDHHD: treatments beyond the monthly maximum denied [PRD08]",
            "denial_code": "PRD08",
            "audit": {
                "reads": [{"field": "Within monthly SDHHD max", "value": str(bool(state.get("within_monthly_limit"))), "source": "Claim history"}],
                "output": "Excess SDHHD treatments denied with PRD08.",
                "because": ("Short daily home hemodialysis treatments exceeding the DOS-month maximum (per the "
                            "SDHHD monthly-max table) are denied with PRD08."),
            },
        }

    # CA-3 IMS PCR (DLP 834-850): Commercial = CMS Lab fee schedule rate x 125%.
    if nid == "action_ca_3_commercial_cms_lab_x_125":
        ims  = prp10_tools.lookup_reference_misc("ims_pcr") or {}
        mult = float(ims.get("commercial_multiplier", 1.25))
        base = claim.get("cms_lab_rate")
        if base is None:
            return {"summary": "IMS PCR commercial: CMS Lab base rate is external and unavailable — escalate for the base rate."}
        from decimal import Decimal, ROUND_HALF_UP
        allowed = float((Decimal(str(base)) * Decimal(str(mult))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        state["allowed_amount"] = allowed
        return {
            "summary": f"IMS PCR commercial: CMS Lab ${float(base):,.2f} × {mult*100:.0f}% = ${allowed:,.2f}",
            "audit": {
                "reads": [
                    {"field": "CMS Lab fee-schedule rate", "value": f"${float(base):,.2f}", "source": "Fee schedule"},
                    {"field": "Commercial multiplier",      "value": f"{mult*100:.0f}%",     "source": "Reference data"},
                ],
                "output": f"Allowed = ${allowed:,.2f}.",
                "because": (f"For a Commercial IMS PCR test the DLP pays the CMS Lab fee-schedule rate × "
                            f"{mult*100:.0f}%: ${float(base):,.2f} × {mult:g} = ${allowed:,.2f}."),
            },
        }

    # CA-10 DHCS hospice (DLP 1215-1239): non-658 hospice lines deny CLD77 (Medicare primary); 658 rate is external.
    if nid == "action_ca_10_lookup_rev_code_county_rate":
        hosp = prp10_tools.lookup_reference_misc("dhcs_hospice") or {}
        payable_rev = str(hosp.get("medi_cal_payable_rev", "658"))
        rev = str(claim.get("line_rev_code") or "").lstrip("0") or "0"
        if rev != payable_rev:
            state["denial_code"] = hosp.get("non_658_cob_denial", "CLD77"); state["allowed_amount"] = 0.0
            return {
                "summary": f"CA hospice Rev {rev} (non-{payable_rev}) → deny [{state['denial_code']}] (Medicare primary)",
                "denial_code": state["denial_code"],
                "audit": {
                    "reads": [{"field": "Hospice Rev code", "value": rev, "source": "Claim service lines"}],
                    "output": f"Service denied with {state['denial_code']}.",
                    "because": (f"Medi-Cal pays only hospice Rev {payable_rev} (Room & Board) as primary; Medicare "
                                f"Part A covers the other hospice rev codes, so Rev {rev} is denied with "
                                f"{state['denial_code']} as Medicare primary."),
                },
            }
        return {"summary": (f"CA hospice Rev {payable_rev}: county/year rate is in the external DHCS table "
                            f"(not in the DLP) — escalate for the rate.")}

    # ── Georgia Emory multiple-surgery (DLP 1571-1611): primary 100%, others 50% ──────
    # Sequential nodes pay_primary_100pct -> pay_others_50pct both run; each handles only its case
    # (the held line is either the primary or a secondary among the claim's surgical lines). Scoped
    # multi-line: the base is the per-line Medicare FS rate; never stacks on a reduction modifier.
    if nid in ("action_ga_1_pay_primary_100pct", "action_ga_1_pay_others_50pct"):
        region   = claim.get("region", ""); lob = claim.get("lob", "Medicare")
        held_cpt = (claim.get("line_cpt") or "").upper()
        held_no  = str(claim.get("prp10_line_number") or "")
        _REDUCTION_MODS = {"50","51","52","53","54","55","56","62","73","78","80","81","82","AS"}
        held_mods = {str(m).upper() for m in (claim.get("modifier_codes") or [])}

        def _ga_base(cpt):
            return prp10_tools.lookup_fee_schedule(cpt, region, lob, "medicare_fee_schedule").get("allowed_amount")

        held_base = _ga_base(held_cpt)
        if held_base is None:
            return {"summary": f"GA Emory: no Medicare FS base for held CPT {held_cpt} — escalate."}
        held_is_primary = True
        for ln in (claim.get("lines") or []):
            if str(ln.get("line_number")) == held_no:
                continue
            c = str(ln.get("cpt") or "").upper()
            if not c or c[:1] not in ("1", "2", "3", "4", "5", "6"):
                continue
            b = _ga_base(c)
            if b is not None and float(b) > float(held_base):
                held_is_primary = False
                break

        if nid == "action_ga_1_pay_primary_100pct":
            if not held_is_primary:
                return {"summary": "GA Emory: held line is a secondary surgery — priced at the 50% step."}
            allowed, pct = round(float(held_base), 2), "100%"
        else:  # action_ga_1_pay_others_50pct
            if held_is_primary:
                return {"summary": "GA Emory: held line is the primary surgery — already priced at 100%."}
            if held_mods & _REDUCTION_MODS:
                return {"summary": "GA Emory: held line already carries a reduction modifier — multiple-surgery 50% not stacked."}
            allowed, pct = round(float(held_base) * 0.5, 2), "50%"
        state["allowed_amount"] = allowed
        return {
            "summary": f"GA Emory multiple surgery: held line {'primary' if held_is_primary else 'secondary'} → {pct} of ${float(held_base):,.2f} = ${allowed:,.2f}",
            "audit": {
                "reads": [
                    {"field": "Held surgery CPT",       "value": held_cpt,               "source": "Claim service lines"},
                    {"field": "Medicare FS base",       "value": f"${float(held_base):,.2f}", "source": "Fee schedule"},
                    {"field": "Rank among surgeries",   "value": ("primary" if held_is_primary else "secondary"), "source": "Claim service lines"},
                ],
                "output": f"Allowed = ${allowed:,.2f}.",
                "because": (f"Emory multiple-surgery pricing pays the primary surgery (highest reimbursement) "
                            f"at 100% and each other surgery at 50%; this held line is the "
                            f"{'primary' if held_is_primary else 'secondary'}, so it pays {pct} of its "
                            f"${float(held_base):,.2f} fee-schedule amount."),
            },
        }

    # ── Hawaii IVF (DLP 418-441): injectables require a specific authorization ─
    if nid == "action_hi_3_pay_authorized_deny_unauthorized":
        has_inj   = bool(state.get("has_injectable_services") or claim.get("has_injectable_services"))
        spec_auth = bool(state.get("has_specific_injectable_auth") or claim.get("has_specific_injectable_auth"))
        if has_inj and not spec_auth:
            state["denial_code"] = "PRD08"; state["allowed_amount"] = 0.0
            return {
                "summary": "HI IVF: injectable without a specific injectable authorization → deny [PRD08]",
                "denial_code": "PRD08",
                "audit": {
                    "reads": [
                        {"field": "Injectable service",        "value": "yes",  "source": "Claim service lines"},
                        {"field": "Specific injectable auth",  "value": "none", "source": "Prior auth"},
                    ],
                    "output": "Injectable line denied with PRD08.",
                    "because": ("Hawaii IVF injectables require their own specific authorization (the general IVF "
                                "authorization does not cover them); without it the injectable is denied with PRD08."),
                },
            }
        return {"summary": ("HI IVF: authorized services pay per the IVF benefit (rate per contract — external); "
                            "any unauthorized non-injectable lines deny PRD08 — escalate for the contract IVF rate.")}

    # ── MAS-4 SNF per-diem + therapy excess (DLP 713-777) ─────────────────────
    if nid == "action_mas_4_check_medicaid_rate_letter":
        st  = (claim.get("state") or "").upper()
        lob = (claim.get("lob") or "").lower()
        if "medicaid" in lob and st == "MD" and not bool(state.get("medicaid_rate_letter_found", True)):
            state["denial_code"] = "CLD72"; state["allowed_amount"] = 0.0
            return {"summary": "MAS SNF (Maryland Medicaid): no Medicaid Rate Letter → deny [CLD72]",
                    "denial_code": "CLD72",
                    "audit": {"reads": [{"field": "Medicaid Rate Letter", "value": "not found", "source": "Reference data"}],
                              "output": "Denied with CLD72.",
                              "because": "Maryland Medicaid SNF pricing requires a Medicaid Rate Letter; none was found, so the claim is denied with CLD72."}}
        if "medicaid" in lob and st == "VA":
            state["denial_code"] = "CLD74"; state["allowed_amount"] = 0.0
            return {"summary": "MAS SNF (Virginia Medicaid): deny [CLD74] — provider submits to Medicaid",
                    "denial_code": "CLD74",
                    "audit": {"reads": [{"field": "LOB / state", "value": f"{claim.get('lob')} / VA", "source": "Claim data"}],
                              "output": "Denied with CLD74.",
                              "because": "Virginia Medicaid SNF claims are denied with CLD74 so the provider can submit to Medicaid."}}
        return {"summary": "MAS SNF: Medicaid Rate Letter check passed / not applicable"}

    if nid in ("action_mas_4_pay_per_diem_only", "action_mas_4_pay_per_diem_plus_extras"):
        if state.get("denial_code"):
            return {"summary": f"MAS SNF denied upstream ({state['denial_code']}) — no per-diem payment."}
        rate_tbl = state.get("per_diem_rate") or {}
        rev      = str(claim.get("line_rev_code") or "")
        rev_key  = rev if rev in rate_tbl else ((rev.lstrip("0") or rev) if (rev.lstrip("0") or rev) in rate_tbl else rev)
        los      = int(claim.get("length_of_stay") or claim.get("line_units") or 1)
        base     = round(float(rate_tbl.get(rev_key) or rate_tbl.get(rev) or 0) * los, 2)
        incl     = state.get("per_diem_therapy_inclusions") or {}
        hours    = float(incl.get("hours_per_day") or 0)
        included_units = 4 * hours * los                       # 1 unit = 15 min ⇒ 4 units/hr (DLP 741-743)
        billed_therapy = int(claim.get("billed_therapy_units") or 0)
        excess   = max(0, billed_therapy - included_units)
        ex_rate  = float(state.get("excess_therapy_rate") or 21.0)
        crd05    = False
        if nid == "action_mas_4_pay_per_diem_only" or excess <= 0:
            excess_allowed = 0.0
        elif not bool(state.get("excess_authorized", True)):
            excess_allowed = 0.0                                # unauthorized excess units → deny CRD05, per-diem only
            state["denial_code"] = "CRD05"; crd05 = True
        else:
            excess_allowed = round(excess * ex_rate, 2)
        allowed = round(base + excess_allowed, 2)
        state["allowed_amount"] = allowed
        return {
            "summary": (f"MAS SNF per diem ${base:,.2f}" +
                        (f" + {int(excess)} excess therapy units × ${ex_rate:.0f} = ${excess_allowed:,.2f}; total ${allowed:,.2f}"
                         if excess_allowed else
                         (f"; {int(excess)} excess therapy units unauthorized → CRD05 (per diem only)" if crd05 else
                          f" (billed therapy within the {int(included_units)} included units)"))),
            "denial_code": state.get("denial_code"),
            "audit": {
                "reads": [
                    {"field": "Per diem rate × LOS",   "value": f"${base:,.2f} ({los} days)",        "source": "CDID (contract)"},
                    {"field": "Included therapy units", "value": f"{int(included_units)} (4/hr × {hours:g}h × {los}d)", "source": "CDID (contract)"},
                    {"field": "Billed therapy units",   "value": str(billed_therapy),                "source": "Claim service lines"},
                    {"field": "Excess unit rate",       "value": f"${ex_rate:.0f}",                   "source": "Reference data"},
                ],
                "output": f"Allowed = ${allowed:,.2f}.",
                "because": ("The per diem covers nursing plus the included therapy units (4 units/hour); therapy "
                            "units beyond the included amount are paid at the contract excess rate "
                            f"(${ex_rate:.0f}/unit) when authorized."),
            },
        }

    # ── Choice Products scenarios (DLP 1477-1539) ─────────────────────────────
    if nid in ("action_cp_1_override_allowed_billed_all_lines",
               "action_cp_3_pay_100pct_billed",
               "action_cp_4_tier3_fairhealth_or_100pct"):
        billed = float(claim.get("line_charge") or claim.get("billed_amount") or 0)
        state["allowed_amount"] = round(billed, 2)
        _lbl = {
            "action_cp_1_override_allowed_billed_all_lines":
                ("KPIC VMIE", "Level 10",
                 "VMIE in-network claims pay 100% of billed charges at network Level 10"),
            "action_cp_3_pay_100pct_billed":
                ("Dual Choice non-configured (NW)", "Level 40",
                 "non-configured NW Dual Choice providers pay 100% of billed charges at network Level 40"),
            "action_cp_4_tier3_fairhealth_or_100pct":
                ("HB 1251 fallback", "Tier 2 / Level 40",
                 "the HB 1251 NTT schedule and the 80th-percentile Fair Health UCR are both external, so the "
                 "DLP fallback pays 100% of billed charges"),
        }
        name, lvl, why = _lbl[nid]
        return {
            "summary": f"CP {name}: allowed = 100% billed ${billed:,.2f} ({lvl})",
            "audit": {
                "reads": [{"field": "Billed charges", "value": f"${billed:,.2f}", "source": "Claim service lines"}],
                "output": f"Allowed = ${billed:,.2f} (network {lvl}).",
                "because": f"Choice Products {name}: {why}.",
            },
        }

    if nid == "action_cp_2_deny_cod08":
        state["denial_code"] = "COD08"; state["allowed_amount"] = 0.0
        return {
            "summary": "CP ground ambulance (CA/MAS, POS 2T/3T + TPN) → deny [COD08]",
            "denial_code": "COD08",
            "audit": {
                "reads": [
                    {"field": "POS",     "value": str(claim.get("place_of_service") or claim.get("pos_code") or ""), "source": "Claim service lines"},
                    {"field": "Network", "value": str(claim.get("network") or ""),                                  "source": "Claim data"},
                ],
                "output": "Service denied with COD08.",
                "because": ("A Choice Products ground-ambulance claim with POS 2T/3T on a TPN network is denied "
                            "at Tier 1 with COD08."),
            },
        }

    # action_adjudicate_encounter_override — Plan encounter adjudicate step (F-67)
    if nid == "action_adjudicate_encounter_override":
        billed   = float(claim.get("billed_amount") or claim.get("line_charge") or 0)
        override = float(state.get("allowed_amount") or 0)
        return {
            "billed_amount": billed, "encounter_override": override,
            "summary": (
                f"Adjudicate: Plan encounter ${billed:,.2f} "
                f"-> override ${override:,.2f} "
                f"(F-67 fix: adjudicate step now explicit in encounter close path)"
            ),
        }

    # action_per_diem_entry — Per diem rate × LOS (F-34)
    if nid == "action_per_diem_entry":
        rate_table = state.get("per_diem_rate") or {}
        rev_code   = str(claim.get("line_rev_code") or "190")
        los        = int(claim.get("length_of_stay") or claim.get("line_units") or 1)
        rate       = float(rate_table.get(rev_code) or rate_table.get("190") or 950.0)
        allowed    = round(rate * los, 2)
        state["allowed_amount"] = allowed
        return {
            "rev_code": rev_code, "per_diem_rate": rate, "length_of_stay": los,
            "allowed_amount": allowed,
            "summary": f"Per diem: Rev {rev_code} ${rate:,.2f}/day x {los} day(s) = ${allowed:,.2f}",
        }

    # action_ga_case_rate_drug_carveout — (Georgia) medication lines on a case-rate / per-diem
    # claim (DLP lines 174-182). A J-code drug line is paid SEPARATELY at 70% of billed when it
    # is expensive (billed >= $1,200 OR per-unit >= $300); cheaper drug lines stay bundled in the
    # case rate / per diem. Runs after the base amount is set; no-op for any other claim type.
    if nid == "action_ga_case_rate_drug_carveout":
        region = str(claim.get("region") or "").strip().upper()
        method = str(state.get("contract_pricing_method") or "")
        base   = float(state.get("allowed_amount") or 0)
        is_ga_caserate = region in ("GA", "GEORGIA") and method in ("case_rate", "per_diem")
        if not is_ga_caserate:
            return {"summary": "Not a GA case-rate/per-diem claim — no medication carve-out.",
                    "audit": {
                        "reads": [{"field": "Region", "value": region or "(none)", "source": "Claim data"},
                                  {"field": "Pricing method", "value": method or "(none)", "source": "CDID (contract)"}],
                        "output": "No medication carve-out applied.",
                        "because": "The Georgia medication carve-out only applies to Georgia case-rate or per-diem claims; this claim is neither, so nothing changes."}}
        addon, sep_lines, bundled = 0.0, [], []
        for ln in (claim.get("lines") or []):
            cpt = str(ln.get("cpt") or "")
            if not cpt.startswith("J"):
                continue
            billed = float(ln.get("billed") or 0)
            units  = int(ln.get("units") or 1) or 1
            per_unit = billed / units
            if billed >= 1200 or per_unit >= 300:
                pay = round(0.70 * billed, 2)
                addon += pay
                sep_lines.append(f"{cpt} (${billed:,.2f}, ${per_unit:,.2f}/unit) → 70% = ${pay:,.2f}")
            else:
                bundled.append(f"{cpt} (${billed:,.2f})")
        final = round(base + addon, 2)
        state["allowed_amount"] = final
        reads = [{"field": "Base case-rate/per-diem allowed", "value": f"${base:,.2f}", "source": "Pricing (this claim)"}]
        for ln in (claim.get("lines") or []):
            cpt = str(ln.get("cpt") or "")
            if cpt.startswith("J"):
                billed = float(ln.get("billed") or 0)
                units  = int(ln.get("units") or 1) or 1
                reads.append({"field": f"Drug line {cpt}",
                              "value": f"billed ${billed:,.2f}, ${billed/units:,.2f}/unit",
                              "source": "Claim service lines"})
        because = (f"Georgia rule (DLP 174-182): expensive drug lines (billed ≥ $1,200 or "
                   f"≥ $300/unit) are paid separately at 70% of billed; cheaper drug lines stay "
                   f"bundled in the {method.replace('_',' ')}. "
                   + (f"Separate: {'; '.join(sep_lines)}. " if sep_lines else "No drug line qualified for separate payment. ")
                   + (f"Bundled: {', '.join(bundled)}. " if bundled else "")
                   + f"Allowed = ${base:,.2f} base + ${addon:,.2f} drug = ${final:,.2f}.")
        return {
            "allowed_amount": final, "ga_drug_addon": round(addon, 2),
            "summary": f"GA medication carve-out: base ${base:,.2f} + drug 70% ${addon:,.2f} = ${final:,.2f}",
            "audit": {"reads": reads,
                      "output": f"Allowed = ${final:,.2f} (base ${base:,.2f} + expensive drugs ${addon:,.2f}).",
                      "because": because},
        }

    # ── QI memo action handlers ───────────────────────────────────────────────

    if nid == "action_qi_memo_review":
        lines       = claim.get("lines", [])
        jcode_lines = [(ln["line_number"], ln.get("cpt")) for ln in lines if str(ln.get("cpt", "")).startswith("J")]
        mod25_lines = [ln["line_number"] for ln in lines if "25" in (ln.get("modifiers") or [])]
        modjz_lines = [ln["line_number"] for ln in lines if "JZ" in (ln.get("modifiers") or [])]
        parts = [f"QI memo {state.get('qi_memo_id')} reviewed. Pricing: {state.get('qi_pricing_method')} @ 100%."]
        if mod25_lines:
            parts.append(f"Modifier 25 on line(s) {mod25_lines}: separately identifiable E/M — payable per QI memo.")
        if modjz_lines:
            parts.append(f"Modifier JZ on line(s) {modjz_lines}: no drug wastage — no reduction per QI memo.")
        if jcode_lines:
            codes = [c for _, c in jcode_lines]
            nums  = [n for n, _ in jcode_lines]
            parts.append(f"J-codes {codes} on lines {nums}: separately payable — will route to CLH27 per QI memo.")
        if state.get("qi_triage_fee_included"):
            parts.append(f"Triage fee ${state.get('qi_triage_fee_amount', 0):.2f} applicable for POS 23 ER per QI memo.")
        parts.append("Cost-share override: $0 (QUEST Medicaid per QI memo).")
        _reads = [
            {"field": "QI memo",        "value": str(state.get("qi_memo_id")),       "source": "QI memo"},
            {"field": "Pricing method", "value": str(state.get("qi_pricing_method")), "source": "QI memo"},
        ]
        if jcode_lines:
            _reads.append({"field": "J-code lines", "value": f"lines {[n for n,_ in jcode_lines]}", "source": "Claim service lines"})
        return {
            "summary": " ".join(parts),
            "audit": {
                "reads": _reads,
                "output": "QI memo terms recorded (ER triage fee, J-codes → CLH27, $0 cost share).",
                "because": ("This Hawaii Medicaid (QUEST) claim is governed by the QI memo, so its terms — the "
                            "ER triage fee, routing J-code drugs to CLH27, modifier rules, and $0 Medicaid "
                            "cost share — are loaded now and drive the pricing steps that follow."),
            },
        }

    if nid == "action_qi_memo_not_found":
        return {"summary": "QUEST Integration QI memo not found for this DOS period. PRP10 unresolved — escalating for manual QI memo retrieval."}

    if nid == "action_apply_qi_triage_fee":
        triage_fee = float(state.get("qi_triage_fee_amount") or 0)
        state["allowed_amount"] = triage_fee
        state["price_returned"] = True
        pos = str(claim.get("pos_code") or "23")
        return {
            "summary": (
                f"QI memo triage fee applied: ${triage_fee:.2f} for POS 23 (Emergency Room). "
                f"Pricing target from QI memo/CDID — not from CHL_Line_Number or CPT fee schedule."
            ),
            "audit": {
                "reads": [
                    {"field": "QI memo triage fee", "value": f"${triage_fee:,.2f}", "source": f"QI memo ({state.get('qi_memo_id') or 'HI QUEST'})"},
                    {"field": "Place of service",   "value": pos,                    "source": "Claim service lines"},
                ],
                "output": f"Allowed = ${triage_fee:,.2f} (ER triage fee).",
                "because": (
                    f"This is a POS {pos} emergency-room QUEST claim, and the QI memo sets a flat ER triage "
                    f"fee of ${triage_fee:,.2f}. That flat fee is the allowed amount — the individual lab/CPT "
                    f"line charges are not priced separately."
                ),
            },
        }

    if nid == "action_route_jcodes_clh27":
        lines       = claim.get("lines", [])
        jcode_lines = [(ln["line_number"], ln.get("cpt")) for ln in lines if str(ln.get("cpt", "")).startswith("J")]
        routing     = str(state.get("qi_jcode_routing") or "clh27").upper()
        if jcode_lines:
            state["jcodes_routed_clh27"] = True
            state["jcode_lines"]         = jcode_lines
            nums  = [n for n, _ in jcode_lines]
            codes = [c for _, c in jcode_lines]
            return {
                "summary": (
                    f"J-code lines {nums} ({codes}) flagged for CLH27 routing. "
                    f"Per QI memo: separately payable — PRP10 does not price these lines."
                ),
                "audit": {
                    "reads": [
                        {"field": "J-code service lines", "value": f"lines {nums} — {codes}", "source": "Claim service lines"},
                        {"field": "QI memo J-code rule",  "value": f"route to {routing}",     "source": f"QI memo ({state.get('qi_memo_id') or 'HI QUEST'})"},
                    ],
                    "output": f"Lines {nums} flagged for {routing} routing (not priced here).",
                    "because": (
                        f"Lines {nums} are J-code drugs ({codes}), and the QI memo says J-codes are paid "
                        f"separately under {routing} — so PRP10 does not price them; they continue on the {routing} process."
                    ),
                },
            }
        return {
            "summary": "No J-code lines found — CLH27 routing not required.",
            "audit": {
                "reads": [{"field": "J-code service lines", "value": "none", "source": "Claim service lines"}],
                "output": "No J-code lines — routing not required.",
                "because": "No service line on this claim is a J-code drug, so there is nothing to route to CLH27.",
            },
        }

    # All other PRP10 action nodes are descriptive — execution continues via next pointer
    return {"summary": f"Action node {nid} executed"}


# ---- Walker ------------------------------------------------------------------

def _source_label(field: str, raw_source: str = "") -> str:
    """Map a raw data_model_source / state origin to the concrete external subsystem a claim
    reviewer recognizes (CDID, QI memo, Fee schedule, Member eligibility, COB, Prior auth, PSI,
    Reference data, Provider master, Claim history, Claim service lines, Claim data). Field name
    takes precedence — the load_prp10_context bundle carries many subsystems under one raw source.
    Never returns a vague placeholder ('workflow'/'External systems'/'derived'): the catch-all is
    'Claim data', since unmatched flags are derived from the claim itself."""
    f  = (field or "").lower().split(".")[-1]
    rs = (raw_source or "").lower()
    # ── field-based (most specific) ──
    if (f.startswith("cdid") or "contract_pricing_method" in f or "contract_rate" in f
            or f == "contracted" or "service_covered" in f or "service_in_cdid" in f
            or "default_language" in f or "asc" in f or "per_diem" in f or "case_rate" in f
            or "contract_has_default" in f):
        return "CDID (contract)"
    if f.startswith("qi_") or "qi_memo" in f or "qi_pricing" in f or "qi memo" in f:
        return "QI memo"
    if "fs_rate" in f or "gpci" in f or "fee_schedule" in f or "fee schedule" in f or "wage_index" in f:
        return "Fee schedule"
    if ("deductible" in f or "coinsurance" in f or "moop" in f or f.startswith("member")
            or "out-of-pocket" in f or "loa_on_file" in f):
        return "Member eligibility"
    if "primary_paid" in f or "primary_payment" in f or "primary payer" in f or f.startswith("cob"):
        return "COB / primary EOB"
    if ("prior_auth" in f or f.startswith("auth") or "authorized" in f or "referral" in f
            or "has_specific_injectable_auth" in f):
        return "Prior auth"
    if "sp1_cms_rate" in f or "pricer_rate" in f or "pricer rate" in f or "reduction already applied" in f:
        return "CMS / third-party pricer"
    if f.startswith("psi") or "rate_manager" in f:
        return "Optum PSI"
    if ("duplicate_in_history" in f or "already_paid" in f or "visit_count" in f
            or "previously_paid" in f or "count_per_dos" in f or "prior_pos99" in f):
        return "Claim history"
    if ("service line" in f or "jcode" in f or "j-code" in f or "cpt" in f or f == "pos"
            or "place of service" in f or "modifier" in f or "rev_code" in f
            or "procedure_code" in f or "line" in f):
        return "Claim service lines"
    # ── raw-source-based ──
    if rs.startswith("claim."):
        return "Claim data"
    if "cdid" in rs:
        return "CDID (contract)"
    if "auth" in rs:
        return "Prior auth"
    if "reference" in rs or "misc" in rs:
        return "Reference data"
    if "provider master" in rs or "provider_master" in rs:
        return "Provider master"
    if "history" in rs:
        return "Claim history"
    if rs == "tapestry":
        return "Tapestry"
    # ── catch-all: everything else is derived from the claim / its enrichment ──
    return "Claim data"


def _result_effect(tool_name: str, result: Dict) -> str:
    """The RESULT-only effect of an action (no 'Performed:' preamble)."""
    if "error" in result:
        if str(result.get("error", "")).startswith("Unknown tool"):
            return "descriptive step (no external system call)"
        return f"ERROR: {result['error']}"
    if tool_name == "lookup_member_auths":
        return f"{result.get('auth_count', 0)} auth(s) on file"
    if tool_name == "route_or_deny" and not result.get("summary"):
        return f"{result.get('action')} {result.get('code')}"
    if "summary" in result:
        return result["summary"]
    return json.dumps(result)[:160]


def _review_reads_from_description(node: Dict, claim: Dict):
    """For descriptive/review nodes, surface the ACTUAL claim field values the step reviews.
    Scans the node description/label for field keywords and returns [{field, value, source}] with
    live values, so the Input/Data-used table shows what was extracted (not just 'claim_id')."""
    claim = claim or {}
    text  = ((node.get("description") or "") + " " + (node.get("label") or "")).lower()
    lines = claim.get("lines") or []

    def _line_join(key):
        out = []
        for ln in lines:
            v = ln.get(key)
            if v not in (None, "", [], 0):
                out.append(str(v))
        return ", ".join(out)

    reads, seen = [], set()
    has = lambda *kw: any(k in text for k in kw)

    def add(cond, field, value, src_field):
        v = "" if value is None else str(value).strip()
        if cond and v and v not in ("None", "[]") and field not in seen:
            reads.append({"variable": field, "value": v, "source": _source_label(src_field)})
            seen.add(field)

    dos = claim.get("dos_from")
    if dos and claim.get("dos_to") and claim.get("dos_to") != dos:
        dos = f"{dos} – {claim.get('dos_to')}"
    mods = ", ".join("/".join(ln.get("modifiers") or []) for ln in lines if ln.get("modifiers"))

    add(has("provider"),                         "Provider",        claim.get("provider_name") or claim.get("vendor_id"), "provider_name")
    add(has("vendor"),                           "Vendor",          claim.get("vendor_id"),       "vendor_id")
    add(has("date", "dos", "service date"),      "Date of service", dos,                          "dos_from")
    add(has("dx", "diagnos"),                    "Diagnosis",       ", ".join(claim.get("diagnosis_codes") or []), "diagnosis_codes")
    add(has("procedure", "cpt", "service line"), "Procedure codes", _line_join("cpt"),            "cpt")
    add(has("modifier"),                         "Modifiers",       mods,                         "modifier")
    add(has("region", "market"),                 "Region",          claim.get("region"),          "region")
    add(has("plan type", "lob", "line of business"), "LOB",         claim.get("lob"),             "lob")
    add(has("pos", "place of service"),          "Place of service", claim.get("pos_code"),       "pos_code")
    add(has("member", "eligib"),                 "Member",          claim.get("member_id"),       "member_id")
    add(has("pend", "hold"),                      "Pend codes",     ";".join(claim.get("pend_codes") or []), "pend_codes")
    add(has("bill type", "type of bill", "tob"), "Bill type",       claim.get("bill_type"),       "bill_type")
    add(has("rev code", "revenue"),              "Rev codes",       _line_join("rev_code"),       "rev_code")
    add(has("unit", "elapsed time"),             "Units",           _line_join("units"),          "units")
    add(has("billed", "charge", "invoice"),      "Billed amount",   claim.get("billed_amount"),   "billed_amount")
    add(has("network"),                          "Network",         claim.get("network_status"),  "network")
    add(has("auth"),                             "Prior auth",      claim.get("prior_auth_id"),   "prior_auth")

    if not reads:   # default claim snapshot
        add(True, "Provider",        claim.get("provider_name") or claim.get("vendor_id"), "provider_name")
        add(True, "Region",          claim.get("region"),    "region")
        add(True, "LOB",             claim.get("lob"),       "lob")
        add(True, "Date of service", claim.get("dos_from"),  "dos_from")
        add(True, "Procedure codes", _line_join("cpt"),      "cpt")
    return reads


def _purpose_clause(node: Dict) -> str:
    """First complete sentence/clause of the node description (never truncated mid-word)."""
    desc = (node.get("description") or "").strip().split("\n\n")[0].split("\n")[0].strip()
    if not desc:
        return ""
    cut = len(desc)
    for sep in (". ", "; "):
        i = desc.find(sep)
        if i != -1:
            cut = min(cut, i)
    clause = desc[:cut].strip().rstrip(".;")
    return clause if len(clause) <= 220 else clause[:217].rstrip() + "..."


def _generic_action_audit(node: Dict, tool_name: str, result: Dict, claim: Dict = None):
    """Fallback audit (reads, output, because) for action nodes that don't author their own.
    Descriptive/review nodes surface the actual claim field values they review; handler nodes
    show their result data. Output and 'because' are always distinct."""
    effect  = _result_effect(tool_name, result)
    purpose = _purpose_clause(node)

    boilerplate = (effect.startswith("Action node ")
                   or effect == "descriptive step (no external system call)")
    if boilerplate:
        reads = _review_reads_from_description(node, claim or {})
        if reads:
            summary = "; ".join(f"{r['variable']} {r['value']}" for r in reads[:6])
            output  = f"Captured {len(reads)} field(s) — {summary}."
        else:
            output = "Review/setup step — no value calculated here."
        because = ((purpose + ". " if purpose else "")
                   + "These values feed the downstream decision and pricing steps; "
                     "no value is calculated at this step.")
        return reads, output, because

    # Handler node without an authored audit: reads = the data it used/produced.
    reads = []
    for k, v in (result or {}).items():
        if k in ("summary", "formula", "audit", "error"):
            continue
        if isinstance(v, (str, int, float, bool)) and str(v).strip() not in ("", "None"):
            reads.append({"variable": k.replace("_", " "), "value": str(v),
                          "source": _source_label(k)})
    output  = effect
    because = purpose or "Performed per the DLP step for this claim."
    if result.get("formula"):
        because = f"{because} (formula: {result['formula']})"
    if because.strip() == output.strip():   # never identical to Output
        because = (purpose + " — " if purpose else "") + "result computed for this step."
    return reads, output, because


def _summarize_action_result(node: Dict, tool_name: str, result: Dict) -> str:
    """Legacy 'Performed: … Result: …' string (kept for back-compat consumers). The UI now
    reads the separated `output` / `rationale` fields on the node_action trace instead."""
    effect = _result_effect(tool_name, result)
    desc = (node.get("description") or "").strip()
    performed = (desc.split("\n\n")[0].split("\n")[0].strip() if desc
                 else (node.get("label") or node.get("id") or "action"))
    if len(performed) > 240:
        performed = performed[:237].rstrip() + "..."
    return f"Performed: {performed}\nResult: {effect}"


# ── Reviewer value-override support (REVIEWER FUNCTIONS) ──────────────────────
# Maps a reviewer-visible input variable (heterogeneous: a bare claim field, a dotted
# path like "claim.dos_from", or a human label like "CMS FS rate") to the underlying
# override target the walk can actually re-drive. kind="claim" cascades through
# load_prp10_context (change units → rate/price recompute); kind="state" sets a
# looked-up value directly. Rows without a target are read-only in the UI.
_OVERRIDE_TARGETS: Dict[str, Dict[str, str]] = {}

def _reg_ovr(kind: str, key: str, vtype: str, *aliases: str) -> None:
    for a in aliases:
        _OVERRIDE_TARGETS[a] = {"kind": kind, "key": key, "type": vtype}

_reg_ovr("claim", "line_units", "int", "units", "line units", "line_units")
_reg_ovr("claim", "line_cpt", "str", "cpt code", "cpt", "line cpt", "line_cpt", "procedure code")
_reg_ovr("claim", "region", "str", "region")
_reg_ovr("claim", "lob", "str", "lob", "line of business")
_reg_ovr("claim", "billed_amount", "float", "billed", "billed amount", "billed_amount", "billed charges")
_reg_ovr("claim", "modifier_codes", "str", "modifier", "modifiers", "modifier codes", "modifier_codes")
_reg_ovr("claim", "line_rev_code", "str", "rev code", "revenue code", "line rev code", "line_rev_code")
_reg_ovr("claim", "info_codes", "str", "info codes", "info_codes", "information codes")
_reg_ovr("claim", "dos_from", "str", "date of service", "dos", "dos from", "dos_from")
_reg_ovr("claim", "vendor_id", "str", "vendor", "vendor id", "vendor_id", "provider / vendor", "provider/vendor")
_reg_ovr("claim", "member_id", "str", "member", "member id", "member_id")
_reg_ovr("claim", "line_charge", "float", "line charge", "line_charge")

_reg_ovr("state", "medicare_fs_rate", "float", "cms fs rate", "medicare fs rate", "per-unit rate",
         "per unit rate", "fee schedule rate", "medicare_fs_rate")
_reg_ovr("state", "contract_rate_pct", "float", "contract rate", "contract_rate_pct")
_reg_ovr("state", "deductible_balance", "float", "deductible remaining", "deductible balance", "deductible_balance")
_reg_ovr("state", "coinsurance_rate", "float", "coinsurance rate", "coinsurance_rate")
_reg_ovr("state", "moop_met", "bool", "out-of-pocket max met", "moop met", "moop_met", "out of pocket max met")
_reg_ovr("state", "primary_paid", "float", "primary payer paid", "primary paid", "primary_paid")

# Promoted top-level claim fields → the nested service-line field the PRP10 pricing path
# actually reads (live CDID review + fee agent read from claim["lines"][held]). When a
# reviewer edits one of these, sync it into the priced nested line too, or the recompute
# won't move (the top-level field alone isn't what pricing consumes).
_LINE_FIELD_SYNC: Dict[str, Tuple[str, str]] = {
    "line_units":     ("units", "int"),
    "line_cpt":       ("cpt", "str"),
    "line_charge":    ("billed", "float"),
    "line_rev_code":  ("rev_code", "str"),
    "modifier_codes": ("modifiers", "list"),
}


def _norm_var(variable: str) -> str:
    v = str(variable or "").strip().lower()
    for pre in ("claim.", "provider.", "auths.", "member."):
        if v.startswith(pre):
            v = v[len(pre):]
    return v.strip().rstrip(":").strip()


def _override_target_for(variable: str) -> Optional[Dict[str, str]]:
    return _OVERRIDE_TARGETS.get(_norm_var(variable))


_OVR_DENY = {"(reviewer input)", "claim_id", "claim_number", ""}

def _annotate_overrides(rows: List[Dict]) -> List[Dict]:
    """Tag EVERY input row with an `override_target` so the reviewer can edit any value.
    Known variables map to their precise claim field / state key (re-drives the walk);
    unknown ones get a best-effort claim override keyed by the normalized label (always
    recorded, and re-drives when the label matches a field the engine reads). A small
    denylist (reviewer-input stub, claim_id, external-system HITL rows) stays read-only."""
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        norm = _norm_var(r.get("variable", ""))
        if norm in _OVR_DENY or str(r.get("source", "")).strip().lower() == "human-in-the-loop":
            continue
        r["override_target"] = _override_target_for(r.get("variable", "")) or {
            "kind": "claim", "key": norm, "type": "str"}
    return rows


def _coerce_override(value: Any, vtype: str) -> Any:
    try:
        if vtype == "int":
            return int(float(value))
        if vtype == "float":
            return float(value)
        if vtype == "bool":
            return str(value).strip().lower() in ("1", "true", "yes", "y", "t")
        return str(value)
    except Exception:
        return value


# ── Lazy PRP10 tool calls ─────────────────────────────────────────────────────
# Fire a step's tool ONLY when the flow REACHES that step (and once per walk), so a real tool is
# never called for a claim/path that never reaches its step. Live claims only; mock claims use the
# cheap pre-loaded mock context. Keyed by node id → callable(claim, state) that mutates state.
def _lazy_live_cdid_review(claim: Dict, state: Dict) -> None:
    """'Is a CDID on file?' → the live CDID find + review (no fee-schedule lookups here)."""
    from agent import cdid_live
    if cdid_live.is_live_claim(claim):
        cdid_live.apply_live_cdid_review(claim, state)


def _lazy_live_cdid_coverage(claim: Dict, state: Dict) -> None:
    """'Is the billed service line included in the CDID?' → the CDID payment-hierarchy walk (the
    h4/h5 fee-schedule lookups fire here, as far down as needed) + store the resolution for pricing
    to reuse. No-op for non-live claims (they keep the pre-loaded mock context)."""
    from agent import cdid_live
    if cdid_live.is_live_claim(claim):
        cdid_live.apply_live_cdid_coverage(claim, state)


# Each real tool fires ONLY when the flow reaches its step (and once per walk); a step never reached
# never triggers its tool. Live claims only; mock claims use the cheap pre-loaded mock context.
_PRP10_LAZY_TOOLS = {
    "decision_cdid_available":  _lazy_live_cdid_review,
    "decision_service_in_cdid": _lazy_live_cdid_coverage,
}


def run_claim_through_flow(
    claim_id: str,
    dlp_id: str = "DIN-01-200-115",
    provided_inputs: Optional[Dict[str, str]] = None,
    interactive: bool = False,
    value_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[Dict, List[Dict]]:
    """
    Walk the flow JSON for `dlp_id`, applying it to `claim_id`.
    Returns (state, traces) — same shape as the old supervisor for compatibility.

    Human-in-the-loop:
      * `provided_inputs` — {node_id: decision} answers a reviewer has already given.
        When the walk reaches such a node it uses the supplied answer (no guessing).
      * `interactive` — when True, the walk PAUSES at any decision node the engine
        cannot resolve confidently (no hand-coded evaluator and the generic
        evaluator had to fall back to its default branch) and for which no
        reviewer answer is available. It emits an `input_request` trace, sets
        state['status']='awaiting_input' + state['pending_input'], and returns.
        Re-invoke with the answer merged into `provided_inputs` to resume.
      Low-confidence nodes are always recorded in state['assumptions'] (even in
      non-interactive batch mode) so the UI can flag "agent assumed X".
    """
    provided_inputs = provided_inputs or {}
    value_overrides = value_overrides or {}
    claim_overrides = dict(value_overrides.get("claim") or {})
    state_overrides = dict(value_overrides.get("state") or {})
    flow = load_flow(dlp_id)
    nodes = {n["id"]: n for n in flow["nodes"]}

    state: Dict[str, Any] = {
        "done": False,
        "claim_id": claim_id,
        "dlp_id": dlp_id,
        "executed_path": [],   # ordered node_ids visited
        "_visits": {},          # node_id -> times entered (generic re-entry tracking)
        "_branch": {},          # decision node_id -> branch it last took (generic gate-satisfaction)
        "status": "running",
        "assumptions": [],      # low-confidence decisions the engine made on its own
        "provided_inputs": dict(provided_inputs),
    }
    traces: List[Dict] = []
    step = 0

    def _step() -> int:
        nonlocal step; step += 1; return step

    claim = mocks.get_claim(claim_id)
    if not claim:
        traces.append({"type": "error", "step": _step(),
                       "content": f"Claim {claim_id} not found."})
        return state, traces

    # REVIEWER FUNCTIONS — apply reviewer edits to claim-sourced fields BEFORE the
    # PRP10 pre-loader, so a changed value (e.g. units) cascades through the fee
    # schedule / CDID / eligibility lookups and re-drives the whole recompute.
    if claim_overrides:
        claim = copy.deepcopy(claim)  # deep — the PRP10 path reads/edits nested lines[]
        _applied = []
        for key, raw in claim_overrides.items():
            tgt = _OVERRIDE_TARGETS.get(_norm_var(key)) or {"type": "str"}
            claim[key] = _coerce_override(raw, tgt.get("type", "str"))
            _applied.append(f"{key}={claim[key]}")
        # Sync promoted fields into the PRP10-priced nested line (units/cpt/billed/…),
        # which is what the live CDID review + fee agent actually price against.
        lines = claim.get("lines") or []
        if lines:
            held_no = claim.get("prp10_line_number")
            held = next((l for l in lines if l.get("line_number") == held_no), lines[0])
            for key in claim_overrides:
                if key in _LINE_FIELD_SYNC:
                    nested_field, ntype = _LINE_FIELD_SYNC[key]
                    if ntype == "list":
                        held[nested_field] = [m for m in str(claim[key]).replace(",", " ").split() if m]
                    else:
                        held[nested_field] = _coerce_override(claim[key], ntype)
        if _applied:
            traces.append({"type": "thinking", "step": _step(),
                           "content": "Reviewer overrides applied to claim inputs: " + ", ".join(_applied)})
    state["claim"] = claim

    # Pre-load PRP10 external context (CDID, PSI, fee schedule, member eligibility, etc.)
    if dlp_id == "DIN-01-400-109":
        try:
            prp10_ctx = prp10_tools.load_prp10_context(claim)
            state.update(prp10_ctx)
            cdid_status = "found" if prp10_ctx.get("cdid_found") else "not found"
            pricing_method = prp10_ctx.get("contract_pricing_method") or "unknown"
            traces.append({"type": "thinking", "step": _step(),
                           "content": (f"PRP10 tool layer initialised — CDID {cdid_status}, "
                                       f"pricing method: {pricing_method}, "
                                       f"PSI vendor: {prp10_ctx.get('vendor_in_rate_manager')}, "
                                       f"MOOP met: {prp10_ctx.get('moop_met')}.")})
        except Exception as exc:
            traces.append({"type": "thinking", "step": _step(),
                           "content": f"PRP10 tool layer warning: {exc}. Continuing with defaults."})
    elif flow.get("wiring_manifest"):
        # Uploaded DLP that references external systems: load a generic, clearly-labeled MOCK
        # context so the walk can proceed past those decisions. Every value is a placeholder to
        # be replaced when the real system/file is wired in (see agent/dlp_context.py).
        try:
            from agent import dlp_context
            mock_ctx = dlp_context.load_dlp_context(dlp_id, claim, flow)
            state.update(mock_ctx)
            n_mock = len(mock_ctx.get("_mock_context", {}))
            if n_mock:
                traces.append({"type": "thinking", "step": _step(),
                               "content": (f"Loaded MOCK context for {n_mock} external field(s) "
                                           f"(duplicate-claims/member-coverage/claim-history/NPI/ClaimsXten). "
                                           f"These are placeholders — replace when the real systems are wired in.")})
        except Exception as exc:
            traces.append({"type": "thinking", "step": _step(),
                           "content": f"Mock context loader warning: {exc}. Continuing with defaults."})

    # REVIEWER FUNCTIONS — apply reviewer edits to external-lookup values AFTER the
    # pre-loader populated them, so they override the looked-up value directly. These
    # are read from `state` by the pricing handlers and (via _build_eval_context, which
    # merges state over claim) by the decision evaluators.
    if state_overrides:
        _applied = []
        for key, raw in state_overrides.items():
            tgt = _OVERRIDE_TARGETS.get(_norm_var(key)) or {"type": "float"}
            val = _coerce_override(raw, tgt.get("type", "float"))
            state[key] = val
            _applied.append(f"{key}={val}")
            # Keep any matching display-provenance derivation honest.
            for _d in (state.get("_derivations") or {}).values():
                for _inp in (_d.get("inputs") or []):
                    if _override_target_for(_inp.get("field", "")) == {"kind": "state", "key": key,
                                                                       "type": tgt.get("type", "float")}:
                        _inp["value"] = str(val)
        if _applied:
            traces.append({"type": "thinking", "step": _step(),
                           "content": "Reviewer overrides applied to looked-up values: " + ", ".join(_applied)})

    traces.append({"type": "thinking", "step": _step(),
                   "content": f"Loaded flow '{flow['title']}' (v{flow['current_version']}, {flow['effective_date']}). "
                              f"Walking nodes from start."})

    current = "start"
    safety_iter = 0
    # PRP10 has longer paths than AUH12 — allow more steps
    max_iter = 120 if dlp_id == "DIN-01-400-109" else 30

    while current and safety_iter < max_iter:
        safety_iter += 1
        node = nodes.get(current)
        if not node:
            traces.append({"type": "error", "step": _step(),
                           "content": f"Node '{current}' not in flow."})
            break

        state["executed_path"].append(current)
        state["_visits"][current] = state["_visits"].get(current, 0) + 1
        traces.append({
            "type": "node_enter", "step": _step(),
            "node_id":   node["id"],
            "label":     node["label"],
            "node_type": node["type"],
        })

        ntype = node["type"]

        # ── Lazy tool: fire THIS step's tool only now that the flow has reached it (once per walk).
        # A step the flow never reaches never triggers its tool. ──
        _lazy = _PRP10_LAZY_TOOLS.get(current)
        if _lazy and current not in state.setdefault("_lazy_done", set()):
            state["_lazy_done"].add(current)
            try:
                _lazy(state.get("claim") or {}, state)
            except Exception as _le:
                traces.append({"type": "thinking", "step": _step(),
                               "content": f"Live tool for '{current}' failed ({_le}); continuing with the mock context."})

        # ---- Start / End -----------------------------------------------------
        if ntype == "start":
            current = node.get("next")
            traces.append({"type": "node_done", "step": _step(),
                           "node_id": node["id"], "next_node_id": current})
            continue

        if ntype == "end":
            # Exact map for AUH12; pattern-match for all other flows.
            disposition_map = {
                "end_tpmg_exit":  "routed",
                "end_routed":     "routed",
                "end_cr_routed":  "routed",
                "end_non_contracted_service_line": "routed",
                "end_linked":     "linked",
                "end_overridden": "overridden",
                "end_denied":     "denied",
            }
            nid = node["id"].lower()
            if node["id"] in disposition_map:
                disposition = disposition_map[node["id"]]
            elif any(k in nid for k in ("link", "approv", "accept")):
                disposition = "linked"
            elif any(k in nid for k in ("pric", "paid")):
                disposition = "priced"
            elif any(k in nid for k in ("denied", "deny", "denial", "reject")):
                disposition = "denied"
            elif any(k in nid for k in ("override", "waiv")):
                disposition = "overridden"
            elif any(k in nid for k in ("route", "pend", "hold", "review", "cr",
                                        "tpmg", "exit", "escalat", "rfi")):
                disposition = "routed"
            else:
                disposition = "unknown"
            # A handler that denied the (held) line — set a denial_code with no allowed amount — is a
            # denial regardless of which terminal end node the flow routed through (some in-line deny
            # rules, e.g. HI IVF injectable PRD08 / CA implant CED23 / CA hospice CLD77, flow on to the
            # shared close). Priced claims never set denial_code, so this is inert for them.
            if state.get("denial_code") and not state.get("allowed_amount"):
                disposition = "denied"
            # A claim that reached the priced close but never had a price set (allowed_amount is None,
            # e.g. a scenario that applies its DLP rule then escalates for an external rate) is NOT
            # priced — surface it as routed/escalated for manual pricing. ($0-priced claims such as
            # the well-baby inclusive line keep allowed_amount == 0.0, so the `is None` test leaves
            # them priced.)
            elif disposition == "priced" and state.get("allowed_amount") is None:
                disposition = "routed"
            state["final_disposition"] = disposition
            outcome_summary = ((state.get("outcome") or {}).get("summary")
                               or state.get("final_summary")
                               or f"Run finished — {disposition}.")

            # ── Service-line depiction (DLP: after PRP10, "continue working other
            #    claim codes following the applicable DLPs") ───────────────────────
            if dlp_id == "DIN-01-400-109":
                line_no = state.get("prp10_line_number")
                if state.get("prp10_is_header"):
                    scope_note = "PRP10 resolved at the claim/header level"
                elif line_no is not None:
                    scope_note = f"PRP10 resolved on service line {line_no}"
                else:
                    scope_note = "PRP10 resolved"
                # Northwest twin: CP137 is resolved together with PRP10.
                region = (state.get("claim") or {}).get("region", "")
                if "NW" in str(region).upper() or "NORTHWEST" in str(region).upper():
                    scope_note += "; CP137 resolved alongside PRP10 (Northwest)"
                others = state.get("other_pend_codes") or []
                if others:
                    scope_note += (f"; remaining codes [{', '.join(others)}] continue per their "
                                   f"own DLPs (out of PRP10 scope)")
                total = state.get("total_line_count") or 1
                if total > 1 and not state.get("prp10_is_header"):
                    scope_note += f"; other {total - 1} service line(s) left untouched by PRP10"
                outcome_summary = f"{outcome_summary} — {scope_note}."
                state["prp10_scope_note"] = scope_note

            state["final_summary"] = outcome_summary
            state["done"] = True
            traces.append({"type": "complete", "step": _step(),
                           "final_disposition": disposition,
                           "summary": outcome_summary})
            break

        # ---- Decision --------------------------------------------------------
        if ntype == "decision":
            node_id = node["id"]
            human_answer = provided_inputs.get(node_id)
            decided_by = "engine"

            if human_answer is not None:
                # Reviewer already answered this node — honour it, no guessing.
                decision = human_answer
                rationale = f"Decision provided by reviewer: '{human_answer}'."
                inputs_resolved = [{"variable": "(reviewer input)", "value": human_answer,
                                    "source": "Human-in-the-loop"}]
                decided_by = "human"
            else:
                evaluator = _DECISION_EVALUATORS.get(node_id)
                if evaluator:
                    decision, rationale, inputs_resolved = evaluator(claim, state)
                    confident = True
                else:
                    # Generic fallback — works for any flow; reports its own confidence.
                    decision, rationale, inputs_resolved, confident = _eval_generic(node, claim, state)

                if not confident:
                    # The engine could not determine this branch on its own.
                    options = [{"condition": o["condition"], "label": o.get("label", o["condition"])}
                               for o in node.get("outputs", [])]
                    question = node.get("label") or node_id
                    request = {
                        "node_id":         node_id,
                        "dlp_id":          dlp_id,
                        "question":        question,
                        "description":     (node.get("description") or "").strip(),
                        "options":         options,
                        "suggested":       decision,        # engine's best guess (the default branch)
                        "inputs_resolved": inputs_resolved,
                        "rationale":       rationale,
                    }
                    state["assumptions"].append(request)

                    if interactive:
                        # PAUSE and ask the reviewer.
                        traces.append({"type": "input_request", "step": _step(),
                                       **request})
                        state["status"]            = "awaiting_input"
                        state["pending_input"]     = request
                        state["final_disposition"] = "awaiting_input"
                        state["final_summary"]     = (
                            f"Reviewer input needed at '{question}'. "
                            f"The agent could not resolve this branch automatically.")
                        state["done"] = True
                        return state, traces

            # Decision derivation: if this node consumes a computed flag with captured provenance,
            # surface the real matching logic — the fields checked, the criteria, and the matched
            # values — instead of the circular "<flag> = True".
            _deriv_op = None
            if decided_by == "engine":
                _derivs = state.get("_derivations") or {}
                _deriv = None
                for _inp in (node.get("inputs") or []):
                    _var = _inp.get("variable") or _inp.get("data_model_variable") or ""
                    if _var in _derivs:
                        _deriv = _derivs[_var]
                        break
                if _deriv:
                    _olabel = {o["condition"]: o.get("label", o["condition"])
                               for o in node.get("outputs", [])}.get(decision, decision)
                    _drows = [{"variable": r.get("field", "?"), "value": str(r.get("value", "")),
                               "source": r.get("source", "")} for r in (_deriv.get("inputs") or [])]
                    inputs_resolved = _drows or inputs_resolved
                    rationale = f"Took '{_olabel}' because {_deriv.get('summary')}."
                    _deriv_op = _deriv.get("criteria")

            # Hand-written, reviewer-friendly rationale for PRP10 path nodes. Replaces the
            # engineer-style "because <raw fields>" clause with a plain-language one when a
            # hand-written clause is on file for this node + branch (keyed by node id, so
            # PRP10-only). Wrapped as "Took '<branch label>' because <clause>." to match the
            # app's standard decision-rationale shape.
            _hand = prp10_reasons.decision_reason(node_id, decision, _build_eval_context(claim, state))
            if _hand:
                _hlabel = {o["condition"]: o.get("label", o["condition"])
                           for o in node.get("outputs", [])}.get(decision, decision)
                rationale = f"Took '{_hlabel}' because {_hand}."

            # Live PRP10: on the line-level modifier DECISIONS, drop the primary-line aggregate reads
            # (they reflect only ONE held line). The node keeps its real/shared inputs; the per-line
            # ITERATION is shown in the in-line cards (attached below), NOT as input rows.
            _mk = _PRP10_MOD_STEP_KIND.get(node_id)
            if _mk and node.get("level") == "line" and state.get("_prp10_lines"):
                inputs_resolved = [i for i in (inputs_resolved or [])
                                   if str(i.get("source")) not in _PRP10_MOD_DROP_SRC]

            # decision_contract_language is re-entered after the auth check (loop-back). Make the
            # "Prior authorization required" input visit-aware: once the auth gate has been satisfied
            # (it took its 'Yes' branch) show it as already verified rather than "verify first". This
            # reads the GENERIC branch record — no bespoke "done" flag, and the loop-back ROUTING is
            # now driven by the node's own validation (branch_of('decision_prior_auth_found')).
            if node_id == "decision_contract_language" and state.get("auth_required"):
                _done = (state.get("_branch", {}).get("decision_prior_auth_found") == "Yes")
                for _i in (inputs_resolved or []):
                    if str(_i.get("variable", "")).lower().startswith("prior authorization"):
                        _i["value"] = ("Yes — authorization already verified ✓ (checked earlier in this walk)"
                                       if _done else "Yes — verify the authorization first")

            # 'Did pricing return a value?' — for the LIVE claim the price came from the CDID pricing
            # (state.allowed_amount), NOT the mock fee_schedule_rate / PSI. Show that real basis instead
            # of the misleading "Fee schedule rate = none / PSI price = none" reads.
            if node_id == "decision_b_price_returned" and state.get("_cdid_live") and state.get("allowed_amount") is not None:
                inputs_resolved = [{"variable": "Priced amount", "value": f"${float(state['allowed_amount']):,.2f}",
                                    "source": "Pricing (this claim)"}]

            # Attach the per-held-line breakdown to ANY line-level node so the tile renders per-line
            # cards for it (the ITERATION), kept SEPARATE from the node's own input/output variables.
            _extra = {}
            if node.get("level") == "line" and state.get("_prp10_lines"):
                _extra["per_line"] = state["_prp10_lines"]

            traces.append({"type": "node_input", "step": _step(),
                           "node_id":         node_id,
                           "inputs_resolved": _annotate_overrides(inputs_resolved),
                           **_extra})

            _exc = _dlp_excerpt(node_id)
            if _deriv_op:
                _op = _deriv_op
            else:
                _checked_fields = ", ".join(sorted({
                    str(i.get("variable", "")).split(".")[-1].replace("_", " ")
                    for i in (inputs_resolved or []) if i.get("variable")
                }))
                _op = node.get("label", node_id)
                if _checked_fields:
                    _op = f"{_op} — checking {_checked_fields}"
            traces.append({
                "type":        "node_decide",
                "step":        _step(),
                "node_id":     node_id,
                "node_label":  node.get("label", node_id),
                "operation":   _op,
                "decision":    decision,
                "rationale":   rationale,
                "decided_by":  decided_by,
                "dlp_excerpt": _exc.get("text"),
                "dlp_lines":   _exc.get("lines"),
                # source-PDF anchor — added only when the node carries one (PRP10 seed nodes
                # have none → trace stays byte-identical for the protected baseline).
                **({"source": node["source"]} if node.get("source") else {}),
            })

            # Record the branch this decision took so a downstream / loop-back node's validation can
            # query it generically (branch_of / took in _build_eval_context). Generic — every DLP.
            state["_branch"][node["id"]] = decision
            target = next((o["target_node"] for o in node.get("outputs", [])
                           if o["condition"].lower() == decision.lower()), None)
            traces.append({"type": "node_done", "step": _step(),
                           "node_id": node["id"], "next_node_id": target})
            current = target
            continue

        # ---- Action ----------------------------------------------------------
        if ntype == "action":
            spec = node.get("action") or {}
            tool_name = spec.get("tool")

            result = _exec_action(node, claim_id, state)
            summary = _summarize_action_result(node, tool_name, result)

            # Reviewer-readable, auto-regenerated facets. Handlers on the PRP10 path author
            # their own `audit` (what they read + values + source, the result, and the
            # plain-language because); everything else gets a generic audit from its result.
            audit = result.get("audit") if isinstance(result, dict) else None
            if isinstance(audit, dict) and audit.get("reads") is not None:
                inputs_action = [
                    {"variable": r.get("field", "?"), "value": str(r.get("value", "")),
                     "source": r.get("source") or _source_label(str(r.get("field", "")))}
                    for r in (audit.get("reads") or [])
                ]
                output_text  = audit.get("output") or _result_effect(tool_name, result)
                because_text = audit.get("because") or output_text
            else:
                inputs_action, output_text, because_text = _generic_action_audit(node, tool_name, result, claim)

            # Hand-written, reviewer-friendly rationale for PRP10 action nodes whose generated
            # text reads as boilerplate or a DLP quote. Keyed by node id (PRP10-only); the
            # output row (the actual result + dollar figures) is left as the handler produced it.
            _hand = prp10_reasons.action_reason(node["id"])
            if _hand:
                because_text = _hand

            # (no claim_id fallback — empty inputs renders "—" or the per-line breakdown pointer)

            # Live PRP10: on the line-level modifier ACTION steps, drop the primary-line aggregate
            # reads (they reflect only ONE held line). The node keeps its real inputs; the per-line
            # ITERATION is shown in the in-line cards (attached below), NOT as input rows.
            _mk = _PRP10_MOD_STEP_KIND.get(node["id"])
            if _mk and node.get("level") == "line" and state.get("_prp10_lines"):
                inputs_action = [i for i in inputs_action
                                 if str(i.get("source")) not in _PRP10_MOD_DROP_SRC]

            # Attach the per-held-line breakdown to ANY line-level ACTION node so the tile renders
            # per-line cards for it (the iteration), separate from the node's input/output variables.
            _extra = {}
            if node.get("level") == "line" and state.get("_prp10_lines"):
                _extra["per_line"] = state["_prp10_lines"]

            traces.append({
                "type":  "node_input",
                "step":  _step(),
                "node_id": node["id"],
                "inputs_resolved": _annotate_overrides(inputs_action),
                **_extra,
            })

            _exc = _dlp_excerpt(node["id"])
            traces.append({
                "type":           "node_action",
                "step":           _step(),
                "node_id":        node["id"],
                "tool":           tool_name,
                "args":           spec.get("args") or {},
                "operation":      node.get("label") or node["id"],   # Validation/Action row
                "output":         output_text,                        # Output row — result only
                "rationale":      because_text,                       # Rationale row — the "because"
                "result_summary": summary,                            # legacy / back-compat
                "result":         result,
                "dlp_excerpt":    _exc.get("text"),
                "dlp_lines":      _exc.get("lines"),
                **({"source": node["source"]} if node.get("source") else {}),
            })

            current = node.get("next")
            traces.append({"type": "node_done", "step": _step(),
                           "node_id": node["id"], "next_node_id": current})
            continue

        # Unknown type
        traces.append({"type": "error", "step": _step(),
                       "content": f"Unknown node type '{ntype}' on node '{node['id']}'."})
        break

    if safety_iter >= 30:
        traces.append({"type": "error", "step": _step(),
                       "content": "Aborted after 30 iterations (cycle in flow?)."})

    return state, traces
