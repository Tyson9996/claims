"""
Escalation Agent
Triggered when the Execution Agent returns 'unknown' or when validation fails hard.
Packages full claim context, scores urgency, and writes to the escalation queue.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Dict, List

from agents.base import AgentResult, BaseAgent
from agent import mock_systems as mocks

# In-memory escalation queue (would be a DB table in production)
_ESCALATION_QUEUE: List[Dict] = []


URGENCY_RULES = [
    # (condition_fn, score_add, reason)
    (lambda c: float(c.get("billed_amount") or 0) >= 50_000, 30, "High-dollar claim (≥$50k)"),
    (lambda c: "MED" in str(c.get("lob", "")), 20, "Medicare LOB"),
    (lambda c: "ER" in str(c.get("line_rev_code", "")), 25, "Emergency revenue code"),
    (lambda c: len(c.get("hold_codes") or []) > 1, 15, "Multiple hold codes"),
]


def _score_urgency(claim: Dict) -> tuple[int, List[str]]:
    score, reasons = 0, []
    for fn, pts, reason in URGENCY_RULES:
        try:
            if fn(claim):
                score += pts
                reasons.append(reason)
        except Exception:
            pass
    return min(score, 100), reasons


class EscalationAgent(BaseAgent):
    NAME = "escalation"

    @property
    def SYSTEM_PROMPT(self) -> str:
        return ""

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return []

    def _dispatch(self, fn_name, fn_args, state):
        return {}

    def _deterministic(self, state: Dict) -> AgentResult:
        claim_id = state["claim_id"]
        claim    = state.get("claim") or mocks.get_claim(claim_id) or {}
        reason   = state.get("escalation_reason", "Flow reached unresolvable branch.")
        execution = state.get("execution", {})
        validation = state.get("validation", {})

        urgency_score, urgency_reasons = _score_urgency(claim)
        urgency_band = (
            "critical" if urgency_score >= 60 else
            "high"     if urgency_score >= 35 else
            "normal"
        )

        # Determine target queue
        hold_codes = claim.get("hold_codes") or []
        if isinstance(hold_codes, str):
            hold_codes = [h.strip() for h in hold_codes.split(";") if h.strip()]

        queue = "general-review"
        if "AUH12" in hold_codes:
            queue = "auth-review"
        elif "CLH130" in hold_codes:
            queue = "cob-review"
        elif "DUP01" in hold_codes:
            queue = "duplicate-review"
        elif "PRP10" in hold_codes:
            queue = "pricing-review"

        ticket = {
            "ticket_id":       f"ESC-{int(datetime.now(timezone.utc).timestamp())}",
            "claim_id":        claim_id,
            "claim_number":    claim.get("claim_number", claim_id),
            "member_name":     claim.get("member_name", ""),
            "billed_amount":   claim.get("billed_amount", ""),
            "hold_codes":      hold_codes,
            "queue":           queue,
            "urgency_score":   urgency_score,
            "urgency_band":    urgency_band,
            "urgency_reasons": urgency_reasons,
            "escalation_reason": reason,
            "execution_path":  execution.get("path", []),
            "validation_issues": validation.get("issues", []),
            "created_at":      datetime.now(timezone.utc).isoformat(),
            "status":          "open",
        }

        _ESCALATION_QUEUE.append(ticket)
        state["escalation"] = ticket

        return AgentResult(
            outcome="escalated",
            summary=(
                f"Escalated to '{queue}' queue (urgency: {urgency_band}, score: {urgency_score}). "
                f"Ticket: {ticket['ticket_id']}."
            ),
            traces=[{
                "type":    "escalation",
                "step":    1,
                "content": f"Ticket {ticket['ticket_id']} created → {queue} / {urgency_band}.",
                "data":    ticket,
            }],
            data=ticket,
        )

    async def run(self, state: Dict) -> AgentResult:
        return self._deterministic(state)


def get_escalation_queue() -> List[Dict]:
    return list(_ESCALATION_QUEUE)


def resolve_ticket(ticket_id: str, resolution: str, user: str) -> bool:
    for t in _ESCALATION_QUEUE:
        if t["ticket_id"] == ticket_id:
            t["status"]      = "resolved"
            t["resolution"]  = resolution
            t["resolved_by"] = user
            t["resolved_at"] = datetime.now(timezone.utc).isoformat()
            return True
    return False
