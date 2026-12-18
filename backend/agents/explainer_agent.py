"""
Explainer — turns the deterministic per-step facts + verbatim DLP excerpts into fluent,
human-readable "agent chatter": a short narrative per step PLUS a holistic walk narrative
explaining WHY the claim routed where it did.

Grounding contract: the LLM is handed the REAL checked values + the VERBATIM, line-cited DLP
excerpts and is instructed to use ONLY those — never to invent a quote, number, or rule. So
the narrative is fluent but cannot fabricate facts; the excerpts/values come from the engine.

This is a PRESENTATION layer invoked by the API *after* the walk — it is NOT part of
`orchestrate_claim`. The QA harness calls `orchestrate_claim` directly (LLM disabled), so it
never triggers narration and stays deterministic. One LLM call per claim, cached in-memory.
No LLM key configured -> returns None and the UI shows the deterministic facts+excerpts alone.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional

import httpx

from agents import base as _b

# In-memory cache: hash(claim + executed path + decisions) -> {walk_narrative, steps{node_id:narrative}}
_CACHE: Dict[str, Dict[str, Any]] = {}

# Few-shot examples — teach the STYLE + RULES (importance filtering, per-line pricing, modifiers,
# and a non-pricing outcome so the summary stays DLP-agnostic). The model must use the CURRENT
# claim's facts, never these numbers.
_EXAMPLES = (
    "\n## Examples (learn the STYLE and RULES — do NOT reuse these numbers; use the current claim's facts)\n"
    "EXAMPLE 1 — priced, two held lines; fee schedules missed so the contract's default rule applied:\n"
    "  Facts: Commercial external-vendor claim EX-1 with line-level manual-pricing holds on line 2 "
    "(E0250 RT, billed $400, 1 unit) and line 3 (E0250 LT, billed $400, 1 unit). Contract found, "
    "matched, effective. Prior auth required and found (AUTH123). governing_rule = 'Percent of Billed'. "
    "pricing_methods_tried_in_order = [CMS DME Fee Schedule -> miss (E0250 not on the DMEPOS schedule); "
    "CMS physician fee schedule -> miss (listed but not payable, procedure status 'X'); contract "
    "default -> pay 80% of billed]. Modifiers RT/LT not listed for the region -> 100%. Deductible $0, "
    "coinsurance 0%.\n"
    "  Good walk_narrative: \"Claim EX-1 was a Commercial external-vendor claim with line-level "
    "manual-pricing holds on two service lines, so only those held lines were manually priced. The "
    "provider contract was found, matched the claim, and was effective for the date of service, and it "
    "required prior authorization, which was verified (AUTH123). Neither Medicare fee schedule produced "
    "a price — E0250 was not on the CMS DME (DMEPOS) fee schedule, and although it appeared on the "
    "physician fee schedule it was marked not payable (procedure status 'X') — so the contract's own "
    "default rule governed: pay 80% of the billed charge. Per held line — line 2 (E0250 RT): $400 "
    "billed x 80% = $320, and RT was not listed for the region so it paid in full with no reduction; "
    "line 3 (E0250 LT): $400 x 80% = $320, LT likewise paid in full. Total allowed $640. With a $0 "
    "deductible and 0% coinsurance, the claim priced at $640 allowed, $0 member cost share, and $640 "
    "payable.\"\n"
    "EXAMPLE 2 — denied (non-pricing outcome; shows DLP-agnostic + skipping untaken gates):\n"
    "  Facts: claim EX-2; the CDID required prior authorization for the held service, but no matching "
    "authorization was on file.\n"
    "  Good walk_narrative: \"Claim EX-2 required prior authorization for the held service, but no "
    "matching authorization was on file, so the service line was denied with PRD08. No pricing was "
    "performed.\"\n"
    "Note: the examples name ONLY the decisive steps (path taken, contract, coverage/method, auth, "
    "pricing, modifiers, outcome) and NEVER list gates that did not fire (e.g. 'not an encounter').\n"
)

_SYSTEM = (
    "You are a claims examiner writing the 'Why this outcome' summary for a health claim processed "
    "through an automated desk-level procedure (DLP). You are given the claim, the ordered steps the "
    "engine took (with the real values checked and verbatim DLP excerpts), and — when the claim was "
    "priced — a per-held-line breakdown. The procedure may be ANY DLP (pricing, authorization, "
    "coordination of benefits, routing, etc.); do NOT assume it is a pricing claim unless the steps "
    "show pricing.\n\n"
    "Write a clear, confident summary a reviewer can trust. RULES:\n"
    "1. FAITHFUL: use ONLY the values and DLP excerpts provided. NEVER invent a number, code, rate, "
    "rule, or identifier. Refer to the claim by the identifier given (claim_ref).\n"
    "2. IMPORTANT STEPS ONLY: summarize the decisions/actions that ACTUALLY determined the outcome — "
    "the path taken and why it priced / denied / routed. Do NOT list gate checks that were not "
    "applicable or did not change the outcome (e.g. 'not an encounter', 'no CLP23', 'not Choice "
    "Products', 'no CP137'). Mention a gate ONLY if it changed the path.\n"
    "3. GOVERNING RULE — name it, in full: whatever authority actually decided the outcome (a "
    "contract/CDID provision, a fee schedule, an authorization requirement, a benefit provision, a "
    "routing rule, etc.), name it explicitly, attribute it to its source, and state its full terms — "
    "the exact rate, percentage, condition, or amount it applied. If that rule was a fallback reached "
    "only after other options were tried, explain IN PLAIN LANGUAGE why each earlier option did not "
    "apply (e.g. 'the item was not on the DMEPOS fee schedule', 'listed but not payable'). Do not "
    "leave the reader guessing which rule governed or on what terms. Naming the rule is NOT the end "
    "of the summary — you must then SHOW it applied and carry through to the final amounts (rules "
    "5-9 below).\n"
    "4. PLAIN LANGUAGE — NO INTERNAL JARGON: write for a reviewer who does not know the engine's "
    "internals. NEVER use internal shorthand, step indices, or ordinal codes such as 'hierarchy 6', "
    "'h6', 'step 4', 'tier 3', or a bare status letter left unexplained. If a supplied fact contains "
    "such a token, translate it — name the real rule/method, and where a code appears say what it "
    "means (e.g. a procedure-status code that means the item is not payable). Convey the ORDER of "
    "attempts in words ('first… then… finally…'), never by a number the reader can't interpret.\n"
    "5. PRICING (only when the steps show pricing): detail EVERY held line separately — for EACH show "
    "the calculation rate/percent x billed x number of units, and ALWAYS state the unit count "
    "explicitly (e.g. '2 units'). Then give the total. Never collapse the lines into one figure.\n"
    "6. MULTIPLE LINES: when more than one line is held/priced, give EACH line individually — its line "
    "number, code, its OWN modifier(s), and its amount. Never collapse to one line or one modifier.\n"
    "7. MODIFIERS: if modifiers were reviewed, state each held line's modifier and its effect (e.g. 'RT "
    "paid at 100% — no reduction'); never mention only one line's modifier.\n"
    "8. OUTCOME: end with the final disposition and the allowed + payable amounts (and member cost "
    "share / benefits when present).\n"
    "9. Be concise — one or two short paragraphs, plain professional English. Concise does NOT mean "
    "stopping early: never drop the numbers.\n"
    "10. COMPLETENESS — run the FULL arc, always: do not end after naming the governing rule. Carry "
    "every summary through to its final outcome. When the claim was priced, the summary MUST include, "
    "after the rule, the calculation for EACH held line (with that line's own modifier), the total, "
    "and the final disposition with allowed / member cost share / payable amounts. (For a non-pricing "
    "DLP, 'the full arc' simply ends at the final disposition.)\n\n"
    "Respond with ONLY this JSON object (no markdown):\n"
    "{\n"
    '  "walk_narrative": "<the summary, following the rules above>",\n'
    '  "steps": [ {"node_id": "<id>", "narrative": "<1-2 sentences on why this step went the way it did>"} ]\n'
    "}\n"
    + _EXAMPLES
)


def _steps_from_traces(traces: List[Dict]) -> List[Dict[str, Any]]:
    """Extract the ordered decision/action steps (with facts + excerpts) the engine recorded."""
    steps: List[Dict[str, Any]] = []
    for t in traces or []:
        ty = t.get("type")
        if ty == "node_decide":
            steps.append({
                "node_id": t.get("node_id"),
                "label": t.get("node_label") or t.get("node_id"),
                "kind": "decision",
                "outcome": t.get("decision"),
                "facts": t.get("rationale"),
                "dlp_excerpt": t.get("dlp_excerpt"),
                "dlp_lines": t.get("dlp_lines"),
            })
        elif ty == "node_action":
            steps.append({
                "node_id": t.get("node_id"),
                "label": t.get("node_id"),
                "kind": "action",
                "outcome": "performed",
                "facts": t.get("result_summary"),
                "dlp_excerpt": t.get("dlp_excerpt"),
                "dlp_lines": t.get("dlp_lines"),
            })
    return steps


def _key(claim: Dict, steps: List[Dict]) -> str:
    sig = json.dumps({
        "claim": claim.get("claim_id"),
        "path": [(s["node_id"], s.get("outcome")) for s in steps],
    }, sort_keys=True, default=str)
    return hashlib.sha256(sig.encode("utf-8")).hexdigest()[:24]


def _claim_summary(claim: Dict) -> Dict[str, Any]:
    out = {k: claim.get(k) for k in (
        "lob", "region", "member_id", "vendor_id", "provider_name", "line_cpt",
        "modifier_codes", "billed_amount", "pos_code", "contracted", "num_lines",
        "prp10_is_header", "prp10_line_number", "other_pend_codes", "dos_from")}
    # Refer to the claim by its business/Plan reference (e.g. MAS7012), never the raw internal id —
    # so the narrative cannot leak the old claim number.
    out["claim_ref"] = claim.get("new_claim_id") or claim.get("claim_number") or claim.get("claim_id")
    return out


def _held_lines_from_traces(traces: List[Dict]) -> List[Dict[str, Any]]:
    """Per-held-line summary (line/code/modifiers/result) so the narrative can describe EACH held
    line — not just the primary line's modifier. Read from the pricing node's per_line audit."""
    for t in traces or []:
        if t.get("type") != "node_action":
            continue
        pl = (((t.get("result") or {}).get("audit")) or {}).get("per_line")
        if isinstance(pl, list) and pl and isinstance(pl[0], dict) and pl[0].get("line") is not None:
            return [{
                "line": x.get("line"), "code": x.get("cpt"),
                "modifiers": x.get("modifiers") or [],
                "billed": x.get("billed"), "units": x.get("units"),
                # The rule that ULTIMATELY governed this line's price — name it, with its terms.
                "governing_rule": x.get("method"),
                # The pricing methods that were tried, IN ORDER, and what happened for each — plain
                # language, with NO engine step/hierarchy numbers. This lets the summary explain WHY
                # the governing rule applied (e.g. earlier fee schedules missed) without leaking the
                # internal "h4/h5/h6" jargon. Order is conveyed by list position, not a number.
                "pricing_methods_tried_in_order": [
                    {"method": s.get("methodology"), "result": s.get("result")}
                    for s in (x.get("trace") or [])],
                "allowed": x.get("allowed"),
                "modifier_result": "; ".join(
                    f"{s.get('modifier')}: {s.get('note')}" for s in (x.get("modifier_steps") or [])),
            } for x in pl]
    return []


def _user_payload(claim: Dict, steps: List[Dict], disposition: str, allowed: Any,
                  held_lines: Optional[List[Dict]] = None) -> str:
    lines = ["## Claim", json.dumps(_claim_summary(claim), indent=2, default=str),
             f"\n## Final outcome\ndisposition = {disposition}; allowed_amount = {allowed}"]
    if held_lines and len(held_lines) > 1:
        lines.append("\n## Priced lines (the narrative MUST describe EACH line individually — its own "
                     "modifier and result)\n" + json.dumps(held_lines, indent=2, default=str))
    lines.append("\n## Ordered steps the engine took (use these facts + excerpts ONLY)")
    for i, s in enumerate(steps, 1):
        block = [f"\n[{i}] node_id={s['node_id']} ({s['kind']}) — {s['label']}"]
        if s.get("facts"):
            block.append(f"  facts:\n    " + "\n    ".join(str(s["facts"]).splitlines()))
        if s.get("dlp_excerpt"):
            block.append(f"  DLP (lines {s.get('dlp_lines')}): \"{s['dlp_excerpt']}\"")
        lines.append("\n".join(block))
    lines.append("\n\nProduce the JSON now.")
    return "\n".join(lines)


async def _call_llm(system: str, user: str) -> Optional[str]:
    """Azure primary -> Anthropic fallback. Returns raw text or None."""
    if _b._AZURE_KEY:
        try:
            url = (f"{_b._AZURE_BASE.rstrip('/')}/openai/deployments/{_b._AZURE_MODEL}"
                   f"/chat/completions?api-version={_b._AZURE_VER}")
            async with httpx.AsyncClient(timeout=90) as client:
                resp = await client.post(url,
                    headers={"api-key": _b._AZURE_KEY, "Content-Type": "application/json"},
                    json={"messages": [{"role": "system", "content": system},
                                       {"role": "user", "content": user}],
                          # gpt-5.5 is a reasoning model — this budget covers reasoning + the
                          # JSON output; too low and a long (many-step) walk gets truncated.
                          "max_completion_tokens": 16000})
            if resp.status_code == 200:
                return resp.json()["choices"][0]["message"]["content"]
        except Exception:
            pass
    if _b._ANTHROPIC_KEY:
        try:
            import anthropic
            ac = anthropic.AsyncAnthropic(api_key=_b._ANTHROPIC_KEY)
            msg = await ac.messages.create(model="claude-sonnet-4-6", max_tokens=8000,
                                           system=system,
                                           messages=[{"role": "user", "content": user}])
            return msg.content[0].text
        except Exception:
            pass
    return None


def _parse(raw: str) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    s = raw.strip()
    if s.startswith("```"):
        s = s.strip("`")
        s = s[s.find("{"):]
    try:
        start, end = s.find("{"), s.rfind("}")
        return json.loads(s[start:end + 1]) if start >= 0 else None
    except Exception:
        return None


def _money(v: Any) -> str:
    try:
        return f"${float(v):,.2f}"
    except (TypeError, ValueError):
        return str(v)


def _pricing_tail(held: List[Dict], allowed: Any) -> str:
    """A deterministic pricing sentence built from the trace, appended ONLY as a last resort when the
    LLM omits the numbers even after the retry — so a priced claim's summary can never drop the math.
    The LLM remains the author of the narrative; this is a guarantee, not a template."""
    parts = []
    for h in held or []:
        amt = h.get("allowed")
        if amt is None:
            continue
        mods = ", ".join(str(m) for m in (h.get("modifiers") or []))
        code = h.get("code") or ""
        units = h.get("units")
        unit_str = f", {units} unit(s)" if units is not None else ""
        parts.append(f"line {h.get('line')} ({code}{(' ' + mods) if mods else ''}{unit_str}) = {_money(amt)}")
    tail = ("Pricing detail — " + "; ".join(parts)) if parts else ""
    if allowed is not None:
        tail += (("; total allowed " if parts else "Total allowed ") + f"{_money(allowed)}.")
    return tail.strip()


def _pricing_incomplete(narrative: str, allowed: Any, held: List[Dict]) -> bool:
    """True when this is a PRICED claim but the narrative dropped the numbers it must show — the
    total allowed and/or each held line's allowed amount. A reasoning LLM sometimes stops after
    naming the pricing rule; this detects that so we can re-ask. NOT a template — it only decides
    whether the model's own prose is complete enough to accept.

    Not a pricing claim (no allowed amount and no priced lines) -> nothing to enforce."""
    if allowed is None and not held:
        return False
    norm = (narrative or "").replace(",", "")
    low = norm.lower()

    def _missing(amt: Any) -> bool:
        if amt is None:
            return False
        try:
            return f"{float(amt):.2f}" not in norm
        except (TypeError, ValueError):
            return False

    # Total allowed must be stated.
    if _missing(allowed):
        return True
    # Units must be stated for a priced claim whenever the lines carry a unit count.
    if any(h.get("units") is not None for h in (held or [])) and "unit" not in low:
        return True
    # EVERY held line must be detailed: its allowed amount present, and the line named by its own
    # modifier — so two lines that share an amount (e.g. RT vs LT, both $36.87) are shown separately
    # rather than collapsed into one.
    for h in (held or []):
        if _missing(h.get("allowed")):
            return True
        mods = [str(m).strip() for m in (h.get("modifiers") or []) if str(m).strip()]
        if mods and not any(re.search(rf"\b{re.escape(m)}\b", norm, re.I) for m in mods):
            return True
    return False


# Correction appended on the retry when a priced summary came back missing its pricing detail.
_REVISION = (
    "\n\n## REVISION REQUIRED — your previous summary was INCOMPLETE\n"
    "This is a PRICED claim, but your summary stopped after naming the pricing rule and omitted the "
    "pricing detail. Rewrite the ENTIRE summary. After naming the rule it MUST show, for EACH held "
    "line: the code, the number of units, the line's own modifier, and the math (billed x percent = "
    "allowed); then the TOTAL allowed; then the final disposition with allowed, member cost share, "
    "and payable amounts. Do not stop early and do not omit any held line.\n"
)


async def explain_walk(claim: Dict, traces: List[Dict], disposition: str = "",
                       allowed: Any = None) -> Optional[Dict[str, Any]]:
    """Return {'walk_narrative': str, 'steps': {node_id: narrative}} or None.

    None when there are no steps or no LLM key is configured (UI then shows the deterministic
    facts + excerpts alone). Regenerated fresh from the live facts on every run (no cache)."""
    steps = _steps_from_traces(traces)
    if not steps:
        return None
    if not (_b._AZURE_KEY or _b._ANTHROPIC_KEY):
        return None

    held = _held_lines_from_traces(traces)
    user = _user_payload(claim, steps, disposition, allowed, held)
    raw = await _call_llm(_SYSTEM, user)
    parsed = _parse(raw or "")
    if not parsed or "walk_narrative" not in parsed:
        return None

    # Completeness guard: for a priced claim the narrative must carry the per-line numbers + total.
    # If the model stopped early, re-ask ONCE with an explicit correction and keep the better answer.
    # The model still authors the prose — this only rejects an incomplete pricing summary.
    if _pricing_incomplete(parsed.get("walk_narrative", ""), allowed, held):
        raw2 = await _call_llm(_SYSTEM, user + _REVISION)
        parsed2 = _parse(raw2 or "")
        if parsed2 and parsed2.get("walk_narrative"):
            n1, n2 = parsed.get("walk_narrative", ""), parsed2["walk_narrative"]
            if (not _pricing_incomplete(n2, allowed, held)) or len(n2) > len(n1):
                parsed = parsed2
        # Last-resort guarantee: the LLM omitted the pricing numbers twice — append them from the
        # trace so a priced claim's summary can NEVER drop the math (rare; the LLM stays the author).
        if _pricing_incomplete(parsed.get("walk_narrative", ""), allowed, held):
            _tail = _pricing_tail(held, allowed)
            if _tail:
                parsed["walk_narrative"] = (parsed.get("walk_narrative", "").rstrip() + " " + _tail).strip()

    step_map = {}
    for s in parsed.get("steps", []) or []:
        if isinstance(s, dict) and s.get("node_id"):
            step_map[s["node_id"]] = s.get("narrative", "")
    return {"walk_narrative": parsed.get("walk_narrative", ""), "steps": step_map}
