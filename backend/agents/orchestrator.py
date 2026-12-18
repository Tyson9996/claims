"""
Claim Orchestrator
Coordinates the full agent pipeline for Stage 2 (claim processing):

  Triage → Validate → Execute (per DLP) → Recommend → Escalate (if needed)

Returns the same response shape as the dev version's /walk endpoint
so the frontend requires zero changes.
"""
from __future__ import annotations

import logging
import os
import time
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
    value_overrides: Dict[str, Dict[str, Any]] | None = None,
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
        "value_overrides": dict(value_overrides or {}),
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
    - Any node we touch gets needs_wiring=True (a dedicated flag, NOT review_state — review_state
      stays the human-review enum accepted/edited/rejected) so the UI shows it is mock.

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
            n["needs_wiring"] = True
    return rewired, flagged


def _resolve_body(sections, unit, title) -> str:
    """Resolve a unit's source text. A consolidated unit may name SEVERAL sections (`section_indices`)
    — the same procedure mentioned briefly up front and detailed later — so we CONCATENATE the text of
    every listed section (brief mention + downstream detail) into one body for the fill. Falls back to
    the single `section_index`, then to a fuzzy title↔heading match. `unit` may be a dict (the map
    unit) or a bare index (legacy callers)."""
    idxs = []
    if isinstance(unit, dict):
        raw = unit.get("section_indices") or []
        if isinstance(raw, list):
            idxs = [i for i in raw if isinstance(i, int)]
        if isinstance(unit.get("section_index"), int):
            idxs.append(unit["section_index"])
    elif isinstance(unit, int):
        idxs = [unit]
    seen, parts = set(), []
    for i in idxs:
        if 0 <= i < len(sections) and i not in seen:
            seen.add(i)
            parts.append(sections[i][1])
    if parts:
        return "\n\n".join(parts)
    t = (title or "").strip().lower()
    if t:
        for h, b in sections:
            hl = (h or "").lower()
            if t in hl or hl in t:
                return b
    return ""


