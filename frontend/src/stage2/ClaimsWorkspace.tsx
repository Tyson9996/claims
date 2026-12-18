import { useEffect, useMemo, useRef, useState } from 'react';
import { useParams, useSearchParams, Link } from 'react-router-dom';
import { Panel, PanelGroup, PanelResizeHandle, type ImperativePanelHandle } from 'react-resizable-panels';
import { MapPin, GitBranch, CheckCircle2, Clock, Sparkles, PanelLeftClose, PanelLeftOpen, FileSpreadsheet, ExternalLink } from 'lucide-react';

import BreadcrumbTab from '../components/BreadcrumbTab';
import PaneTabs from '../components/PaneTabs';
import ProcedureFlowPane from '../components/ProcedureFlowPane';
import ClaimsDataPane, { type SubTab } from '../components/ClaimsDataPane';
import AIInsightsChat, { type ChatMsg, type Chip } from '../components/AIInsightsChat';
import Modal from '../components/Modal';
import KpiTile from '../components/KpiTile';
import FlowModal from '../components/FlowModal';
import SlideOverChat from '../components/SlideOverChat';
import DetailedWalkthrough from './DetailedWalkthrough';
import ExecutionPath from './ExecutionPath';
import RecommendationTab from './RecommendationTab';
import InputRequestDialog from '../components/InputRequestDialog';
import { takenPath as takenPathFromTraces } from './walkthrough_helpers';
import { classifySource } from './sourceLinks';
import { api } from '../api';
import type { Claim, FlowDoc, RunResponse, PendingInput, ValueOverrides, ClaimReview, OverrideTarget, ReviewerChange } from '../types';
import { DISPOSITION_COLOR, type Disposition } from '../theme';

type LeftTab  = 'flow' | 'data';
type RightTab = 'walkthrough' | 'path' | 'recommendation' | 'summary';

const DEFAULT_DLP = 'DIN-01-200-115';

// Session result cache — survives route navigation so re-opening an already-processed claim
// restores its result instead of re-walking it from scratch. Cleared on a hard reload.
type CachedRun = {
  run: RunResponse;
  valueOverrides: ValueOverrides;
  pathOverrides: Record<string, string>;
  changeReasons: Record<string, string>;
  providedInputs: Record<string, string>;
};
const _runCache = new Map<string, CachedRun>();

