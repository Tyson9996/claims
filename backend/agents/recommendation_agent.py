"""
Recommendation Agent
Synthesises the execution trace into a human-readable recommendation with:
  - Plain-English explanation of why the disposition was reached
  - Confidence score (high/medium/low) based on path clarity
  - Key evidence items (auth ID matched, exception rule, denial code)
  - Any exceptions or overrides applied
"""
from __future__ import annotations

import json
import os
from typing import Dict, List

from agents.base import AgentResult, BaseAgent
from agent import mock_systems as mocks

DISPOSITION_LABELS = {
    "priced":     "Recommend: Price & Release",
    "linked":     "Recommend: Link Authorization",
    "denied":     "Recommend: Deny Claim",
    "routed":     "Recommend: Route for Review",
    "overridden": "Recommend: Override Auth Requirement",
    "escalated":  "Recommend: Escalate for Review",
    "unknown":    "Manual Review Recommended",
}

DISPOSITION_COLORS = {
    "priced":     "#0f7b3a",
    "linked":     "#0f7b3a",
    "denied":     "#b00020",
    "routed":     "#460073",
    "overridden": "#b85c00",
    "escalated":  "#460073",
    "unknown":    "#5b6470",
}


class RecommendationAgent(BaseAgent):
    NAME = "recommendation"

    @property
    def SYSTEM_PROMPT(self) -> str:
        return (
            "You are the Recommendation Agent for Claims Advisor. "
            "Given a claim, its DLP execution trace, and the final disposition, "
            "produce a concise examiner-facing recommendation. Include:\n"
            "1. A one-sentence action statement (what the examiner should do)\n"
            "2. The primary evidence that supports it (auth ID, rule reference, flag)\n"
            "3. Any exceptions or overrides applied\n"
            "4. Confidence: high (clear decision path), medium (one ambiguous step), low (manual check advised)\n\n"
            "Respond as JSON: {\"action\": str, \"evidence\": [str], \"exceptions\": [str], "
            "\"confidence\": \"high\"|\"medium\"|\"low\", \"narrative\": str}"
        )

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return []  # Single-turn: no tools, just a completion

    def _dispatch(self, fn_name, fn_args, state):
        return {}

    def _deterministic(self, state: Dict) -> AgentResult:
        execution = state.get("execution", {})
        disposition = execution.get("disposition", state.get("final_disposition", "unknown"))
        path  = execution.get("path", [])
        claim = state.get("claim") or mocks.get_claim(state.get("claim_id", "")) or {}

        # Build evidence from the execution path
        evidence: List[str] = []
        exceptions: List[str] = []

        for step in path:
            node_id = step if isinstance(step, str) else step.get("node_id", "")
            if "cigna" in node_id.lower():
                evidence.append("Cigna pricing flag detected (CGD01/CGI03/CI482)")
            if "auth" in node_id.lower() and disposition == "linked":
                evidence.append(f"Authorization matched on node {node_id}")
            if "exception" in node_id.lower():
                exceptions.append(f"Auth Exception List override applied ({node_id})")
            if "deny" in node_id.lower() or "denied" in node_id.lower():
                evidence.append(f"Denial triggered at {node_id}")

        # Preliminary pricing (from the execution traces) so the recommendation can state the
        # numbers even when it recommends review.
        allowed = kp = None
        for t in execution.get("traces", []):
            if t.get("type") == "node_action":
                r = t.get("result") or {}
                if r.get("allowed_amount") is not None:
                    allowed = r["allowed_amount"]
                if r.get("kp_payable") is not None:
                    kp = r["kp_payable"]
        money = ""
        if allowed is not None:
            money = f" Allowed ${float(allowed):,.2f}" + (f", Plan pays ${float(kp):,.2f}" if kp is not None else "") + "."
            evidence.append(f"Priced: allowed ${float(allowed):,.2f}"
                            + (f", Plan pays ${float(kp):,.2f}" if kp is not None else ""))

        # Confidence: based on path length and ambiguity
        confidence = "high"
        if disposition in ("unknown", "escalated"):
            confidence = "low"
        elif execution.get("llm_resolved"):
            confidence = "medium"

        action = {
            "priced":     f"Price and release the claim.{money}".strip(),
            "linked":     "Link the authorization and release the AUH12 hold.",
            "denied":     "Deny the claim per the DLP deny matrix. Issue EOB to member.",
            "routed":     f"Reached a review/pending end state — resolve it before release, then adjudicate.{money}".rstrip(),
            "overridden": "Override the authorization requirement and adjudicate in-network.",
            "escalated":  f"Escalate for manual review — the flow reached no deterministic outcome.{money}".rstrip(),
            "unknown":    f"Send to manual review.{money}".rstrip(),
        }.get(disposition, f"Review required.{money}".rstrip())

        narrative = (
            f"Claim {claim.get('claim_number', state.get('claim_id', ''))} "
            f"({claim.get('member_name', '')}) processed through "
            f"{len(path)} decision node(s). "
            f"Final disposition: {disposition.upper()}. "
            f"Confidence: {confidence}."
        )

        rec = {
            "label":      DISPOSITION_LABELS.get(disposition, "Review Required"),
            "color":      DISPOSITION_COLORS.get(disposition, "#5b6470"),
            "action":     action,
            "evidence":   evidence,
            "exceptions": exceptions,
            "confidence": confidence,
            "narrative":  narrative,
            "disposition": disposition,
        }
        state["recommendation"] = rec

        return AgentResult(
            outcome=disposition,
            summary=action,
            traces=[{"type": "recommendation", "step": 1, "content": narrative, "data": rec}],
            data=rec,
        )

    async def run(self, state: Dict) -> AgentResult:
        from agents.base import _AZURE_KEY, _ANTHROPIC_KEY

        # Try LLM synthesis if a key is available
        if _AZURE_KEY or _ANTHROPIC_KEY:
            try:
                return await self._llm_synthesise(state)
            except Exception:
                pass

        return self._deterministic(state)

    async def _llm_synthesise(self, state: Dict) -> AgentResult:
        from agents.base import _AZURE_KEY, _ANTHROPIC_KEY
        import httpx

        execution   = state.get("execution", {})
        disposition = execution.get("disposition", "unknown")
        path        = execution.get("path", [])
        claim       = state.get("claim") or mocks.get_claim(state.get("claim_id", "")) or {}
        traces_raw  = execution.get("traces", [])

        # Summarise traces for context (keep short)
        trace_summary = []
        for t in traces_raw[-10:]:
            if t.get("type") in ("node_decide", "node_action"):
                trace_summary.append(
                    f"{t.get('node_id','')}: {t.get('decision', t.get('result_summary',''))}"
                )

        prompt = (
            f"Claim: {json.dumps({k: claim.get(k) for k in ['claim_number','member_name','vendor_name','dos_from','billed_amount','hold_codes','info_codes']}, indent=2)}\n"
            f"DLP: {state.get('dlp_id','')}\n"
            f"Disposition: {disposition}\n"
            f"Execution path ({len(path)} nodes): {path}\n"
            f"Key decisions:\n" + "\n".join(trace_summary) +
            "\n\nProduce the recommendation JSON."
        )

        messages = [
            {"role": "system",  "content": self.SYSTEM_PROMPT},
            {"role": "user",    "content": prompt},
        ]

        raw = ""
        if _AZURE_KEY:
            base  = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
            model = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
            ver   = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
            url   = f"{base}/openai/deployments/{model}/chat/completions?api-version={ver}"
            async with httpx.AsyncClient(timeout=45) as client:
                resp = await client.post(url,
                    headers={"api-key": _AZURE_KEY, "Content-Type": "application/json"},
                    json={"messages": messages, "max_completion_tokens": 400})
            raw = resp.json()["choices"][0]["message"]["content"]
        else:
            import anthropic
            ac  = anthropic.AsyncAnthropic(api_key=_ANTHROPIC_KEY)
            msg = await ac.messages.create(model="claude-sonnet-4-6", max_tokens=400,
                                           system=self.SYSTEM_PROMPT,
                                           messages=[{"role": "user", "content": prompt}])
            raw = msg.content[0].text

        parsed = json.loads(raw.strip().strip("```json").strip("```"))
        rec = {
            "label":       DISPOSITION_LABELS.get(disposition, "Review Required"),
            "color":       DISPOSITION_COLORS.get(disposition, "#5b6470"),
            "action":      parsed.get("action", ""),
            "evidence":    parsed.get("evidence", []),
            "exceptions":  parsed.get("exceptions", []),
            "confidence":  parsed.get("confidence", "medium"),
            "narrative":   parsed.get("narrative", ""),
            "disposition": disposition,
        }
        state["recommendation"] = rec

        return AgentResult(
            outcome=disposition,
            summary=rec["action"],
            traces=[{"type": "recommendation", "step": 1,
                     "content": rec["narrative"], "data": rec}],
            data=rec,
            used_llm=True,
        )
