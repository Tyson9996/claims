"""
AUH12 Agent Version — FastAPI app.
Same endpoint surface as the dev version. Internals wired through the Orchestrator.
Backend port: 8002  |  Frontend: 5176
"""
from __future__ import annotations

import asyncio
import logging
import os
import pathlib

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent import mock_systems as mocks
from agent.auh12_supervisor import run_auh12_agent
from agent.flow_engine import load_flow, list_flows, run_claim_through_flow
from agent.dlp_store import store as dlp_store
from agent import pdf_parser
from agent import dlp_jobs
from agent.scenarios import SCENARIOS, SCENARIO_BY_ID

from agents.orchestrator import orchestrate_claim, orchestrate_dlp_upload
from agents.explainer_agent import explain_walk
from agents.change_summary_agent import ChangeSummaryAgent
from agents.insights_agent import InsightsAgent
from agents.formula_agent import FormulaAgent
from agents.escalation_agent import get_escalation_queue, resolve_ticket
from agents.batch_scoring_agent import get_cached_scores, run_batch_sync, get_cache_meta, invalidate
from agents import playground_cache
from agents import review_store

load_dotenv(override=False)

app = FastAPI(title="AUH12 Claims Advisor — Agent Version", version="2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_change_summary = ChangeSummaryAgent()
_insights       = InsightsAgent()
_formula        = FormulaAgent()

# Strong refs to in-flight background extraction tasks so they aren't garbage-collected
# before they finish (asyncio only keeps weak refs to tasks).
_BG_TASKS: set = set()

# ── Models ────────────────────────────────────────────────────────────────────

class RunResponse(BaseModel):
    claim_id:          str
    final_disposition: str
    summary:           str
    traces:            list
    foundry_used:      bool
    # Human-in-the-loop extras
    status:            str = "complete"        # "complete" | "awaiting_input"
    pending_input:     dict | None = None      # question to put to the reviewer
    assumptions:       list = []               # low-confidence calls the agent made
    walk_narrative:    str = ""                # holistic "agent chatter" — why the claim routed as it did
    pricing:           dict | None = None      # breakdown: allowed / coinsurance / paid / denied / preliminary
    end_node_id:       str | None = None       # the actual end node reached
    end_node_label:    str | None = None       # human label of the reached end state


class WalkRequest(BaseModel):
    """Optional body for /walk — carries reviewer answers when resuming, plus any
    reviewer value edits (REVIEWER FUNCTIONS: recompute with corrected inputs)."""
    provided_inputs: dict[str, str] = {}
    # {"claim": {field: value}, "state": {key: value}} — reviewer edits to input values.
    value_overrides: dict[str, dict[str, object]] = {}


class ApproveRequest(BaseModel):
    """Body for Approve & Process Claim — commits the reviewer-corrected result."""
    reviewer: str = "Reviewer"
    provided_inputs: dict[str, str] = {}
    value_overrides: dict[str, dict[str, object]] = {}
    changes: list = []          # per-change reviewer reasoning: [{id, kind, label, reason}]
    note: str = ""


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/api/health")
def health():
    return {
        "service":           "AUH12 Claims Advisor — Agent Version",
        "version":           "2.0",
        "agent_version":     True,
        "agents":            [
            "triage", "validation", "extraction", "execution",
            "recommendation", "escalation", "change_summary",
            "insights", "batch_scoring", "orchestrator",
        ],
        "foundry_configured": bool(os.environ.get("AZURE_OPENAI_API_KEY")),
        "anthropic_configured": bool(os.environ.get("ANTHROPIC_API_KEY")),
        "endpoints": [
            "/api/claims", "/api/claims/{id}", "/api/claims/{id}/run",
            "/api/claims/{id}/walk", "/api/claims/recommendations",
            "/api/dlps", "/api/dlps/{id}", "/api/dlps/{id}/nodes", "/api/dlps/{id}/nodes/{nid}",
            "/api/dlps/{id}/nodes/{nid}/undo", "/api/dlps/{id}/nodes/{nid}/formula",
            "/api/dlps/{id}/promote", "/api/dlps/{id}/audit",
            "/api/agent/chat", "/api/escalations", "/api/playground/scenarios",
        ],
    }


# ── Claims ────────────────────────────────────────────────────────────────────

@app.get("/api/claims")
def list_claims():
    return {"claims": mocks.list_claims()}


@app.get("/api/claims/{claim_id}")
def get_claim(claim_id: str):
    if claim_id == "recommendations":          # declared later, but this route would shadow it
        return get_recommendations()
    _ensure_scenario_claim(claim_id)
    claim = mocks.get_claim(claim_id)
    if not claim:
        raise HTTPException(404, f"Claim {claim_id} not found")
    return claim


@app.post("/api/claims/{claim_id}/run", response_model=RunResponse)
async def run_claim(claim_id: str):
    """Stage 2 — LLM supervisor (AUH12 agent loop). Unchanged from dev version."""
    _ensure_scenario_claim(claim_id)
    claim = mocks.get_claim(claim_id)
    if not claim:
        raise HTTPException(404, f"Claim {claim_id} not found")
    try:
        state, traces = await run_auh12_agent(claim_id)
    except Exception as e:
        raise HTTPException(500, f"Supervisor error: {e}")
    return RunResponse(
        claim_id=claim_id,
        final_disposition=state.get("final_disposition", "unknown"),
        summary=state.get("final_summary", "No summary."),
        traces=traces,
        foundry_used=bool(os.environ.get("AZURE_OPENAI_API_KEY")),
    )


@app.post("/api/claims/{claim_id}/walk", response_model=RunResponse)
async def walk_claim(claim_id: str, dlp_id: str = "", body: WalkRequest | None = None):
    """
    Stage 2 — Orchestrated multi-agent walk (interactive / human-in-the-loop).

    Runs the full Triage → Validate → Execute → Recommend → Escalate pipeline.
    If the agent reaches a branch it cannot resolve on its own it PAUSES and
    returns status='awaiting_input' with a `pending_input` question. The UI puts
    the question to the reviewer and re-POSTs here with their answer in
    `provided_inputs` ({node_id: choice}); the walk then resumes from the top
    with that answer applied (and pauses again if a further branch is unclear).
    """
    _ensure_scenario_claim(claim_id)
    claim = mocks.get_claim(claim_id)
    if not claim:
        raise HTTPException(404, f"Claim {claim_id} not found")

    provided_inputs = (body.provided_inputs if body else {}) or {}
    value_overrides = (body.value_overrides if body else {}) or {}

    state, traces = await orchestrate_claim(
        claim_id,
        dlp_id_override=dlp_id,
        provided_inputs=provided_inputs,
        interactive=True,
        value_overrides=value_overrides,
    )
    invalidate(claim_id)  # bust batch cache for this claim

    # Hybrid "agent chatter" — grounded narrative built from the deterministic facts + verbatim
    # DLP excerpts on the traces. Per-step narrative is injected onto the traces so the Detailed
    # Walkthrough renders it; skipped while paused for reviewer input.
    disposition = state.get("final_disposition", "unknown")
    pricing = _pricing_from_traces(traces, disposition)
    end_id, end_label = _end_node_from_traces(traces)

    walk_narrative = ""
    if state.get("status", "complete") != "awaiting_input":
        allowed = pricing.get("allowed") if pricing else None
        narr = await explain_walk(claim, traces, disposition, allowed)
        if narr:
            walk_narrative = narr.get("walk_narrative", "") or ""
            step_narr = narr.get("steps", {})
            for t in traces:
                if t.get("type") in ("node_decide", "node_action") and step_narr.get(t.get("node_id")):
                    t["narrative"] = step_narr[t["node_id"]]
        # The summary is AI-generated from the live facts (no cache, no deterministic bolt-ons). The
        # only deterministic path is a safety fallback when NO LLM key is configured (e.g. QA), so the
        # banner is never blank; with a key, the AI narrative (which already covers per-line pricing +
        # modifiers + the Plan reference via its rules/examples) is used as-is.
        if not walk_narrative:
            walk_narrative = _outcome_narrative(disposition, end_label, pricing,
                                                state.get("final_summary"))

    return RunResponse(
        claim_id=claim_id,
        final_disposition=disposition,
        summary=state.get("final_summary", "No summary."),
        traces=traces,
        foundry_used=bool(os.environ.get("AZURE_OPENAI_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")),
        status=state.get("status", "complete"),
        pending_input=state.get("pending_input"),
        assumptions=state.get("assumptions", []),
        walk_narrative=walk_narrative,
        pricing=pricing,
        end_node_id=end_id,
        end_node_label=end_label,
    )


@app.post("/api/claims/{claim_id}/approve")
async def approve_claim(claim_id: str, dlp_id: str = "", body: ApproveRequest | None = None):
    """Approve & Process Claim (REVIEWER FUNCTIONS). Re-runs the walk with the reviewer's
    edits + decision toggles applied (non-interactive so it never pauses), then persists the
    corrected final state as the processed record. A re-opened claim reads this back."""
    _ensure_scenario_claim(claim_id)
    claim = mocks.get_claim(claim_id)
    if not claim:
        raise HTTPException(404, f"Claim {claim_id} not found")

    provided_inputs = (body.provided_inputs if body else {}) or {}
    value_overrides = (body.value_overrides if body else {}) or {}

    state, traces = await orchestrate_claim(
        claim_id,
        dlp_id_override=dlp_id,
        provided_inputs=provided_inputs,
        interactive=False,
        value_overrides=value_overrides,
    )
    disposition = state.get("final_disposition", "unknown")
    pricing = _pricing_from_traces(traces, disposition)
    executed_path = [t.get("node_id") for t in traces if t.get("type") == "node_enter"]

    record = review_store.record_approval(claim_id, {
        "reviewer":        (body.reviewer if body else "Reviewer") or "Reviewer",
        "disposition":     disposition,
        "final_summary":   state.get("final_summary", ""),
        "pricing":         pricing,
        "executed_path":   executed_path,
        "provided_inputs": provided_inputs,
        "value_overrides": value_overrides,
        "changes":         (body.changes if body else []) or [],
        "note":            (body.note if body else "") or "",
    })
    return record


@app.get("/api/claims/{claim_id}/review")
def get_claim_review(claim_id: str):
    """Return the persisted approval record for a claim, or {status:'none'} if unprocessed."""
    rec = review_store.get_approval(claim_id)
    return rec or {"claim_id": claim_id, "status": "none"}


@app.delete("/api/claims/{claim_id}")
def delete_claim(claim_id: str):
    removed = mocks.delete_demo_claim(claim_id)
    if not removed:
        raise HTTPException(404, f"Demo claim {claim_id} not found")
    invalidate(claim_id)
    return {"ok": True}


# ── Recommendations (batch-scored) ────────────────────────────────────────────

@app.get("/api/claims/recommendations")
def get_recommendations():
    """Returns pre-scored recommendations from the Batch Scoring Agent cache."""
    scores = get_cached_scores()
    return {"recommendations": scores, "meta": get_cache_meta()}


@app.post("/api/claims/recommendations/refresh")
def refresh_recommendations():
    """Force a full re-score of all claims."""
    scores = run_batch_sync()
    return {"recommendations": scores, "meta": get_cache_meta()}


# ── DLPs / Stage 1 ────────────────────────────────────────────────────────────

@app.get("/api/dlps")
def list_dlps():
    return {"dlps": list_flows()}


# NOTE: these /api/dlps/jobs routes MUST be declared before /api/dlps/{dlp_id},
# otherwise "jobs" would be captured as a dlp_id by the path-param route.
@app.get("/api/dlps/jobs")
def list_dlp_jobs():
    """Background DLP-extraction jobs (newest first) — the frontend polls this to notify the user."""
    return {"jobs": dlp_jobs.list_jobs()}


@app.get("/api/dlps/jobs/{job_id}")
def get_dlp_job(job_id: str):
    j = dlp_jobs.get(job_id)
    if not j:
        raise HTTPException(404, f"Job {job_id} not found")
    return j


@app.get("/api/dlps/{dlp_id}")
def get_dlp(dlp_id: str):
    try:
        return load_flow(dlp_id)
    except FileNotFoundError:
        raise HTTPException(404, f"DLP {dlp_id} not found")


class PatchDlpMetaReq(BaseModel):
    dlp_name:    str | None = None
    description: str | None = None


@app.patch("/api/dlps/{dlp_id}/meta")
def patch_dlp_meta(dlp_id: str, req: PatchDlpMetaReq):
    """Update DLP display name and/or description in-place (persisted to the store)."""
    try:
        dlp_store.update_meta(dlp_id, dlp_name=req.dlp_name, description=req.description)
    except KeyError:
        raise HTTPException(404, f"DLP {dlp_id} not found")
    return {"ok": True, "dlp_id": dlp_id}


@app.delete("/api/dlps/{dlp_id}")
def delete_dlp(dlp_id: str):
    """Delete an uploaded DLP from the tool. Built-in DLPs (e.g. PRP10) are protected."""
    if not dlp_store.get(dlp_id):
        raise HTTPException(404, f"DLP {dlp_id} not found")
    res = dlp_store.delete_upload(dlp_id)
    if not res.get("deleted"):
        raise HTTPException(400, res.get("reason", "This DLP cannot be deleted."))
    return {"ok": True, "dlp_id": dlp_id}


@app.post("/api/dlp/scan-scope")
async def scan_scope(file: UploadFile = File(...)):
    raw = await file.read()
    try:
        text = pdf_parser.extract_pdf_text(raw)
    except Exception as e:
        raise HTTPException(422, f"Could not extract text: {e}")
    return {"sections": pdf_parser.scan_scope(text), "total_chars": len(text)}


@app.post("/api/dlps")
async def create_dlp(
    file:     UploadFile = File(None),
    dlp_name: str        = Form(...),
    dlp_id:   str        = Form(""),
    region:   str        = Form("All Markets"),
    lob:      str        = Form("Commercial"),
    reviewer: str        = Form(...),
    comment:  str        = Form(""),
    scope:    str        = Form(""),
    supplement: UploadFile = File(None),   # optional FR-by-pend-code document (.xlsx or .pdf)
    pend_code:  str        = Form(""),     # optional; defaults to the code at the start of dlp_name
):
    """Stage 1 — DLP upload. Extraction now runs as a BACKGROUND job so the app stays usable;
    returns a job id immediately. Poll GET /api/dlps/jobs/{job_id} (the frontend does this and
    notifies the user when the flow is ready)."""
    if not dlp_name.strip() or not reviewer.strip():
        raise HTTPException(422, "dlp_name and reviewer are required")

    pdf_bytes = None
    if file and file.content_type == "application/pdf":
        pdf_bytes = await file.read()

    sup_bytes, sup_name = None, ""
    if supplement and supplement.filename:
        sup_name = supplement.filename
        if not sup_name.lower().endswith((".xlsx", ".pdf")):
            raise HTTPException(422, "Supplemental document must be .xlsx or .pdf")
        sup_bytes = await supplement.read()

    import json as _json
    scope_regions = _json.loads(scope) if scope.strip() else []

    job = dlp_jobs.create_job(dlp_name.strip(), dlp_id.strip(), reviewer.strip())

    def _progress(step: str, status: str, detail: str):
        dlp_jobs.add_step(job["job_id"], step, status, detail)

    async def _run_extraction(job_id: str):
        try:
            flow = await orchestrate_dlp_upload(
                dlp_name=dlp_name.strip(), dlp_id=dlp_id.strip(),
                region=region, lob=lob, reviewer=reviewer.strip(),
                comment=comment.strip(), pdf_bytes=pdf_bytes,
                scope_regions=scope_regions or None,
                progress_cb=_progress,
                supplement_bytes=sup_bytes, supplement_name=sup_name,
                pend_code=pend_code.strip(),
            )
            dlp_jobs.set_done(job_id, flow)
        except Exception as e:                       # noqa: BLE001 — record failure on the job
            logging.exception("DLP extraction job %s failed", job_id)
            dlp_jobs.set_error(job_id, str(e))

    task = asyncio.create_task(_run_extraction(job["job_id"]))
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)

    # 202 Accepted — the flow is being built in the background.
    return Response(
        content=_json.dumps({
            "job_id":   job["job_id"],
            "status":   job["status"],
            "dlp_name": job["dlp_name"],
            "dlp_id":   job["dlp_id"],
        }),
        media_type="application/json",
        status_code=202,
    )


