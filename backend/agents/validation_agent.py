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

from collections import Counter
from datetime import date
from typing import Dict, List, Tuple

from agents.base import AgentResult, BaseAgent
from agents import extraction_rubric as rubric

REQUIRED_CLAIM_FIELDS = [
    "claim_id", "claim_form", "dos_from", "dos_to",
    "member_id", "vendor_id", "provider_id", "region", "lob",
]

KNOWN_TOOLS = {
    # legacy AUH12-era tools
    "cigna_check", "lookup_member_auths", "referral_match",
    "link_referral", "auth_exception_lookup", "route_or_deny", "declare_complete",
    # general extractor action tools (see pdf_parser._SCHEMA "Available action tools")
    "override_adjustment", "price_claim", "adjudicate_claim", "resolve_hold", "lookup_data",
    # operator-step tools: navigation / value-capture / add-note steps (carry inputs:[])
    "note", "navigate",
}

# Multi-way decision conditions that count as an explicit else/none/catch-all branch.
_CATCHALL_CONDITIONS = {
    "", "else", "default", "other", "others", "otherwise", "none", "no match", "n/a", "na",
    "*", "any", "any other", "all other", "all others", "remaining", "neither", "unknown",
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

        # Build adjacency. These flows carry edges ON the nodes (decision.outputs[].target_node
        # and action/start.next), NOT in a top-level `edges` array — read both so the structural
        # checks reflect the real graph instead of reporting every node as a dead end.
        out_edges: Dict[str, List[str]] = {nid: [] for nid in nodes}
        for e in edges:
            src = e.get("source") or e.get("from")
            if src in out_edges:
                out_edges[src].append(e.get("target") or e.get("to", ""))
        for nid, node in nodes.items():
            for o in (node.get("outputs") or []):
                tgt = o.get("target_node") or o.get("target") or o.get("to")
                if tgt:
                    out_edges[nid].append(tgt)
            nxt = node.get("next")
            if nxt:
                out_edges[nid].append(nxt)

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

        # ── Structural-fidelity checks (general; warn-only — never block validity) ─────
        # These catch the extractor's modelling-fidelity failure modes surfaced by the DUP01
        # review. All warn-level so they never flip `valid`; they only feed validation_summary.
        issues.extend(self._structural_fidelity_checks(nodes, out_edges))

        errors = [i for i in issues if i["severity"] == "error"]
        return len(errors) == 0, issues

    @staticmethod
    def _structural_fidelity_checks(nodes: Dict[str, Dict], out_edges: Dict[str, List[str]]) -> List[Dict]:
        """Domain-agnostic structural checks for extractor fidelity (all warn-level)."""
        issues: List[Dict] = []

        # (1) Reachability — any node not reachable from a start node.
        start_ids = [nid for nid, n in nodes.items() if n.get("type") == "start"]
        if start_ids:
            seen: set = set()
            stack = list(start_ids)
            while stack:
                cur = stack.pop()
                if cur in seen:
                    continue
                seen.add(cur)
                for t in out_edges.get(cur, []):
                    if t in nodes and t not in seen:
                        stack.append(t)
            for nid, n in nodes.items():
                if nid not in seen and n.get("type") != "start":
                    issues.append({"severity": "warn", "code": "UNREACHABLE_NODE",
                                   "detail": f"Node '{nid}' is not reachable from any start node.",
                                   "node_id": nid})

        code_counter: Counter = Counter()
        for nid, node in nodes.items():
            ntype = node.get("type", "")
            meta  = node.get("metadata") or {}

            # (2) Multi-way decision missing an explicit else/none/catch-all branch.
            if ntype == "decision":
                outs = node.get("outputs") or []
                if len(outs) >= 3:
                    conds = [str(o.get("condition") or o.get("label") or "").strip().lower() for o in outs]
                    if not any(c in _CATCHALL_CONDITIONS for c in conds):
                        issues.append({"severity": "warn", "code": "MULTIWAY_NO_ELSE",
                                       "detail": (f"Decision '{nid}' has {len(outs)} branches but no explicit "
                                                  f"else/none/'no match' branch — verify the 'none of the above' "
                                                  f"case is modelled."), "node_id": nid})

                # (3) Hollow loop — a 'more candidates/categories?' test without metadata.loop.
                lbl = str(node.get("label") or "").lower()
                looks_loop = nid.startswith("decision_more") or (
                    "more" in lbl and any(w in lbl for w in
                                          ("candidate", "categor", "claim", "item", "duplicate", "line", "record")))
                if looks_loop and not meta.get("loop"):
                    issues.append({"severity": "warn", "code": "HOLLOW_LOOP",
                                   "detail": (f"Loop-test '{nid}' has no metadata.loop describing the collection / "
                                              f"item_key / scope — the per-item iteration is likely not modelled."),
                                   "node_id": nid})

            # (4)/(5) Opaque comparison input — bundled fields instead of metadata.compared_fields.
            has_compared_fields = bool(meta.get("compared_fields"))
            for inp in (node.get("inputs") or []):
                name = str(inp.get("variable") or inp.get("data_model_variable") or "").lower()
                if name.endswith(rubric.OPAQUE_INPUT_SUFFIXES):
                    if ntype == "action":
                        issues.append({"severity": "warn", "code": "ACTION_HAS_COMPARISON_INPUT",
                                       "detail": (f"Action '{nid}' carries a comparison input '{name}' — comparison "
                                                  f"belongs on a decision; a navigate/note/initialise action should "
                                                  f"have inputs:[]."), "node_id": nid})
                    elif not has_compared_fields:
                        issues.append({"severity": "warn", "code": "OPAQUE_COMPARISON_INPUT",
                                       "detail": (f"Node '{nid}' bundles compared values into one opaque input "
                                                  f"'{name}' — list each concrete field under metadata.compared_fields."),
                                       "node_id": nid})
                    break

            # (7) Supporting-only node routing to a denial.
            if meta.get("standalone_denial_allowed") is False:
                for t in out_edges.get(nid, []):
                    tn = nodes.get(t) or {}
                    tact = tn.get("action") if isinstance(tn.get("action"), dict) else {}
                    if ("deny" in t.lower() or "denied" in t.lower()
                            or (tact.get("args") or {}).get("action") == "deny"):
                        issues.append({"severity": "warn", "code": "SUPPORTING_REACHES_DENIAL",
                                       "detail": (f"Node '{nid}' is tagged supporting-only "
                                                  f"(standalone_denial_allowed:false) but routes to denial '{t}' — "
                                                  f"supporting factors must only record a finding, not deny."),
                                       "node_id": nid})
                        break

            # (6) collect outcome codes for the duplicate-concept check.
            act = node.get("action")
            if isinstance(act, dict):
                code = (act.get("args") or {}).get("code")
                if code:
                    code_counter[str(code).strip().upper()] += 1

        # (6) Duplicate concept — the same outcome code applied by 3+ distinct nodes.
        for code, c in code_counter.items():
            if c >= 3:
                issues.append({"severity": "warn", "code": "DUPLICATE_CONCEPT",
                               "detail": (f"Outcome code '{code}' is applied by {c} different nodes — verify these "
                                          f"are genuinely distinct roles (tag metadata.role/doc_layer) and not a "
                                          f"duplicated concept.")})

        return issues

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
            nested claim path instead of a context loader / NEEDS_WIRING flag (rubric GW).
          - DEP_ROUTE_INVALID      : a dependency-manifest routing_target is not a real node id (G4).
        Warnings (surface as TODOs):
          - NEEDS_WIRING           : an input explicitly flagged for wiring (GW).
          - SYSTEM_NOT_MAPPED      : a system the source references is not truly wired (G3).
          - CALLOUTS_NOT_CAPTURED  : the source has Warning/Note/Tip callouts the flow does not mention (G1).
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
                                   "rubric_id": "GW", "node_id": nid})
                elif rubric.looks_like_external_field(src):
                    issues.append({"severity": "error", "code": "UNWIRED_EXTERNAL_FIELD",
                                   "detail": (f"Node '{nid}' input '{var}' reads external value from "
                                              f"'{src}' — must use dlp_context.load_dlp_context (mock) "
                                              f"or NEEDS_WIRING, not a fabricated claim path."),
                                   "rubric_id": "GW", "node_id": nid})

        # R4 — dependency routing targets must be real nodes.
        for dep in dependency_manifest:
            tgt = dep.get("routing_target")
            if tgt and tgt not in node_ids:
                issues.append({"severity": "error", "code": "DEP_ROUTE_INVALID",
                               "detail": f"Dependency code '{dep.get('code')}' routes to '{tgt}', "
                                         f"which is not a node in the flow.",
                               "rubric_id": "G4"})

        # SYSTEM_NOT_MAPPED — systems the source references but the manifest does not truly back.
        scan_text = pdf_text if (pdf_text and len(pdf_text.strip()) >= 200) else self._flow_blob(nodes)
        expected = rubric.expected_systems_for_text(scan_text)
        mapped = {m.get("system") for m in wiring_manifest if m.get("status") != "MISSING_FROM_MANIFEST"}
        for system in sorted(expected - mapped):
            issues.append({"severity": "warn", "code": "SYSTEM_NOT_MAPPED",
                           "detail": f"Source references external system '{system}' but it is not wired in the flow.",
                           "rubric_id": "G3"})

        # R3 — Warning/Note/Tip callouts present in the source but absent from the flow.
        if pdf_text and len(pdf_text.strip()) >= 200:
            src_low = pdf_text.lower()
            flow_low = self._flow_blob(nodes).lower()
            if any(k in src_low for k in ("warning", "note:", "tip:")) and \
               not any(k in flow_low for k in ("warning", "note", "tip", "cleared")):
                issues.append({"severity": "warn", "code": "CALLOUTS_NOT_CAPTURED",
                               "detail": "Source contains Warning/Note/Tip callouts not reflected in any flow node.",
                               "rubric_id": "G1"})

        # ── Operational-fidelity heuristics (general; warn-only, never block) ──────────
        def _txt(n): return f"{n.get('label','')} {n.get('description','')}".lower()

        # G11 — a job aid / decision tree modeled as a processing node.
        for n in nodes:
            if any(t in _txt(n) for t in rubric.JOB_AID_TERMS):
                issues.append({"severity": "warn", "code": "JOB_AID_AS_STEP",
                               "detail": f"Node '{n.get('id')}' looks like a job aid/decision tree — verify it is "
                                         f"not modeled as an operational step.", "rubric_id": "G11", "node_id": n.get("id")})

        # G10 — denial/outcome end nodes that may terminate without converging to the
        # closing spine (note → resolve → adjudicate → accept) when that spine exists.
        spine_present = any(any(s in _txt(n) for s in ("resolve", "adjudicate", "accept"))
                            for n in nodes if n.get("type") == "action")
        if spine_present:
            for n in nodes:
                if n.get("type") == "end" and any(d in _txt(n) for d in rubric.DENIAL_TERMS):
                    issues.append({"severity": "warn", "code": "OUTCOME_TERMINATES_EARLY",
                                   "detail": f"End node '{n.get('id')}' is a denial/outcome terminal — verify it "
                                             f"should converge to the closing spine (note/resolve/adjudicate/accept) "
                                             f"rather than ending.", "rubric_id": "G10", "node_id": n.get("id")})

        # G14 — duplicate / over-generic decision labels.
        dec_labels = [str(n.get("label", "")).strip().lower() for n in nodes if n.get("type") == "decision"]
        seen = set()
        for lbl in dec_labels:
            if lbl and lbl in seen:
                issues.append({"severity": "warn", "code": "GENERIC_DECISION_LABEL",
                               "detail": f"Decision label repeated ('{lbl}') — verify distinct source conditions "
                                         f"are not collapsed into one over-generic decision.", "rubric_id": "G14"})
            seen.add(lbl)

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
