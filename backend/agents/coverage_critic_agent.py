"""
Coverage Critic Agent
----------------------
Re-reads the source against the Extraction Rubric and reports gaps — and, unlike the
inert `flag_coverage_gap`, these gaps FEED BACK into a bounded extraction revision pass
(the orchestrator re-runs the extractor with the gaps appended).

Deterministic mode (always available): for each SEMANTIC rubric dimension, if a concept is
present in the source text but absent from the extracted flow's node labels/descriptions,
it is reported as a gap.  This is low-false-positive (only fires when the document clearly
contains something the flow does not).  When the source text is sparse (scanned PDF) the
semantic checks are skipped honestly — only the manifest cross-checks run.
"""
from __future__ import annotations

from typing import Dict, List

from agents.base import AgentResult, BaseAgent
from agents import extraction_rubric as rubric


# Semantic rubric id -> concept keywords used for the deterministic source-vs-flow check.
# General dimensions — applies to any DLP, not a specific procedure.
_SEMANTIC_CONCEPTS: Dict[str, List[str]] = {
    "G1": ["warning", "note:", "tip:", "reminder", "caution", "cleared"],
    "G2": ["table", "category", "matrix", "grid", "each row", "for each row"],
    "G5": ["service line", "line level", "line-level", "claim header", "header level"],
    "G6": ["scenario", "sub-scenario", "for each", "repeat", "special case", "otherwise"],
    "G9": ["route to", "refer to", "escalate", "forward to", "hand off", "handoff", "manual review"],
    # Operational-fidelity dimensions (source mentions it but the flow doesn't model it)
    "G10": rubric.SPINE_TERMS,       # a closing sequence exists in the source
    "G12": rubric.LOOP_TERMS,        # 'review all / each' implies a loop
    "G15": rubric.GATE_TERMS,        # a mandatory gate (e.g. documentation review)
    "G17": rubric.REGION_TERMS,      # an in-step state/region carve-out the flow must branch on
    "G18": rubric.EXCEPTION_TERMS,   # 'unless / except' carve-outs
}


def _flow_text(nodes: List[Dict]) -> str:
    parts: List[str] = []
    for n in nodes or []:
        parts.append(str(n.get("label") or ""))
        parts.append(str(n.get("description") or ""))
    return " ".join(parts).lower()


def find_gaps(nodes: List[Dict], text: str, wiring_manifest: List[Dict]) -> List[Dict]:
    gaps: List[Dict] = []
    flow_low = _flow_text(nodes)
    rubric_by_id = {r["id"]: r for r in rubric.RUBRIC}

    # Semantic concepts present in the source but missing from the flow.
    if text and len(text.strip()) >= 200:
        src_low = text.lower()
        for rid, kws in _SEMANTIC_CONCEPTS.items():
            in_src = any(k in src_low for k in kws)
            in_flow = any(k in flow_low for k in kws)
            if in_src and not in_flow:
                r = rubric_by_id.get(rid, {})
                gaps.append({
                    "rubric_id": rid,
                    "severity": "warn",
                    "evidence": f"Source mentions {rid} concept ({', '.join(kws[:2])}…) but no flow node models it.",
                    "suggested_fix": r.get("requires", ""),
                })

    # Manifest cross-check: any system referenced but not really backed.
    for m in (wiring_manifest or []):
        if m.get("status") == "MISSING_FROM_MANIFEST":
            gaps.append({
                "rubric_id": "RW",
                "severity": "warn",
                "evidence": f"System '{m.get('system')}' referenced in the document but not wired in the flow.",
                "suggested_fix": "Add node inputs sourced from dlp_context.load_dlp_context (mock) for this system.",
            })

    return gaps


_CRITIC_TOOLS = [{
    "type": "function",
    "function": {
        "name": "report_gap",
        "description": "Report a single coverage gap against the rubric.",
        "parameters": {
            "type": "object",
            "properties": {
                "rubric_id":     {"type": "string"},
                "severity":      {"type": "string", "enum": ["error", "warn"]},
                "evidence":      {"type": "string"},
                "suggested_fix": {"type": "string"},
            },
            "required": ["rubric_id", "evidence"],
        },
    },
}]


class CoverageCriticAgent(BaseAgent):
    NAME = "coverage_critic"
    ACTION_TOOLS = ["report_gap"]

    @property
    def SYSTEM_PROMPT(self) -> str:
        return ("You audit an extracted DLP flow against the rubric and report what the source "
                "contains but the flow misses. Cite evidence and a concrete fix per gap.")

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return _CRITIC_TOOLS

    def _dispatch(self, fn_name, fn_args, state):
        if fn_name == "report_gap":
            state.setdefault("critic_gaps", []).append({
                "rubric_id":     fn_args.get("rubric_id"),
                "severity":      fn_args.get("severity", "warn"),
                "evidence":      fn_args.get("evidence"),
                "suggested_fix": fn_args.get("suggested_fix", ""),
            })
            return {"logged": len(state["critic_gaps"])}
        return {"error": f"Unknown tool: {fn_name}"}

    def _build_user_message(self, state: Dict) -> str:
        return "Audit this flow against the rubric."

    def analyze(self, nodes: List[Dict], text: str, wiring_manifest: List[Dict]) -> AgentResult:
        gaps = find_gaps(nodes, text, wiring_manifest)
        return AgentResult(
            outcome="audited",
            summary=f"Coverage critic: {len(gaps)} gap(s) found.",
            traces=[{"type": "coverage_critique", "step": 1, "gaps": gaps}],
            data={"critic_gaps": gaps},
        )

    def _deterministic(self, state: Dict) -> AgentResult:
        return self.analyze(state.get("nodes") or [], state.get("pdf_text") or "",
                            state.get("wiring_manifest") or [])