class EditNodeReq(BaseModel):
    field:      str
    value:      object
    user:       str
    comment:    str = ""
    edit_batch: str = ""   # groups the field-edits of one Save so Undo can revert them together


class UndoNodeReq(BaseModel):
    user: str


@app.post("/api/dlps/{dlp_id}/nodes/{node_id}")
async def edit_node(dlp_id: str, node_id: str, req: EditNodeReq):
    """Stage 1 — node edit + Change Summary Agent."""
    try:
        # Get old value for change summary
        flow     = dlp_store.get(dlp_id) or load_flow(dlp_id)
        node     = next((n for n in flow.get("nodes", []) if n["id"] == node_id), {})
        old_val  = node.get(req.field)

        updated  = dlp_store.edit_node(dlp_id, node_id, field=req.field,
                                       value=req.value, user=req.user, comment=req.comment,
                                       edit_batch=req.edit_batch)

        # Async Change Summary Agent
        cs_result = await _change_summary.run({
            "dlp_id":    dlp_id,
            "node_id":   node_id,
            "field":     req.field,
            "old_value": old_val,
            "new_value": req.value,
        })
        updated["change_summary"] = cs_result.data
        playground_cache.invalidate()  # rules changed → cached scenario results are stale
        return updated

    except KeyError as e:
        raise HTTPException(404, str(e))


