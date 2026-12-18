"""
Shared agent base — LLM loop pattern used by every agent in this version.

Every agent subclass implements:
  - SYSTEM_PROMPT  : str
  - TOOLS_SCHEMA   : list[dict]   (OpenAI function-calling format)
  - _dispatch(fn_name, fn_args, state) -> dict
  - _deterministic(state) -> AgentResult  (no-LLM fallback)

The base run() method handles:
  - Azure OpenAI primary  →  Anthropic fallback  →  deterministic fallback
  - Forced thinking turn  →  tool-call loop  →  reflection turns
  - Trace accumulation
"""
from __future__ import annotations

import json
import logging
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx
from dotenv import load_dotenv

load_dotenv(override=False)

MAX_TURNS = 12

_AZURE_BASE    = os.environ.get("AZURE_OPENAI_ENDPOINT", "https://agentdataops.services.ai.azure.com")
_AZURE_VER     = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
_AZURE_MODEL   = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
_AZURE_KEY     = os.environ.get("AZURE_OPENAI_API_KEY", "")
_ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")


@dataclass
class AgentResult:
    outcome: str                          # agent-specific disposition string
    summary: str                          # human-readable one-liner
    traces:  List[Dict] = field(default_factory=list)
    data:    Dict[str, Any] = field(default_factory=dict)   # agent-specific payload
    used_llm: bool = False


