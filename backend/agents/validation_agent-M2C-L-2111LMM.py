"""
Validation Agent — two modes:

  Stage 1 (DLP): validates a flow JSON for structural soundness
    - dangling branches (nodes with no outgoing edge)
    - missing terminal (end) nodes
    - decision nodes with fewer than 2 outgoing edges
    - action nodes referencing unknown tools

  Stage 2 (Claim): validates incoming claim data before flow execution
    - required fields present
    - date logic (dos_from <= dos_to, dos not in the future)
    - numeric fields parseable
    - hold_codes non-empty (claim should have a reason to be here)
"""
from __future__ import annotations

from datetime import date
from typing import Dict, List, Tuple

from agents.base import AgentResult, BaseAgent
from agents import extraction_rubric as rubric

REQUIRED_CLAIM_FIELDS = [
    "claim_id", "claim_form", "dos_from", "dos_to",
    "member_id", "vendor_id", "provider_id", "region", "lob",
]

KNOWN_TOOLS = {
    "cigna_check", "lookup_member_auths", "referral_match",
    "link_referral", "auth_exception_lookup", "route_or_deny", "declare_complete",
}


class ValidationAgent(BaseAgent):
    NAME = "validation"

    @property
    def SYSTEM_PROMPT(self) -> str:
        return ""

    @property
    def TOOLS_SCHEMA(self) -> List[Dict]:
        return []

    def _dispatch(self, fn_name, fn_args, state):
        return {}

    # ── Stage 1: DLP flow validation ──────────────────────────────────────────

    def validate_flow(self, flow: Dict) -> Tuple[bool, List[Dict]]:
        """
        Returns (is_valid, issues).
        Each issue: {"severity": "error"|"warn", "code": str, "detail": str}
        """
        issues: List[Dict] = []
        nodes  = {n["id"]: n for n in flow.get("nodes", [])}
        edges  = flow.get("edges", [])

        # Build adjacency
        out_edges: Dict[str, List[str]] = {nid: [] for nid in nodes}
        for e in edges:
            src = e.get("source") or e.get("from")
            if src in out_edges:
                out_edges[src].append(e.get("target") or e.get("to", ""))

        has_end = any(n.get("type") == "end" for n in nodes.values())
        if not has_end:
            issues.append({"severity": "error", "code": "NO_END_NODE",
                           "detail": "Flow has no terminal (end) node."})

        has_start = any(n.get("type") == "start" for n in nodes.values())
        if not has_start:
            issues.append({"severity": "error", "code": "NO_START_NODE",
                           "detail": "Flow has no start node."})

        for nid, node in nodes.items():
            ntype = node.get("type", "")
            outs  = out_edges.get(nid, [])

            if ntype == "decision" and len(outs) < 2:
                issues.append({"severity": "error", "code": "DECISION_UNDERBRANCHED",
                               "detail": f"Decision node '{nid}' has only {len(outs)} outgoing edge(s) — needs ≥ 2."})

            if ntype not in ("end",) and not outs:
                issues.append({"severity": "warn", "code": "DANGLING_NODE",
                               "detail": f"Node '{nid}' (type={ntype}) has no outgoing edges — possible dead end."})

            # Tool reference may be a plain string (node.tool / node.action) OR an action
            # object {"tool": "...", "args": {...}} as produced by the AI extractor.
            action = node.get("action")
            tool_ref = node.get("tool")
            if not tool_ref:
                tool_ref = action.get("tool") if isinstance(action, dict) else action
            if tool_ref and not isinstance(tool_ref, str):
                tool_ref = None  # malformed/non-string tool ref — skip the membership check
            if tool_ref and tool_ref not in KNOWN_TOOLS:
                issues.append({"severity": "warn", "code": "UNKNOWN_TOOL",
                               "detail": f"Node '{nid}' references unknown tool '{tool_ref}'."})

        errors = [i for i in issues if i["severity"] == "error"]
        return len(errors) == 0, issues

    # ── Stage 1b: Rubric gate (external-system wiring + dependency routing) ─────

    def validate_flow_against_rubric(
        self,
        flow: Dict,
        pdf_text: str = "",
        wiring_manifest: List[Dict] | None = None,
        dependency_manifest: List[Dict] | None = None,
    ) -> Tuple[bool, List[Dict]]:
        """
        Deterministic rubric enforcement (semantics are left to the Coverage Critic).

        Errors (block promotion to Active):
          - UNWIRED_EXTERNAL_FIELD : a node input reads an external value via a fabricated
            nested claim path instead of a context loader / NEEDS_WIRING flag (rubric RW).
          - DEP_ROUTE_INVALID      : a dependency-manifest routing_target is not a real node id (R4).
        Warnings (surface as TODOs):
          - NEEDS_WIRING           : an input explicitly flagged for wiring.
          - SYSTEM_NOT_MAPPED      : a system the source references is not truly wired (R4/R8/R11/R13/R15).
          - CALLOUTS_NOT_CAPTURED  : the source has Warning/Note/Tip callouts the flow does not mention (R3).
        """
        issues: List[Dict] = []
        nodes = flow.get("nodes", []) or []
        node_ids = {n.get("id") for n in nodes}
        wiring_manifest = wiring_manifest or flow.get("wiring_manifest") or []
        dependency_manifest = dependency_manifest or flow.get("dependency_manifest") or []

        # RW — every node input's data_model_source.
        for node in nodes:
            nid = node.get("id")
            for inp in (node.get("inputs") or []):
                src = str(inp.get("data_model_source") or "")
                var = inp.get("data_model_variable") or inp.get("variable") or "?"
                if src.startswith("NEEDS_WIRING:"):
                    issues.append({"severity": "warn", "code": "NEEDS_WIRING",
                                   "detail": f"Node '{nid}' input '{var}' is flagged for wiring: {src[13:].strip()}",
                                   "rubric_id": "RW", "node_id": nid})
                elif rubric.looks_like_external_field(src):
                    issues.append({"severity": "error", "code": "UNWIRED_EXTERNAL_FIELD",
                                   "detail": (f"Node '{nid}' input '{var}' reads external value from "
                                              f"'{src}' — must use dlp_context.load_dlp_context (mock) "
                                              f"or NEEDS_WIRING, not a fabricated claim path."),
                                   "rubric_id": "RW", "node_id": nid})

        # R4 — dependency routing targets must be real nodes.
        for dep in dependency_manifest:
            tgt = dep.get("routing_target")
            if tgt and tgt not in node_ids:
                issues.append({"severity": "error", "code": "DEP_ROUTE_INVALID",
                               "detail": f"Dependency code '{dep.get('code')}' routes to '{tgt}', "
                                         f"which is not a node in the flow.",
                               "rubric_id": "R4"})

        # SYSTEM_NOT_MAPPED — systems the source references but the manifest does not truly back.
        scan_text = pdf_text if (pdf_text and len(pdf_text.strip()) >= 200) else self._flow_blob(nodes)
        expected = rubric.expected_systems_for_text(scan_text)
        mapped = {m.get("system") for m in wiring_manifest if m.get("status") != "MISSING_FROM_MANIFEST"}
        for system in sorted(expected - mapped):
            issues.append({"severity": "warn", "code": "SYSTEM_NOT_MAPPED",
                           "detail": f"Source references external system '{system}' but it is not wired in the flow.",
                           "rubric_id": "R4"})

        # R3 — Warning/Note/Tip callouts present in the source but absent from the flow.
        if pdf_text and len(pdf_text.strip()) >= 200:
            src_low = pdf_text.lower()
            flow_low = self._flow_blob(nodes).lower()
            if any(k in src_low for k in ("warning", "note:", "tip:")) and \
               not any(k in flow_low for k in ("warning", "note", "tip", "cleared")):
                issues.append({"severity": "warn", "code": "CALLOUTS_NOT_CAPTURED",
                               "detail": "Source contains Warning/Note/Tip callouts not reflected in any flow node.",
                               "rubric_id": "R3"})

        errors = [i for i in issues if i["severity"] == "error"]
        return len(errors) == 0, issues

    @staticmethod
    def _flow_blob(nodes: List[Dict]) -> str:
        parts: List[str] = []
        for n in nodes or []:
            parts.append(str(n.get("label") or ""))
            parts.append(str(n.get("description") or ""))
        return " ".join(parts)

    # ── Stage 2: Claim data validation ────────────────────────────────────────

    def validate_claim(self, claim: Dict) -> Tuple[bool, List[Dict]]:
        issues: List[Dict] = []

        for f in REQUIRED_CLAIM_FIELDS:
            if not claim.get(f):
                issues.append({"severity": "error", "code": "MISSING_FIELD",
                               "detail": f"Required field '{f}' is missing or empty."})

        dos_from_str = claim.get("dos_from", "")
        dos_to_str   = claim.get("dos_to",   "")
        try:
            dos_from = date.fromisoformat(dos_from_str)
            dos_to   = date.fromisoformat(dos_to_str)
            if dos_from > dos_to:
                issues.append({"severity": "error", "code": "DATE_RANGE_INVALID",
                               "detail": f"dos_from ({dos_from_str}) is after dos_to ({dos_to_str})."})
            if dos_to > date.today():
                issues.append({"severity": "warn", "code": "FUTURE_DOS",
                               "detail": f"dos_to ({dos_to_str}) is in the future."})
        except (ValueError, TypeError):
            issues.append({"severity": "error", "code": "DATE_PARSE_ERROR",
                           "detail": f"Could not parse dates: dos_from='{dos_from_str}', dos_to='{dos_to_str}'."})

        for field in ("billed_amount", "line_charge", "line_units"):
            val = claim.get(field)
            if val is not None and val != "":
                try:
                    float(val)
                except (ValueError, TypeError):
                    issues.append({"severity": "error", "code": "NUMERIC_PARSE_ERROR",
                                   "detail": f"Field '{field}' is not numeric: '{val}'."})

        hold_codes = claim.get("hold_codes") or []
        if isinstance(hold_codes, str):
            hold_codes = [h.strip() for h in hold_codes.split(";") if h.strip()]
        if not hold_codes:
            issues.append({"severity": "warn", "code": "NO_HOLD_CODES",
                           "detail": "Claim has no hold codes — nothing to resolve."})

        errors = [i for i in issues if i["severity"] == "error"]
        return len(errors) == 0, issues

    # ── AgentResult wrappers ───────────────────────────────────────────────────

    def run_flow_validation(self, flow: Dict) -> AgentResult:
        valid, issues = self.validate_flow(flow)
        errors = [i for i in issues if i["severity"] == "error"]
        warns  = [i for i in issues if i["severity"] == "warn"]
        traces = [{"type": "validation", "step": 1, "mode": "flow",
                   "valid": valid, "errors": errors, "warnings": warns}]
        return AgentResult(
            outcome="valid" if valid else "invalid",
            summary=(f"Flow valid — {len(warns)} warning(s)." if valid
                     else f"Flow invalid — {len(errors)} error(s), {len(warns)} warning(s)."),
            traces=traces,
            data={"valid": valid, "issues": issues},
        )

    def run_claim_validation(self, claim: Dict) -> AgentResult:
        valid, issues = self.validate_claim(claim)
        errors = [i for i in issues if i["severity"] == "error"]
        warns  = [i for i in issues if i["severity"] == "warn"]
        traces = [{"type": "validation", "step": 1, "mode": "claim",
                   "valid": valid, "errors": errors, "warnings": warns}]
        return AgentResult(
            outcome="valid" if valid else "invalid",
            summary=(f"Claim data valid — {len(warns)} warning(s)." if valid
                     else f"Claim data invalid — {len(errors)} error(s), {len(warns)} warning(s)."),
            traces=traces,
            data={"valid": valid, "issues": issues},
        )

    def _deterministic(self, state: Dict) -> AgentResult:
        if "flow" in state:
            return self.run_flow_validation(state["flow"])
        if "claim" in state:
            return self.run_claim_validation(state["claim"])
        return AgentResult(outcome="skipped", summary="Nothing to validate.", traces=[])

    async def run(self, state: Dict) -> AgentResult:
        return self._deterministic(state)