@app.post("/api/dlps/{dlp_id}/nodes/{node_id}/undo")
def undo_node(dlp_id: str, node_id: str, req: UndoNodeReq):
    """Stage 1 — revert the node's most recent not-yet-undone Save batch (reload-proof,
    multi-level), restoring each field's prior value from the audit trail."""
    try:
        updated = dlp_store.undo_node(dlp_id, node_id, user=req.user)
        playground_cache.invalidate()  # rules changed → cached scenario results are stale
        return updated
    except KeyError as e:
        raise HTTPException(404, str(e))


class AddNodeReq(BaseModel):
    node:    dict
    user:    str
    comment: str = ""


class DeleteNodeReq(BaseModel):
    user:    str
    comment: str = ""


@app.post("/api/dlps/{dlp_id}/nodes")
def add_dlp_node(dlp_id: str, req: AddNodeReq):
    """Stage 1 — add a new flow node (defaults to review_state='pending'). Response carries the
    recomputed summary + validation_summary so the UI can surface structural issues."""
    try:
        updated = dlp_store.add_node(dlp_id, req.node, user=req.user, comment=req.comment)
        playground_cache.invalidate()
        return updated
    except ValueError as e:
        raise HTTPException(400, str(e))
    except KeyError as e:
        raise HTTPException(404, str(e))


