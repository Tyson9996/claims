"""
Dependency / Co-pend Sequencer Agent
-------------------------------------
Answers the question the extractor never asked: "which OTHER hold/info codes must be
resolved BEFORE this DLP's code, and where does each route?"  Emits a DEPENDENCY MANIFEST
the gate and the UI can act on.  This is the analogue of PRP10's `other_pend_codes`.

Branches gated on another DLP/hold code are handoffs — the extractor models them as END
nodes; this manifest records the dependency + the routing target so nothing is dropped.

Deterministic by design: scans the source text (or node labels/descriptions when text is
sparse) for code tokens sitting near sequencing triggers ("first", "before", "must be
worked", "replacement", …).
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from agents.base import AgentResult, BaseAgent


# Plan-style hold/info code token: 2-4 letters + 2-4 digits (CH396, CLP23, CI471, CLD59 …).
_CODE_RE = re.compile(r"\b([A-Z]{2,4}\d{2,4}[A-Z]?)\b")

# Phrases that indicate a sequencing/precedence relationship.
_TRIGGERS = (
    "first", "before", "must be worked", "must be resolved", "prior to", "work the",
    "resolve the", "replacement", "linked or unlinked", "co-pend", "copend", "co pend",
    "pended", "previously", "outstanding",
)


def _node_text(nodes: List[Dict]) -> str:
    parts: List[str] = []
    for n in nodes or []:
        parts.append(str(n.get("label") or ""))
        parts.append(str(n.get("description") or ""))
    return " ".join(parts)


def _route_for(code: str, nodes: List[Dict]) -> Optional[str]:
    """Find a node that handles this code / a replacement handoff, to route the dependency to."""
    code_low = code.lower()
    for n in nodes or []:
        blob = f"{n.get('label','')} {n.get('description','')}".lower()
        if code_low in blob:
            return n.get("id")
    # fall back to a replacement/route handoff node if one exists
    for n in nodes or []:
        nid = str(n.get("id") or "")
        if "replacement" in nid or "route" in nid or "handoff" in nid:
            return nid
    return None


def _outcome_codes(nodes: List[Dict], scan: str) -> set:
    """Codes that are DENIAL/OUTCOME codes, not prerequisites — they must never be
    treated as 'work before this DLP'. A code is an outcome if it is the action code of a
    deny (route_or_deny) node, or if it appears as the object of a denial ('deny ... with CODE',
    'with CODE')."""
    out: set = set()
    for n in nodes or []:
        act = n.get("action") or {}
        if act.get("tool") == "route_or_deny" and (act.get("args") or {}).get("action") == "deny":
            code = (act.get("args") or {}).get("code")
            if code:
                out.add(str(code).upper())
    # textual: a code that is the object of "with" (deny ... with CODE) is an outcome, not a prerequisite
    for m in re.finditer(r"\bwith\s+([A-Z]{2,4}\d{2,4}[A-Z]?)\b", scan):
        out.add(m.group(1).upper())
    return out


def build_dependency_manifest(nodes: List[Dict], text: str, this_code: str = "") -> List[Dict]:
    scan = text if (text and len(text.strip()) >= 200) else _node_text(nodes)
    this_up = (this_code or "").upper()
    outcome_codes = _outcome_codes(nodes, scan)
    entries: Dict[str, Dict] = {}
    rank = 0
    for line in re.split(r"[\n.;]", scan):
        low = line.lower()
        if not any(t in low for t in _TRIGGERS):
            continue
        for code in _CODE_RE.findall(line):
            cu = code.upper()
            if this_up and cu == this_up:
                continue
            if cu in outcome_codes:
                # a denial/outcome code (e.g. CLD60, CED12) is never a prerequisite
                continue
            if cu in entries:
                continue
            rank += 1
            entries[cu] = {
                "code": cu,
                "must_resolve_before": this_up or "this DLP",
                "ordering_rank": rank,
                "source_quote": line.strip()[:180],
                "routing_target": _route_for(cu, nodes),
            }
    return list(entries.values())


_SEQ_TOOLS = [{
    "type": "function",
    "function": {
        "name": "submit_dependency_manifest",
        "description": "Submit the list of other hold/info codes that must resolve before this DLP.",
        "parameters": {
            "type": "object",
            "properties": {
                "manifest": {"type": "array", "items": {"type": "object"}},
                "reasoning": {"type": "string"},
            },
            "required": ["manifest"],
        },
    },
}]


class DependencySequencerAgent(BaseAgent):
    NAME = "dependency_sequencer"
    ACTION_TOOLS = ["submit_dependency_manifest"]

    @property
    def SYSTEM_PROMPT(self) -> str:
        return ("You identify which other hold/info codes must be resolved before the current DLP's "
                "code, and where each routes. A code that must resolve first is a handoff (END node).")

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return _SEQ_TOOLS

    def _dispatch(self, fn_name, fn_args, state):
        if fn_name == "submit_dependency_manifest":
            state["dependency_manifest"] = fn_args.get("manifest", [])
            state["done"] = True
            return {"received": len(state["dependency_manifest"])}
        return {"error": f"Unknown tool: {fn_name}"}

    def _build_user_message(self, state: Dict) -> str:
        return "List the codes that must resolve before this DLP."

    def analyze(self, nodes: List[Dict], text: str, this_code: str = "") -> AgentResult:
        manifest = build_dependency_manifest(nodes, text, this_code)
        return AgentResult(
            outcome="sequenced",
            summary=f"Dependency manifest: {len(manifest)} prerequisite code(s).",
            traces=[{"type": "dependency_manifest", "step": 1, "manifest": manifest}],
            data={"dependency_manifest": manifest},
        )

    def _deterministic(self, state: Dict) -> AgentResult:
        return self.analyze(state.get("nodes") or [], state.get("pdf_text") or "",
                            state.get("dlp_code") or state.get("dlp_name") or "")
