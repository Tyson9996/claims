"""
DLP Extraction Agent
Autonomous multi-turn agent that converts a DLP PDF into a validated flow JSON.

Improvements over dev version's pdf_parser.py:
  - Self-reviews its own output for scenario coverage gaps before committing
  - Second pass to detect sub-scenarios, denial codes, pause/resume patterns
  - Returns structured extraction traces for the UI
"""
from __future__ import annotations

import json
import os
from typing import Dict, List

from agents.base import AgentResult, BaseAgent
from agent import pdf_parser


EXTRACTION_TOOLS_SCHEMA = [
    {
        "type": "function",
        "function": {
            "name": "submit_flow_nodes",
            "description": "Submit the extracted flow nodes for self-review.",
            "parameters": {
                "type": "object",
                "properties": {
                    "nodes": {
                        "type": "array",
                        "description": "Array of flow node objects.",
                        "items": {"type": "object"},
                    },
                    "reasoning": {"type": "string"},
                },
                "required": ["nodes"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "flag_coverage_gap",
            "description": "Flag a scenario or denial code that is missing from the extracted nodes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "gap_type":    {"type": "string", "enum": [
                        "scenario", "denial_code", "sub_scenario", "pause_resume",
                        "R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8",
                        "R9", "R10", "R11", "R12", "R13", "R14", "R15", "R16", "RW",
                    ]},
                    "description": {"type": "string"},
                    "reasoning":   {"type": "string"},
                },
                "required": ["gap_type", "description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "declare_extraction_complete",
            "description": "Mark extraction complete and commit the final nodes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "final_nodes": {"type": "array", "items": {"type": "object"}},
                    "coverage_gaps": {"type": "array", "items": {"type": "string"}},
                    "summary":      {"type": "string"},
                    "reasoning":    {"type": "string"},
                },
                "required": ["final_nodes", "summary"],
            },
        },
    },
]