@app.delete("/api/dlps/{dlp_id}/nodes/{node_id}")
def delete_dlp_node(dlp_id: str, node_id: str, req: DeleteNodeReq):
    """Stage 1 — delete a flow node; inbound edges to it are stripped and validation recomputed."""
    try:
        updated = dlp_store.delete_node(dlp_id, node_id, user=req.user, comment=req.comment)
        playground_cache.invalidate()
        return updated
    except KeyError as e:
        raise HTTPException(404, str(e))


class FormulaReq(BaseModel):
    plain_text: str
    variables:  list[str] | None = None   # override (e.g. unsaved input edits); else node.inputs
    conditions: list[str] | None = None   # override; else node.outputs conditions


@app.post("/api/dlps/{dlp_id}/nodes/{node_id}/formula")
async def convert_node_formula(dlp_id: str, node_id: str, req: FormulaReq):
    """Stage 1 — GenAI: convert a plain-language rule into the node's executable `validation`
    expression. Returns a suggestion (the reviewer reviews + saves); never auto-saves."""
    flow = dlp_store.get(dlp_id) or load_flow(dlp_id)
    node = next((n for n in flow.get("nodes", []) if n["id"] == node_id), None)
    if not node:
        raise HTTPException(404, f"node {node_id} not found")
    variables = (req.variables if req.variables is not None
                 else [i.get("variable") for i in (node.get("inputs") or []) if i.get("variable")])
    conditions = (req.conditions if req.conditions is not None
                  else [o.get("condition") for o in (node.get("outputs") or []) if o.get("condition")])
    result = await _formula.run({
        "plain_text": req.plain_text, "variables": variables, "conditions": conditions,
        "node_type": node.get("type"), "node_id": node_id, "dlp_id": dlp_id,
    })
    return {
        "expression":  result.data.get("expression", ""),
        "explanation": result.summary,
        "valid":       result.data.get("valid", False),
        "warnings":    result.data.get("warnings", []),
        "used_llm":    result.used_llm,
    }


