"""
AUH12 Supervisor — the brain of the PoC.

Loop pattern (lifted from DataOps profiling_supervisor):
  Turn 1     : tool_choice="none" -> forced thinking trace
  Turn 2..N  : tool_choice="auto" -> the LLM picks tools
  After each tool batch (when not yet complete) -> a reflection turn
  Terminates on declare_complete or after MAX_TURNS

Deterministic fallback runs the same logical flow without an LLM, so the
PoC still demos when Foundry is unreachable.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from typing import Any, Dict, List, Tuple

import httpx
from dotenv import load_dotenv

from agent import auh12_tools as tools
from agent import mock_systems as mocks


# ---- Azure OpenAI endpoint (read from .env) ----------------------------------

_DEFAULT_ENDPOINT = "https://agentdataops.services.ai.azure.com"
_DEFAULT_API_VER  = "2024-12-01-preview"
MAX_TURNS = 12


# ---- System prompt -----------------------------------------------------------

SYSTEM_PROMPT = """You are the AUH12 Resolution Brain — an autonomous claims examiner agent.

You receive a claim that has been pended with hold code AUH12 (Authorization Not Found). Your job is to decide ONE outcome:
  - linked     : you found a valid authorization and linked it
  - overridden : an exception applies (Cigna pricing, vendor on auth-exception list, ER rev codes)
  - routed     : the claim must be routed to clinical review or an ancillary pool
  - denied     : no valid auth and no exception applies

DECISION ORDER (do not skip steps):

  1. cigna_check FIRST. If is_cigna_priced=true, the entire AUH12 flow is short-circuited:
       call route_or_deny(action="route", code="Cigna pricing pool",
                          reason="CGD01/CGI03/CI482 detected — Cigna-priced claim")
       then declare_complete(final_disposition="routed").

  2. Otherwise, lookup_member_auths to retrieve all auths for the member.

  3. For each auth that looks plausible (vendor matches, dates near DOS, status not closed-with-zero-counters),
     call referral_match to apply the AUH12 link rules:
        - DOS within auth window
        - vendor / triplet match
        - counters_remaining > 0
        - referral_type compatible with claim form

  4. If any referral_match returns can_link=true:
       call link_referral with that (claim_id, auth_id)
       then declare_complete(final_disposition="linked").

  5. If no auth links, call auth_exception_lookup. If exception_found=true:
       call route_or_deny(action="override", code="AUTH-EXCEPTION",
                          reason="Vendor on regional Auth Exception List")
       then declare_complete(final_disposition="overridden").

  6. Otherwise, deny:
       call route_or_deny(action="deny", code="AUD02" if contracted else "AUD01",
                          reason="No matching authorization and no exception applies")
       then declare_complete(final_disposition="denied").

REASONING QUALITY:
  - In every tool call's `reasoning` field, state in one sentence why you are calling it now.
  - Be specific about claim_id, auth numbers, dates, and counters.
  - When a match fails, name the field that blocked it.
  - When an action is applied, summarise it in plain English.
