"""
Claim Orchestrator
Coordinates the full agent pipeline for Stage 2 (claim processing):

  Triage → Validate → Execute (per DLP) → Recommend → Escalate (if needed)

Returns the same response shape as the dev version's /walk endpoint
so the frontend requires zero changes.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Tuple

from agent import mock_systems as mocks
from agents.triage_agent        import TriageAgent
from agents.validation_agent    import ValidationAgent
from agents.execution_agent     import ExecutionAgent
from agents.recommendation_agent import RecommendationAgent
from agents.escalation_agent    import EscalationAgent


# ── Singleton agent instances (stateless — safe to share) ─────────────────────
_triage     = TriageAgent()
_validation = ValidationAgent()
_execution  = ExecutionAgent()
_recommend  = RecommendationAgent()
_escalation = EscalationAgent()


async def orchestrate_claim(
    claim_id: str,
    dlp_id_override: str = "",
    provided_inputs: Dict[str, str] | None = None,
    interactive: bool = False,
) -> Tuple[Dict[str, Any], List[Dict]]:
    """
    Full pipeline. Returns (state, all_traces) matching the dev /walk response shape.

    `provided_inputs` / `interactive` enable human-in-the-loop: when interactive,
    execution pauses at any branch the agent cannot resolve and returns
    status='awaiting_input' with a pending_input describing the question. Re-call
    with the reviewer's answer merged into provided_inputs to resume.
    """
    all_traces: List[Dict] = []
    state: Dict[str, Any]  = {
        "claim_id": claim_id,
        "provided_inputs": dict(provided_inputs or {}),
        "interactive": interactive,
    }

    # ── 0. Load claim ──────────────────────────────────────────────────────────
    claim = mocks.get_claim(claim_id)
    if not claim:
        return {"final_disposition": "error", "final_summary": f"Claim {claim_id} not found."}, []
    state["claim"] = claim

    def _collect(result, agent_name: str):
        for t in (result.traces or []):
            t.setdefault("agent", agent_name)
            all_traces.append(t)

    # ── 1. Triage ──────────────────────────────────────────────────────────────
    triage_result = await _triage.run(state)
    _collect(triage_result, "triage")
    triage_plan = triage_result.data

    # Use explicit override if provided, else first DLP from triage
    dlp_sequence: List[str] = triage_plan.get("dlp_sequence", [])
    if dlp_id_override:
        dlp_sequence = [dlp_id_override]
    elif claim.get("scenario") and not dlp_sequence:
        dlp_sequence = [claim["scenario"]]

    if not dlp_sequence:
        dlp_sequence = ["DIN-01-200-115"]   # default

    # ── 2. Validate claim data ─────────────────────────────────────────────────
    val_result = _validation.run_claim_validation(claim)
    _collect(val_result, "validation")
    state["validation"] = val_result.data

    if val_result.outcome == "invalid":
        errors = [i for i in val_result.data.get("issues", []) if i["severity"] == "error"]
        if errors:
            # Hard validation failure → escalate immediately
            state["escalation_reason"] = f"Claim failed data validation: {errors[0]['detail']}"
            esc = await _escalation.run(state)
            _collect(esc, "escalation")
            return _build_response(state, "escalated", f"Claim failed validation and was escalated. {esc.summary}"), all_traces

    # ── 3. Execute each DLP in sequence ───────────────────────────────────────
    final_disposition = "unknown"
    final_summary     = ""

    for dlp_id in dlp_sequence:
        state["dlp_id"] = dlp_id
        state.pop("done", None)

        exec_result = await _execution.run(state)
        _collect(exec_result, "execution")
        state["execution"] = exec_result.data

        final_disposition = exec_result.outcome
        final_summary     = exec_result.summary

        # Human-in-the-loop: the walk paused for reviewer input. Return a
        # response that asks the question; the caller resumes with the answer.
        if final_disposition == "awaiting_input":
            state["final_disposition"] = "awaiting_input"
            state["final_summary"]     = final_summary
            pending = exec_result.data.get("pending_input") or state.get("pending_input")
            resp = _build_response(state, "awaiting_input", final_summary)
            resp["status"]        = "awaiting_input"
            resp["pending_input"] = pending
            return resp, all_traces

        # If a DLP produced a definitive outcome, stop processing further DLPs
        if final_disposition in ("linked", "denied", "overridden", "priced", "routed"):
            break

    state["final_disposition"] = final_disposition
    state["final_summary"]     = final_summary

    # ── 4. Escalate if unresolved ──────────────────────────────────────────────
    if final_disposition == "unknown":
        state["escalation_reason"] = "Flow engine reached no deterministic outcome after all DLP passes."
        esc = await _escalation.run(state)
        _collect(esc, "escalation")
        state["escalation"]       = esc.data
        final_disposition         = "escalated"
        final_summary             = esc.summary
        state["final_disposition"] = final_disposition
        state["final_summary"]     = final_summary

    # ── 5. Generate recommendation ────────────────────────────────────────────
    rec_result = await _recommend.run(state)
    _collect(rec_result, "recommendation")
    state["recommendation"] = rec_result.data

    return _build_response(state, final_disposition, final_summary), all_traces


def _build_response(state: Dict, disposition: str, summary: str) -> Dict:
    """Build the response dict that matches dev /walk shape."""
    exec_data = state.get("execution", {})
    rec_data  = state.get("recommendation", {})
    esc_data  = state.get("escalation", {})
    triage    = state.get("triage", {})

    return {
        # Core fields (same as dev /walk)
        "final_disposition": disposition,
        "final_summary":     summary,
        "executed_path":     exec_data.get("path", []),

        # Agent-version extras (ignored by frontend if not consumed)
        "agent_version":     True,
        "status":            "awaiting_input" if disposition == "awaiting_input" else "complete",
        "assumptions":       exec_data.get("assumptions", []),
        "triage":            triage,
        "validation":        state.get("validation", {}),
        "recommendation":    rec_data,
        "escalation":        esc_data or None,
        "multi_hold":        triage.get("multi_hold", False),
        "flags":             triage.get("flags", []),
    }


# ── Stage 1: DLP upload pipeline ──────────────────────────────────────────────

def _apply_mock_wiring(nodes) -> tuple[int, int]:
    """Per the agreed policy: mock-wire external/un-backed node inputs so the flow can
    PROCEED, and label the node so the placeholder is visible.

    - An external value attributable to a known system → data_model_source becomes
      'dlp_context.load_dlp_context' (the generic mock loader provides a labeled value).
    - An external value we cannot attribute → 'NEEDS_WIRING:<original>' (flagged, still
      mocked-to-proceed by the loader).
    - Any node we touch gets review_state='needs_wiring' so the UI shows it is mock.

    Human-intervention / other-DLP branches are modeled as END nodes by the extractor, so
    this never fabricates a continuation past them. Returns (rewired_count, flagged_count).
    Run AFTER the wiring manifest is built (it reads the original sources for attribution).
    """
    from agents import extraction_rubric as rubric
    known = set(rubric.SYSTEM_KEYWORDS.keys())
    rewired = flagged = 0
    for n in nodes or []:
        touched = False
        for inp in (n.get("inputs") or []):
            src = str(inp.get("data_model_source") or "")
            if src.startswith("dlp_context"):
                rewired += 1; touched = True; continue
            if src.startswith("NEEDS_WIRING:"):
                flagged += 1; touched = True; continue
            if rubric.looks_like_external_field(src):
                if rubric.system_for_source(src) in known:
                    inp["data_model_source"] = "dlp_context.load_dlp_context"
                    rewired += 1
                else:
                    inp["data_model_source"] = f"NEEDS_WIRING:{src}"
                    flagged += 1
                touched = True
        if touched:
            n["review_state"] = "needs_wiring"
    return rewired, flagged


async def orchestrate_dlp_upload(
    dlp_name: str,
    dlp_id:   str,
    region:   str,
    lob:      str,
    reviewer: str,
    comment:  str,
    pdf_bytes: bytes | None,
    scope_regions: List[str] | None,
) -> Dict:
    """
    Stage 1 pipeline:
      Extract (if PDF) → Validate flow structure → Store → Return
    Adds Change Summary and Validation traces to the processing log.
    """
    from agent.dlp_store import store as dlp_store
    from agent import pdf_parser
    from agents.extraction_agent       import ExtractionAgent
    from agents.validation_agent       import ValidationAgent
    from agents.wiring_mapper_agent     import WiringMapperAgent
    from agents.dependency_sequencer_agent import DependencySequencerAgent
    from agents.coverage_critic_agent   import CoverageCriticAgent

    _extractor  = ExtractionAgent()
    _validator  = ValidationAgent()
    _mapper     = WiringMapperAgent()
    _sequencer  = DependencySequencerAgent()
    _critic     = CoverageCriticAgent()

    processing_log: List[Dict] = []
    llm_call_log:   List[Dict] = []
    pdf_nodes = None
    text      = ""
    used_llm  = False

    def _log(step, status, detail):
        processing_log.append({"step": step, "status": status, "detail": detail})

    _log("DLP Upload Received", "ok", f"'{dlp_name}' submitted by {reviewer}")

    # ── Extract from PDF ───────────────────────────────────────────────────────
    if pdf_bytes:
        try:
            text = pdf_parser.extract_pdf_text(pdf_bytes)
            _log("Text Extracted", "ok", f"{len(text):,} characters extracted")

            if len(text.strip()) < 200:
                # Scanned / image-only PDF: there is no text for the text-based extraction
                # agent to read, so it would yield 0 nodes ("decision flow not extracted").
                # Route to the vision-capable extractor, which renders the pages to images
                # and sends them to the Azure (vision) model.
                _log("Scanned PDF detected", "ok",
                     f"Only {len(text.strip())} chars of text — using vision extraction (page images).")
                pdf_nodes, llm_call_log = await pdf_parser.generate_flow_nodes(
                    text, dlp_name, dlp_id, lob, region,
                    file_bytes=pdf_bytes, scope_regions=scope_regions,
                )
                pdf_nodes = pdf_nodes or []
                _log("AI Flow Generation", "ok" if pdf_nodes else "warn",
                     f"Vision extraction produced {len(pdf_nodes)} nodes.")
            else:
                ext_state = {
                    "pdf_text":   text,
                    "dlp_name":   dlp_name,
                    "dlp_id":     dlp_id,
                    "lob":        lob,
                    "region":     region,
                }
                ext_result  = await _extractor.run(ext_state)
                pdf_nodes   = ext_result.data.get("nodes") or []
                llm_call_log = ext_result.traces
                used_llm    = bool(ext_result.used_llm)

                gaps = ext_result.data.get("coverage_gaps", [])
                _log("AI Flow Generation", "ok",
                     f"Extraction agent produced {len(pdf_nodes)} nodes. "
                     f"Coverage gaps flagged: {len(gaps)}.")
                if gaps:
                    for g in gaps:
                        _log("Coverage Gap", "warn", f"{g.get('type')}: {g.get('description')}")

        except Exception as e:
            _log("PDF Processing", "error", f"Failed: {e}. Using template fallback.")
            pdf_nodes = None
    else:
        _log("PDF Ingested", "skipped", "No PDF attached — template flow will be used")

    # ── Verification pipeline: map external systems, sequence co-pend codes, critique ──
    wiring_manifest:     List[Dict] = []
    dependency_manifest: List[Dict] = []
    if pdf_nodes:
        # B. Wiring Mapper — every external system + the data fields it reads/compares.
        map_res = _mapper.analyze(pdf_nodes, text)
        wiring_manifest = map_res.data.get("wiring_manifest", [])
        # C. Dependency Sequencer — which other codes must resolve first.
        seq_res = _sequencer.analyze(pdf_nodes, text, dlp_name or dlp_id)
        dependency_manifest = seq_res.data.get("dependency_manifest", [])
        # D. Coverage Critic — what the source contains but the flow misses.
        crit_res   = _critic.analyze(pdf_nodes, text, wiring_manifest)
        critic_gaps = crit_res.data.get("critic_gaps", [])

        # D(revise). Bounded feedback: re-run the extractor once with the gaps (LLM path only).
        if critic_gaps and used_llm and text and len(text.strip()) >= 200:
            try:
                rev_state = {
                    "pdf_text": text, "dlp_name": dlp_name, "dlp_id": dlp_id,
                    "lob": lob, "region": region, "revision_gaps": critic_gaps,
                }
                rev_result = await _extractor.run(rev_state)
                rev_nodes  = rev_result.data.get("nodes") or []
                if rev_nodes:
                    pdf_nodes = rev_nodes
                    map_res = _mapper.analyze(pdf_nodes, text)
                    wiring_manifest = map_res.data.get("wiring_manifest", [])
                    seq_res = _sequencer.analyze(pdf_nodes, text, dlp_name or dlp_id)
                    dependency_manifest = seq_res.data.get("dependency_manifest", [])
                    crit_res = _critic.analyze(pdf_nodes, text, wiring_manifest)
                    critic_gaps = crit_res.data.get("critic_gaps", [])
                    _log("Coverage Revision", "ok",
                         f"Re-extracted after critic feedback — {len(pdf_nodes)} nodes, "
                         f"{len(critic_gaps)} gap(s) remaining.")
            except Exception as e:
                _log("Coverage Revision", "warn", f"Revision pass skipped: {e}")

        # Mock-wire external inputs so the flow proceeds, labeled needs_wiring (policy #2).
        rewired, flagged = _apply_mock_wiring(pdf_nodes)

        _log("External Systems Mapped", "ok" if wiring_manifest else "skipped",
             f"{len(wiring_manifest)} external system(s) in the wiring manifest "
             f"({rewired} mock-wired, {flagged} flagged NEEDS_WIRING). All values are mock placeholders.")
        for m in wiring_manifest:
            tag = "warn" if m.get("status") == "MISSING_FROM_MANIFEST" else "ok"
            _log("Wiring Manifest", tag,
                 f"{m.get('system')} [{m.get('status')}] — fields: {', '.join(m.get('fields') or []) or '(none)'}")
        if dependency_manifest:
            _log("Code Dependencies", "ok",
                 f"{len(dependency_manifest)} code(s) must resolve before this DLP: "
                 + ", ".join(d.get("code") for d in dependency_manifest))
        for g in critic_gaps:
            _log("Coverage Gap", g.get("severity", "warn"),
                 f"[{g.get('rubric_id')}] {g.get('evidence')}")

    # ── Create flow in store ───────────────────────────────────────────────────
    flow = dlp_store.create_upload(
        dlp_name=dlp_name.strip(), dlp_id=dlp_id.strip(),
        region=region, lob=lob, reviewer=reviewer.strip(),
        comment=comment.strip(), pdf_nodes=pdf_nodes,
        llm_call_log=llm_call_log,
        wiring_manifest=wiring_manifest, dependency_manifest=dependency_manifest,
    )

    if pdf_bytes:
        dlp_store.store_pdf(flow["dlp_id"], pdf_bytes)

    # ── Validate the produced flow (structural + rubric gate) ──────────────────
    val_result = _validator.run_flow_validation(flow)
    errors  = [i for i in val_result.data.get("issues", []) if i["severity"] == "error"]
    warns   = [i for i in val_result.data.get("issues", []) if i["severity"] == "warn"]

    if errors:
        for e in errors:
            _log("Flow Validation", "error", e["detail"])
    if warns:
        for w in warns:
            _log("Flow Validation", "warn", w["detail"])
    if not errors and not warns:
        _log("Flow Validation", "ok", "Flow structure valid — no issues found.")

    # Rubric gate: external-field wiring contract + dependency routing.
    rub_valid, rub_issues = _validator.validate_flow_against_rubric(
        flow, pdf_text=text, wiring_manifest=wiring_manifest, dependency_manifest=dependency_manifest)
    for i in rub_issues:
        _log("Rubric Gate", i["severity"], f"[{i.get('rubric_id')}] {i['code']}: {i['detail']}")
    if rub_valid and not rub_issues:
        _log("Rubric Gate", "ok", "No un-wired external fields; dependency routing valid.")

    _log("DLP Ready for Review", "ok",
         "All sections updated. Rule Validation, Summary, and Audit Trail are now populated.")

    flow["processing_log"]      = processing_log
    flow["agent_version"]       = True
    flow["validation_summary"]  = val_result.data
    flow["rubric_validation"]   = {"valid": rub_valid, "issues": rub_issues}
    return flow
