"""
Formula Agent
Converts a reviewer's plain-language rule into the executable `validation` expression for a
DLP decision node. The expression must return EXACTLY one of the node's output `condition`
strings and reference ONLY the node's declared input variables (the flow engine evaluates it
via eval() with no builtins). Output is validated (parses + variable/condition scoping) before
it is returned; the reviewer reviews and saves it — it is never auto-saved or auto-executed.
"""
from __future__ import annotations

import ast
import json
import os
from typing import Dict, List, Tuple

from agents.base import AgentResult, BaseAgent


def _validate_expression(expr: str, variables: List[str], conditions: List[str]) -> Tuple[bool, List[str]]:
    """Return (parses_ok, warnings). Parsing is the hard requirement; variable/condition
    scoping issues are surfaced as soft warnings (the reviewer can still edit + save)."""
    warnings: List[str] = []
    expr = (expr or "").strip()
    if not expr:
        return False, ["empty expression"]
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        return False, [f"does not parse as a Python expression: {e}"]
    allowed = set(variables or [])
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    unknown = sorted(names - allowed - {"True", "False", "None"})
    if unknown:
        warnings.append(f"references variables not declared on this node: {', '.join(unknown)}")
    if any(isinstance(n, ast.Call) for n in ast.walk(tree)):
        warnings.append("uses a function call — the engine evaluates with no builtins, so calls may fail at runtime")
    if conditions:
        # Only check RESULT-position string literals (the ternary branches / a bare literal) —
        # not comparison values like ... == 'Pending', which are inputs, not returned conditions.
        off = sorted(_result_literals(tree.body) - set(conditions))
        if off:
            warnings.append(f"returns value(s) not in this node's conditions {conditions}: {', '.join(off)}")
    return True, warnings


def _result_literals(node: ast.AST) -> set:
    """String literals that could be the VALUE the expression returns (recurse ternary branches)."""
    if isinstance(node, ast.IfExp):
        return _result_literals(node.body) | _result_literals(node.orelse)
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    return set()


class FormulaAgent(BaseAgent):
    NAME = "formula"

    @property
    def SYSTEM_PROMPT(self) -> str:
        return (
            "You are the Formula Agent for Claims Advisor. Convert a reviewer's plain-language "
            "rule for a DLP DECISION node into a single Python conditional EXPRESSION (not a "
            "statement) that evaluates to EXACTLY one of the node's allowed output conditions.\n"
            "Hard rules:\n"
            "- Reference ONLY the provided variable names. Do not invent variables.\n"
            "- The expression must return one of the provided conditions as a string literal "
            "(e.g. \"'Yes' if x == True else 'No'\").\n"
            "- It is evaluated with eval() and NO builtins — do not call functions (no len(), etc.); "
            "use comparisons, ==, in, and/or/not, ternary if/else.\n"
            "Respond as JSON: {\"expression\": str, \"explanation\": str} — no markdown."
        )

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return []

    def _dispatch(self, fn_name, fn_args, state):
        return {}

    def _deterministic(self, state: Dict) -> AgentResult:
        variables: List[str] = list(state.get("variables") or [])
        conditions: List[str] = list(state.get("conditions") or [])
        c0 = conditions[0] if conditions else "Yes"
        cN = conditions[-1] if len(conditions) > 1 else "No"
        if variables:
            expr = f"'{c0}' if {variables[0]} else '{cN}'"
            note = ("No LLM configured — generated a scaffold from the first variable/condition. "
                    "Edit it to match your rule before saving.")
        else:
            expr = f"'{c0}'"
            note = "No LLM configured and no input variables declared — add inputs, then edit this scaffold."
        valid, warnings = _validate_expression(expr, variables, conditions)
        return AgentResult(
            outcome="converted", summary=note, used_llm=False,
            data={"expression": expr, "valid": valid, "warnings": warnings},
        )

    async def run(self, state: Dict) -> AgentResult:
        from agents.base import _AZURE_KEY, _ANTHROPIC_KEY
        import httpx

        if not (_AZURE_KEY or _ANTHROPIC_KEY):
            return self._deterministic(state)

        plain      = state.get("plain_text", "")
        variables  = list(state.get("variables") or [])
        conditions = list(state.get("conditions") or [])
        prompt = (
            f"Allowed variables: {variables}\n"
            f"Allowed output conditions (return exactly one): {conditions}\n"
            f"Reviewer's rule (plain language):\n{plain}\n\n"
            "Produce the {\"expression\", \"explanation\"} JSON."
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
                        ], "max_completion_tokens": 300})
                raw = resp.json()["choices"][0]["message"]["content"]
            else:
                import anthropic
                ac  = anthropic.AsyncAnthropic(api_key=_ANTHROPIC_KEY)
                msg = await ac.messages.create(model="claude-sonnet-4-6", max_tokens=300,
                                               system=self.SYSTEM_PROMPT,
                                               messages=[{"role": "user", "content": prompt}])
                raw = msg.content[0].text

            parsed = json.loads(raw.strip().strip("```json").strip("```").strip())
            expr = str(parsed.get("expression", "")).strip()
            valid, warnings = _validate_expression(expr, variables, conditions)
            return AgentResult(
                outcome="converted",
                summary=str(parsed.get("explanation", "")),
                used_llm=True,
                data={"expression": expr, "valid": valid, "warnings": warnings},
            )
        except Exception:
            return self._deterministic(state)