"""


# ---- API call helper ---------------------------------------------------------

async def _call_api(client: httpx.AsyncClient, messages: List[Dict],
                    tool_choice: str, api_key: str, model: str,
                    base_url: str = _DEFAULT_ENDPOINT, api_ver: str = _DEFAULT_API_VER) -> Dict:
    url = f"{base_url.rstrip('/')}/openai/deployments/{model}/chat/completions?api-version={api_ver}"
    resp = await client.post(
        url,
        headers={"api-key": api_key, "Content-Type": "application/json"},
        json={
            "messages":              messages,
            "tools":                 tools.AUH12_TOOLS_SCHEMA,
            "tool_choice":           tool_choice,
            "max_completion_tokens": 1500,
        },
    )
    if resp.status_code != 200:
        raise RuntimeError(f"Foundry API {resp.status_code}: {resp.text[:300]}")
    return resp.json()["choices"][0]


# ---- Tool dispatch -----------------------------------------------------------

def _dispatch_tool(fn_name: str, fn_args: Dict, state: Dict) -> Dict:
    reasoning = fn_args.pop("reasoning", "") if "reasoning" in fn_args else ""

    if fn_name == "cigna_check":
        return tools.tool_cigna_check(fn_args["claim_id"], reasoning, state)
    if fn_name == "lookup_member_auths":
        return tools.tool_lookup_member_auths(fn_args["member_id"], reasoning, state)
    if fn_name == "auth_exception_lookup":
        return tools.tool_auth_exception_lookup(fn_args["claim_id"], reasoning, state)
    if fn_name == "referral_match":
        return tools.tool_referral_match(fn_args["claim_id"], fn_args["auth_id"], reasoning, state)
    if fn_name == "link_referral":
        return tools.tool_link_referral(fn_args["claim_id"], fn_args["auth_id"], reasoning, state)
    if fn_name == "route_or_deny":
        return tools.tool_route_or_deny(
            fn_args["claim_id"], fn_args["action"], fn_args["code"],
            fn_args["reason"], reasoning, state,
        )
    if fn_name == "declare_complete":
        return tools.tool_declare_complete(
            fn_args["final_disposition"], fn_args["summary"], state,
        )
    return {"error": f"Unknown tool: {fn_name}"}


def _summarize_result(fn_name: str, result: Dict) -> str:
    if fn_name == "cigna_check":
        return f"Cigna={result.get('is_cigna_priced')}, flags={result.get('matched_flags')}"
    if fn_name == "lookup_member_auths":
        return f"{result.get('auth_count', 0)} auth(s) on file for {result.get('member_id')}"
    if fn_name == "auth_exception_lookup":
        return ("Exception MATCH: " + (result.get('service_category') or '')) if result.get('exception_found') else "No exception match"
    if fn_name == "referral_match":
        return f"can_link={result.get('can_link')}, blocks={result.get('blocks', [])}"
    if fn_name == "link_referral":
        return result.get("summary", "Link applied")
    if fn_name == "route_or_deny":
        return result.get("summary", f"{result.get('action')} {result.get('code')}")
    if fn_name == "declare_complete":
        return f"DONE: {result.get('final_disposition')}"
    return json.dumps(result)[:120]


# ---- Main supervisor loop (LLM-driven) ---------------------------------------

async def run_auh12_agent(claim_id: str) -> Tuple[Dict, List[Dict]]:
    """
    Returns (state, traces). traces entries:
      {"type": "thinking",  "content": str, "step": int}
      {"type": "tool_call", "tool": str, "reasoning": str, "result_summary": str, "result": dict, "step": int}
      {"type": "complete",  "final_disposition": str, "summary": str, "step": int}
      {"type": "error",     "content": str, "step": int}
    """
    load_dotenv(override=False)

    api_key  = os.environ.get("AZURE_OPENAI_API_KEY", "")
    model    = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
    base_url = os.environ.get("AZURE_OPENAI_ENDPOINT", _DEFAULT_ENDPOINT)
    api_ver  = os.environ.get("AZURE_OPENAI_API_VERSION", _DEFAULT_API_VER)

    state: Dict[str, Any] = {"done": False, "claim_id": claim_id}
    traces: List[Dict] = []
    step = 0

    def _step() -> int:
        nonlocal step; step += 1; return step

    claim = mocks.get_claim(claim_id)
    if not claim:
        traces.append({"type": "error", "content": f"Claim {claim_id} not found in mock data.", "step": _step()})
        return state, traces

    state["claim"] = claim

    # Without an API key, run the deterministic fallback and stub the trace as if it came from the LLM
    if not api_key:
        logging.warning("[AUH12 Agent] FALLBACK: AZURE_OPENAI_API_KEY not set — running deterministic fallback")
        traces.append({
            "type": "thinking", "step": _step(),
            "content": "⚠ FALLBACK: Azure OpenAI key not configured — running deterministic rule-based fallback. Set AZURE_OPENAI_API_KEY in backend/.env to enable the live agent.",
        })
        return _run_deterministic_fallback(claim_id, state, traces, _step)

    user_brief = (
        f"Claim {claim['claim_number']} ({claim_id}) is pended with AUH12.\n"
        f"  Form: {claim.get('claim_form')}  |  Region: {claim.get('region')}  |  LOB: {claim.get('lob')}\n"
        f"  Member: {claim.get('member_name')} ({claim.get('member_id')})  DOS: {claim.get('dos_from')}\n"
        f"  Vendor: {claim.get('vendor_name')} ({claim.get('vendor_id')})  POS: {claim.get('pos_code')}\n"
        f"  Service: CPT {claim.get('line_cpt')}  charge ${claim.get('line_charge')}\n"
        f"  Hold codes: {claim.get('hold_codes')}\n"
        f"  Info codes: {claim.get('info_codes')}\n\n"
        f"Apply the AUH12 decision order. Think first, then act."
    )

    messages: List[Dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user",   "content": user_brief},
    ]

    try:
        async with httpx.AsyncClient(timeout=120) as client:
            # Forced thinking turn
            choice = await _call_api(client, messages, "none", api_key, model, base_url, api_ver)
            msg = choice["message"]
            think = (msg.get("content") or "").strip()
            if think:
                traces.append({"type": "thinking", "content": think, "step": _step()})
            messages.append(msg)

            # Tool-call turns
            for _ in range(MAX_TURNS):
                if state.get("done"):
                    break

                choice = await _call_api(client, messages, "auto", api_key, model, base_url, api_ver)
                msg = choice["message"]
                messages.append(msg)
                tool_calls = msg.get("tool_calls") or []

                if tool_calls:
                    ran_action = False
                    for tc in tool_calls:
                        fn_name = tc["function"]["name"]
                        fn_args = json.loads(tc["function"]["arguments"])
                        reasoning_text = fn_args.get("reasoning", "")

                        result = _dispatch_tool(fn_name, dict(fn_args), state)

                        traces.append({
                            "type":           "tool_call",
                            "tool":           fn_name,
                            "args":           {k: v for k, v in fn_args.items() if k != "reasoning"},
                            "reasoning":      reasoning_text,
                            "result_summary": _summarize_result(fn_name, result),
                            "result":         result,
                            "step":           _step(),
                        })

                        messages.append({
                            "role":         "tool",
                            "tool_call_id": tc["id"],
                            "content":      json.dumps(result),
                        })

                        if fn_name in tools.ACTION_TOOLS:
                            ran_action = True

                    # Reflection turn after action tools (helps the LLM call declare_complete)
                    if ran_action and not state.get("done"):
                        r_choice = await _call_api(client, messages, "none", api_key, model, base_url, api_ver)
                        r_msg = r_choice["message"]
                        reflect = (r_msg.get("content") or "").strip()
                        if reflect:
                            traces.append({"type": "thinking", "content": reflect, "step": _step()})
                        messages.append(r_msg)

                elif choice.get("finish_reason") == "stop":
                    final_text = (msg.get("content") or "").strip()
                    if final_text:
                        traces.append({"type": "thinking", "content": final_text, "step": _step()})
                    state["done"] = True
                    break

    except Exception as e:
        logging.warning("[AUH12 Agent] FALLBACK: Azure OpenAI call failed (%s) — switching to deterministic fallback", e)
        traces.append({"type": "error", "step": _step(),
                       "content": f"⚠ FALLBACK: Azure OpenAI call failed ({str(e)[:120]}). Switching to deterministic rule-based fallback."})
        # Reset partial state so the fallback runs cleanly
        state.pop("done", None)
        return _run_deterministic_fallback(claim_id, state, traces, _step)

    traces.append({
        "type":              "complete",
        "step":              _step(),
        "final_disposition": state.get("final_disposition", "unknown"),
        "summary":           state.get("final_summary",
                                       (state.get("outcome") or {}).get("summary", "Run finished.")),
    })
    return state, traces


# ---- Deterministic fallback (no LLM) ----------------------------------------

def _emit_thinking(traces: List[Dict], step_fn, text: str) -> None:
    traces.append({"type": "thinking", "step": step_fn(), "content": text})


def _emit_tool(traces: List[Dict], step_fn, name: str, args: Dict, reasoning: str, result: Dict) -> None:
    traces.append({
        "type":           "tool_call",
        "tool":           name,
        "args":           args,
        "reasoning":      reasoning,
        "result_summary": _summarize_result(name, result),
        "result":         result,
        "step":           step_fn(),
    })


def _run_deterministic_fallback(claim_id: str, state: Dict, traces: List[Dict], step_fn) -> Tuple[Dict, List[Dict]]:
    claim = state.get("claim") or mocks.get_claim(claim_id)

    _emit_thinking(traces, step_fn,
                   f"Examining claim {claim['claim_number']} pended with AUH12. "
                   "Applying the DLP decision order: Cigna check first, then lookup auths, "
                   "then match, then exception list, then deny.")

    # Step 1 — Cigna
    r = tools.tool_cigna_check(claim_id, "Always check Cigna pricing flags first.", state)
    _emit_tool(traces, step_fn, "cigna_check", {"claim_id": claim_id},
               "Always check Cigna pricing flags first.", r)

    if r.get("is_cigna_priced"):
        _emit_thinking(traces, step_fn,
                       f"Cigna flags {r.get('matched_flags')} present. Skipping auth lookup, routing to Cigna pricing pool.")
        action = tools.tool_route_or_deny(
            claim_id, "route", "Cigna pricing pool",
            f"Cigna pricing flag(s) {r.get('matched_flags')} detected — claim is Cigna-priced.",
            "Cigna detected -> route", state)
        _emit_tool(traces, step_fn, "route_or_deny",
                   {"claim_id": claim_id, "action": "route", "code": "Cigna pricing pool"},
                   "Cigna detected -> route", action)
        done = tools.tool_declare_complete(
            "routed",
            f"Routed to Cigna pricing pool ({', '.join(r.get('matched_flags', []))} present). AUH12 cleared via Cigna sub-task.",
            state)
        _emit_tool(traces, step_fn, "declare_complete", {"final_disposition": "routed"},
                   "Done.", done)
        traces.append({"type": "complete", "step": step_fn(),
                       "final_disposition": "routed", "summary": state["final_summary"]})
        return state, traces

    # Step 2 — Member auths
    r = tools.tool_lookup_member_auths(
        claim["member_id"], "Pull all auths on file for the member.", state)
    _emit_tool(traces, step_fn, "lookup_member_auths", {"member_id": claim["member_id"]},
               "Pull all auths on file for the member.", r)

    auths = state.get("member_auths") or []
    linked_auth_id = None

    if auths:
        _emit_thinking(traces, step_fn,
                       f"Found {len(auths)} auth(s) for member {claim['member_id']}. "
                       "Running link-rules against each.")

        for a in auths:
            mr = tools.tool_referral_match(claim_id, a["auth_id"],
                                          f"Test if auth {a['auth_id']} links to {claim_id}.", state)
            _emit_tool(traces, step_fn, "referral_match",
                       {"claim_id": claim_id, "auth_id": a["auth_id"]},
                       f"Test if {a['auth_id']} links.", mr)
            if mr.get("can_link"):
                linked_auth_id = a["auth_id"]
                break

    if linked_auth_id:
        _emit_thinking(traces, step_fn,
                       f"Auth {linked_auth_id} satisfies all link rules. Applying link.")
        action = tools.tool_link_referral(claim_id, linked_auth_id,
                                          "All link-rules pass. Link.", state)
        _emit_tool(traces, step_fn, "link_referral",
                   {"claim_id": claim_id, "auth_id": linked_auth_id},
                   "All link-rules pass. Link.", action)
        done = tools.tool_declare_complete(
            "linked",
            f"Linked auth {linked_auth_id} to claim {claim['claim_number']}. AUH12 + service-line denials resolved.",
            state)
        _emit_tool(traces, step_fn, "declare_complete", {"final_disposition": "linked"},
                   "Done.", done)
        traces.append({"type": "complete", "step": step_fn(),
                       "final_disposition": "linked", "summary": state["final_summary"]})
        return state, traces

    # Step 3 — Exception list
    r = tools.tool_auth_exception_lookup(claim_id, "No auth linked. Check Auth Exception List.", state)
    _emit_tool(traces, step_fn, "auth_exception_lookup", {"claim_id": claim_id},
               "No auth linked. Check Auth Exception List.", r)

    if r.get("exception_found"):
        action = tools.tool_route_or_deny(
            claim_id, "override", "AUTH-EXCEPTION",
            f"Vendor on {claim.get('region')} Auth Exception List ({r.get('service_category')}).",
            "Exception applies -> override.", state)
        _emit_tool(traces, step_fn, "route_or_deny",
                   {"claim_id": claim_id, "action": "override", "code": "AUTH-EXCEPTION"},
                   "Exception applies -> override.", action)
        done = tools.tool_declare_complete(
            "overridden",
            f"Auth requirement overridden — vendor on Auth Exception List under '{r.get('service_category')}'.",
            state)
        _emit_tool(traces, step_fn, "declare_complete", {"final_disposition": "overridden"},
                   "Done.", done)
        traces.append({"type": "complete", "step": step_fn(),
                       "final_disposition": "overridden", "summary": state["final_summary"]})
        return state, traces

    # Step 4 — Deny
    provider = mocks.get_provider(claim.get("provider_id", ""))
    contracted = (provider or {}).get("contracted_status", "") == "Contracted"
    deny_code = "AUD02" if contracted else "AUD01"

    action = tools.tool_route_or_deny(
        claim_id, "deny", deny_code,
        f"No matching authorization and no exception. Provider {('contracted' if contracted else 'non-contracted')}.",
        f"No options left -> deny {deny_code}.", state)
    _emit_tool(traces, step_fn, "route_or_deny",
               {"claim_id": claim_id, "action": "deny", "code": deny_code},
               f"No options left -> deny {deny_code}.", action)
    done = tools.tool_declare_complete(
        "denied",
        f"Denied with {deny_code} — no matching auth and no exception applies.",
        state)
    _emit_tool(traces, step_fn, "declare_complete", {"final_disposition": "denied"},
               "Done.", done)
    traces.append({"type": "complete", "step": step_fn(),
                   "final_disposition": "denied", "summary": state["final_summary"]})
    return state, traces