class PromoteReq(BaseModel):
    user:    str
    comment: str = ""


@app.post("/api/dlps/{dlp_id}/promote")
def promote_dlp(dlp_id: str, req: PromoteReq):
    try:
        result = dlp_store.promote_to_kb(dlp_id, user=req.user, comment=req.comment)
        playground_cache.invalidate()  # rules changed → cached scenario results are stale
        return result
    except KeyError as e:
        raise HTTPException(404, str(e))


_DOCS_DIR = os.path.join(os.path.dirname(__file__), "..", "agent", "docs")


@app.get("/api/dlps/{dlp_id}/document")
def get_dlp_document(dlp_id: str):
    pdf = dlp_store.get_pdf(dlp_id)
    if pdf:
        return Response(content=pdf, media_type="application/pdf")
    disk_path = os.path.join(_DOCS_DIR, f"{dlp_id}.pdf")
    if os.path.isfile(disk_path):
        with open(disk_path, "rb") as f:
            return Response(content=f.read(), media_type="application/pdf")
    raise HTTPException(404, "No source document stored for this DLP")


_XLSX_MEDIA = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@app.get("/api/source-file")
def get_source_file(kind: str, file: str = "dmepos"):
    """Stream the REAL source workbook a run priced from, so a reviewer can open the actual
    document (opens in Excel) instead of a collated table. `kind` = 'cdid' | 'fee_schedule'.
    For fee_schedule, `file` selects which release workbook: 'dmepos' (the per-unit rate file)
    or 'rural_zip' (the file that decides the rural vs non-rural column).
    Gated to the live CDID pipeline (MAS7012); returns 404 when no real workbook exists."""
    from agent import cdid_live
    if kind == "cdid":
        path = cdid_live.cdid_source_file()
    elif kind in ("fee_schedule", "fee-schedule", "feeschedule"):
        path = cdid_live.fee_schedule_source_file(which=file)
    else:
        raise HTTPException(400, f"unknown source kind '{kind}'")
    if not path or not os.path.isfile(path):
        raise HTTPException(404, f"No source workbook available for '{kind}'")
    fn = os.path.basename(path)
    media = _XLSX_MEDIA if fn.lower().endswith(".xlsx") else "application/octet-stream"
    return FileResponse(path, media_type=media, filename=fn)


@app.get("/api/dlps/{dlp_id}/audit")
def list_audit(dlp_id: str):
    return {"audit": dlp_store.list_audit(dlp_id)}


# ── AI Insights (RAG) ─────────────────────────────────────────────────────────

class ChatReq(BaseModel):
    stage:    str
    message:  str
    dlp_id:   str | None = None
    node_id:  str | None = None
    claim_id: str | None = None


@app.post("/api/agent/chat")
async def agent_chat(req: ChatReq):
    result = await _insights.run({
        "stage":    req.stage,
        "message":  req.message,
        "dlp_id":   req.dlp_id,
        "node_id":  req.node_id,
        "claim_id": req.claim_id,
    })
    return {
        "reply":       result.data.get("reply", result.summary),
        "used_foundry": result.used_llm,
        "rag_chunks":  result.data.get("rag_chunk_count", 0),
        "agent_version": True,
    }


# ── Escalations ───────────────────────────────────────────────────────────────

@app.get("/api/escalations")
def list_escalations():
    return {"escalations": get_escalation_queue()}


class ResolveReq(BaseModel):
    resolution: str
    user:       str


@app.post("/api/escalations/{ticket_id}/resolve")
def resolve_escalation(ticket_id: str, req: ResolveReq):
    ok = resolve_ticket(ticket_id, req.resolution, req.user)
    if not ok:
        raise HTTPException(404, f"Ticket {ticket_id} not found")
    return {"ok": True}


# ── Demo utilities ────────────────────────────────────────────────────────────

