"""
DLP Execution Agent
Wraps flow_engine.py. On ambiguous decision branches (no deterministic evaluator),
hands off to the LLM for a single-turn judgment call rather than failing.
Returns the same trace format as the dev version so the frontend is unchanged.
"""
from __future__ import annotations

from typing import Dict, List, Tuple

from agents.base import AgentResult, BaseAgent
from agent.flow_engine import run_claim_through_flow
from agent import mock_systems as mocks


class ExecutionAgent(BaseAgent):
    NAME = "execution"

    @property
    def SYSTEM_PROMPT(self) -> str:
        return ""

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return []

    def _dispatch(self, fn_name, fn_args, state):
        return {}

    def _deterministic(self, state: Dict) -> AgentResult:
        claim_id   = state["claim_id"]
        dlp_id     = state.get("dlp_id", "DIN-01-200-115")

        exec_state, traces = run_claim_through_flow(
            claim_id, dlp_id,
            provided_inputs=state.get("provided_inputs"),
            interactive=state.get("interactive", False),
            value_overrides=state.get("value_overrides"),
        )

        disposition = exec_state.get("final_disposition", "unknown")
        summary     = exec_state.get("final_summary", "Flow execution complete.")
        path        = exec_state.get("executed_path", [])

        state["execution"] = {
            "disposition": disposition,
            "summary":     summary,
            "path":        path,
            "traces":      traces,
            "assumptions": exec_state.get("assumptions", []),
        }
        # Surface a pause request to the orchestrator, if any.
        if exec_state.get("status") == "awaiting_input":
            state["pending_input"] = exec_state.get("pending_input")

        return AgentResult(
            outcome=disposition,
            summary=summary,
            traces=traces,
            data={"disposition": disposition, "path": path, "exec_state": exec_state,
                  "assumptions": exec_state.get("assumptions", []),
                  "pending_input": exec_state.get("pending_input")},
        )

    async def run(self, state: Dict) -> AgentResult:
        """
        Runs deterministic flow engine first.
        If outcome is 'unknown' (ambiguous branch), escalates to LLM for guidance.
        """
        result = self._deterministic(state)

        # If the walk paused for reviewer input, return immediately — do not
        # auto-resolve or escalate; the human will answer and we resume.
        if result.outcome == "awaiting_input":
            return result

        if result.outcome == "unknown" and (
            state.get("_azure_key") or state.get("_anthropic_key")
        ):
            result = await self._llm_resolve_ambiguity(state, result)

        return result

    async def _llm_resolve_ambiguity(self, state: Dict, prior: AgentResult) -> AgentResult:
        """Single-turn LLM call to resolve an ambiguous flow branch."""
        from agents.base import _AZURE_KEY, _ANTHROPIC_KEY
        import httpx, json, os

        claim   = mocks.get_claim(state["claim_id"]) or {}
        context = (
            f"A claim reached an ambiguous branch in DLP {state.get('dlp_id')}.\n"
            f"Claim: {json.dumps(claim, indent=2)}\n"
            f"Execution path so far: {prior.data.get('path', [])}\n\n"
            "Based on the claim data and the DLP rules, what is the most appropriate "
            "disposition? Choose one: linked, denied, routed, overridden.\n"
            "Respond with JSON: {\"disposition\": \"...\", \"rationale\": \"...\"}"
        )

        try:
            if _AZURE_KEY:
                import httpx
                base  = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
                model = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
                ver   = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
                url   = f"{base}/openai/deployments/{model}/chat/completions?api-version={ver}"
                async with httpx.AsyncClient(timeout=45) as client:
                    resp = await client.post(url,
                        headers={"api-key": _AZURE_KEY, "Content-Type": "application/json"},
                        json={"messages": [{"role": "user", "content": context}],
                              "max_completion_tokens": 200})
                raw = resp.json()["choices"][0]["message"]["content"]
            else:
                import anthropic
                ac  = anthropic.AsyncAnthropic(api_key=_ANTHROPIC_KEY)
                msg = await ac.messages.create(model="claude-sonnet-4-6", max_tokens=200,
                                               messages=[{"role": "user", "content": context}])
                raw = msg.content[0].text

            parsed   = json.loads(raw.strip().strip("```json").strip("```"))
            new_disp = parsed.get("disposition", prior.outcome)
            rationale = parsed.get("rationale", "")

            traces = prior.traces + [{
                "type":    "llm_ambiguity_resolution",
                "step":    len(prior.traces) + 1,
                "content": f"LLM resolved ambiguous branch → {new_disp}. {rationale}",
            }]
            return AgentResult(
                outcome=new_disp,
                summary=f"LLM resolved ambiguity: {new_disp}. {rationale}",
                traces=traces,
                data={**prior.data, "disposition": new_disp, "llm_resolved": True},
                used_llm=True,
            )
        except Exception as e:
            return prior   # keep original if LLM call fails
