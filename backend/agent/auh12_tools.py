"""
AUH12 toolset.

Six deterministic tools the supervisor can call. Every gate that the DLP
treats as a hard rule (Cigna flags, referral matching math, exception
list lookups) is implemented as plain Python — no LLM judgement on
auditable rules.

Each tool returns a JSON-serialisable dict. The supervisor accumulates
findings into a shared `state` dict.
"""
from __future__ import annotations

from typing import Dict, List

from agent import mock_systems as mocks


# -- Cigna pricing flag set (per AUH12 DLP) ------------------------------------
CIGNA_FLAGS = {"CGD01", "CGI03", "CI482"}


# ---- Tool 1: Cigna check -----------------------------------------------------

def tool_cigna_check(claim_id: str, reasoning: str, state: Dict) -> Dict:
    """Deterministic: any of CGD01 / CGI03 / CI482 in info_codes -> Cigna path."""
    claim = mocks.get_claim(claim_id)
    if not claim:
        return {"error": f"Claim {claim_id} not found"}

    info_codes = claim.get("info_codes", []) or []
    matches = sorted(set(info_codes) & CIGNA_FLAGS)
    is_cigna = len(matches) > 0

    state["cigna"] = {"is_cigna_priced": is_cigna, "matched_flags": matches, "info_codes": info_codes}
    return {
        "is_cigna_priced": is_cigna,
        "matched_flags":   matches,
        "info_codes_seen": info_codes,
        "interpretation":  ("Cigna pricing flag present — switch to Cigna no-auth task."
                            if is_cigna else
                            "No Cigna pricing flag — continue with normal AUH12 flow."),
    }


# ---- Tool 2: Lookup member authorizations ------------------------------------

def tool_lookup_member_auths(member_id: str, reasoning: str, state: Dict) -> Dict:
    """Pulls all authorizations on file for a member."""
    auths = mocks.get_member_authorizations(member_id)
    state["member_auths"] = auths
    summary = [
        {
            "auth_id":            a["auth_id"],
            "auth_number":        a["auth_number"],
            "vendor_id":          a["vendor_id"],
            "auth_status":        a["auth_status"],
            "dates":              f"{a['auth_start_date']} -> {a['auth_end_date']}",
            "counters_remaining": a["counters_remaining"],
            "referral_type":      a["referral_type"],
        }
        for a in auths
    ]
    return {"member_id": member_id, "auth_count": len(auths), "auths": summary}


# ---- Tool 3: Auth Exception List lookup --------------------------------------

def tool_auth_exception_lookup(claim_id: str, reasoning: str, state: Dict) -> Dict:
    """Vendor + region check against the Auth Exception List SharePoint."""
    claim = mocks.get_claim(claim_id)
    if not claim:
        return {"error": f"Claim {claim_id} not found"}

    vendor_name = claim.get("vendor_name", "")
    region      = claim.get("region", "")
    hit = mocks.lookup_auth_exception(vendor_name, region)

    state["exception_match"] = hit
    if hit:
        return {
            "vendor_name":      vendor_name,
            "region":           region,
            "exception_found":  True,
            "service_category": hit.get("service_category"),
            "interpretation":   f"Vendor '{vendor_name}' is on the {region} Auth Exception List "
                                f"under '{hit.get('service_category')}'. Override auth requirement.",
        }
    return {
        "vendor_name":     vendor_name,
        "region":          region,
        "exception_found": False,
        "interpretation":  f"Vendor '{vendor_name}' is not on the {region} Auth Exception List.",
    }


# ---- Tool 4: Referral match --------------------------------------------------