async def _mapped_extract(pdf_parser, text, dlp_name, dlp_id, lob, region,
                          _log, llm_call_log, scope_regions):
    """DLP_PIPELINE=mapped: scenario map → declared-id backbone → per-scenario fill → (assembled
    downstream). Connectivity is guaranteed by construction — routers point at scenario/shared
    *stub* ids that pre-exist, so each fill just replaces a stub that is already reachable (no
    islands possible), and scenarios reference shared subprocesses by their canonical id (no
    duplicate copies). The unit of work is a SCENARIO, never a page. Returns nodes, or None to
    signal the caller to fall back to the legacy single-pass extractor (never a wholesale failure)."""
    import time as _time
    from agent import flow_standardize as _fs

    # 1) Deterministic split — heading-preserving (MAJOR headings are never merged away; only same-parent
    #    sub-chunks coalesce). Keep the (heading, body) view for _resolve_body + the MAJOR-heading list.
    _smax = int(os.environ.get("DLP_SECTION_MAX", "0")) or min(60, max(12, len(text) // 6000))
    try:
        sections_meta = pdf_parser.split_transcript_sections_meta(text, max_sections=_smax)
    except Exception:
        sections_meta = []
    if not sections_meta:
        return None
    sections = [(s["heading"], s["body"]) for s in sections_meta]
    majors   = pdf_parser.major_headings(sections_meta)      # [(section_index, heading)]

    # 2) Document map — ONE bounded LLM call on headings/snippets only (scales to 100 pages).
    doc_map, map_log = await pdf_parser.build_document_map(sections_meta, dlp_name, dlp_id, lob, region)
    if map_log:
        llm_call_log.append(map_log)
    if not doc_map or not (doc_map.get("scenarios")):
        _log("Document Map", "warn", "Map unavailable — falling back to legacy single-pass extractor.")
        return None
    scenarios = doc_map.get("scenarios") or []
    shared    = doc_map.get("shared_subprocesses") or []
    _log("Document Map", "ok",
         f"{len(scenarios)} scenario(s), {len(shared)} shared subprocess(es), "
         f"{len(doc_map.get('routers') or [])} router(s) mapped from {len(sections)} section(s) "
         f"({len(majors)} major headings).")
    # Visibility: which units were CONSOLIDATED from a brief mention + downstream detail (multi-section).
    _consol = [u for u in (scenarios + shared) if len(u.get("section_indices") or []) > 1]
    if _consol:
        _log("Scenario Consolidation", "ok",
             f"{len(_consol)} unit(s) consolidated from repeated mentions: "
             + "; ".join(f"{(u.get('title') or u.get('id'))[:34]} [secs {u.get('section_indices')}]"
                         for u in _consol[:6])
             + ("…" if len(_consol) > 6 else ""))

    # 2b) COVERAGE CHECKPOINT 1 (post-map, pre-fill): every MAJOR heading must map to a unit. For any
    #     heading the map missed, an LLM fit-call decides where it attaches (predecessor + condition)
    #     and converges, then we append a synthetic scenario so it gets a fill + a FAITHFUL stitch.
    def _covered_indices(units):
        cov = set()
        for u in units:
            if isinstance(u.get("section_index"), int):
                cov.add(u["section_index"])
            for i in (u.get("section_indices") or []):
                if isinstance(i, int):
                    cov.add(i)
        return cov
    covered = _covered_indices(scenarios + shared)
    uncovered = [(idx, h) for (idx, h) in majors if idx not in covered]
    auto_added = 0
    if uncovered:
        candidates = ([{"id": r.get("id"), "kind": "router", "label": r.get("label")} for r in (doc_map.get("routers") or [])]
                      + [{"id": s.get("id"), "kind": "scenario", "label": s.get("title")} for s in scenarios]
                      + [{"id": s.get("id"), "kind": "shared", "label": s.get("title")} for s in shared])
        import re as _re
        for idx, heading in uncovered:
            body = sections[idx][1] if 0 <= idx < len(sections) else heading
            try:
                fit, fit_log = await pdf_parser.fit_section(heading, body, candidates,
                                                            dlp_name, dlp_id, lob, region)
            except Exception as e:
                fit, fit_log = None, {"mode": "section-fit", "status": "failed", "error": str(e)}
            if fit_log:
                llm_call_log.append(fit_log)
            slug = _re.sub(r"[^a-z0-9]+", "_", (heading or f"sec{idx}").lower()).strip("_")[:48] or f"sec{idx}"
            syn = {"id": f"scn_auto_{slug}", "title": heading, "section_index": idx,
                   "node_type": "decision", "metadata": {"auto_added": True}}
            att = (fit or {}).get("attach") or {}
            if att.get("node_id"):
                syn["attach"] = {"router_id": att.get("node_id"), "condition": att.get("condition") or heading[:40]}
            if (fit or {}).get("converges_to"):
                syn["next"] = fit["converges_to"]
            scenarios.append(syn)
            auto_added += 1
        doc_map["scenarios"] = scenarios
    _log("Coverage Checkpoint", "ok" if not uncovered else "warn",
         f"{len(majors)} major headings; {len(majors) - len(uncovered)} mapped; "
         f"{auto_added} auto-added (fit-stitched).")

    # 2c) SECTION COVERAGE GUARANTEE — never drop real content. The map can leave whole sections
    #     uncovered (variance: it makes only the TITLE a scenario and never assigns the procedure body;
    #     CLH27 lost ~15k chars / 14 nodes this way). Fold every uncovered section into the nearest
    #     PRECEDING unit's section_indices so its full text reaches the fill; decomposition then handles
    #     the size. The unit of work stays the SCENARIO — this only widens its source, never its count.
    def _minidx(u):
        xs = [x for x in ([u.get("section_index")] + (u.get("section_indices") or [])) if isinstance(x, int)]
        return min(xs) if xs else 10 ** 9
    covered_secs = _covered_indices(scenarios + shared)
    units_all = scenarios + shared
    folded = 0
    for i in range(len(sections)):
        if i in covered_secs or not units_all:
            continue
        host, host_i = None, -1
        for u in units_all:
            ui = _minidx(u)
            if ui <= i and ui > host_i:
                host, host_i = u, ui
        host = host or units_all[0]
        host.setdefault("section_indices", [])
        if i not in host["section_indices"]:
            host["section_indices"].append(i)
            folded += 1
    if folded:
        _log("Section Coverage", "ok",
             f"{folded} uncovered section(s) folded into the nearest scenario — no source content "
             f"dropped; the full procedure body now reaches the fill/decomposition.")

    # 3) Deterministic backbone — every scenario + shared subprocess is a reachable stub up front.
    nodes = _fs.build_backbone(doc_map)
    shared_ids = [s.get("id") for s in shared if s.get("id")]
    closing_id = next(
        (s["id"] for s in shared
         if any(k in ((s.get("id", "") + " " + s.get("title", "")).lower())
                for k in ("clos", "accept", "wrap"))),
        None)

    # 4) Fill each scenario (and each shared subprocess once) into its declared id. BIG units are
    #    DECOMPOSED into ordered sub-sections first (a single huge fill truncates + produces islands;
    #    decomposition keeps every step + makes the stitch deterministic, ordered, and faithful).
    total = len(scenarios) + len(shared)
    t0 = _time.monotonic()
    done = filled = gaps = 0
    _decomp_min = int(os.environ.get("DLP_DECOMPOSE_MIN", "4000"))
    decomposed: List = []            # (title, n_subsections) per decomposed unit
    audits: List = []                # faithfulness findings per decomposed unit
    unit_body: Dict = {}             # unit id -> its source text (for faithful island resolution)

    def _eta():
        if done <= 0:
            return "estimating…"
        avg = (_time.monotonic() - t0) / done
        rem = int(avg * (total - done))
        return f"~{rem // 60}m {rem % 60}s left" if rem >= 60 else f"~{rem}s left"

    def _apply_faithfulness(findings: Dict, uid: str) -> int:
        """Apply the CONSERVATIVE half of the hybrid stitch: repoint only edges the audit flagged, and
        only to EXISTING nodes — repoint a dangling output, else add a 'continue' branch when the
        decision has <2 live branches. Everything else is surfaced, never silently changed."""
        by_id = {n.get("id"): n for n in nodes if n.get("id")}
        applied = 0
        for m in (findings.get("misrouted") or []):
            nid, tgt = m.get("node_id"), m.get("should_go_to")
            if nid not in by_id or tgt not in by_id or nid == tgt:
                continue
            n = by_id[nid]
            if n.get("type") == "decision":
                outs = n.setdefault("outputs", [])
                dang = next((o for o in outs if o.get("target_node") not in by_id), None)
                live = {o.get("target_node") for o in outs if o.get("target_node") in by_id}
                if dang:
                    dang["target_node"] = tgt; applied += 1
                elif len(live) < 2 and tgt not in live:
                    outs.append({"condition": "Continue (per source)", "target_node": tgt, "label": "Continue"})
                    applied += 1
            elif n.get("next") not in by_id:
                n["next"] = tgt; applied += 1
        return applied

    async def _fill_unit(uid: str, title: str, body: str, peer_shared: List[str], kind: str) -> int:
        """Fill one map unit. If big, decompose → fill each sub-section → deterministic ordered chain →
        LLM faithfulness pass (apply safe repoints, surface the rest). Returns filled count (0/1)."""
        nonlocal nodes
        unit_body[uid] = body
        subs = None
        if body and len(body) > _decomp_min:
            try:
                subs, dlog = await pdf_parser.decompose_scenario(title, body, dlp_name, dlp_id, lob, region)
                if dlog:
                    llm_call_log.append(dlog)
            except Exception as e:
                subs, dlog = None, None
                _log("Scenario Decomposition", "warn", f"'{title[:36]}' not decomposed: {e}")
        if subs and len(subs) >= 2:
            entry_ids = [uid] + [f"{uid}__s{i}" for i in range(1, len(subs))]
            any_filled = False
            for i, ss in enumerate(subs):
                eid = entry_ids[i]
                _log("Scenario Extraction", "ok",
                     f"Scenario {done + 1}/{total}: {title[:40]} — part {i + 1}/{len(subs)} ({_eta()})")
                try:
                    sub, fl = await pdf_parser.fill_scenario(
                        eid, ss["title"], ss["text"], peer_shared, closing_id, dlp_name, dlp_id, lob, region)
                    if fl:
                        llm_call_log.append(fl)
                except Exception as e:
                    sub, fl = None, None
                if sub:
                    for n in sub:                                    # provenance for chaining + restitch
                        meta = n.setdefault("metadata", {})
                        meta["_subsec"] = i
                        meta["_unit"] = uid
                    nodes = _fs.splice_subgraph(nodes, eid, sub)
                    any_filled = True
            if any_filled:
                nodes, _ce = _fs.chain_subsections(nodes, entry_ids)            # deterministic K→K+1
                seg = [n for n in nodes if (n.get("metadata") or {}).get("_unit") == uid]
                fixes = 0
                findings = None
                try:                                                            # hybrid LLM faithfulness
                    findings, vlog = await pdf_parser.verify_scenario_faithfulness(
                        title, body, seg, dlp_name, dlp_id, lob, region)
                    if vlog:
                        llm_call_log.append(vlog)
                    if findings:
                        fixes = _apply_faithfulness(findings, uid)
                except Exception as e:
                    _log("Faithfulness Audit", "warn", f"'{title[:36]}' audit skipped: {e}")
                decomposed.append((title, len(subs)))
                audits.append({"title": title, "faithful": bool((findings or {}).get("faithful", True)),
                               "missing": (findings or {}).get("missing") or [],
                               "misrouted": len((findings or {}).get("misrouted") or []),
                               "fixes": fixes, "chained": _ce})
                return 1
        # single fill (small unit, or decomposition unavailable)
        _log(("Shared Subprocess" if kind == "shared" else "Scenario Extraction"), "ok",
             f"{'Subprocess' if kind == 'shared' else 'Scenario'} {done + 1}/{total}: {title[:48]} — extracting ({_eta()})")
        try:
            sub, fl = await pdf_parser.fill_scenario(
                uid, title, body, peer_shared, closing_id, dlp_name, dlp_id, lob, region)
            if fl:
                llm_call_log.append(fl)
        except Exception as e:
            _log(("Shared Subprocess" if kind == "shared" else "Scenario Extraction"), "warn",
                 f"'{title[:40]}' skipped: {e}")
            return 0
        if sub:
            nodes = _fs.splice_subgraph(nodes, uid, sub)
            return 1
        _log("Scenario Extraction", "warn", f"'{title[:40]}' left as a labeled stub (needs extraction).")
        return 0

    for sc in scenarios:
        sid   = sc.get("id")
        title = sc.get("title") or sid
        body  = _resolve_body(sections, sc, title) or title
        if await _fill_unit(sid, title, body, shared_ids, "scenario"):
            filled += 1
        else:
            gaps += 1
        done += 1

    for sh in shared:
        shid  = sh.get("id")
        title = sh.get("title") or shid
        body  = _resolve_body(sections, sh, title) or title
        if await _fill_unit(shid, title, body, [x for x in shared_ids if x != shid], "shared"):
            filled += 1
        else:
            gaps += 1
        done += 1

    # Decomposition + faithfulness ledger (visibility — every big unit, every audit finding shown).
    if decomposed:
        _log("Scenario Decomposition", "ok",
             f"{len(decomposed)} big scenario(s) decomposed into ordered sub-sections: "
             + "; ".join(f"{t[:30]} ×{k}" for t, k in decomposed[:6]) + ("…" if len(decomposed) > 6 else ""))
        _miss = sum(len(a["missing"]) for a in audits)
        _unfaithful = [a for a in audits if not a["faithful"]]
        _fixes = sum(a["fixes"] for a in audits)
        _log("Faithfulness Audit", "ok" if not (_unfaithful or _miss) else "warn",
             f"{len(audits)} scenario(s) audited vs source; {len(_unfaithful)} flagged unfaithful, "
             f"{_miss} missing step(s) reported, {_fixes} edge(s) repointed to match source"
             + ("; review: " + "; ".join(a["title"][:28] for a in _unfaithful[:4]) if _unfaithful else ""))

    # Map-driven re-stitch: re-apply the map's declared edges (router branches, exits → declared next).
    # attach_islands=False — we do NOT let it guess by document order; residual islands are resolved
    # FAITHFULLY below (source-fit), and only what that can't place falls back as a last resort.
    try:
        nodes, _rs = _fs.restitch_from_map(nodes, doc_map, attach_islands=False)
    except Exception as e:
        _rs = {}
        _log("Connectivity Re-stitch", "warn", f"map re-stitch skipped: {e}")

    # FAITHFUL island resolution (resolve, don't warn): for each still-unreachable component, ask the
    # source where it attaches (fit_section, by analogy to existing nodes) and wire it there + converge
    # its loose ends — NOT a document-order guess. Bounded; one fit-call per island component.
    async def _resolve_islands_faithfully() -> int:
        nonlocal nodes
        resolved = 0
        for _ in range(40):
            by_id = {n["id"]: n for n in nodes if n.get("id")}
            reached = _fs.reachable_ids(nodes)
            islands = [nid for nid in by_id if nid not in reached]
            if not islands:
                break
            inb = {i: 0 for i in islands}
            for i in islands:
                for t in _fs.out_targets(by_id[i]):
                    if t in inb:
                        inb[t] += 1
            entry = next((i for i in islands if inb[i] == 0), islands[0])
            uid = (by_id[entry].get("metadata") or {}).get("_unit") or entry
            src = unit_body.get(uid) or by_id[entry].get("label") or ""
            cands = [{"id": r, "kind": (by_id[r].get("metadata") or {}).get("role", "node"),
                      "label": by_id[r].get("label")} for r in reached if r in by_id][:60]
            fit = None
            try:
                fit, flog = await pdf_parser.fit_section(
                    by_id[entry].get("label") or uid, src, cands, dlp_name, dlp_id, lob, region)
                if flog:
                    llm_call_log.append(flog)
            except Exception:
                fit = None
            att = (fit or {}).get("attach") or {}
            anchor = att.get("node_id")
            if anchor not in by_id or not _fs._connect(
                    by_id[anchor], entry, by_id, condition=(att.get("condition") or "continue")[:60]):
                break                                    # faithful placement failed → leave to last-resort
            conv = (fit or {}).get("converges_to")
            if conv in by_id:
                comp = [n for n in nodes if (n.get("metadata") or {}).get("_unit") == uid] or [by_id[entry]]
                for ex in _fs._exits_of(comp, by_id):
                    _fs._connect(ex, conv, by_id)
            resolved += 1
        return resolved

    _faithful = 0
    try:
        _faithful = await _resolve_islands_faithfully()
    except Exception as e:
        _log("Island Resolution", "warn", f"faithful resolution skipped: {e}")
    # Last-resort net ONLY for whatever faithful resolution could not place (should be ~0).
    _closing = doc_map.get("closing_target")
    nodes, _ai = _fs._attach_remaining_islands(nodes, _closing if _closing else None)
    _sa = _fs.analyze_flow(nodes)
    _lastresort = _ai.get("islands_attached", 0)
    _log("Connectivity Re-stitch",
         "ok" if (_sa["unreachable_count"] == 0 and _lastresort == 0) else "warn",
         f"router branches +{_rs.get('router_branches_added', 0)}, exits routed "
         f"{_rs.get('exits_routed', 0)}, islands resolved faithfully {_faithful}, "
         f"last-resort attach {_lastresort}; reachable {_sa['reachable']}/{_sa['total_nodes']}.")

    # COVERAGE CHECKPOINT 2 (hand-in-hand with assembly): verify every MAJOR heading's unit produced
    # ≥1 node. Reports a coverage % and names any heading that came out empty.
    try:
        unit_counts: Dict[str, int] = {}
        for n in nodes:
            u = (n.get("metadata") or {}).get("_unit")
            if u:
                unit_counts[u] = unit_counts.get(u, 0) + 1
        idx_to_unit: Dict[int, str] = {}
        for u in (scenarios + shared):
            uid = u.get("id")
            for i in ([u.get("section_index")] + (u.get("section_indices") or [])):
                if isinstance(i, int):
                    idx_to_unit.setdefault(i, uid)
        covered_h, missing = 0, []
        for idx, heading in majors:
            uid = idx_to_unit.get(idx)
            if uid and unit_counts.get(uid, 0) > 0:
                covered_h += 1
            else:
                missing.append(heading[:40])
        pct = int(100 * covered_h / max(1, len(majors)))
        _log("Coverage Ledger", "ok" if not missing else "warn",
             f"{covered_h}/{len(majors)} major headings have nodes ({pct}%)"
             + (f"; MISSING: {', '.join(missing[:5])}" + ("…" if len(missing) > 5 else "") if missing else ""))
    except Exception as e:
        _log("Coverage Ledger", "warn", f"coverage check skipped: {e}")

    # --- PRE-CHECK stage (Task-boundary update): pre-Task preamble → entry-gate chain + downstream
    #     guards; the flow now STARTS at the pre-checks and falls through to the first task. ---
    try:
        import re as _re
        def _n(s): return _re.sub(r"\s+", " ", str(s or "").strip().lower())
        # Pre-checks come ONLY from the INTRO preamble (blocks before the first task). Scattered
        # mid-document is_preamble fragments (PDF line-wrap of task headers) would otherwise pollute
        # the classifier with operational steps (seen on AUH12: 20 spurious 'path_select' gates).
        _pre = pdf_parser.preamble_blocks(sections_meta)
        _first_task_idx = min((i for i, _ in majors), default=10 ** 9)
        # No Task boundary detected (no major headings) → there is no reliable preamble/task split, so the
        # "blocks before the first task" would be the WHOLE document. Skip pre-check extraction rather than
        # mis-classify operational content as gates (the map already covers every section as a scenario).
        preamble_txt = "\n\n".join(b for (i, _, b) in _pre if i < _first_task_idx)[:12000] if majors else ""
        prechecks = []
        if preamble_txt.strip():
            prechecks, pc_log = await pdf_parser.extract_prechecks(
                preamble_txt, [h for (_, h) in majors], dlp_name, dlp_id, lob, region)
            if pc_log:
                llm_call_log.append(pc_log)
        if prechecks:
            node_ids = {n.get("id") for n in nodes}
            task_entries = {_n(s["title"]): s["id"] for s in scenarios if s.get("title") and s.get("id")}
            first_task = doc_map.get("start_target")
            if first_task not in node_ids:
                first_task = scenarios[0]["id"] if scenarios else None
            entry_pcs = [p for p in prechecks if (p.get("type") or "") != "downstream_conditional"]
            down_pcs  = [p for p in prechecks if (p.get("type") or "") == "downstream_conditional"]
            chain, head = _fs.build_precheck_chain(entry_pcs, first_task, task_entries)
            if chain and head:
                nodes = nodes + chain
                for n in nodes:
                    if n.get("id") == "start":
                        n["next"] = head           # flow now ENTERS at the pre-check gate chain
            injected = 0
            for dpc in down_pcs:                    # inject step-specific pre-checks at the matching step
                toks = [t for t in _re.findall(r"[a-z0-9]{4,}", _n(dpc.get("step_hint") or dpc.get("condition")))]
                best, best_sc = None, 0
                for n in nodes:
                    sc = sum(1 for t in toks if t in _n(n.get("label")))
                    if sc > best_sc and n.get("type") in ("decision", "action"):
                        best, best_sc = n.get("id"), sc
                if best and best_sc >= 2:
                    nodes, ok = _fs.inject_downstream_guard(
                        nodes, best, {"label": dpc.get("label") or dpc.get("condition"),
                                      "condition": dpc.get("condition")})
                    injected += 1 if ok else 0
            nodes, _rr = _fs.resolve_references(nodes, task_entries)
            byt = {}
            for p in prechecks:
                byt[p.get("type", "?")] = byt.get(p.get("type", "?"), 0) + 1
            _log("Pre-check", "ok",
                 f"{len(prechecks)} pre-checks {byt}; entry gates {len(entry_pcs)} (flow starts here), "
                 f"downstream injected {injected}, 'continue to' refs resolved {_rr}.")
        elif preamble_txt.strip():
            _log("Pre-check", "ok", "no actionable pre-checks classified from preamble.")
    except Exception as e:
        _log("Pre-check", "warn", f"skipped: {e}")

    # FINAL structural confirmation. Defects should already be RESOLVED (decomposition + ordered
    # chaining + faithful island-fit), so this CONFIRMS a clean graph — it is not a warning bin. Any
    # island the pre-check rewiring may have left is resolved faithfully one more time; only the truly
    # unplaceable falls to the last-resort net, and a remaining ERROR is surfaced loudly (status error).
    try:
        _faithful2 = await _resolve_islands_faithfully()
        _closing2 = doc_map.get("closing_target")
        nodes, _ai2 = _fs._attach_remaining_islands(nodes, _closing2 if _closing2 else None)
        # One canonical start (per-scenario fills each return a 'start' node) BEFORE validating, so the
        # confirmation reflects the post-assemble reality instead of a false 'multiple starts' error.
        nodes, _ = _fs.normalize_single_start(nodes)
        rep = _fs.validate_flow(nodes)
        lvl = "ok" if (rep["ok"] and not rep["warnings"]) else ("warn" if rep["ok"] else "error")
        msg = (f"{rep['reachable']}/{rep['nodes']} reachable; islands {rep['islands']}, "
               f"dangling {rep['dangling']}, doc-order edges {rep['synthetic_edges']}"
               + (f"; +{_faithful2} late faithful fix(es)" if _faithful2 else ""))
        if rep["errors"]:
            msg += " | ERRORS: " + " | ".join(rep["errors"])
        if rep["warnings"]:
            msg += " | review: " + " | ".join(rep["warnings"])
        _log("Flow Validation", lvl, msg)
    except Exception as e:
        _log("Flow Validation", "warn", f"validation skipped: {e}")

    _log("Mapped Pipeline", "ok" if gaps == 0 else "warn",
         f"{filled}/{total} unit(s) filled, {gaps} left as stub; flow now {len(nodes)} nodes.")
    return nodes


async def orchestrate_dlp_upload(
    dlp_name: str,
    dlp_id:   str,
    region:   str,
    lob:      str,
    reviewer: str,
    comment:  str,
    pdf_bytes: bytes | None,
    scope_regions: List[str] | None,
    progress_cb=None,
    supplement_bytes: bytes | None = None,
    supplement_name:  str = "",
    pend_code:        str = "",
) -> Dict:
    """
    Stage 1 pipeline:
      Extract (if PDF) → Validate flow structure → Store → Return
    Adds Change Summary and Validation traces to the processing log.
    """
    from agent.dlp_store import store as dlp_store
    from agent import pdf_parser
    from agents.validation_agent       import ValidationAgent
    from agents.wiring_mapper_agent     import WiringMapperAgent
    from agents.dependency_sequencer_agent import DependencySequencerAgent
    from agents.coverage_critic_agent   import CoverageCriticAgent

    _validator  = ValidationAgent()
    _mapper     = WiringMapperAgent()
    _sequencer  = DependencySequencerAgent()
    _critic     = CoverageCriticAgent()

    processing_log: List[Dict] = []
    llm_call_log:   List[Dict] = []
    pdf_nodes = None
    vision_nodes: List[Dict] = []     # image-grounded first-pass draft (kept for no-downgrade + cross-check)
    text      = ""
    used_llm  = False
    # Mapped (declared-id) pipeline is opt-in behind a flag (default legacy stays the proven path).
    # When it succeeds, the per-scenario fills + backbone already give a connected, de-duplicated
    # flow, so the legacy section-aware enrichment pass is skipped (it would re-introduce islands).
    _use_mapped  = os.environ.get("DLP_PIPELINE", "legacy") == "mapped"
    _mapped_done = False

    def _log(step, status, detail):
        processing_log.append({"step": step, "status": status, "detail": detail})
        # Stream the same milestones to the background-job tracker (best-effort; never break
        # extraction if the callback misbehaves).
        if progress_cb is not None:
            try:
                progress_cb(step, status, detail)
            except Exception:
                pass

    _log("DLP Upload Received", "ok", f"'{dlp_name}' submitted by {reviewer}")
    # Up-front roadmap so the tracker shows what's coming + what's left from the very first poll
    # (no opaque "stuck" spinner). The frontend renders these phases as a live checklist and matches
    # each against the real step names below. PLAN: prefix is the parse marker.
    _plan_phases = ("Reading document", "Generating flow", "Extracting scenarios",
                    "Assembling & de-duplicating", "Wiring & validation", "Ready for review")
    _log("Extraction Plan", "ok", "PLAN: " + " → ".join(_plan_phases))

    # ── Supplemental BR document (optional) ─────────────────────────────────────
    supplement: Dict | None = None
    fr_report:  Dict | None = None
    if supplement_bytes:
        try:
            from agent.supplement_reader import read_supplement, pend_code_from_name
            _code = (pend_code or "").strip().upper() or pend_code_from_name(dlp_name)
            supplement = read_supplement(supplement_bytes, supplement_name, _code)
            if supplement["sections"]:
                _log("Supplemental Document", "ok",
                     f"'{supplement_name}' — pend code {_code or '(none)'}; "
                     + "; ".join(f"{k}: {v} row(s)" for k, v in supplement["row_counts"].items()))
            else:
                _log("Supplemental Document", "warn",
                     f"'{supplement_name}' — no FR rows found for pend code '{_code or '(none)'}'; skipped.")
        except Exception as e:
            supplement = None
            _log("Supplemental Document", "warn", f"Could not read '{supplement_name}': {e}")

    # ── Extract from PDF ───────────────────────────────────────────────────────
    if pdf_bytes:
        try:
            text = pdf_parser.extract_pdf_text(pdf_bytes)
            _log("Text Extracted", "ok", f"{len(text):,} characters extracted")

            if len(text.strip()) < 200:
                # Scanned / image-only PDF: there is no text for the text-based extraction
                # agent to read. Route to the vision-capable extractor, which renders the
                # pages to images and sends them to the Azure (vision) model.
                _log("Scanned PDF detected", "ok",
                     f"Only {len(text.strip())} chars of text — rendering page images for vision.")
                # (1) Vision node extraction from the page images (best fidelity — text is still
                #     sparse here so generate_flow_nodes stays in vision mode).
                pdf_nodes, gen_log = await pdf_parser.generate_flow_nodes(
                    text, dlp_name, dlp_id, lob, region,
                    file_bytes=pdf_bytes, scope_regions=scope_regions,
                )
                llm_call_log.extend(gen_log or [])
                pdf_nodes = pdf_nodes or []
                vision_nodes = list(pdf_nodes)          # keep the image-grounded draft (no-downgrade + cross-check)
                _log("AI Flow Generation", "ok" if pdf_nodes else "warn",
                     f"Vision extraction produced {len(pdf_nodes)} nodes.")
                # (2) Faithful transcript so the downstream semantic-QA layer (Coverage Critic +
                #     bounded verification re-read) — all gated on text >= 200 chars — re-activates
                #     for scanned flowcharts instead of being silently skipped.
                transcript, t_log = await pdf_parser.transcribe_pdf_images(pdf_bytes)
                if t_log:
                    llm_call_log.append(t_log)
                if transcript and len(transcript.strip()) >= 200:
                    text     = transcript
                    used_llm = True
                    _log("Vision Transcription", "ok",
                         f"Transcribed scanned pages to {len(transcript):,} chars — semantic QA enabled.")
                    # Mapped pipeline (scenario map → backbone → fills) runs on the transcript; the
                    # vision nodes above remain the fallback if the map is unavailable.
                    if _use_mapped:
                        _mn = await _mapped_extract(pdf_parser, text, dlp_name, dlp_id, lob, region,
                                                    _log, llm_call_log, scope_regions)
                        if _mn:
                            # NO-DOWNGRADE: the mapped flow is better-STRUCTURED, but never let it
                            # replace the image-grounded draft with something substantially THINNER —
                            # a big shrink means the mapped pipeline under-extracted (the 104→14 case).
                            # Adopt mapped when comparable/richer; else keep the richer vision draft and
                            # let the image-grounded enrichment passes build on THAT instead.
                            if len(_mn) >= 0.7 * max(1, len(vision_nodes)):
                                pdf_nodes = _mn
                                _mapped_done = True
                                _log("AI Flow Generation", "ok",
                                     f"Mapped pipeline produced {len(_mn)} nodes "
                                     f"(replacing the {len(vision_nodes)}-node vision draft).")
                            else:
                                pdf_nodes = vision_nodes
                                _log("AI Flow Generation", "warn",
                                     f"Mapped pipeline produced only {len(_mn)} nodes vs the "
                                     f"{len(vision_nodes)}-node vision draft — NOT downgrading; keeping the "
                                     f"richer vision draft and enriching it instead.")
                else:
                    _log("Vision Transcription", "warn",
                         "Transcription unavailable — semantic QA limited to structural checks.")
            else:
                # Born-digital PDF (has a text layer).
                # Mapped pipeline first (if enabled): scenario map → declared-id backbone →
                # per-scenario fill — connected + de-duplicated by construction.
                if _use_mapped:
                    _mn = await _mapped_extract(pdf_parser, text, dlp_name, dlp_id, lob, region,
                                                _log, llm_call_log, scope_regions)
                    if _mn:
                        pdf_nodes   = _mn
                        used_llm    = True
                        _mapped_done = True
                        _log("AI Flow Generation", "ok",
                             f"Mapped pipeline produced {len(pdf_nodes)} nodes.")
                # Legacy single-pass extractor — proven path; also the fallback when the map is
                # unavailable. Full _SYSTEM prompt, 50k-token budget, streaming + retry. (The old
                # multi-turn ExtractionAgent capped output at 1500 tokens → returned 0 nodes.) The
                # richer self-review then runs downstream via section-aware enrichment + Coverage
                # Critic + verification re-read.
                if not _mapped_done:
                    pdf_nodes, gen_log = await pdf_parser.generate_flow_nodes(
                        text, dlp_name, dlp_id, lob, region,
                        scope_regions=scope_regions,
                    )
                    llm_call_log.extend(gen_log or [])
                    pdf_nodes = pdf_nodes or []
                    used_llm  = any(c.get("status") == "success" for c in (gen_log or []))
                    _log("AI Flow Generation", "ok" if pdf_nodes else "warn",
                         f"Text extraction produced {len(pdf_nodes)} nodes.")

        except Exception as e:
            _log("PDF Processing", "error", f"Failed: {e}. Using template fallback.")
            pdf_nodes = None
    else:
        _log("PDF Ingested", "skipped", "No PDF attached — template flow will be used")

    # ── Verification pipeline: map external systems, sequence co-pend codes, critique ──
    wiring_manifest:     List[Dict] = []
    dependency_manifest: List[Dict] = []
    if pdf_nodes:
        # A2. Section-aware enrichment — walk the source ONE SECTION AT A TIME and ensure each
        #     section's detail is in the flow. Each pass sends the FULL current flow + one
        #     section's text and returns the COMPLETE corrected flow (NO array-merge to corrupt
        #     wiring). The pass is then SCOPE-CONFINED in pdf_parser.revise_flow_for_section:
        #     only nodes belonging to this section's scenario may be edited; every other
        #     scenario/region (and its own closing path) is frozen and no existing node is
        #     deleted — so a section's checks can never contaminate another scenario. On top of
        #     that, a pass is accepted only if it neither shrinks the flow (<80%) nor adds
        #     structural errors, else it is rolled back. Disable with DLP_SECTION_AWARE=0.
        def _struct_errors(_nodes) -> int:
            try:
                _ok, _iss = _validator.validate_flow({"nodes": _nodes})
                return sum(1 for i in _iss if i.get("severity") == "error")
            except Exception:
                return 0

        if (not _mapped_done
                and text and len(text.strip()) >= 200
                and os.environ.get("DLP_SECTION_AWARE", "1") != "0"):
            try:
                # Scale the number of (token-bounded) section passes with document size so large /
                # 100-page DLPs are covered exhaustively without any single call truncating —
                # ~1 section per 6k chars, floor 12, ceiling 40. Override with DLP_SECTION_MAX.
                _smax = int(os.environ.get("DLP_SECTION_MAX", "0")) or min(40, max(12, len(text) // 6000))
                sections = pdf_parser.split_transcript_sections(text, max_sections=_smax)
            except Exception:
                sections = []
            applied = 0
            n_sec = len(sections)
            t_start = time.monotonic()
            for i, (heading, sect_text) in enumerate(sections, 1):
                # Live per-section progress + ETA (each section pass is a multi-minute LLM call;
                # logging one summary at the end is what made the tracker look frozen).
                done = i - 1
                if done > 0:
                    avg = (time.monotonic() - t_start) / done
                    rem = int(avg * (n_sec - done))
                    eta = f"~{rem // 60}m {rem % 60}s left" if rem >= 60 else f"~{rem}s left"
                else:
                    eta = "estimating…"
                _log("Section-Aware Enrichment", "ok",
                     f"Section {i}/{n_sec}: {heading[:48]} — extracting  ({eta})")
                try:
                    enr_nodes, enr_log = await pdf_parser.revise_flow_for_section(
                        pdf_nodes, heading, sect_text, dlp_name, dlp_id, lob, region)
                    if enr_log:
                        llm_call_log.append(enr_log)
                    # Accept only a non-shrinking revision that does not worsen structure.
                    if (enr_nodes
                            and len(enr_nodes) >= 0.8 * max(1, len(pdf_nodes))
                            and _struct_errors(enr_nodes) <= _struct_errors(pdf_nodes)):
                        pdf_nodes = enr_nodes
                        applied += 1
                except Exception as e:
                    _log("Section Enrichment", "warn", f"Section '{heading[:40]}' skipped: {e}")
            if sections:
                _log("Section-Aware Enrichment", "ok",
                     f"{applied}/{n_sec} section pass(es) applied — flow now {len(pdf_nodes)} nodes.")

        # A3. Supplemental BR document (FR by pend code). Applied after the DLP is extracted so the
        #     FR rows add / modify steps on top of it; each batch is rolled back if it adds
        #     structural errors. Runs before the Wiring Mapper so new FR inputs get mapped too.
        if supplement and supplement.get("sections"):
            try:
                from agent.fr_integration import integrate_functional_requirements
                _before = len(pdf_nodes)
                pdf_nodes, fr_logs, fr_report = await integrate_functional_requirements(
                    pdf_nodes, supplement, dlp_name, dlp_id, lob, region,
                    accept=lambda new, old: _struct_errors(new) <= _struct_errors(old),
                    log=_log)
                llm_call_log.extend(fr_logs)
                _log("FR Integration", "ok" if not fr_report["failed_batches"] else "warn",
                     f"{fr_report['applied_batches']}/{fr_report['batches']} batch(es) applied — nodes "
                     f"{_before}→{len(pdf_nodes)}; {len(fr_report['fr_ids_in_flow'])} FR id(s) in flow, "
                     f"{len(fr_report['fr_ids_not_in_flow'])} not in flow.")
            except Exception as e:
                _log("FR Integration", "warn", f"FR pass skipped: {e}")

        # B. Wiring Mapper — every external system + the data fields it reads/compares.
        map_res = _mapper.analyze(pdf_nodes, text)
        wiring_manifest = map_res.data.get("wiring_manifest", [])
        # C. Dependency Sequencer — which other codes must resolve first.
        seq_res = _sequencer.analyze(pdf_nodes, text, dlp_name or dlp_id)
        dependency_manifest = seq_res.data.get("dependency_manifest", [])
        # D. Coverage Critic — what the source contains but the flow misses.
        crit_res   = _critic.analyze(pdf_nodes, text, wiring_manifest)
        critic_gaps = crit_res.data.get("critic_gaps", [])

        # D2. VISION CROSS-CHECK (no-waste): use the image-grounded draft as a second source of truth.
        #     Any draft node whose label isn't represented in the current flow is a candidate the flow
        #     may have missed — feed it as a gap so the image-grounded verification re-read recovers it.
        #     This makes the vision pass USEFUL even when the mapped flow is primary (instead of discarded).
        if vision_nodes and len(pdf_nodes) >= 1:
            import re as _re2
            def _tok(s): return {t for t in _re2.findall(r"[a-z0-9]{4,}", str(s or "").lower())}
            _flow_tok = [_tok(n.get("label")) for n in pdf_nodes]
            _missed = []
            for vn in vision_nodes:
                vt = _tok(vn.get("label"))
                if len(vt) < 2:
                    continue
                if not any(len(vt & ft) >= max(2, len(vt) // 2) for ft in _flow_tok):
                    _missed.append((vn.get("label") or "")[:60])
            if len(_missed) >= 3:
                critic_gaps = (critic_gaps or []) + [{
                    "rubric_id": "VISION-XCHECK", "severity": "warn",
                    "evidence": (f"Image-grounded draft has {len(_missed)} node(s) not represented in the "
                                 f"flow — verify/recover: " + "; ".join(_missed[:8])
                                 + ("…" if len(_missed) > 8 else ""))}]
                _log("Vision Cross-check", "warn",
                     f"{len(_missed)} node(s) from the {len(vision_nodes)}-node vision draft not found in the "
                     f"flow — queued for the verification re-read to recover.")
            else:
                _log("Vision Cross-check", "ok",
                     f"vision draft fully represented ({len(vision_nodes)} draft node(s) covered by the flow).")

        # D(revise). Bounded verification re-read: ONE gap-driven pass that re-reads the source
        # (page images for scanned, transcript for all) plus the current flow, and returns the
        # corrected node array. Works for scanned docs too now that `text` is the transcript.
        if critic_gaps and used_llm and text and len(text.strip()) >= 200:
            try:
                rev_nodes, rev_log = await pdf_parser.revise_flow_with_gaps(
                    pdf_nodes, critic_gaps, dlp_name, dlp_id, lob, region,
                    file_bytes=pdf_bytes, transcript=text,
                )
                if rev_log:
                    llm_call_log.append(rev_log)
                # Guard: only accept a revision that did not shrink the flow (truncation/garbage
                # safety) — never let a bad re-read wipe a good extraction.
                if rev_nodes and len(rev_nodes) >= 0.8 * max(1, len(pdf_nodes)):
                    pdf_nodes = rev_nodes
                    map_res = _mapper.analyze(pdf_nodes, text)
                    wiring_manifest = map_res.data.get("wiring_manifest", [])
                    seq_res = _sequencer.analyze(pdf_nodes, text, dlp_name or dlp_id)
                    dependency_manifest = seq_res.data.get("dependency_manifest", [])
                    crit_res = _critic.analyze(pdf_nodes, text, wiring_manifest)
                    critic_gaps = crit_res.data.get("critic_gaps", [])
                    _log("Coverage Revision", "ok",
                         f"Verification re-read applied — {len(pdf_nodes)} nodes, "
                         f"{len(critic_gaps)} gap(s) remaining.")
                else:
                    _log("Coverage Revision", "warn",
                         "Verification re-read skipped (revision empty or shrank the flow).")
            except Exception as e:
                _log("Coverage Revision", "warn", f"Revision pass skipped: {e}")

        # ── Deterministic assembly (fail-proof): dedup identical nodes + merge identical tails ──
        # Pure graph clean-up — no LLM, wrapped so it can never break extraction. Removes
        # repetition safely (only fully-identical nodes / identical closing tails) and preserves
        # pre-existing islands' content (never mis-wires, never silently drops).
        if pdf_nodes and os.environ.get("DLP_ASSEMBLE", "1") != "0":
            try:
                from agent import flow_standardize as _fs
                pdf_nodes, _asm = _fs.assemble(pdf_nodes)
                _log("Assembly", "ok",
                     f"deduped {_asm['dedup_merged']} + merged {_asm['tail_merged']} tail(s); "
                     f"nodes {_asm['before']['nodes']}→{_asm['after']['nodes']}; "
                     f"duplicate groups {_asm['before']['dup_groups']}→{_asm['after']['dup_groups']}; "
                     f"reachable {_asm['after']['reachable']}/{_asm['after']['nodes']}.")
                # Recompute deterministic manifests on the cleaned flow so node_ids stay consistent.
                map_res = _mapper.analyze(pdf_nodes, text)
                wiring_manifest = map_res.data.get("wiring_manifest", [])
                seq_res = _sequencer.analyze(pdf_nodes, text, dlp_name or dlp_id)
                dependency_manifest = seq_res.data.get("dependency_manifest", [])
            except Exception as _e:
                _log("Assembly", "warn", f"assembly skipped: {_e}")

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

    if supplement_bytes:
        # Keep the supplement next to the flow and record what was used (lead asked for a log).
        _ext = os.path.splitext(supplement_name or "")[1].lower() or ".bin"
        _sup_path = dlp_store._upload_path(flow["dlp_id"], "supplement" + _ext)
        try:
            with open(_sup_path, "wb") as _f:
                _f.write(supplement_bytes)
        except OSError:
            _sup_path = ""
        flow["supplemental_docs"] = [{
            "type":        "FR by pend code",
            "file_name":   supplement_name,
            "stored_as":   os.path.basename(_sup_path) if _sup_path else None,
            "pend_code":   (supplement or {}).get("pend_code"),
            "sheets_used": (supplement or {}).get("row_counts", {}),
            "fr_ids_total": len((supplement or {}).get("fr_ids") or []),
            "applied":     fr_report is not None,
            "report":      fr_report,
            "uploaded_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }]
        dlp_store._persist(flow)

    # ── Structure analysis (Stage S; read-only metrics surfaced to the reviewer) ──
    try:
        from agent import flow_standardize as _fs
        _sa = _fs.analyze_flow(flow.get("nodes", []))
        _sev = "warn" if (_sa["unreachable_count"] or _sa["duplicate_node_total"]) else "ok"
        _log("Structure Analysis", _sev,
             f"{_sa['reachable']}/{_sa['total_nodes']} nodes reachable; "
             f"{_sa['unreachable_count']} unreachable; "
             f"{_sa['duplicate_node_total']} duplicate node(s) across "
             f"{_sa['duplicate_signature_groups']} group(s).")
        flow["structure_analysis"] = _sa
        # Final structural CONFIRMATION on the stored flow (resolve-not-warn). A clean flow logs 'ok';
        # any residual island/dangling is surfaced as an ERROR (these must not occur after resolution).
        _rep = _fs.validate_flow(flow.get("nodes", []))
        flow["structure_analysis"]["validation"] = _rep
        if not _rep["ok"]:
            _log("Flow Validation", "error",
                 "UNRESOLVED structural defect(s): " + " | ".join(_rep["errors"]))
        elif _rep["warnings"]:
            _log("Flow Validation", "warn", "review: " + " | ".join(_rep["warnings"]))
        else:
            _log("Flow Validation", "ok",
                 f"clean — {_rep['reachable']}/{_rep['nodes']} reachable; 0 islands, 0 dangling, "
                 f"{_rep['synthetic_edges']} doc-order edge(s).")
        # Stage 6 — stamp schema_version + derived normalized_code/signature (additive only; never
        # rewrites ids/wiring, so PRP10/DUP01 baselines stay byte-identical as they aren't re-run).
        _fs.stamp_standardization(flow)
    except Exception as _e:                                   # never block on analysis
        logging.warning("[orchestrator] structure analysis failed: %s", _e)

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