@app.post("/api/demo/reset")
def demo_reset():
    hidden = dlp_store.demo_reset()
    mocks.reset_demo_claims()
    invalidate()
    return {"ok": True, "hidden_ids": hidden}


class DemoCasesReq(BaseModel):
    dlp_ids: list[str]


@app.post("/api/demo/cases")
def create_demo_cases(req: DemoCasesReq):
    created = []
    for dlp_id in req.dlp_ids:
        try:
            flow = dlp_store.get(dlp_id) or load_flow(dlp_id)
            dlp_name = flow.get("dlp_name") or dlp_id
        except Exception:
            dlp_name = dlp_id
        claim = mocks.create_demo_claim(dlp_id=dlp_id, dlp_name=dlp_name)
        created.append(claim)
    return {"claims": created}


@app.post("/api/dev/reload-mock-data")
def reload_mock_data():
    mocks.reload_mock_data()
    invalidate()
    return {"ok": True}


@app.post("/api/dev/clear-store")
def clear_store():
    dlp_store._overrides.clear()
    dlp_store._hidden_ids = set()
    return {"ok": True, "cleared": True}


# ── Playground ────────────────────────────────────────────────────────────────

_OUTCOME_SUMMARIES = {
    "priced":     ("Priced & Released",
                   "The claim was priced through the DLP and is ready to release."),
    "linked":     ("Authorization Matched — Claim Cleared",
                   "A valid, unexpired authorization was found. The AUH12 hold was released and the claim linked."),
    "overridden": ("Auth Requirement Waived — Emergency Override",
                   "ER revenue code detected. Federal regulations prohibit denying ER claims for lack of auth."),
    "denied":     ("No Valid Authorization — Claim Denied (AUD01)",
                   "No authorization on file. Non-contracted provider. Denial code AUD01 applied."),
    "routed":     ("Reached a review/pending end state",
                   "The claim completed the flow and reached a review/pending end state; manual review is recommended to resolve it before release."),
    "escalated":  ("Escalated for Manual Review",
                   "The flow reached no deterministic outcome; the claim was escalated for manual review."),
    "unknown":    ("Manual Review Recommended",
                   "The claim completed the flow; manual review is recommended."),
}

_COLORS = {
    "priced": "#0f7b3a", "linked": "#0f7b3a", "overridden": "#b85c00",
    "denied": "#b00020", "routed": "#460073", "escalated": "#460073", "unknown": "#5b6470",
}


@app.get("/api/playground/scenarios")
def get_playground_scenarios():
    return {"scenarios": SCENARIOS}


# Scenario claims the reviewer has opened (claim_id -> the pinned object). Kept separate from the
# temporary copies /api/playground/run adds and removes, so a concurrent run can never delete an
# opened claim (that race left the claim screen stuck on "Loading...").
_PINNED_SCENARIO_CLAIMS: dict = {}


def _is_base_claim(claim_id: str) -> bool:
    """True for claims that come from the CSV/datafiles (e.g. MAS7012) rather than _demo_claims."""
    return any(c.get("claim_id") == claim_id and not any(c is d for d in mocks._demo_claims)
               for c in mocks.list_claims())


def _pin_scenario_claim(scenario: dict) -> str:
    claim_id = scenario["claim"]["claim_id"]
    pinned = _PINNED_SCENARIO_CLAIMS.get(claim_id)
    if pinned is not None and any(c is pinned for c in mocks._demo_claims):
        return claim_id
    if _is_base_claim(claim_id):      # never duplicate a datafile claim
        return claim_id
    obj = dict(scenario["claim"])
    mocks._demo_claims.append(obj)
    _PINNED_SCENARIO_CLAIMS[claim_id] = obj
    return claim_id


def _ensure_scenario_claim(claim_id: str) -> None:
    """Re-pin a playground claim if it's missing (container restart, demo reset, concurrent run)."""
    for scenario in SCENARIOS:
        if scenario["claim"]["claim_id"] == claim_id:
            _pin_scenario_claim(scenario)
            return


@app.post("/api/playground/inject/{scenario_id}")
def inject_playground_scenario(scenario_id: str):
    scenario = SCENARIO_BY_ID.get(scenario_id)
    if not scenario:
        raise HTTPException(404, f"Scenario '{scenario_id}' not found")
    claim    = dict(scenario["claim"])
    claim_id = _pin_scenario_claim(scenario)
    return {"claim_id": claim_id, "dlp_id": scenario["dlp_id"],
            "claim_number": claim.get("claim_number", claim_id)}


