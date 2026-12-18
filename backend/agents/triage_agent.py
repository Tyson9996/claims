"""
Triage & Routing Agent
Reads hold codes, claim type, payer, and LOB from a claim and determines:
  - Which DLP(s) apply
  - Execution order when multiple holds are present
  - Edge-case flags (ER override, Cigna short-circuit, high-dollar)
Returns a triage plan consumed by the Orchestrator.
"""
from __future__ import annotations

from typing import Dict, List

import re

from agents.base import AgentResult, BaseAgent
from agent import mock_systems as mocks

# Static seed mapping (hold code → DLP id) for the four known DLPs. This is a
# fallback only — the live map is built dynamically from every registered flow
# (see `build_hold_to_dlp`) so that dropping a new *.flow.json into flows/ makes
# its hold code routable with no code change.
HOLD_TO_DLP_SEED: Dict[str, str] = {
    "AUH12":  "DIN-01-200-115",
    "PRP10":  "DIN-01-400-109",
    "DUP01":  "DIN-01-300-201",
    "CLH130": "DIN-01-100-130",
}

# DLP execution priority (lower = first). Unknown DLPs default to 50 — after the
# four known holds but before pricing-style tails.
DLP_PRIORITY: Dict[str, int] = {
    "DIN-01-300-201": 1,   # DUP01 — check for duplicates first
    "DIN-01-200-115": 2,   # AUH12
    "DIN-01-100-130": 3,   # CLH130
    "DIN-01-400-109": 4,   # PRP10 — pricing last
}


def _hold_code_for_flow(flow: Dict) -> str:
    """
    Derive the hold/trigger code a DLP resolves.
      1. explicit `hold_codes` / `hold_code` field on the flow, else
      2. the leading token of `dlp_name` (our convention: "AUH12 — ...").
    """
    explicit = flow.get("hold_codes") or flow.get("hold_code")
    if isinstance(explicit, list) and explicit:
        return str(explicit[0]).strip().upper()
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().upper()
    name = (flow.get("dlp_name") or flow.get("title") or "").strip()
    m = re.match(r"[A-Za-z]+\d+", name)   # AUH12, PRP10, CLH130, DUP01, ...
    return m.group(0).upper() if m else ""


def build_hold_to_dlp() -> Dict[str, str]:
    """Live hold→DLP map: seed overlaid with everything currently registered."""
    mapping = dict(HOLD_TO_DLP_SEED)
    try:
        from agent.dlp_store import store
        for flow in store.merged_flows().values():
            code = _hold_code_for_flow(flow)
            dlp_id = flow.get("dlp_id")
            if code and dlp_id:
                mapping[code] = dlp_id
    except Exception:
        pass
    return mapping


# Back-compat alias (some callers import HOLD_TO_DLP directly).
HOLD_TO_DLP: Dict[str, str] = build_hold_to_dlp()

ER_REV_CODES   = {"0450", "0451", "0452", "0459", "0981"}
CIGNA_FLAGS    = {"CGD01", "CGI03", "CI482"}
HIGH_DOLLAR_THRESHOLD = 50_000.0


class TriageAgent(BaseAgent):
    NAME = "triage"

    @property
    def SYSTEM_PROMPT(self) -> str:
        return ""  # Not LLM-driven — purely deterministic

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return []

    def _dispatch(self, fn_name, fn_args, state):
        return {}

    def _deterministic(self, state: Dict) -> AgentResult:
        claim_id = state["claim_id"]
        claim    = state.get("claim") or mocks.get_claim(claim_id) or {}
        traces   = []

        hold_codes = claim.get("hold_codes") or []
        if isinstance(hold_codes, str):
            hold_codes = [h.strip() for h in hold_codes.split(";") if h.strip()]

        info_codes = claim.get("info_codes") or []
        if isinstance(info_codes, str):
            info_codes = [c.strip() for c in info_codes.split(";") if c.strip()]

        rev_code      = str(claim.get("line_rev_code", ""))
        billed        = float(claim.get("billed_amount") or 0)
        claim_form    = claim.get("claim_form", "")
        lob           = claim.get("lob", "")

        # Map holds → DLPs using the LIVE map (picks up any newly added DLPs),
        # sorted by priority (unknown DLPs run after the four seed holds).
        hold_to_dlp = build_hold_to_dlp()
        dlp_ids = sorted(
            {hold_to_dlp[h] for h in hold_codes if h in hold_to_dlp},
            key=lambda d: DLP_PRIORITY.get(d, 50),
        )

        # Edge-case flags
        flags: List[str] = []
        if set(info_codes) & CIGNA_FLAGS:
            flags.append("cigna_short_circuit")
        if rev_code in ER_REV_CODES:
            flags.append("er_override")
        if billed >= HIGH_DOLLAR_THRESHOLD:
            flags.append("high_dollar")
        if claim_form == "UB-04" and lob == "Medicare":
            flags.append("ub04_medicare")

        triage_plan = {
            "claim_id":       claim_id,
            "hold_codes":     hold_codes,
            "dlp_sequence":   dlp_ids,
            "flags":          flags,
            "multi_hold":     len(dlp_ids) > 1,
            "dlp_count":      len(dlp_ids),
        }

        traces.append({
            "type":   "triage",
            "step":   1,
            "detail": triage_plan,
            "content": (
                f"Claim {claim_id}: {len(hold_codes)} hold(s) → "
                f"{len(dlp_ids)} DLP(s) in order {[d.split('-')[-1] for d in dlp_ids]}. "
                f"Flags: {flags or 'none'}."
            ),
        })

        state["triage"] = triage_plan

        outcome = "triaged" if dlp_ids else "no_holds"
        summary = (
            f"Routed to {len(dlp_ids)} DLP(s): {', '.join(dlp_ids)}. Flags: {flags or ['none']}."
            if dlp_ids else
            "No recognised hold codes — no DLP routing needed."
        )
        return AgentResult(outcome=outcome, summary=summary, traces=traces, data=triage_plan)

    async def run(self, state: Dict) -> AgentResult:
        # Triage is always deterministic — no LLM needed
        result = self._deterministic(state)
        return result