def _check_match(claim: Dict, auth: Dict) -> Dict:
    """Apply the AUH12 link-rules to a (claim, auth) pair."""
    reasons: List[str] = []
    blocks:  List[str] = []

    # Member match (already filtered upstream, but defensive)
    if claim.get("member_id") != auth.get("member_id"):
        blocks.append("Member mismatch")

    # DOS in window
    dos = mocks.parse_date(claim.get("dos_from", ""))
    s = mocks.parse_date(auth.get("auth_start_date", ""))
    e = mocks.parse_date(auth.get("auth_end_date", ""))
    if dos and s and e and (s <= dos <= e):
        reasons.append(f"DOS {dos} within auth window {s} -> {e}")
    else:
        blocks.append(f"DOS {dos} not within auth window {s} -> {e}")

    # Vendor / triplet match
    if claim.get("vendor_id") == auth.get("vendor_id"):
        reasons.append(f"Vendor match ({claim.get('vendor_id')})")
    else:
        blocks.append(f"Vendor mismatch (claim={claim.get('vendor_id')}, auth={auth.get('vendor_id')})")

    # Counters remaining
    cr = int(auth.get("counters_remaining") or 0)
    if cr > 0:
        reasons.append(f"{cr} counter(s) remaining")
    else:
        blocks.append("No counters remaining")

    # Auth status
    status = auth.get("auth_status", "")
    if status in ("Authorized", "Denied", "Closed") and cr > 0:
        reasons.append(f"Auth status '{status}' acceptable")
    elif status == "Closed" and cr <= 0:
        blocks.append(f"Auth status '{status}' with no counters")

    # CPT-on-auth (preferred but not required)
    line_cpt = str(claim.get("line_cpt", "")).strip()
    auth_cpts = auth.get("authorized_cpts", []) or []
    if line_cpt and auth_cpts and line_cpt in auth_cpts:
        reasons.append(f"Billed CPT {line_cpt} authorized")
    elif line_cpt and auth_cpts and line_cpt not in auth_cpts:
        reasons.append(f"Billed CPT {line_cpt} not on auth — link will require lower-of-rate adjustment")

    return {"can_link": not blocks, "reasons": reasons, "blocks": blocks}


def tool_referral_match(claim_id: str, auth_id: str, reasoning: str, state: Dict) -> Dict:
    """Run the AUH12 link-rules against a specific (claim, auth) pair."""
    claim = mocks.get_claim(claim_id)
    auth  = mocks.get_auth(auth_id)
    if not claim:
        return {"error": f"Claim {claim_id} not found"}
    if not auth:
        return {"error": f"Auth {auth_id} not found"}

    result = _check_match(claim, auth)
    result.update({"claim_id": claim_id, "auth_id": auth_id})

    state.setdefault("match_attempts", []).append(result)
    return result


# ---- Tool 5: Link referral (action) ------------------------------------------

def tool_link_referral(claim_id: str, auth_id: str, reasoning: str, state: Dict) -> Dict:
    """Action: link an auth to a claim and clear AUH12 + service-line BED03/BED08."""
    claim = mocks.get_claim(claim_id)
    auth  = mocks.get_auth(auth_id)
    if not claim or not auth:
        return {"error": "Claim or Auth not found"}

    # Re-verify before acting (defensive)
    check = _check_match(claim, auth)
    if not check["can_link"]:
        return {"linked": False, "reason": "Pre-link check failed", "blocks": check["blocks"]}

    cleared = [c for c in (claim.get("hold_codes") or []) if c in ("AUH12", "BED03", "BED08")]
    state["outcome"] = {
        "action":          "link_referral",
        "claim_id":        claim_id,
        "auth_id":         auth_id,
        "auth_number":     auth.get("auth_number"),
        "codes_cleared":   cleared,
        "summary":         f"Linked {auth.get('auth_number')} to {claim.get('claim_number')}. "
                           f"AUH12 + service-line denials resolved.",
    }
    return state["outcome"]


# ---- Tool 6: Route or deny (action) ------------------------------------------

def tool_route_or_deny(claim_id: str, action: str, code: str, reason: str,
                      reasoning: str, state: Dict) -> Dict:
    """
    Generic terminal action.
      action = 'route'    -> pool routing (e.g., Cigna pricing pool, AUH18 CR)
      action = 'deny'     -> apply a denial code (e.g., AUD01 / AUD02)
      action = 'override' -> override auth requirement (set adj-options in-network flag)
    """
    claim = mocks.get_claim(claim_id)
    if not claim:
        return {"error": f"Claim {claim_id} not found"}

    state["outcome"] = {
        "action":      action,
        "claim_id":    claim_id,
        "code":        code,
        "reason":      reason,
        "summary":     f"{action.title()} applied: {code} ({reason}).",
    }
    return state["outcome"]


# ---- Tool 7: Declare complete ------------------------------------------------