def _pricing_from_traces(traces: list, disposition: str) -> dict | None:
    """Financial breakdown whenever the walk computed an allowed amount — NOT gated on the
    'priced' disposition, so review/routed/pending claims still surface their preliminary result.
    Read from the action-node results (action_review_benefits carries allowed + cost_share +
    deductible; action_adjudicate_tapestry carries primary_payment + kp_payable from COB).
    Paid (Plan payable) = max(0, allowed - coinsurance - deductible - primary_paid); when the engine
    emitted kp_payable (COB at adjudication) that authoritative value is used. `preliminary` is
    True when the claim did not end in a clean 'priced' disposition (so the UI can label it)."""
    allowed = cost_share = deductible = None
    primary_payment = kp_payable = None
    for t in traces:
        if t.get("type") != "node_action":
            continue
        r = t.get("result") or {}
        if isinstance(r, dict):
            if r.get("allowed_amount") is not None:
                allowed = r["allowed_amount"]
            if r.get("cost_share") is not None:
                cost_share = r["cost_share"]
            if r.get("deductible") is not None:
                deductible = r["deductible"]
            if r.get("primary_payment") is not None:
                primary_payment = r["primary_payment"]
            if r.get("kp_payable") is not None:
                kp_payable = r["kp_payable"]
    if allowed is None:
        return None
    allowed = round(float(allowed), 2)
    cs = round(float(cost_share or 0), 2)
    ded = round(float(deductible or 0), 2)
    primary = round(float(primary_payment or 0), 2)
    paid = (round(float(kp_payable), 2) if kp_payable is not None
            else round(max(0.0, allowed - cs - ded - primary), 2))
    return {"allowed": allowed, "coinsurance": cs, "deductible": ded,
            "primary_payment": primary, "paid": paid, "denied": 0.0,
            "preliminary": disposition != "priced"}


def _end_node_from_traces(traces: list) -> tuple:
    """Return (end_node_id, end_node_label) for the last end node the walk entered, so the UI can
    always show the real end state reached (e.g. 'Claim priced and released', 'Pending UM
    documentation') instead of a generic 'Outcome Undetermined'."""
    end_id = end_label = None
    for t in traces:
        if t.get("type") == "node_enter" and (
                t.get("node_type") == "end" or str(t.get("node_id", "")).startswith("end")):
            end_id, end_label = t.get("node_id"), t.get("label")
    return end_id, end_label


def _outcome_narrative(disposition: str, end_label: str | None,
                       pricing: dict | None, summary: str | None) -> str:
    """Deterministic 'Why this outcome' summary — always available (no LLM needed). Names the end
    state reached and the (preliminary) result so a review/routed claim never looks like an error."""
    where = f"Reached “{end_label}”" if end_label else "Flow completed"
    money = ""
    if pricing:
        a = pricing.get("allowed"); p = pricing.get("paid"); m = pricing.get("coinsurance")
        prim = pricing.get("primary_payment") or 0
        bits = []
        if a is not None:  bits.append(f"allowed ${a:,.2f}")
        if m is not None:  bits.append(f"member ${m:,.2f}")
        if prim:           bits.append(f"primary paid ${prim:,.2f}")
        if p is not None:  bits.append(f"Plan pays ${p:,.2f}")
        if bits:
            lead = "Preliminary result: " if pricing.get("preliminary") else "Result: "
            money = " " + lead + ", ".join(bits) + "."
    tail = {
        "priced":     " The claim priced and is ready to release.",
        "denied":     " The claim was denied.",
        "linked":     " The authorization matched and the hold was released.",
        "overridden": " The auth requirement was waived.",
        "routed":     " Manual review is recommended to resolve this before release.",
        "escalated":  " The claim was escalated for manual review.",
        "unknown":    " Manual review is recommended.",
    }.get(disposition, "")
    base = f"{where} ({disposition})."
    return (base + money + tail).strip()


def _per_line_price_note(traces: list) -> str:
    """One-line per-held-line pricing calc for the 'Why this outcome' summary, e.g.
    'Default pricing per the CDID — line 3 (A6593): 65% of billed $56.72 (2 units) = $36.87; line 4
    (A6593): 65% of billed $56.72 (2 units) = $36.87. Total $73.74 across 2 held lines.'
    Read from the pricing node's per_line audit (live PRP10). Empty when not available."""
    for t in traces:
        if t.get("type") != "node_action":
            continue
        pl = (((t.get("result") or {}).get("audit")) or {}).get("per_line")
        if not (isinstance(pl, list) and pl and isinstance(pl[0], dict) and pl[0].get("line") is not None):
            continue
        parts, total = [], 0.0
        for ln in pl:
            billed = ln.get("billed"); pre = ln.get("pre_modifier"); allowed = ln.get("allowed")
            units = ln.get("units")
            amt = float(allowed if allowed is not None else (pre or 0))
            total += amt
            u = f" ({int(units)} units)" if units and int(units) != 1 else ""
            if billed and pre is not None and float(billed) > 0:
                pct = round(float(pre) / float(billed) * 100)
                parts.append(f"line {ln.get('line')} ({ln.get('cpt')}): {pct}% of billed "
                             f"${float(billed):,.2f}{u} = ${amt:,.2f}")
            else:
                parts.append(f"line {ln.get('line')} ({ln.get('cpt')}): {ln.get('method') or 'CDID pricing'} = ${amt:,.2f}")
        if parts:
            return ("Default pricing per the CDID — " + "; ".join(parts)
                    + f". Total ${round(total, 2):,.2f} across {len(pl)} held line{'s' if len(pl) != 1 else ''}.")
    return ""