class BaseAgent(ABC):
    """Subclass and implement the four abstract members."""

    NAME: str = "base"

    @property
    @abstractmethod
    def SYSTEM_PROMPT(self) -> str: ...

    @property
    @abstractmethod
    def TOOLS_SCHEMA(self) -> List[Dict]: ...

    # Tools that, once called, warrant a reflection turn
    ACTION_TOOLS: List[str] = []

    @abstractmethod
    def _dispatch(self, fn_name: str, fn_args: Dict, state: Dict) -> Dict: ...

    @abstractmethod
    def _deterministic(self, state: Dict) -> AgentResult: ...

    # ── Helpers ────────────────────────────────────────────────────────────────

    def _step(self, state: Dict) -> int:
        state["_step"] = state.get("_step", 0) + 1
        return state["_step"]

    def _emit(self, traces: List, **kwargs) -> None:
        traces.append(kwargs)

    def _result_summary(self, fn_name: str, result: Dict) -> str:
        return json.dumps(result)[:120]

    # ── Azure OpenAI call ──────────────────────────────────────────────────────

    async def _azure_call(
        self,
        client: httpx.AsyncClient,
        messages: List[Dict],
        tool_choice: str,
    ) -> Dict:
        url = (
            f"{_AZURE_BASE.rstrip('/')}/openai/deployments/{_AZURE_MODEL}"
            f"/chat/completions?api-version={_AZURE_VER}"
        )
        resp = await client.post(
            url,
            headers={"api-key": _AZURE_KEY, "Content-Type": "application/json"},
            json={
                "messages":              messages,
                "tools":                 self.TOOLS_SCHEMA,
                "tool_choice":           tool_choice,
                "max_completion_tokens": 1500,
            },
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Azure {resp.status_code}: {resp.text[:200]}")
        return resp.json()["choices"][0]

    # ── Anthropic call ─────────────────────────────────────────────────────────

    async def _anthropic_call(self, messages: List[Dict], system: str) -> Dict:
        import anthropic
        # Convert OpenAI tool schema to Anthropic format
        tools = []
        for t in self.TOOLS_SCHEMA:
            fn = t.get("function", t)
            tools.append({
                "name":         fn["name"],
                "description":  fn.get("description", ""),
                "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
            })

        client = anthropic.AsyncAnthropic(api_key=_ANTHROPIC_KEY)
        resp = await client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1500,
            system=system,
            tools=tools if tools else anthropic.NOT_GIVEN,
            messages=messages,
        )

        # Normalise to OpenAI-style choice dict
        tool_calls = []
        text_parts = []
        for block in resp.content:
            if block.type == "tool_use":
                tool_calls.append({
                    "id": block.id,
                    "function": {
                        "name":      block.name,
                        "arguments": json.dumps(block.input),
                    },
                })
            elif block.type == "text":
                text_parts.append(block.text)

        return {
            "finish_reason": "tool_calls" if tool_calls else "stop",
            "message": {
                "role":       "assistant",
                "content":    "\n".join(text_parts),
                "tool_calls": tool_calls or None,
            },
        }

    # ── Main loop ──────────────────────────────────────────────────────────────

    async def run(self, state: Dict) -> AgentResult:
        """
        Primary entry point. Returns AgentResult.
        Falls through: Azure → Anthropic → deterministic.
        """
        traces: List[Dict] = []
        state.setdefault("_step", 0)

        user_message = self._build_user_message(state)
        messages: List[Dict] = [
            {"role": "system",  "content": self.SYSTEM_PROMPT},
            {"role": "user",    "content": user_message},
        ]

        # ── Try Azure OpenAI ──────────────────────────────────────────────────
        if _AZURE_KEY:
            try:
                result = await self._llm_loop(
                    messages, traces, state, provider="azure"
                )
                result.used_llm = True
                result.traces   = traces
                return result
            except Exception as e:
                logging.warning("[%s] Azure failed (%s) — trying Anthropic", self.NAME, e)
                self._emit(traces, type="warning", step=self._step(state),
                           content=f"Azure unavailable ({str(e)[:80]}) — switching to Anthropic.")

        # ── Try Anthropic ─────────────────────────────────────────────────────
        if _ANTHROPIC_KEY:
            try:
                result = await self._llm_loop(
                    messages, traces, state, provider="anthropic"
                )
                result.used_llm = True
                result.traces   = traces
                return result
            except Exception as e:
                logging.warning("[%s] Anthropic failed (%s) — deterministic fallback", self.NAME, e)
                self._emit(traces, type="warning", step=self._step(state),
                           content=f"Anthropic unavailable ({str(e)[:80]}) — deterministic fallback.")

        # ── Deterministic fallback ────────────────────────────────────────────
        self._emit(traces, type="thinking", step=self._step(state),
                   content=f"[{self.NAME}] No LLM key configured — running deterministic fallback.")
        result = self._deterministic(state)
        result.traces = traces + result.traces
        return result

    async def _llm_loop(
        self,
        messages: List[Dict],
        traces: List[Dict],
        state: Dict,
        provider: str,
    ) -> AgentResult:
        async with httpx.AsyncClient(timeout=120) as client:
            # Forced thinking turn
            if provider == "azure":
                choice = await self._azure_call(client, messages, "none")
            else:
                choice = await self._anthropic_call(messages, self.SYSTEM_PROMPT)

            msg = choice["message"]
            think = (msg.get("content") or "").strip()
            if think:
                self._emit(traces, type="thinking", step=self._step(state), content=think)
            messages.append({"role": "assistant", "content": msg.get("content", ""),
                             **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {})})

            # Tool-call turns
            for _ in range(MAX_TURNS):
                if state.get("done"):
                    break

                if provider == "azure":
                    choice = await self._azure_call(client, messages, "auto")
                else:
                    choice = await self._anthropic_call(messages, self.SYSTEM_PROMPT)

                msg = choice["message"]
                tool_calls = msg.get("tool_calls") or []

                assistant_msg: Dict = {"role": "assistant", "content": msg.get("content") or ""}
                if tool_calls:
                    assistant_msg["tool_calls"] = tool_calls
                messages.append(assistant_msg)

                if tool_calls:
                    ran_action = False
                    for tc in tool_calls:
                        fn_name = tc["function"]["name"]
                        fn_args = json.loads(tc["function"]["arguments"])
                        reasoning = fn_args.pop("reasoning", "")

                        result_dict = self._dispatch(fn_name, fn_args, state)

                        self._emit(traces,
                                   type="tool_call",
                                   tool=fn_name,
                                   args=fn_args,
                                   reasoning=reasoning,
                                   result_summary=self._result_summary(fn_name, result_dict),
                                   result=result_dict,
                                   step=self._step(state))

                        tool_msg: Dict = {
                            "role":    "tool",
                            "content": json.dumps(result_dict),
                        }
                        if provider == "azure":
                            tool_msg["tool_call_id"] = tc["id"]
                        messages.append(tool_msg)

                        if fn_name in self.ACTION_TOOLS:
                            ran_action = True

                    # Reflection after action tools
                    if ran_action and not state.get("done"):
                        if provider == "azure":
                            r = await self._azure_call(client, messages, "none")
                        else:
                            r = await self._anthropic_call(messages, self.SYSTEM_PROMPT)
                        reflect = (r["message"].get("content") or "").strip()
                        if reflect:
                            self._emit(traces, type="thinking", step=self._step(state), content=reflect)
                        messages.append({"role": "assistant", "content": reflect})

                elif choice.get("finish_reason") == "stop":
                    final = (msg.get("content") or "").strip()
                    if final:
                        self._emit(traces, type="thinking", step=self._step(state), content=final)
                    state["done"] = True
                    break

        return self._extract_result(state, traces)

    # ── Subclass hooks ─────────────────────────────────────────────────────────

    def _build_user_message(self, state: Dict) -> str:
        """Override to build the initial user message from state."""
        return json.dumps({k: v for k, v in state.items() if not k.startswith("_")}, indent=2)

    def _extract_result(self, state: Dict, traces: List[Dict]) -> AgentResult:
        """Override to extract AgentResult from completed state."""
        return AgentResult(
            outcome=state.get("final_disposition", "unknown"),
            summary=state.get("final_summary", "Agent completed."),
            traces=traces,
            data=state,
        )
