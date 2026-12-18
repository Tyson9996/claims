"""
Change Summary Agent
Triggered on every DLP node edit. Reads the before/after diff from the audit entry
and generates: plain-English summary, downstream impact on claim outcomes, risk flag.
"""
from __future__ import annotations

import json
import os
from typing import Dict, List

from agents.base import AgentResult, BaseAgent

IMPACT_KEYWORDS = {
    "deny":     "high",
    "denied":   "high",
    "route":    "medium",
    "routed":   "medium",
    "link":     "medium",
    "linked":   "medium",
    "override": "medium",
    "cigna":    "low",
    "label":    "low",
    "description": "low",
}


def _infer_impact(field: str, old_val, new_val) -> str:
    field_lower = str(field).lower()
    for kw, level in IMPACT_KEYWORDS.items():
        if kw in field_lower:
            return level
    if str(old_val).lower() in ("true", "false") or str(new_val).lower() in ("true", "false"):
        return "medium"
    return "low"


class ChangeSummaryAgent(BaseAgent):
    NAME = "change_summary"

    @property
    def SYSTEM_PROMPT(self) -> str:
        return (
            "You are the Change Summary Agent for Claims Advisor. "
            "A DLP rule node has just been edited. Given the field name, old value, and new value, write:\n"
            "1. A one-sentence plain-English summary of what changed\n"
            "2. The downstream impact on claim outcomes (1–2 sentences)\n"
            "3. A risk level: low | medium | high\n\n"
            "Respond as JSON: {\"summary\": str, \"impact\": str, \"risk\": \"low\"|\"medium\"|\"high\"}"
        )

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return []

    def _dispatch(self, fn_name, fn_args, state):
        return {}

    def _deterministic(self, state: Dict) -> AgentResult:
        field   = state.get("field", "unknown")
        old_val = state.get("old_value", "")
        new_val = state.get("new_value", "")
        node_id = state.get("node_id", "")
        dlp_id  = state.get("dlp_id", "")

        risk    = _infer_impact(field, old_val, new_val)
        summary = f"Node '{node_id}': field '{field}' changed from '{old_val}' to '{new_val}'."
        impact  = (
            "This change may affect how claims route through this decision step. "
            "Review downstream nodes to confirm no unintended outcomes."
            if risk in ("high", "medium") else
            "Low-impact change — label or description only, no logic affected."
        )

        result = {"summary": summary, "impact": impact, "risk": risk,
                  "node_id": node_id, "dlp_id": dlp_id, "field": field}
        return AgentResult(
            outcome="summarised",
            summary=summary,
            traces=[{"type": "change_summary", "step": 1, "content": summary, "data": result}],
            data=result,
        )

    async def run(self, state: Dict) -> AgentResult:
        from agents.base import _AZURE_KEY, _ANTHROPIC_KEY
        import httpx

        if not (_AZURE_KEY or _ANTHROPIC_KEY):
            return self._deterministic(state)

        field   = state.get("field", "")
        old_val = state.get("old_value", "")
        new_val = state.get("new_value", "")
        node_id = state.get("node_id", "")
        dlp_id  = state.get("dlp_id", "")

        prompt = (
            f"DLP: {dlp_id} | Node: {node_id}\n"
            f"Field changed: '{field}'\n"
            f"Old value: {json.dumps(old_val)}\n"
            f"New value: {json.dumps(new_val)}\n\n"
            "Produce the change summary JSON."
        )

        try:
            raw = ""
            if _AZURE_KEY:
                base  = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
                model = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
                ver   = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
                url   = f"{base}/openai/deployments/{model}/chat/completions?api-version={ver}"
                async with httpx.AsyncClient(timeout=30) as client:
                    resp = await client.post(url,
                        headers={"api-key": _AZURE_KEY, "Content-Type": "application/json"},
                        json={"messages": [
                            {"role": "system", "content": self.SYSTEM_PROMPT},
                            {"role": "user",   "content": prompt},
                        ], "max_completion_tokens": 200})
                raw = resp.json()["choices"][0]["message"]["content"]
            else:
                import anthropic
                ac  = anthropic.AsyncAnthropic(api_key=_ANTHROPIC_KEY)
                msg = await ac.messages.create(model="claude-sonnet-4-6", max_tokens=200,
                                               system=self.SYSTEM_PROMPT,
                                               messages=[{"role": "user", "content": prompt}])
                raw = msg.content[0].text

            parsed  = json.loads(raw.strip().strip("```json").strip("```"))
            result  = {**parsed, "node_id": node_id, "dlp_id": dlp_id, "field": field}
            return AgentResult(
                outcome="summarised",
                summary=parsed.get("summary", ""),
                traces=[{"type": "change_summary", "step": 1,
                         "content": parsed.get("summary", ""), "data": result}],
                data=result,
                used_llm=True,
            )
        except Exception:
            return self._deterministic(state)