@app.post("/api/playground/run/{scenario_id}")
async def run_playground_scenario(scenario_id: str):
    """Run a pre-crafted scenario through the full orchestrated pipeline."""
    scenario = SCENARIO_BY_ID.get(scenario_id)
    if not scenario:
        raise HTTPException(404, f"Scenario '{scenario_id}' not found")

    claim    = dict(scenario["claim"])
    dlp_id   = scenario["dlp_id"]
    claim_id = claim["claim_id"]

    mocks._demo_claims.append(claim)
    try:
        state, traces = await orchestrate_claim(claim_id, dlp_id_override=dlp_id)
    finally:
        # Remove only this run's temporary copy - never a claim the reviewer has opened.
        mocks._demo_claims[:] = [c for c in mocks._demo_claims if c is not claim]

    disposition      = state.get("final_disposition", "unknown")
    outcome_title, outcome_body = _OUTCOME_SUMMARIES.get(disposition, _OUTCOME_SUMMARIES["unknown"])

    # Allowed amount (for the narrative context) — last action that recorded one.
    allowed = None
    for t in traces:
        if t.get("type") == "node_action":
            amt = (t.get("result") or {}).get("allowed_amount")
            if amt is not None:
                allowed = amt

    # Hybrid "agent chatter": fluent narrative grounded in the deterministic facts + verbatim
    # DLP excerpts already on the traces. None when no LLM key (UI shows facts+excerpts alone).
    narr = await explain_walk(claim, traces, disposition, allowed)
    step_narr = (narr or {}).get("steps", {})

    def _reason_row(t: dict) -> dict:
        is_dec = t.get("type") == "node_decide"
        nid = t.get("node_id")
        return {
            "node_id":     nid,
            "node_label":  t.get("node_label") or nid,
            "kind":        "decision" if is_dec else "action",
            "decision":    t.get("decision") if is_dec else "performed",
            "rationale":   (t.get("rationale") if is_dec else t.get("result_summary")) or "",
            "dlp_excerpt": t.get("dlp_excerpt"),
            "dlp_lines":   t.get("dlp_lines"),
            "narrative":   step_narr.get(nid, ""),
        }

    reasoning_steps = [_reason_row(t) for t in traces
                       if t.get("type") in ("node_decide", "node_action")]

    rec = state.get("recommendation", {})
    pricing = _pricing_from_traces(traces, disposition)
    end_id, end_label = _end_node_from_traces(traces)

    # The curated _OUTCOME_SUMMARIES blurbs are written for the built-in AUH12/PRP10/DUP01/CLH130
    # flows (e.g. the "linked" blurb talks about the AUH12 authorization hold). For any other
    # (uploaded) DLP, that text is wrong — use the actual end node's label/description so the
    # outcome banner reflects THIS flow instead of AUH12 boilerplate.
    _BUILTIN_DLP_IDS = {"DIN-01-200-115", "DIN-01-400-109", "DIN-01-300-201", "DIN-01-100-130"}
    if dlp_id not in _BUILTIN_DLP_IDS and end_id:
        _flow = dlp_store.get(dlp_id) or {}
        _end_node = next((n for n in (_flow.get("nodes") or []) if n.get("id") == end_id), None)
        if _end_node:
            outcome_title = _end_node.get("label") or end_label or outcome_title
            outcome_body  = _end_node.get("description") or outcome_body

    walk_narrative = (narr or {}).get("walk_narrative", "") or _outcome_narrative(
        disposition, end_label, pricing, state.get("final_summary"))

    result = {
        "scenario_id":    scenario_id,
        "claim_id":       claim_id,
        "disposition":    disposition,
        "color":          _COLORS.get(disposition, "#5b6470"),
        "outcome_title":  outcome_title,
        "outcome_body":   outcome_body,
        "pricing":        pricing,
        "end_node_id":    end_id,
        "end_node_label": end_label,
        "walk_narrative": walk_narrative,
        "reasoning":      reasoning_steps,
        "path":           state.get("executed_path", []),
        "traces":         traces,
        "dlp_id":         dlp_id,
        "dlp_code":       scenario.get("dlp_code"),
        # Agent extras
        "recommendation": rec,
        "triage":         state.get("triage", {}),
        "agent_version":  True,
    }
    playground_cache.put(scenario_id, result)
    return result


@app.get("/api/playground/results")
def get_playground_results():
    """Cached scenario run results — lets the Playground render without re-running."""
    return {"results": playground_cache.get_all()}


# ── Serve built frontend (SPA catch-all) ─────────────────────────────────────

_DIST = pathlib.Path(__file__).parent.parent.parent / "frontend" / "dist"


@app.get("/{full_path:path}")
def serve_frontend(full_path: str):
    if _DIST.exists():
        file_path = _DIST / full_path
        if file_path.is_file():
            return FileResponse(str(file_path))
        index = _DIST / "index.html"
        if index.exists():
            return FileResponse(str(index))
    raise HTTPException(404, "Not found")
