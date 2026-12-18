import { useState } from 'react';
import { ChevronDown, ChevronRight, Filter, Maximize2, Minimize2, Download, Pencil } from 'lucide-react';
import type { FlowDoc, TraceEvent, ValueOverrides, OverrideTarget, ReviewerChange } from '../types';
import { buildWalkSteps, ioRole, type WalkStep } from './walkthrough_helpers';
import { PerLineCards, hasPerLineCards } from './PerLineCards';
import ReviewerChanges from './ReviewerChanges';
import PdfRegionViewer from '../components/PdfRegionViewer';
import ReferenceCell, { referenceOf } from './ReferenceCell';

// Color dot per node type — at-a-glance scanning of the executed steps.
const TYPE_DOT: Record<string, string> = {
  decision: '#dcb800', action: '#0b5ed7', start: '#003B71', end: '#0f7b3a',
};

interface Props {
  flow: FlowDoc;
  traces: TraceEvent[];
  pathOverrides: Record<string, string>;                 // node_id -> reviewer-chosen branch
  onPathToggle: (nodeId: string, condition: string) => void;
  valueOverrides: ValueOverrides;                        // reviewer-edited input values
  onValueEdit: (target: OverrideTarget, value: string) => void;
  changes: ReviewerChange[];                             // active reviewer changes + reasons
  onReasonChange: (id: string, reason: string) => void;
  reasonsComplete: boolean;                              // every change has a reason
  pendingEdits: boolean;
  onRecompute: () => void;
  onRevert: () => void;                                  // discard edits → AI-computed result
  locked?: boolean;
  busy?: boolean;
  onSecondaryReview: () => void;
  onSaveValidate: () => void;
  walkNarrative?: string;
  onViewSource?: (source: string, variable: string, value?: string) => void;
}