class ExtractionAgent(BaseAgent):
    NAME = "extraction"
    ACTION_TOOLS = ["submit_flow_nodes", "declare_extraction_complete"]

    @property
    def SYSTEM_PROMPT(self) -> str:
        return """You are the DLP Extraction Agent. Your job is to convert a Decision Logic Procedure (DLP) document into a structured, executable flow JSON.

STEPS:
1. Read the DLP text carefully.
2. Call submit_flow_nodes with your initial extraction.
3. Self-review against the rubric below: identify anything missing. Call flag_coverage_gap for each (use the rubric id R1–R16/RW as gap_type, or scenario/denial_code/sub_scenario/pause_resume).
4. Revise nodes to fill the gaps.
5. Call declare_extraction_complete with the final nodes and a coverage summary.

NODE FORMAT (each node must have):
  id, type (start|decision|action|end), label, description,
  rule_ref (e.g. "§3 Step 2"), and for decisions/actions an `inputs` list.

DECISION NODES must enumerate Yes/No (or multi-way) paths.
ACTION NODES must specify the tool or system action.
END NODES must specify the final disposition (linked|denied|routed|overridden|pending).

CAPTURE THE SIX COMMONLY-MISSED SOURCES — do NOT bury them in descriptions:
1. Warning/Note/Tip callouts contain branching LOGIC (e.g. a "cleared" condition) — model them as nodes; a Step-1 Warning is a real check on the main trunk.
2. Category→action and field-comparison TABLES — one branch PER ROW; never collapse.
3. External systems & the data FIELDS they read/compare (NPI/CMS-1500, member coverage, member claim history, a duplicate-claims system, ClaimsXten, supporting docs, crossover) — declare as node inputs.
4. Co-pend / "resolve other codes first" ordering — check it, route each to a handoff END node.
5. Line-level vs claim/header scope — add a decision that distinguishes them.
6. Sub-scenarios / repeat cycles (multiple duplicates) / crossover / CCA-encounter — own branches each.

WIRING RULE (CRITICAL — never fabricate):
- A flat claim-header field → "data_model_source":"claim.<field>" (one dot only).
- An external value (not on the claim header) → "data_model_source":"dlp_context.load_dlp_context".
- NEVER invent a nested claim path like claim.duplicate_claim.rendering_provider.npi.
- An unidentifiable system → "data_model_source":"NEEDS_WIRING:<description>".
- A branch needing HUMAN intervention or ANOTHER DLP/hold code to resolve first → route to an END node (pause/handoff); do NOT fabricate a continuation.
"""

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return EXTRACTION_TOOLS_SCHEMA

    def _dispatch(self, fn_name: str, fn_args: Dict, state: Dict) -> Dict:
        if fn_name == "submit_flow_nodes":
            state["draft_nodes"] = fn_args.get("nodes", [])
            return {"received": len(state["draft_nodes"]), "status": "draft_accepted"}

        if fn_name == "flag_coverage_gap":
            gaps = state.setdefault("coverage_gaps", [])
            gaps.append({
                "type":        fn_args.get("gap_type"),
                "description": fn_args.get("description"),
            })
            return {"gap_logged": True, "total_gaps": len(gaps)}

        if fn_name == "declare_extraction_complete":
            state["final_nodes"]    = fn_args.get("final_nodes", state.get("draft_nodes", []))
            state["coverage_gaps"]  = fn_args.get("coverage_gaps", state.get("coverage_gaps", []))
            state["extraction_summary"] = fn_args.get("summary", "")
            state["done"] = True
            return {"committed": len(state["final_nodes"])}

        return {"error": f"Unknown tool: {fn_name}"}

    def _result_summary(self, fn_name: str, result: Dict) -> str:
        if fn_name == "submit_flow_nodes":
            return f"Draft submitted: {result.get('received')} nodes"
        if fn_name == "flag_coverage_gap":
            return f"Gap flagged (total: {result.get('total_gaps')})"
        if fn_name == "declare_extraction_complete":
            return f"Extraction complete: {result.get('committed')} nodes committed"
        return super()._result_summary(fn_name, result)

    def _build_user_message(self, state: Dict) -> str:
        dlp_name = state.get("dlp_name", "Unknown DLP")
        dlp_id   = state.get("dlp_id", "")
        text     = state.get("pdf_text", "")[:12000]   # keep within context

        # Revision pass: the Coverage Critic flagged gaps against the previous draft.
        # Feed them back so this run fills them (bounded — orchestrator caps the cycles).
        revision = ""
        gaps = state.get("revision_gaps") or []
        if gaps:
            lines = "\n".join(
                f"  - [{g.get('rubric_id') or g.get('type')}] {g.get('description') or g.get('detail')}"
                f"{(' — fix: ' + g['suggested_fix']) if g.get('suggested_fix') else ''}"
                for g in gaps
            )
            revision = (
                "\n\n--- COVERAGE GAPS FROM REVIEW (your previous draft missed these — fix them now) ---\n"
                f"{lines}\n--- END GAPS ---\n"
            )

        return (
            f"DLP Name: {dlp_name}\n"
            f"DLP ID: {dlp_id}\n\n"
            f"--- DOCUMENT TEXT (truncated to 12k chars) ---\n{text}\n"
            f"--- END ---\n"
            f"{revision}\n"
            "Extract the complete decision flow. Apply the six-source capture and the wiring rule. "
            "Self-review against the rubric before submitting final nodes."
        )

    def _deterministic(self, state: Dict) -> AgentResult:
        """Fallback: use the existing pdf_parser LLM call (single-pass, no self-review)."""
        import asyncio

        async def _inner():
            text   = state.get("pdf_text", "")
            name   = state.get("dlp_name", "")
            dlp_id = state.get("dlp_id", "")
            nodes, log = await pdf_parser.generate_flow_nodes(text, dlp_name=name, dlp_id=dlp_id)
            return nodes or [], log

        try:
            loop = asyncio.get_event_loop()
            nodes, log = loop.run_until_complete(_inner())
        except Exception:
            nodes, log = [], []

        state["final_nodes"]         = nodes
        state["coverage_gaps"]       = []
        state["extraction_summary"]  = f"Single-pass extraction: {len(nodes)} nodes (no self-review)."

        traces = [{"type": "thinking", "step": 1,
                   "content": "Deterministic fallback: used pdf_parser single-pass (no multi-turn self-review)."}]
        traces.extend(log)

        return AgentResult(
            outcome="extracted",
            summary=state["extraction_summary"],
            traces=traces,
            data={"nodes": nodes, "coverage_gaps": []},
        )

    def _extract_result(self, state: Dict, traces: List[Dict]) -> AgentResult:
        nodes = state.get("final_nodes", state.get("draft_nodes", []))
        gaps  = state.get("coverage_gaps", [])
        return AgentResult(
            outcome="extracted",
            summary=state.get("extraction_summary", f"Extracted {len(nodes)} nodes, {len(gaps)} gap(s) flagged."),
            traces=traces,
            data={"nodes": nodes, "coverage_gaps": gaps},
        )