def tool_declare_complete(final_disposition: str, summary: str, state: Dict) -> Dict:
    """Terminal: tell the supervisor we are done."""
    state["done"]              = True
    state["final_disposition"] = final_disposition
    state["final_summary"]     = summary
    return {"done": True, "final_disposition": final_disposition, "summary": summary}


# -- Tool registry & schema (OpenAI / Foundry tool-calling format) -------------

TOOL_MAP = {
    "cigna_check":           tool_cigna_check,
    "lookup_member_auths":   tool_lookup_member_auths,
    "auth_exception_lookup": tool_auth_exception_lookup,
    "referral_match":        tool_referral_match,
    "link_referral":         tool_link_referral,
    "route_or_deny":         tool_route_or_deny,
    "declare_complete":      tool_declare_complete,
}


AUH12_TOOLS_SCHEMA = [
    {"type": "function", "function": {
        "name": "cigna_check",
        "description": "Check if the claim has any Cigna pricing flag (CGD01 / CGI03 / CI482). Always call this FIRST.",
        "parameters": {
            "type": "object",
            "properties": {
                "claim_id":  {"type": "string"},
                "reasoning": {"type": "string", "description": "Why you are calling this tool."},
            },
            "required": ["claim_id", "reasoning"],
        },
    }},
    {"type": "function", "function": {
        "name": "lookup_member_auths",
        "description": "Pull all authorizations on file for a member from Tapestry.",
        "parameters": {
            "type": "object",
            "properties": {
                "member_id": {"type": "string"},
                "reasoning": {"type": "string"},
            },
            "required": ["member_id", "reasoning"],
        },
    }},
    {"type": "function", "function": {
        "name": "auth_exception_lookup",
        "description": "Check the Auth Exception List SharePoint for a vendor + region match.",
        "parameters": {
            "type": "object",
            "properties": {
                "claim_id":  {"type": "string"},
                "reasoning": {"type": "string"},
            },
            "required": ["claim_id", "reasoning"],
        },
    }},
    {"type": "function", "function": {
        "name": "referral_match",
        "description": "Run the AUH12 link-rules against a (claim, auth) pair. Returns can_link + reasons + blocks.",
        "parameters": {
            "type": "object",
            "properties": {
                "claim_id":  {"type": "string"},
                "auth_id":   {"type": "string"},
                "reasoning": {"type": "string"},
            },
            "required": ["claim_id", "auth_id", "reasoning"],
        },
    }},
    {"type": "function", "function": {
        "name": "link_referral",
        "description": "Action — link an auth to a claim. Clears AUH12 and service-line denials. Only call after referral_match returns can_link=true.",
        "parameters": {
            "type": "object",
            "properties": {
                "claim_id":  {"type": "string"},
                "auth_id":   {"type": "string"},
                "reasoning": {"type": "string"},
            },
            "required": ["claim_id", "auth_id", "reasoning"],
        },
    }},
    {"type": "function", "function": {
        "name": "route_or_deny",
        "description": "Action — route to a downstream pool, deny with a code, or override the auth requirement.",
        "parameters": {
            "type": "object",
            "properties": {
                "claim_id":  {"type": "string"},
                "action":    {"type": "string", "enum": ["route", "deny", "override"]},
                "code":      {"type": "string", "description": "Routing pool code (e.g. AUH18, CLP06) or denial code (AUD01 / AUD02) or override reason flag."},
                "reason":    {"type": "string"},
                "reasoning": {"type": "string"},
            },
            "required": ["claim_id", "action", "code", "reason", "reasoning"],
        },
    }},
    {"type": "function", "function": {
        "name": "declare_complete",
        "description": "Final tool — call this when you have applied an action and are done. final_disposition is one of: linked, overridden, routed, denied.",
        "parameters": {
            "type": "object",
            "properties": {
                "final_disposition": {"type": "string", "enum": ["linked", "overridden", "routed", "denied"]},
                "summary":           {"type": "string", "description": "One-sentence summary of what you did and why."},
            },
            "required": ["final_disposition", "summary"],
        },
    }},
]


# Tools that modify outcome state — supervisor uses this to know the run is "near complete"
ACTION_TOOLS = {"link_referral", "route_or_deny"}