export default function DetailedWalkthrough({
  flow, traces, pathOverrides, onPathToggle, valueOverrides, onValueEdit,
  changes, onReasonChange, reasonsComplete,
  pendingEdits, onRecompute, onRevert, locked, busy, onSecondaryReview, onSaveValidate, onViewSource,
}: Props) {
  const steps = buildWalkSteps(traces, flow);
  // Held-line numbers (from the pricing step's per-line result) — used to badge the line-level
  // steps so a reviewer sees which held lines each line-scoped step applies to.
  const heldLines: number[] = (() => {
    for (const s of steps) {
      const hl = (s.result as any)?.held_lines;
      if (Array.isArray(hl) && hl.length) return hl as number[];
      const pl = (s.result as any)?.audit?.per_line;
      if (Array.isArray(pl) && pl.length) return pl.map((x: any) => x.line).filter((x: any) => x != null);
    }
    return [];
  })();
  // Claims reviewers are non-technical — resolve a node id to its human label everywhere
  // a target/next node is shown, never the raw id.
  const nodeName = (id?: string | null): string =>
    id ? (flow.nodes.find(n => n.id === id)?.label ?? id) : '—';
  const [expanded, setExpanded] = useState<Record<string, boolean>>(() => {
    // Open the first non-start node by default
    const out: Record<string, boolean> = {};
    const firstReal = steps.find(s => s.node.type !== 'start' && s.node.type !== 'end');
    if (firstReal) out[firstReal.node_id] = true;
    return out;
  });
  const [allOpen, setAllOpen] = useState(false);
  const [viewNode, setViewNode] = useState<string | null>(null);

  function toggle(id: string) { setExpanded(s => ({ ...s, [id]: !s[id] })); }
  function setAll(open: boolean) {
    setAllOpen(open);
    const out: Record<string, boolean> = {};
    for (const s of steps) out[s.node_id] = open;
    setExpanded(out);
  }

  // Download the trace path as JSON — the executed node path plus the full raw trace events.
  function downloadTrace() {
    const completeEvt = traces.find(t => t.type === 'complete') as any;
    const claimId = (traces.find(t => (t as any).claim_id) as any)?.claim_id || '';
    const exportObj = {
      dlp_id: flow.dlp_id,
      dlp_name: flow.dlp_name || flow.title,
      claim_id: claimId || undefined,
      generated_at: new Date().toISOString(),
      final_disposition: completeEvt?.final_disposition,
      summary: completeEvt?.summary,
      executed_path: steps.map(s => s.node_id),
      traces,
    };
    const blob = new Blob([JSON.stringify(exportObj, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const code = (flow.dlp_name || flow.title || '').split(/\s*[—–-]\s*/)[0].trim() || flow.dlp_id;
    a.download = `${code}-${flow.dlp_id}${claimId ? `-${claimId}` : ''}-trace.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div style={{ padding: '12px 18px', display: 'flex', alignItems: 'center', gap: 10, borderBottom: '1px solid var(--line)' }}>
        <span style={{ color: 'var(--brand)', fontWeight: 600, fontSize: 13 }}>Detailed flow execution</span>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 8 }}>
          <button className="btn ghost" title="Filter"><Filter size={14} /></button>
          <button
            className="btn"
            onClick={downloadTrace}
            disabled={steps.length === 0}
            title="Download this claim's trace path as JSON"
          >
            <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}><Download size={12} /> Trace JSON</span>
          </button>
          <button className="btn" onClick={() => setAll(true)}>
            <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}><Maximize2 size={12} /> Expand All</span>
          </button>
          <button className="btn" onClick={() => setAll(false)}>
            <span style={{ display: 'inline-flex', gap: 4, alignItems: 'center' }}><Minimize2 size={12} /> Collapse All</span>
          </button>
        </div>
      </div>

      {changes.length > 0 && !locked && (
        <div style={{ padding: '12px 18px 0' }}>
          <ReviewerChanges changes={changes} onReasonChange={onReasonChange} locked={locked} />
        </div>
      )}

      <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
        {steps.map(s => (
          <Row
            key={s.node_id + '_' + s.step}
            step={s}
            open={!!expanded[s.node_id]}
            onToggle={() => toggle(s.node_id)}
            pathOverride={pathOverrides[s.node_id]}
            onPathToggle={cond => onPathToggle(s.node_id, cond)}
            valueOverrides={valueOverrides}
            onValueEdit={onValueEdit}
            locked={locked}
            onViewInDlp={() => setViewNode(s.node_id)}
            nodeName={nodeName}
            heldLines={heldLines}
            onViewSource={onViewSource}
          />
        ))}
      </div>

      {viewNode && (
        <div className="modal-bg" style={{ zIndex: 60 }} onClick={() => setViewNode(null)}>
          <div onClick={e => e.stopPropagation()}
               style={{ background: '#fff', borderRadius: 10, width: '82vw', height: '86vh',
                        display: 'flex', flexDirection: 'column', overflow: 'hidden', maxWidth: 'none' }}>
            <div style={{ padding: '10px 14px', borderBottom: '1px solid var(--line)', display: 'flex',
                          alignItems: 'center', fontWeight: 700, color: 'var(--brand-deep)' }}>
              Source in DLP — {flow.dlp_id}
              <button className="btn ghost" style={{ marginLeft: 'auto' }} onClick={() => setViewNode(null)}>Close</button>
            </div>
            <PdfRegionViewer dlpId={flow.dlp_id} nodes={flow.nodes} selectedNodeId={viewNode} />
          </div>
        </div>
      )}

      <div style={{ borderTop: '1px solid var(--line)', padding: '12px 18px', display: 'flex', gap: 10, alignItems: 'center' }}>
        {pendingEdits && !locked && (
          <span style={{ fontSize: 12, color: '#b85c00', fontWeight: 600 }}>
            {reasonsComplete ? 'You have unsaved edits — Recompute to apply them.'
                             : 'Add a reason for each change above, then Recompute.'}
          </span>
        )}
        {locked && (
          <span style={{ fontSize: 12, color: '#0f7b3a', fontWeight: 600 }}>
            Processed — this claim is locked.
          </span>
        )}
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 10 }}>
          {!locked && changes.length > 0 && (
            <button
              className="btn"
              onClick={onRevert}
              disabled={busy}
              title="Discard your edits and go back to the AI-computed result"
            >
              Revert to AI version
            </button>
          )}
          {!locked && (
            <button
              className={pendingEdits && reasonsComplete ? 'btn solid-blue' : 'btn'}
              onClick={onRecompute}
              disabled={busy || !pendingEdits || !reasonsComplete}
              title={!reasonsComplete ? 'Add a reason for each change first'
                                      : 'Re-run the claim with your edited inputs and path choices'}
            >
              {busy ? 'Recomputing…' : 'Recompute'}
            </button>
          )}
          <button className="btn" onClick={onSecondaryReview} disabled={locked}>Move to Secondary Review</button>
          <button className="btn solid-blue" onClick={onSaveValidate} disabled={locked}>Save &amp; Validate All</button>
        </div>
      </div>
    </div>
  );
}

interface RowProps {
  step: WalkStep;
  open: boolean;
  onToggle: () => void;
  pathOverride?: string;
  onPathToggle: (condition: string) => void;
  valueOverrides: ValueOverrides;
  onValueEdit: (target: OverrideTarget, value: string) => void;
  locked?: boolean;
  onViewInDlp?: () => void;
  nodeName: (id?: string | null) => string;
  heldLines?: number[];
  onViewSource?: (source: string, variable: string, value?: string) => void;
}

function Row({ step, open, onToggle, pathOverride, onPathToggle, valueOverrides, onValueEdit, locked, onViewInDlp, nodeName, heldLines, onViewSource }: RowProps) {
  const n = step.node;
  const isLineLevel = n.level === 'line' && Array.isArray(heldLines) && heldLines.length > 0;
  return (
    <div className="accordion-row">
      <div className="accordion-head" onClick={onToggle}>
        {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        <span title={n.type} style={{ width: 9, height: 9, borderRadius: '50%', flexShrink: 0,
                                      background: TYPE_DOT[n.type] || '#999' }} />
        <span style={{ fontWeight: 600 }}>
          {n.type === 'start' ? 'Start' :
           n.type === 'end'   ? `End — ${n.label}` :
                                n.label}
        </span>
        {isLineLevel && (
          <span style={{ display: 'inline-flex', gap: 3, marginLeft: 6 }}
                title="This is a line-level step; it applies to each held service line">
            {heldLines!.map(ln => (
              <span key={ln} style={{ padding: '1px 6px', borderRadius: 6, fontSize: 9.5, fontWeight: 700,
                                      background: '#e0edff', color: '#1e40af' }}>Line {ln}</span>
            ))}
          </span>
        )}
        <span style={{ marginLeft: 'auto', fontSize: 12, color: 'var(--muted)', fontWeight: 600 }}>step {step.step}</span>
      </div>

      {open && (
        <div className="accordion-body">
          <table className="kv-table">
            <tbody>
              <tr><th>Input</th><td>{renderInputs(step, valueOverrides, onValueEdit, locked)}</td></tr>
              <tr><th>Validation/Action to be performed</th><td style={{ whiteSpace: 'pre-wrap' }}>{step.operation || n.label || n.validation || '—'}</td></tr>
              <tr><th>Output</th><td>{renderOutput(step, pathOverride, onPathToggle, locked, nodeName)}</td></tr>
              <tr><th>Rationale</th><td style={{ whiteSpace: 'pre-wrap' }}>{step.rationale || '—'}</td></tr>
              {step.dlp_excerpt && (
                <tr><th>DLP basis</th><td>
                  <b style={{ color: 'var(--brand-deep)' }}>{step.dlp_lines ? `Lines ${step.dlp_lines}` : 'DLP'}</b>
                  {' — '}<i>&ldquo;{step.dlp_excerpt}&rdquo;</i>
                </td></tr>
              )}
              {step.narrative && (
                <tr><th>Explanation</th><td style={{ whiteSpace: 'pre-wrap' }}>{step.narrative}</td></tr>
              )}
              <tr><th>Data used</th><td>{renderDataUsed(step)}</td></tr>
              {Array.isArray((step.result as any)?.audit?.fee_schedule_trace) &&
               (step.result as any).audit.fee_schedule_trace.length > 0 && (
                <tr>
                  <th>Fee Schedule Lookup</th>
                  <td><FeeScheduleTrace stages={(step.result as any).audit.fee_schedule_trace} /></td>
                </tr>
              )}
              {referenceOf(step.result) && (
                <tr>
                  <th>Rule reference</th>
                  <td><ReferenceCell reference={referenceOf(step.result)!} /></td>
                </tr>
              )}
              {step.source?.page && (
                <tr><th>Source in DLP</th><td>
                  <button className="btn" style={{ padding: '4px 10px', fontSize: 12 }} onClick={onViewInDlp}>View in DLP</button>
                  {step.source.section && (
                    <span style={{ marginLeft: 8, color: 'var(--muted)', fontSize: 12 }}>
                      {step.source.section} · p.{step.source.page}
                    </span>
                  )}
                </td></tr>
              )}
              <tr><th>Next Step</th><td>{nodeName(step.next_node_id)}</td></tr>
              <tr><th>User Notes</th><td><i style={{ color: 'var(--muted)' }}>HII Intervention notes</i></td></tr>
            </tbody>
          </table>

          {/* Per-held-line ITERATION cards — same component as the Recommendation tile, so both
              surfaces match. Separate from the Input/Output rows above. */}
          <PerLineCards perLine={(step as any).per_line} nodeId={step.node_id} onViewSource={onViewSource} />

          {n.type === 'decision' && step.decision && (
            <div style={{ padding: '4px 0 2px', fontSize: 12, color: 'var(--muted)' }}>
              Agent took: <b style={{ color: 'var(--brand-deep)' }}>{step.decision}</b>
              {pathOverride && pathOverride !== step.decision && !locked && (
                <span style={{ color: '#b85c00', fontWeight: 600 }}>
                  {'  →  reviewer set '}<b>{pathOverride}</b> (Recompute to apply)
                </span>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function renderInputs(step: WalkStep, valueOverrides: ValueOverrides,
                      onValueEdit: (t: OverrideTarget, v: string) => void, locked?: boolean) {
  // Show only what the step READ. Values it PRODUCED (outputs) are demarcated in the Output row.
  const rows = step.inputs_resolved.filter(i => ioRole(i.source) === 'input');
  if (rows.length === 0) {
    // A line-level step whose inputs are itemized per held line (no claim-level input) — point the
    // reviewer to the per-line breakdown instead of a bare "—".
    if (hasPerLineCards(step.node_id, (step as any).per_line))
      return <i style={{ color: 'var(--muted)' }}>Itemized per held line — see the breakdown below.</i>;
    return step.node.type === 'start' ? 'NA / Start Node' : '—';
  }
  return (
    <table className="field-table">
      <thead><tr><th>Variable</th><th>Value {!locked && <span style={{ color: 'var(--brand)', fontWeight: 700 }}>✎ editable</span>}</th><th>Source</th></tr></thead>
      <tbody>
        {rows.map((i, idx) => {
          const tgt = i.override_target;
          const overridden = tgt ? valueOverrides[tgt.kind]?.[tgt.key] : undefined;
          const shown = overridden ?? i.value;
          const editable = !!tgt && !locked;
          return (
            <tr key={idx}>
              <td><code>{i.variable}</code></td>
              <td>
                {editable ? (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 5 }}>
                    <Pencil size={11} style={{ color: 'var(--brand)', flexShrink: 0 }} />
                    <input
                      value={shown}
                      onChange={e => onValueEdit(tgt!, e.target.value)}
                      title="Reviewer-editable — change the value and Recompute"
                      style={{
                        width: '100%', minWidth: 60, boxSizing: 'border-box',
                        fontSize: 12, padding: '3px 7px',
                        border: `1px solid ${overridden !== undefined ? '#e5a33a' : 'var(--brand)'}`,
                        borderRadius: 5,
                        background: overridden !== undefined ? '#fff8e6' : '#f4f8fc',
                        color: 'var(--ink)', fontWeight: overridden !== undefined ? 700 : 400,
                      }}
                    />
                  </div>
                ) : shown}
              </td>
              <td>{i.source}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function renderOutput(step: WalkStep, pathOverride?: string,
                      onPathToggle?: (condition: string) => void, locked?: boolean,
                      nodeName: (id?: string | null) => string = (id) => id ?? '—') {
  // Values the step PRODUCED (computed results), demarcated from what it read (the Input row).
  const outRows = step.inputs_resolved.filter(i => ioRole(i.source) === 'output');
  const outputsTable = outRows.length > 0 ? (
    <table className="field-table" style={{ marginBottom: 8 }}>
      <thead><tr><th>Variable</th><th>Value</th><th>Source</th></tr></thead>
      <tbody>
        {outRows.map((o, idx) => (
          <tr key={idx}><td><code>{o.variable}</code></td><td>{o.value ?? '—'}</td><td>{o.source}</td></tr>
        ))}
      </tbody>
    </table>
  ) : null;

  if (step.node.type === 'decision' && step.node.outputs) {
    // Effective branch = reviewer's toggle (if set) else what the engine took.
    const effective = (pathOverride ?? step.decision ?? '').toLowerCase();
    return (
      <>
      {outputsTable}
      {!locked && (
        <div style={{ fontSize: 11, color: 'var(--brand)', fontWeight: 700, marginBottom: 4 }}>
          ✎ editable — click a branch below to change the path taken
        </div>
      )}
      <table className="field-table">
        <thead><tr><th>Condition</th><th>Goes to</th><th>Path taken</th></tr></thead>
        <tbody>
          {step.node.outputs.map(o => {
            const isTaken = effective === o.condition.toLowerCase();
            return (
              <tr key={o.condition}>
                <td>{o.condition}</td>
                <td>{nodeName(o.target_node)}</td>
                <td>
                  <button
                    onClick={() => { if (!locked) onPathToggle?.(o.condition); }}
                    disabled={locked}
                    title={locked ? 'Processed — locked' : 'Set this as the path taken, then Recompute'}
                    style={{
                      cursor: locked ? 'default' : 'pointer',
                      width: 22, height: 22, borderRadius: '50%', padding: 0, lineHeight: '18px',
                      fontSize: 12, fontWeight: 800,
                      border: isTaken ? '1.5px solid #0f7b3a' : '1.5px solid var(--line)',
                      background: isTaken ? '#dcfce7' : '#fff',
                      color: isTaken ? '#0f7b3a' : 'var(--muted)',
                    }}
                  >
                    {isTaken ? '✓' : ''}
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      </>
    );
  }
  if (step.action || outRows.length > 0) {
    const text = step.output || step.action?.result_summary || '';
    return <>{outputsTable}{text && <div style={{ marginTop: outRows.length > 0 ? 6 : 0 }}>{text}</div>}</>;
  }
  return step.node.type === 'end' ? `Disposition: ${step.node.label}` : '—';
}

function renderDataUsed(step: WalkStep) {
  const sources = [...new Set(step.inputs_resolved.map(i => i.source))].filter(Boolean);
  return sources.length ? sources.join(' · ') : (step.node.type === 'start' ? '—' : 'Relevant Claims data');
}

interface FeeStage { id?: string; title?: string; decision?: string; reasoning?: string; _downstream?: boolean; }

function FeeScheduleTrace({ stages }: { stages: FeeStage[] }) {
  const [open, setOpen] = useState(false);
  const tool = stages.filter(s => !s._downstream);
  return (
    <div>
      <button
        className="btn"
        style={{ padding: '3px 10px', fontSize: 11, marginBottom: open ? 8 : 0 }}
        onClick={() => setOpen(v => !v)}
      >
        {open ? '▲' : '▼'} CMS DMEPOS lookup · {tool.length} stages
      </button>
      {open && (
        <table className="field-table" style={{ marginTop: 4 }}>
          <thead><tr><th>Stage</th><th>Decision</th><th>Reasoning</th></tr></thead>
          <tbody>
            {tool.map((s, i) => (
              <tr key={i}>
                <td style={{ whiteSpace: 'nowrap', fontWeight: 600 }}>{s.title || s.id}</td>
                <td style={{ fontWeight: 600, color: 'var(--brand-deep)' }}>{s.decision}</td>
                <td style={{ color: 'var(--muted)', fontSize: 11.5 }}>{s.reasoning}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