export default function ClaimsWorkspace() {
  const { claimId = '' } = useParams();
  const [params] = useSearchParams();
  const dlpId = params.get('dlp') || DEFAULT_DLP;

  const [claim, setClaim] = useState<Claim | null>(null);
  const [flow,  setFlow]  = useState<FlowDoc | null>(null);
  const [run,   setRun]   = useState<RunResponse | null>(null);
  const [running, setRunning] = useState(false);
  const [leftTab,  setLeftTab]  = useState<LeftTab>('flow');
  const [dataSubTab, setDataSubTab] = useState<SubTab>('claim');
  // The exact field a "verify in source" click is pointing at, so the Claims Data pane can
  // highlight that row. Cleared when the reviewer navigates the data tabs manually.
  const [sourceHighlight, setSourceHighlight] = useState<{ variable: string; value: string } | null>(null);
  const [rightTab, setRightTab] = useState<RightTab>('recommendation');
  const leftPaneRef = useRef<ImperativePanelHandle>(null);
  const [leftCollapsed, setLeftCollapsed] = useState(false);
  const [decisions, setDecisions] = useState<Record<string, string | undefined>>({});
  const [modal, setModal] = useState(false);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [showFlowModal, setShowFlowModal] = useState(false);
  const [sourceModal, setSourceModal] = useState<null | { kind: 'cdid' | 'fee_schedule'; file?: 'dmepos' | 'rural_zip' | 'pfs' }>(null);
  const [chatOpen, setChatOpen] = useState(false);
  // Human-in-the-loop: answers the reviewer has supplied + the open question.
  const [providedInputs, setProvidedInputs] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<PendingInput | null>(null);
  // REVIEWER FUNCTIONS — reviewer value edits + path toggles + per-change reasons.
  const [valueOverrides, setValueOverrides] = useState<ValueOverrides>({});
  const [pathOverrides, setPathOverrides] = useState<Record<string, string>>({});   // reviewer path toggles (distinct from HITL answers)
  const [changeReasons, setChangeReasons] = useState<Record<string, string>>({});   // reason per change id
  const [pendingEdits, setPendingEdits] = useState(false);   // edits not yet recomputed
  const [review, setReview] = useState<ClaimReview | null>(null);
  const [reviewLoaded, setReviewLoaded] = useState(false);
  const [approving, setApproving] = useState(false);
  const [approveModal, setApproveModal] = useState(false);

  const locked = review?.status === 'processed';

  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);

  useEffect(() => {
    setReviewLoaded(false);
    setLoadError(null);
    api.getClaim(claimId).then(setClaim).catch(e => { console.error(e); setLoadError(`Couldn't load claim ${claimId}.`); });
    api.getDlp(dlpId).then(setFlow).catch(e => { console.error(e); setLoadError(`Couldn't load procedure ${dlpId}.`); });
    // Load any prior approval so a re-opened claim shows its Processed state + saved corrections.
    api.getClaimReview(claimId).then(r => {
      if (r && r.status === 'processed') {
        setReview(r);
        if (r.provided_inputs) setProvidedInputs(r.provided_inputs);
        if (r.value_overrides) setValueOverrides(r.value_overrides);
        if (r.changes) setChangeReasons(Object.fromEntries(r.changes.map(c => [c.id, c.reason])));
      }
    }).catch(() => {}).finally(() => setReviewLoaded(true));
  }, [claimId, dlpId, loadAttempt]);

  const cacheKey = `${claimId}::${dlpId}`;

  // Auto-process once claim, flow, and any prior review are loaded — BUT if this claim was already
  // processed earlier this session, restore that result instead of re-walking it from scratch.
  useEffect(() => {
    if (claim && flow && reviewLoaded && !run && !running) {
      const cached = _runCache.get(cacheKey);
      if (cached) {
        setRun(cached.run);
        setValueOverrides(cached.valueOverrides);
        setPathOverrides(cached.pathOverrides);
        setChangeReasons(cached.changeReasons);
        setProvidedInputs(cached.providedInputs);
        const next: Record<string, string> = {};
        for (const t of cached.run.traces) if (t.type === 'node_decide') next[t.node_id] = t.decision;
        setDecisions(next);
        setRightTab('recommendation');
        return;
      }
      void runWalk({ ...providedInputs, ...pathOverrides }, valueOverrides);
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [claim, flow, reviewLoaded]);

  // Persist the last processed result (with the reviewer state that produced it) so re-opening
  // this claim restores it rather than re-processing.
  useEffect(() => {
    if (run) _runCache.set(cacheKey, { run, valueOverrides, pathOverrides, changeReasons, providedInputs });
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run]);

  // Run (or resume/recompute) the walk. `inputs` already merges HITL answers + path toggles.
  async function runWalk(inputs: Record<string, string>, overrides: ValueOverrides) {
    if (!claimId) return;
    setRunning(true);
    try {
      const r = await api.walkClaim(claimId, dlpId, inputs, overrides);
      const next: Record<string, string> = {};
      for (const t of r.traces) {
        if (t.type === 'node_decide') next[t.node_id] = t.decision;
      }
      setDecisions(next);
      setRun(r);
      setRightTab('recommendation');
      setPendingEdits(false);   // the shown result now reflects all edits
      // If the agent needs a decision from the reviewer, open the dialog.
      setPending(r.status === 'awaiting_input' ? (r.pending_input ?? null) : null);
    } finally {
      setRunning(false);
    }
  }

  // Reviewer answers the open question → merge and resume the walk.
  function answerPending(choice: string) {
    if (!pending) return;
    const merged = { ...providedInputs, [pending.node_id]: choice };
    setProvidedInputs(merged);
    setPending(null);
    void runWalk({ ...merged, ...pathOverrides }, valueOverrides);
  }

  // ── Reviewer edits ─────────────────────────────────────────────────────────
  function onValueEdit(target: OverrideTarget, value: string) {
    if (locked) return;
    setValueOverrides(prev => {
      const group = { ...(prev[target.kind] ?? {}) };
      group[target.key] = value;
      return { ...prev, [target.kind]: group };
    });
    setChangeReasons(prev => ({ ...prev, [`val:${target.kind}.${target.key}`]: prev[`val:${target.kind}.${target.key}`] ?? '' }));
    setPendingEdits(true);
  }

  function onPathToggle(nodeId: string, condition: string) {
    if (locked) return;
    setPathOverrides(prev => ({ ...prev, [nodeId]: condition }));
    setChangeReasons(prev => ({ ...prev, [`path:${nodeId}`]: prev[`path:${nodeId}`] ?? '' }));
    setPendingEdits(true);
  }

  function onReasonChange(id: string, reason: string) {
    setChangeReasons(prev => ({ ...prev, [id]: reason }));
  }

  function recompute() {
    if (locked || !reasonsComplete) return;
    void runWalk({ ...providedInputs, ...pathOverrides }, valueOverrides);
  }

  // Discard all reviewer edits and re-run the original AI-computed result.
  function revertToAI() {
    if (locked) return;
    setValueOverrides({});
    setPathOverrides({});
    setChangeReasons({});
    setPendingEdits(false);
    void runWalk(providedInputs, {});   // HITL answers stay; reviewer overrides cleared
  }

  // "Verify in source system" — only fires for inputs that come from a real source system
  // (classifySource returns a target). CDID (provider contract) opens the CDID panel; claim /
  // member fields open the Claims Data pane at the sub-tab that holds that field.
  function viewSource(source: string, variable = '', value = '') {
    const t = classifySource(source, variable);
    if (!t) return;
    if (t.system === 'cdid')         { setSourceModal({ kind: 'cdid' });                       return; }
    if (t.system === 'fee_schedule') { setSourceModal({ kind: 'fee_schedule', file: t.file }); return; }
    // Jump to the Claims Data sub-tab that holds this field AND flag the exact row to highlight.
    setSourceHighlight({ variable, value });
    setDataSubTab(t.tab);
    setLeftTab('data');
    leftPaneRef.current?.expand();
  }

  // The live CDID / fee-schedule pipeline (real source workbooks) is gated to one claim
  // (MAS7012). Other claims read synthetic mock values, so there is no real file to open.
  const isLiveClaim = ['208977012', 'MAS7012'].includes(claim?.claim_number ?? '');

  async function approveClaim() {
    if (!claimId || locked || !reasonsComplete) return;
    setApproving(true);
    try {
      const rec = await api.approveClaim(claimId, dlpId, {
        reviewer: 'Reviewer',
        provided_inputs: { ...providedInputs, ...pathOverrides },
        value_overrides: valueOverrides,
        changes: activeChanges,
      });
      setReview(rec);
      setApproveModal(true);
    } finally {
      setApproving(false);
    }
  }

  // Active reviewer changes (edited inputs + toggled paths) with their reasons.
  const activeChanges = useMemo<ReviewerChange[]>(() => {
    const out: ReviewerChange[] = [];
    const hz = (s: string) => s.replace(/_/g, ' ');
    for (const kind of ['claim', 'state'] as const) {
      for (const [key, value] of Object.entries(valueOverrides[kind] ?? {})) {
        const id = `val:${kind}.${key}`;
        out.push({ id, kind: 'input', label: `${hz(key)} = ${value}`, reason: changeReasons[id] ?? '' });
      }
    }
    for (const [nodeId, cond] of Object.entries(pathOverrides)) {
      const id = `path:${nodeId}`;
      const label = flow?.nodes.find(n => n.id === nodeId)?.label ?? nodeId;
      out.push({ id, kind: 'path', node_id: nodeId, label: `${label}: path → ${cond}`, reason: changeReasons[id] ?? '' });
    }
    return out;
  }, [valueOverrides, pathOverrides, changeReasons, flow]);

  const reasonsComplete = activeChanges.every(c => c.reason.trim().length > 0);

  const editCount = useMemo(() => {
    const vals = Object.keys(valueOverrides.claim ?? {}).length + Object.keys(valueOverrides.state ?? {}).length;
    const paths = Object.keys(pathOverrides).length;
    return { vals, paths, total: vals + paths };
  }, [valueOverrides, pathOverrides]);

  const taken = useMemo(() => run ? takenPathFromTraces(run.traces) : [], [run]);

  // Left-panel header financials = the claim's OWN adjudicated amounts (source of truth). Only fall
  // back to the agent's computed walk pricing when the claim record carries no header financials, so
  // the raw Claim tab never shows the agent's (possibly in-progress) pricing over real source data.
  const enrichedClaim = useMemo(() => {
    if (!claim) return null;
    if (!run?.pricing) return claim;
    const p = run.pricing;
    return {
      ...claim,
      header_allowed:          claim.header_allowed ?? p.allowed,
      header_paid:             claim.header_paid ?? p.paid,
      header_denied:           claim.header_denied ?? p.denied,
      header_member_liability: claim.header_member_liability ?? ((p.coinsurance ?? 0) + (p.deductible ?? 0)),
    };
  }, [claim, run]);

  function handleSelectNode(id: string) {
    setSelectedNodeId(prev => (prev === id ? null : id));
  }

  // ── DLP short code (e.g. "AUH12" from "AUH12 — Authorization Not Found Holds")
  const dlpCode = useMemo(() => {
    if (!flow) return dlpId;
    return (flow.dlp_name || flow.title || '').split(/\s*[—–-]\s*/)[0].trim() || flow.dlp_id;
  }, [flow, dlpId]);

  // ---- Chat -----------------------------------------------------------------

  const initialChat: ChatMsg[] = useMemo(() => {
    if (!run) {
      return [{ from: 'agent',
                title: 'Welcome 👋',
                body: `Click Process Claim to walk this claim through the ${dlpCode} flow. I'll narrate each decision.` }];
    }
    return [
      { from: 'agent',
        body: `I have walked claim ${run.claim_id} through the ${dlpCode} flow (${run.traces.length} trace events). Final disposition: ${run.final_disposition}.` },
      ...run.traces.filter(t => t.type === 'node_decide' || t.type === 'node_action').map<ChatMsg>(t => {
        if (t.type === 'node_decide') return {
          from: 'agent', title: `NODE ID: ${t.node_id}`,
          body: `Decision = ${t.decision}. ${t.rationale}`,
        };
        return {
          from: 'agent', title: `NODE ID: ${(t as any).node_id}`,
          body: `${(t as any).tool} — ${(t as any).result_summary}`,
        };
      }),
    ];
  }, [run, dlpCode]);

  const chips: Chip[] = useMemo(() => {
    if (!flow || !claim) return [];
    const out: Chip[] = [];

    if (run) {
      const last = [...run.traces].reverse().find(t => t.type === 'node_decide') as any;
      if (last) {
        out.push({
          label: 'Why this decision?',
          prompt: 'Walk me through the most recent decision the agent made.',
          reply: `Last decision was on node ${last.node_id} → "${last.decision}".\nRationale: ${last.rationale}`,
        });
      }
      out.push({
        label: 'Show full trace summary',
        prompt: 'Give me a one-paragraph summary of the run.',
        reply: `Run summary for ${claim.claim_number}:\n` +
               `Visited ${takenPathFromTraces(run.traces).length} of ${flow.nodes.length} nodes. ` +
               `Took ${run.traces.filter(t => t.type === 'node_decide').length} decision(s) and ` +
               `${run.traces.filter(t => t.type === 'node_action').length} action(s). ` +
               `Final disposition: ${run.final_disposition}. ${run.summary}`,
      });
    }

    if (selectedNodeId) {
      const node = flow.nodes.find(n => n.id === selectedNodeId);
      if (node) {
        out.push({
          label: 'Show source rule',
          prompt: `Where does ${node.label} come from?`,
          reply: `${node.label} maps to ${node.rule_ref?.replace('§','Section ') || '(no rule_ref)'} in ${flow.source_doc_ref}.`,
        });
      }
    }

    out.push({
      label: 'Open CAT request',
      prompt: 'Send this to UM via CAT.',
      reply: '(stub) CAT request drafted: topic = Authorization, subtopic = AUH12 review. Click "Move to Secondary Review" to actually send in v2.',
    });

    return out;
  }, [flow, claim, run, selectedNodeId]);

  async function askAgent(question: string): Promise<string> {
    const r = await fetch(`${import.meta.env.BASE_URL}api/agent/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        stage: 'claims',
        message: question,
        dlp_id: flow?.dlp_id,
        node_id: selectedNodeId,
        claim_id: claimId,
      }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const j = await r.json();
    return j.reply || '(empty reply)';
  }

  // ---- Render ---------------------------------------------------------------

  if (loadError && (!claim || !flow)) return (
    <div className="placeholder-page">
      <h2>{loadError}</h2>
      <p>The Claims service may still be starting. Please try again.</p>
      <button className="btn primary" onClick={() => setLoadAttempt(n => n + 1)}>Retry</button>{' '}
      <Link to="/claims">Back to claims</Link>
    </div>
  );
  if (!claim || !flow) return <div className="placeholder-page">Loading…</div>;

  const disposition = (run?.final_disposition || 'unknown') as Disposition;
  const dispColor = DISPOSITION_COLOR[disposition] || DISPOSITION_COLOR.unknown;

  return (
    <div className="workspace">
      <BreadcrumbTab
        title={`URN — 1111/${flow.dlp_id.replace('DIN-', '')}`}
        fields={[{ label: 'Claim #', value: claim.new_claim_id || claim.claim_number || claim.claim_id }]}
        rightActions={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {params.get('dlp') && (
              <>
                <span style={{ color: 'var(--line)', fontSize: 14 }}>|</span>
                <span style={{ color: 'var(--muted)', fontSize: 12 }}>Processing against:</span>
                {/* Plain label: in the SynOps platform DTP Catalyst is its own app, so the claim
                    screen no longer jumps there. */}
                <span
                  title={flow.dlp_id}
                  style={{
                    fontFamily: 'ui-monospace, Menlo, monospace',
                    fontSize: 12, fontWeight: 700, color: 'var(--brand-deep)',
                  }}
                >
                  {dlpCode}
                </span>
                <span style={{
                  padding: '1px 7px', borderRadius: 999, fontSize: 11, fontWeight: 600,
                  background: flow.status === 'Active' ? '#e6f4ec' : '#fff3e0',
                  color: flow.status === 'Active' ? '#0f7b3a' : '#b85c00',
                }}>
                  {flow.status || 'New'}
                </span>
              </>
            )}
            {run && (
              <span className="tag" style={{
                background: dispColor.bg, color: dispColor.fg, borderColor: 'transparent',
              }}>
                {dispColor.label}
              </span>
            )}
            <button
              className="btn primary"
              onClick={() => setChatOpen(true)}
              style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
              title="Open AI Insights"
            >
              <Sparkles size={14} /> AI Insights
            </button>
          </div>
        }
      />

      <div className="workspace-card" style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        {/* 2-pane split */}
        <div style={{ flex: 1, minHeight: 0, position: 'relative' }}>
          <PanelGroup
            direction="horizontal"
            autoSaveId={`claims-v3-${claimId}`}
            style={{ height: '100%' }}
          >
            {/* LEFT — Procedure Flow / Claims Data (resizable + collapsible) */}
            <Panel
              ref={leftPaneRef}
              order={1}
              defaultSize={32}
              minSize={18}
              collapsible
              collapsedSize={0}
              onCollapse={() => setLeftCollapsed(true)}
              onExpand={() => setLeftCollapsed(false)}
            >
              <div style={{ height: '100%', minHeight: 0, display: leftCollapsed ? 'none' : 'flex', flexDirection: 'column' }}>
                <PaneTabs
                  tabs={[{ id: 'flow', label: 'Procedure Flow' }, { id: 'data', label: 'Claims Data' }]}
                  active={leftTab}
                  onChange={setLeftTab}
                  actions={
                    <button
                      onClick={() => leftPaneRef.current?.collapse()}
                      title="Collapse this panel"
                      style={{
                        display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                        background: 'transparent', border: 'none', cursor: 'pointer',
                        color: 'var(--muted)', padding: 4, borderRadius: 6,
                      }}
                    >
                      <PanelLeftClose size={16} />
                    </button>
                  }
                />
                <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                  {leftTab === 'flow'
                    ? <ProcedureFlowPane
                        flow={flow}
                        takenPath={taken}
                        selectedNodeId={selectedNodeId || undefined}
                        onNodeClick={handleSelectNode}
                        onMaximize={() => setShowFlowModal(true)}
                      />
                    : <ClaimsDataPane
                        claim={enrichedClaim ?? claim}
                        active={dataSubTab}
                        onTabChange={(t) => { setDataSubTab(t); setSourceHighlight(null); }}
                        highlight={sourceHighlight}
                      />}
                </div>
              </div>
            </Panel>

            <PanelResizeHandle
              className="kp-split-handle"
              style={leftCollapsed ? { display: 'none' } : undefined}
            />

            {/* RIGHT — Walkthrough / Execution Path / Recommendation */}
            <Panel order={2} defaultSize={68} minSize={32}>
              <div style={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                <PaneTabs
                  tabs={[
                    { id: 'recommendation', label: 'Recommendation' },
                    { id: 'walkthrough',    label: 'Detailed Walkthrough' },
                    { id: 'path',           label: 'Execution Path' },
                    { id: 'summary',        label: 'Run Summary' },
                  ]}
                  active={rightTab}
                  onChange={setRightTab}
                  variant="underline"
                />
                <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                  {rightTab === 'walkthrough' ? (
                    run ? (
                      <DetailedWalkthrough
                        flow={flow}
                        traces={run.traces}
                        walkNarrative={run.walk_narrative}
                        pathOverrides={pathOverrides}
                        onPathToggle={onPathToggle}
                        valueOverrides={valueOverrides}
                        onValueEdit={onValueEdit}
                        changes={activeChanges}
                        onReasonChange={onReasonChange}
                        reasonsComplete={reasonsComplete}
                        pendingEdits={pendingEdits}
                        onRecompute={recompute}
                        onRevert={revertToAI}
                        locked={locked}
                        busy={running || approving}
                        onSecondaryReview={() => alert('Routed to secondary review.')}
                        onSaveValidate={() => setModal(true)}
                        onViewSource={viewSource}
                      />
                    ) : (
                      <div className="placeholder-page" style={{ margin: 24 }}>
                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 10, color: 'var(--muted)' }}>
                          <span style={{
                            display: 'inline-block', width: 16, height: 16,
                            border: '2px solid #c0c8d8', borderTopColor: 'var(--brand)',
                            borderRadius: '50%', animation: 'spin 0.8s linear infinite',
                          }} />
                          Analyzing claim against {dlpCode} flow…
                        </div>
                      </div>
                    )
                  ) : rightTab === 'path' ? (
                    <ExecutionPath flow={flow} takenPath={taken} run={run ?? undefined} />
                  ) : rightTab === 'recommendation' ? (
                    run ? (
                      <RecommendationTab
                        run={run}
                        flow={flow}
                        onViewSource={viewSource}
                        editCount={editCount}
                        changes={activeChanges}
                        onReasonChange={onReasonChange}
                        reasonsComplete={reasonsComplete}
                        pendingEdits={pendingEdits}
                        locked={locked}
                        review={review}
                        busy={running || approving}
                        onRecompute={recompute}
                        onRevert={revertToAI}
                        onApprove={approveClaim}
                      />
                    ) : (
                      <div className="placeholder-page" style={{ margin: 24 }}>
                        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 10, color: 'var(--muted)' }}>
                          <span style={{
                            display: 'inline-block', width: 16, height: 16,
                            border: '2px solid #c0c8d8', borderTopColor: 'var(--brand)',
                            borderRadius: '50%', animation: 'spin 0.8s linear infinite',
                          }} />
                          Analyzing claim against {dlpCode} flow…
                        </div>
                      </div>
                    )
                  ) : (
                    <RunSummaryTab run={run} flow={flow} taken={taken} />
                  )}
                </div>
              </div>
            </Panel>
          </PanelGroup>

          {leftCollapsed && (
            <button
              onClick={() => leftPaneRef.current?.expand()}
              title="Show Procedure Flow / Claims Data"
              style={{
                position: 'absolute', top: 12, left: 0,
                background: 'var(--brand)', color: '#fff', border: 'none',
                padding: '10px 6px', borderRadius: '0 8px 8px 0', cursor: 'pointer',
                display: 'flex', alignItems: 'center', gap: 6,
                fontSize: 11.5, fontWeight: 700, letterSpacing: 0.05,
                writingMode: 'vertical-rl',
                zIndex: 4, boxShadow: '0 2px 10px rgba(0,59,113,0.35)',
              }}
            >
              <PanelLeftOpen size={12} />
              {'Flow & Data'}
            </button>
          )}
        </div>
      </div>

      {/* Slide-over AI Insights chat */}
      <SlideOverChat open={chatOpen} onClose={() => setChatOpen(false)}>
        <AIInsightsChat
          agentName="Claims Agent"
          initialMessages={initialChat}
          chips={chips}
          onAsk={askAgent}
          onClose={() => setChatOpen(false)}
        />
      </SlideOverChat>

      <FlowModal
        open={showFlowModal}
        onClose={() => setShowFlowModal(false)}
        flow={flow}
        takenPath={taken}
        selectedNodeId={selectedNodeId}
        onSelectNode={handleSelectNode}
      />

      <Modal
        open={modal}
        onClose={() => setModal(false)}
        title="The changes have been approved successfully."
      />

      <Modal
        open={approveModal}
        onClose={() => setApproveModal(false)}
        title="Claim approved and submitted for processing."
      />

      <InputRequestDialog
        open={!!pending}
        pending={pending}
        claimLabel={claim?.new_claim_id || claim?.claim_number || claimId}
        busy={running}
        onAnswer={answerPending}
      />

      {sourceModal && (() => {
        const isCdid   = sourceModal.kind === 'cdid';
        const isPfs    = sourceModal.kind === 'fee_schedule' && sourceModal.file === 'pfs';
        const isRural  = sourceModal.kind === 'fee_schedule' && sourceModal.file === 'rural_zip';
        const title    = isCdid  ? 'CDID — provider contract (source system)'
                       : isPfs   ? 'CMS Physician Fee Schedule (source system)'
                       : isRural ? 'CMS DMEPOS rural-ZIP file (source system)'
                                 : 'CMS DMEPOS Fee Schedule (source system)';
        const fileName = isCdid  ? 'CDID_Master _ KAISER_010122  v1.xlsx'
                       : isPfs   ? 'PPRRVU (CMS Physician Fee Schedule RVU file)'
                       : isRural ? 'DME Rural Zip Code Quarter 2 2026.xlsx'
                                 : 'DMEPOS_APR.xlsx';
        const href     = isCdid ? `${import.meta.env.BASE_URL}api/source-file?kind=cdid`
                       : isPfs  ? `${import.meta.env.BASE_URL}api/source-file?kind=fee_schedule&file=pfs`
                                : `${import.meta.env.BASE_URL}api/source-file?kind=fee_schedule&file=${isRural ? 'rural_zip' : 'dmepos'}`;
        const btnLabel = isCdid  ? 'Open the actual CDID contract (.xlsx)'
                       : isPfs   ? 'Open the CMS Physician Fee Schedule (RVU) file'
                       : isRural ? 'Open the CMS DMEPOS rural-ZIP file (.xlsx)'
                                 : 'Open the CMS DMEPOS fee schedule (.xlsx)';
        const blurb    = isCdid
          ? 'Open the actual provider contract (CDID) this claim was priced against — the real workbook, not a summary.'
          : isPfs
          ? 'Open the actual CMS Physician Fee Schedule (RVU) file — the list the walk checked for a payable procedure status for this code.'
          : isRural
          ? 'Open the actual CMS DMEPOS rural-ZIP file — the list that decides whether the beneficiary ZIP prices at the rural or non-rural column.'
          : 'Open the actual CMS DMEPOS fee-schedule release the per-unit rate was read from — the real workbook, not a summary.';
        return (
          <div className="modal-bg" style={{ zIndex: 70 }} onClick={() => setSourceModal(null)}>
            <div onClick={e => e.stopPropagation()}
                 style={{ background: '#fff', borderRadius: 12, width: 'min(560px, 92vw)',
                          display: 'flex', flexDirection: 'column', overflow: 'hidden' }}>
              <div style={{ padding: '12px 16px', borderBottom: '1px solid var(--line)', display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{ fontWeight: 700, color: 'var(--brand-deep)' }}>{title}</span>
                <button className="btn ghost" style={{ marginLeft: 'auto' }} onClick={() => setSourceModal(null)}>Close</button>
              </div>
              <div style={{ padding: '18px 16px' }}>
                {isLiveClaim ? (
                  <>
                    <div style={{ fontSize: 12.5, color: 'var(--muted)', lineHeight: 1.5, marginBottom: 14 }}>{blurb}</div>
                    <a href={href} target="_blank" rel="noopener noreferrer"
                       style={{ display: 'inline-flex', alignItems: 'center', gap: 9, textDecoration: 'none',
                                background: 'var(--brand)', color: '#fff', fontWeight: 700, fontSize: 13.5,
                                padding: '11px 16px', borderRadius: 10 }}>
                      <FileSpreadsheet size={17} />
                      {btnLabel}
                      <ExternalLink size={13} />
                    </a>
                    <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 12, wordBreak: 'break-all' }}>
                      {fileName}
                    </div>
                  </>
                ) : (
                  <div style={{ color: 'var(--muted)', fontSize: 13, lineHeight: 1.55 }}>
                    No real source workbook is available for this claim — its {isCdid ? 'CDID' : 'fee-schedule'} values come from mock demo data.
                  </div>
                )}
              </div>
            </div>
          </div>
        );
      })()}
    </div>
  );
}

function RunSummaryTab({
  run, flow, taken,
}: { run: RunResponse | null; flow: FlowDoc; taken: string[] }) {
  if (!run) {
    return (
      <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <div style={{ textAlign: 'center', color: 'var(--muted)', padding: 32 }}>
          <div style={{ fontSize: 36, marginBottom: 10 }}>📊</div>
          <div style={{ fontWeight: 600, fontSize: 14 }}>No run yet</div>
          <div style={{ fontSize: 12.5, marginTop: 6 }}>
            Click <b>Process Claim</b> to generate run statistics.
          </div>
        </div>
      </div>
    );
  }

  const decisionsCount = run.traces.filter(t => t.type === 'node_decide').length;
  const actionsCount   = run.traces.filter(t => t.type === 'node_action').length;
  const coverage = Math.round((taken.length / flow.nodes.length) * 100);
  const dispColor = DISPOSITION_COLOR[(run.final_disposition as Disposition)] || DISPOSITION_COLOR.unknown;

  // Build a plain-English step list from decision + action traces
  const steps = run.traces.filter(t => t.type === 'node_decide' || t.type === 'node_action');

  return (
    <div style={{ flex: 1, overflowY: 'auto', padding: '20px 24px', display: 'flex', flexDirection: 'column', gap: 20 }}>

      {/* KPI row */}
      <div className="kpi-grid" style={{ gridTemplateColumns: 'repeat(4, 1fr)' }}>
        <KpiTile label="Nodes visited"   value={`${taken.length} / ${flow.nodes.length}`} delta={`${coverage}% coverage`} Icon={MapPin}       variant="blue"  />
        <KpiTile label="Decisions taken" value={decisionsCount}                                                            Icon={GitBranch}    variant="warn"  />
        <KpiTile label="Actions applied" value={actionsCount}                                                              Icon={CheckCircle2} variant="green" />
        <KpiTile label="Final result"    value={dispColor.label}                                                           Icon={Clock}        variant={
          run.final_disposition === 'denied' ? 'red' : run.final_disposition === 'linked' ? 'green' : 'blue'
        } />
      </div>

      {/* Pricing breakdown — shown when the claim priced */}
      {run.pricing && (
        <div>
          <div style={{ fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.07em', color: 'var(--muted)', marginBottom: 8 }}>
            Pricing
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 32 }}>
            {([
              ['Allowed', run.pricing.allowed, 'var(--ink)'],
              ['Coinsurance', run.pricing.coinsurance, '#b85c00'],
              // COB: show the primary payer's payment when present (payer-of-last-resort)
              ...((run.pricing.primary_payment ?? 0) > 0
                ? [['Primary paid', run.pricing.primary_payment as number, '#5a4fcf'] as [string, number, string]]
                : []),
              ['Plan paid', run.pricing.paid, '#0f7b3a'],
              ['Denied', run.pricing.denied, '#b00020'],
            ] as [string, number, string][]).map(([k, v, c]) => (
              <div key={k} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <span style={{ fontSize: 11.5, color: 'var(--muted)' }}>{k}</span>
                <span style={{ fontSize: 17, fontWeight: 700, color: c }}>
                  {'$' + (v ?? 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Path taken */}
      <div>
        <div style={{
          fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
          letterSpacing: '0.07em', color: 'var(--muted)', marginBottom: 8,
        }}>
          Path Taken ({taken.length} nodes)
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
          {taken.map((nid, i) => {
            const isLast = i === taken.length - 1;
            const node   = flow.nodes.find(n => n.id === nid);
            return (
              <span key={i} title={node?.label} style={{
                padding: '3px 10px', borderRadius: 4, fontSize: 11,
                fontFamily: 'ui-monospace, Menlo, monospace',
                background: isLast ? dispColor.fg : '#eef0f3',
                color:      isLast ? '#fff' : 'var(--muted)',
                fontWeight: isLast ? 700 : 400,
              }}>
                {node?.label ?? nid}
              </span>
            );
          })}
        </div>
      </div>

      {/* Steps */}
      {steps.length > 0 && (
        <div>
          <div style={{
            fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
            letterSpacing: '0.07em', color: 'var(--muted)', marginBottom: 8,
          }}>
            Decision Log
          </div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {steps.map((t, i) => {
              if (t.type === 'node_decide') {
                const label = (t as any).node_label ?? t.node_id;
                return (
                  <div key={i} style={{
                    background: 'white', border: '1px solid var(--line)',
                    borderRadius: 7, padding: '8px 12px',
                    display: 'flex', gap: 10, alignItems: 'flex-start',
                  }}>
                    <span style={{
                      fontSize: 9, fontWeight: 700, textTransform: 'uppercase',
                      padding: '2px 6px', borderRadius: 3,
                      background: '#fffbf0', color: '#8a4f00',
                      flexShrink: 0, marginTop: 2,
                    }}>Check</span>
                    <div style={{ flex: 1 }}>
                      <span style={{ fontSize: 12.5, fontWeight: 600 }}>{label}</span>
                      <span style={{
                        marginLeft: 8, padding: '1px 8px', borderRadius: 999,
                        fontSize: 11, fontWeight: 700,
                        background: t.decision.toLowerCase() === 'yes' || t.decision.toLowerCase() === 'verified'
                          ? '#dcfce7' : t.decision.toLowerCase() === 'no' ? '#fee2e2' : '#ede9fe',
                        color: t.decision.toLowerCase() === 'yes' || t.decision.toLowerCase() === 'verified'
                          ? '#0f7b3a' : t.decision.toLowerCase() === 'no' ? '#b3261e' : '#5b21b6',
                      }}>
                        {t.decision}
                      </span>
                    </div>
                  </div>
                );
              }
              if (t.type === 'node_action') {
                return (
                  <div key={i} style={{
                    background: 'white', border: '1px solid var(--line)',
                    borderRadius: 7, padding: '8px 12px',
                    display: 'flex', gap: 10, alignItems: 'flex-start',
                  }}>
                    <span style={{
                      fontSize: 9, fontWeight: 700, textTransform: 'uppercase',
                      padding: '2px 6px', borderRadius: 3,
                      background: '#f0f4ff', color: '#2842b2',
                      flexShrink: 0, marginTop: 2,
                    }}>Action</span>
                    <span style={{ fontSize: 12, color: 'var(--ink)' }}>{t.result_summary}</span>
                  </div>
                );
              }
              return null;
            })}
          </div>
        </div>
      )}
    </div>
  );
}
