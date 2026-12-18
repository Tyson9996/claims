import { useState, type ReactNode } from 'react';
import { ChevronDown, ChevronRight, ExternalLink } from 'lucide-react';
import type { RunResponse, TraceEvent, ClaimReview, ReviewerChange, FlowDoc, ResolvedInput } from '../types';
import { buildWalkSteps, splitIO, type WalkStep } from './walkthrough_helpers';
import { PerLineCards, hasPerLineCards } from './PerLineCards';
import { classifySource } from './sourceLinks';
import ReviewerChanges from './ReviewerChanges';
import ReferenceCell, { referenceOf } from './ReferenceCell';

interface Props {
  run: RunResponse | null;
  flow?: FlowDoc | null;
  onViewSource?: (source: string, variable: string, value?: string) => void;
  editCount?: { vals: number; paths: number; total: number };
  changes?: ReviewerChange[];
  onReasonChange?: (id: string, reason: string) => void;
  reasonsComplete?: boolean;
  pendingEdits?: boolean;
  locked?: boolean;
  review?: ClaimReview | null;
  busy?: boolean;
  onRecompute?: () => void;
  onRevert?: () => void;
  onApprove?: () => void;
}

// ---- Verdict banner ----------------------------------------------------------

type Verdict = {
  label: string;
  icon: string;
  bg: string;
  border: string;
  color: string;
};

const VERDICT_MAP: Record<string, Verdict> = {
  priced:     { label: 'PRICE & RELEASE', icon: '✓', bg: '#dcfce7', border: '#86efac', color: '#0f7b3a' },
  linked:     { label: 'APPROVE',  icon: '✓', bg: '#dcfce7', border: '#86efac', color: '#0f7b3a' },
  denied:     { label: 'REJECT',   icon: '✗', bg: '#fee2e2', border: '#fca5a5', color: '#b3261e' },
  routed:     { label: 'ROUTE',    icon: '→', bg: '#ede9fe', border: '#c4b5fd', color: '#5b21b6' },
  overridden: { label: 'OVERRIDE', icon: '!', bg: '#ffedd5', border: '#fdba74', color: '#b85c00' },
  escalated:  { label: 'ESCALATE', icon: '↑', bg: '#ede9fe', border: '#c4b5fd', color: '#5b21b6' },
  unknown:    { label: 'REVIEW',   icon: '·', bg: '#f3f4f6', border: '#d1d5db', color: '#5b6470' },
};

function fmtUSD(n: number): string {
  return '$' + (n ?? 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

// ---- Helpers -----------------------------------------------------------------

function decisionStyle(decision: string): { bg: string; color: string } {
  const lo = decision.toLowerCase();
  if (lo === 'yes' || lo === 'verified' || lo === 'linked')
    return { bg: '#dcfce7', color: '#0f7b3a' };
  if (lo === 'no' || lo === 'denied' || lo === 'missing')
    return { bg: '#fee2e2', color: '#b3261e' };
  return { bg: '#ede9fe', color: '#5b21b6' };
}

function humanizeNodeId(id: string): string {
  return id
    .replace(/^(decision_|action_|end_|start_?)/, '')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, c => c.toUpperCase())
    .trim() || id;
}

// ---- Reasoning cards ---------------------------------------------------------

function ReasoningCardsBasic({ traces }: { traces: TraceEvent[] }) {
  const steps = traces.filter(
    t => t.type === 'node_decide' || t.type === 'node_action',
  );

  if (steps.length === 0) {
    return (
      <p style={{ fontSize: 12, color: 'var(--muted)', margin: 0 }}>
        No decision steps recorded.
      </p>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {steps.map((t, i) => {
        if (t.type === 'node_decide') {
          const label = (t as any).node_label
            ? (t as any).node_label
            : humanizeNodeId(t.node_id);
          const ds = decisionStyle(t.decision);
          return (
            <div key={i} style={{
              background: 'white',
              border: '1px solid var(--line)',
              borderRadius: 8,
              padding: '10px 14px',
              display: 'flex',
              flexDirection: 'column',
              gap: 5,
            }}>
              {/* Header row */}
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{
                  fontSize: 11, fontWeight: 700,
                  color: 'var(--muted)', textTransform: 'uppercase',
                  letterSpacing: 0.07, flexShrink: 0,
                }}>
                  Decision
                </span>
                <span style={{ flex: 1, fontSize: 12.5, fontWeight: 600, color: 'var(--ink)' }}>
                  {label}
                </span>
                <span style={{
                  padding: '2px 10px', borderRadius: 999,
                  fontSize: 11, fontWeight: 700,
                  background: ds.bg, color: ds.color,
                  flexShrink: 0,
                }}>
                  {t.decision}
                </span>
              </div>
              {/* Rationale */}
              {t.rationale && (
                <p style={{
                  margin: 0,
                  fontSize: 12, lineHeight: 1.6,
                  color: 'var(--inkSoft)',
                  paddingLeft: 2,
                }}>
                  {t.rationale}
                </p>
              )}
            </div>
          );
        }

        if (t.type === 'node_action') {
          const label = humanizeNodeId(t.node_id);
          return (
            <div key={i} style={{
              background: 'white',
              border: '1px solid var(--line)',
              borderRadius: 8,
              padding: '10px 14px',
              display: 'flex',
              flexDirection: 'column',
              gap: 5,
            }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span style={{
                  fontSize: 11, fontWeight: 700,
                  color: 'var(--muted)', textTransform: 'uppercase',
                  letterSpacing: 0.07,
                }}>
                  Action
                </span>
                <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ink)' }}>
                  {label}
                </span>
              </div>
              {t.result_summary && (
                <p style={{
                  margin: 0,
                  fontSize: 12, lineHeight: 1.6,
                  color: 'var(--inkSoft)',
                  paddingLeft: 2,
                }}>
                  {t.result_summary}
                </p>
              )}
            </div>
          );
        }

        return null;
      })}
    </div>
  );
}

// ---- Expandable, read-only reasoning tiles -----------------------------------

function InputsList({ inputs, onViewSource }: { inputs: ResolvedInput[]; onViewSource?: (source: string, variable: string, value?: string) => void }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
      {inputs.map((i, idx) => {
        // A blank/absent value (e.g. network_tier on a non-Choice-Products claim) has no verifiable
        // source — show "N/A" and drop the source link/label so we don't imply it came from a system.
        const s = i.value == null ? '' : String(i.value).trim();
        const isBlank = s === '' || s.toLowerCase() === 'undefined' || s.toLowerCase() === 'null';
        return (
          <div key={idx} style={{ fontSize: 12, lineHeight: 1.5 }}>
            <code style={{ color: 'var(--brand)', fontWeight: 700 }}>{i.variable}</code>
            {' = '}
            <b style={{ color: isBlank ? 'var(--muted)' : 'var(--ink)' }}>{isBlank ? 'N/A' : String(i.value)}</b>
            {!isBlank && i.source && (onViewSource && classifySource(i.source, i.variable) ? (
              <button
                onClick={() => onViewSource(i.source, i.variable, String(i.value))}
                title={`Verify in source system — open ${i.source}`}
                style={{ all: 'unset', cursor: 'pointer', marginLeft: 7, color: 'var(--brand)',
                         textDecoration: 'underline', textUnderlineOffset: 2,
                         display: 'inline-flex', alignItems: 'center', gap: 3, fontWeight: 600 }}
              >
                {i.source}<ExternalLink size={10} />
              </button>
            ) : (
              <span style={{ color: 'var(--muted)', marginLeft: 7 }}>{'· '}{i.source}</span>
            ))}
          </div>
        );
      })}
    </div>
  );
}

function KVRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <tr>
      <th style={{ verticalAlign: 'top', textAlign: 'left', width: 92, padding: '7px 12px 7px 0',
                   fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.06,
                   color: 'var(--muted)', whiteSpace: 'nowrap' }}>{label}</th>
      <td style={{ padding: '7px 0', fontSize: 12.5, color: 'var(--ink)', lineHeight: 1.55,
                   whiteSpace: 'pre-wrap' }}>{children}</td>
    </tr>
  );
}

function ReasoningTile({ step, onViewSource, heldLines }: { step: WalkStep; onViewSource?: (source: string, variable: string, value?: string) => void; heldLines?: number[] }) {
  const [open, setOpen] = useState(false);
  const [showLogic, setShowLogic] = useState(false);
  const isDecision = step.node.type === 'decision';
  const isLineLevel = step.node.level === 'line' && Array.isArray(heldLines) && heldLines.length > 0;
  // Demarcate what the step READ (inputs) from what it PRODUCED (outputs). A decision's produced
  // value is its verdict (shown as the Decision row); an action's produced value is its result —
  // the computed rows (e.g. the priced amounts) plus its output text.
  const { inputs: inputRows, outputs: outputRows } = splitIO(step.inputs_resolved);
  const outputText = !isDecision ? (step.output || step.action?.result_summary || '') : '';
  const reasoning = step.rationale || step.narrative || '';
  const brief = reasoning || outputText;   // collapsed one-liner
  const ds = isDecision && step.decision ? decisionStyle(step.decision) : null;

  return (
    <div style={{ background: 'white', border: '1px solid var(--line)', borderRadius: 8, overflow: 'hidden' }}>
      {/* Header — click to expand */}
      <div onClick={() => setOpen(o => !o)}
           style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 14px', cursor: 'pointer' }}>
        <span style={{ padding: '2px 8px', borderRadius: 6, fontSize: 10.5, fontWeight: 700,
                       textTransform: 'uppercase', letterSpacing: 0.05,
                       background: isDecision ? '#fef3c7' : '#e0edff',
                       color: isDecision ? '#92400e' : '#1e40af', flexShrink: 0 }}>
          {isDecision ? 'Decision' : 'Action'}
        </span>
        <span style={{ flex: 1, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap',
                       fontSize: 12.5, fontWeight: 600, color: 'var(--ink)' }}>
          {step.node.label}
          {isLineLevel && (
            <span style={{ display: 'inline-flex', gap: 3 }} title="Line-level step — applies to each held service line">
              {heldLines!.map(ln => (
                <span key={ln} style={{ padding: '1px 6px', borderRadius: 6, fontSize: 9.5, fontWeight: 700,
                                        background: '#e0edff', color: '#1e40af' }}>Line {ln}</span>
              ))}
            </span>
          )}
        </span>
        {ds && (
          <span style={{ padding: '2px 10px', borderRadius: 999, fontSize: 11, fontWeight: 700,
                         background: ds.bg, color: ds.color, flexShrink: 0 }}>{step.decision}</span>
        )}
        {open ? <ChevronDown size={15} color="var(--muted)" /> : <ChevronRight size={15} color="var(--muted)" />}
      </div>

      {/* Collapsed brief summary */}
      {!open && brief && (
        <p style={{ margin: 0, padding: '0 14px 10px', fontSize: 12, lineHeight: 1.6, color: 'var(--inkSoft)' }}>
          {brief}
        </p>
      )}

      {/* Expanded detail (read-only) */}
      {open && (
        <div style={{ borderTop: '1px solid var(--line)', background: '#f7f8fb', padding: '10px 14px' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse' }}>
            <tbody>
              {isDecision && step.decision && (
                <KVRow label="Decision"><b style={{ color: ds?.color }}>{step.decision}</b></KVRow>
              )}
              {inputRows.length > 0 ? (
                <KVRow label="Parameters"><InputsList inputs={inputRows} onViewSource={onViewSource} /></KVRow>
              ) : hasPerLineCards(step.node_id, step.per_line) ? (
                <KVRow label="Parameters">
                  <span style={{ color: 'var(--muted)', fontStyle: 'italic' }}>Itemized per held line — see the breakdown below.</span>
                </KVRow>
              ) : null}
              {(outputRows.length > 0 || outputText) && (
                <KVRow label={isDecision ? 'Decision' : 'Results'}>
                  {outputRows.length > 0 && <InputsList inputs={outputRows} onViewSource={onViewSource} />}
                  {outputText && (
                    <div style={{ marginTop: outputRows.length > 0 ? 6 : 0, color: 'var(--inkSoft)' }}>{outputText}</div>
                  )}
                </KVRow>
              )}
              {reasoning && <KVRow label="Reasoning">{reasoning}</KVRow>}
              {step.dlp_excerpt && (
                <KVRow label="Rule">
                  <i style={{ color: 'var(--brand-deep)' }}>&ldquo;{step.dlp_excerpt}&rdquo;</i>
                  {step.dlp_lines && <span style={{ color: 'var(--muted)', fontSize: 11 }}>{`  (lines ${step.dlp_lines})`}</span>}
                </KVRow>
              )}
              {referenceOf(step.result) && (
                <KVRow label="Rule reference"><ReferenceCell reference={referenceOf(step.result)!} /></KVRow>
              )}
            </tbody>
          </table>

          {/* Per-held-line ITERATION cards — separate from the node's Inputs/Output above. Rendered
              per line-level step with a step-appropriate view (coverage walk / pricing / modifiers). */}
          <PerLineCards perLine={(step as any).per_line} nodeId={step.node_id} onViewSource={onViewSource} />

          {/* Validation logic — collapsed by default */}
          {isDecision && step.node.validation && (
            <div style={{ marginTop: 8 }}>
              <button onClick={() => setShowLogic(s => !s)}
                      style={{ all: 'unset', cursor: 'pointer', display: 'inline-flex', alignItems: 'center',
                               gap: 4, fontSize: 11.5, fontWeight: 600, color: 'var(--brand)' }}>
                {showLogic ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                {showLogic ? 'Hide validation logic' : 'Show validation logic'}
              </button>
              {showLogic && (
                <div style={{ marginTop: 6, background: '#0f172a', borderRadius: 8, padding: '10px 14px' }}>
                  <div style={{ fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.06,
                                color: '#94a3b8', marginBottom: 4 }}>
                    Condition (validation rule)
                  </div>
                  <code style={{ fontSize: 12, color: '#e2e8f0', whiteSpace: 'pre-wrap',
                                 fontFamily: 'ui-monospace, Menlo, monospace' }}>
                    {step.node.validation}
                  </code>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ReasoningCards({ traces, flow, onViewSource }: { traces: TraceEvent[]; flow?: FlowDoc | null; onViewSource?: (source: string, variable: string, value?: string) => void }) {
  // Prefer rich, expandable tiles (needs the flow for inputs/validation/rule); fall back to the
  // trace-only cards when the flow isn't available.
  if (!flow) return <ReasoningCardsBasic traces={traces} />;
  const steps = buildWalkSteps(traces, flow)
    .filter(s => s.node.type === 'decision' || s.node.type === 'action');
  if (steps.length === 0) {
    return <p style={{ fontSize: 12, color: 'var(--muted)', margin: 0 }}>No decision steps recorded.</p>;
  }
  // Held-line numbers (from the pricing step's per-line result) — used to badge every line-level
  // tile so the Recommendation tab shows the same per-line context as the detailed walkthrough.
  const heldLines: number[] = (() => {
    for (const s of steps) {
      const hl = (s.result as any)?.held_lines;
      if (Array.isArray(hl) && hl.length) return hl as number[];
      const pl = (s.result as any)?.audit?.per_line;
      if (Array.isArray(pl) && pl.length) return pl.map((x: any) => x.line).filter((x: any) => x != null);
    }
    return [];
  })();
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      {steps.map((s, i) => <ReasoningTile key={s.node_id + '_' + i} step={s} onViewSource={onViewSource} heldLines={heldLines} />)}
    </div>
  );
}

// ---- Reviewer decision (edit summary + actions) ------------------------------

function ReviewerDecision({
  editCount, changes = [], onReasonChange, reasonsComplete = true,
  pendingEdits, locked, review, busy, onRecompute, onRevert, onApprove,
}: Omit<Props, 'run'>) {
  if (locked) {
    return (
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <span style={{
          padding: '4px 12px', borderRadius: 999, fontSize: 12, fontWeight: 700,
          background: '#dcfce7', color: '#0f7b3a',
        }}>
          ✓ Processed
        </span>
        <span style={{ fontSize: 12.5, color: 'var(--muted)' }}>
          Approved by <b style={{ color: 'var(--ink)' }}>{review?.reviewer || 'Reviewer'}</b>
          {review?.processed_at ? ` · ${new Date(review.processed_at).toLocaleString()}` : ''}
        </span>
      </div>
    );
  }

  const approveDisabled = busy || pendingEdits || !reasonsComplete;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div style={{ fontSize: 12.5, color: 'var(--inkSoft)', lineHeight: 1.55 }}>
        {editCount && editCount.total > 0
          ? <>You changed <b>{editCount.vals}</b> input value(s) and <b>{editCount.paths}</b> path decision(s) in the Detailed Walkthrough.</>
          : <>No reviewer edits — approve the AI recommendation as-is, or edit an input value / toggle the path taken in the Detailed Walkthrough, then Recompute.</>}
      </div>

      {/* Per-change reasons (required) */}
      {changes.length > 0 && onReasonChange && (
        <ReviewerChanges changes={changes} onReasonChange={onReasonChange} locked={locked} />
      )}

      {pendingEdits && (
        <div style={{ fontSize: 12, color: '#b85c00', fontWeight: 600 }}>
          {reasonsComplete
            ? 'You have unsaved edits — Recompute to apply them before approving.'
            : 'Add a reason for each change above before recomputing.'}
        </div>
      )}

      {/* Secondary actions (only shown when relevant) */}
      {(changes.length > 0 || pendingEdits) && (
        <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
          {changes.length > 0 && (
            <button className="btn" onClick={onRevert} disabled={busy}
                    title="Discard your edits and go back to the AI-computed result">
              Revert to AI version
            </button>
          )}
          {pendingEdits && (
            <button className="btn solid-blue" onClick={onRecompute} disabled={busy || !reasonsComplete}>
              {busy ? 'Recomputing…' : 'Recompute with corrections'}
            </button>
          )}
        </div>
      )}

      {/* Primary CTA — clear and prominent, but restrained */}
      <button
        onClick={onApprove}
        disabled={approveDisabled}
        title={pendingEdits ? 'Recompute your edits before approving'
                            : !reasonsComplete ? 'Add a reason for each change first'
                            : 'Approve and submit this claim for processing'}
        style={{
          width: '100%', border: 'none', borderRadius: 10,
          padding: '12px 20px', background: '#0f7b3a', color: '#fff',
          fontSize: 14, fontWeight: 700, letterSpacing: '0.01em',
          display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8,
          cursor: approveDisabled ? 'not-allowed' : 'pointer',
          opacity: approveDisabled ? 0.4 : 1,
          boxShadow: approveDisabled ? 'none' : '0 1px 2px rgba(15,123,58,0.25)',
          transition: 'opacity .15s, box-shadow .15s',
        }}
      >
        <span style={{ fontSize: 15, lineHeight: 1 }}>✓</span>
        {busy ? 'Working…' : 'Approve & Process Claim'}
      </button>
    </div>
  );
}

// ---- Main component ----------------------------------------------------------

export default function RecommendationTab({
  run, flow, onViewSource, editCount, changes = [], onReasonChange, reasonsComplete = true,
  pendingEdits, locked, review, busy, onRecompute, onRevert, onApprove,
}: Props) {
  if (!run) {
    return (
      <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
        <div style={{ textAlign: 'center', color: 'var(--muted)', padding: 32 }}>
          <div style={{ fontSize: 36, marginBottom: 10 }}>⚡</div>
          <div style={{ fontWeight: 600, fontSize: 14 }}>No run yet</div>
          <div style={{ fontSize: 12.5, marginTop: 6, lineHeight: 1.5 }}>
            Click <b>Process Claim</b> to walk this claim through the DLP<br />and generate a recommendation.
          </div>
        </div>
      </div>
    );
  }

  const verdict = VERDICT_MAP[run.final_disposition] ?? VERDICT_MAP.unknown;

  return (
    <div style={{ flex: 1, overflowY: 'auto', padding: '20px 24px', display: 'flex', flexDirection: 'column', gap: 16 }}>

      <div style={{ width: '100%', maxWidth: 780, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>

        {/* ── Recommendation — one calm, sectioned card ── */}
        <div style={{
          background: '#fff',
          border: '1px solid var(--line)',
          borderRadius: 14,
          overflow: 'hidden',
          boxShadow: '0 1px 3px rgba(16,24,40,0.05)',
        }}>

          {/* Header */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 13, padding: '16px 20px' }}>
            <span style={{
              width: 36, height: 36, borderRadius: '50%',
              background: verdict.bg, color: verdict.color,
              display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
              fontSize: 17, fontWeight: 800, flexShrink: 0,
            }}>
              {verdict.icon}
            </span>
            <div style={{ minWidth: 0 }}>
              <div style={{
                fontSize: 9.5, fontWeight: 700, textTransform: 'uppercase',
                letterSpacing: '0.1em', color: 'var(--muted)',
              }}>
                AI Recommendation
              </div>
              <div style={{
                fontSize: 19, fontWeight: 800, color: verdict.color,
                letterSpacing: '-0.2px', lineHeight: 1.2,
              }}>
                {verdict.label}
              </div>
            </div>
            {run.end_node_label && (
              <div style={{
                marginLeft: 'auto', fontSize: 11.5, color: 'var(--muted)',
                textAlign: 'right', paddingLeft: 12,
              }}>
                {run.end_node_label}
              </div>
            )}
          </div>

          {/* Result */}
          {run.pricing && (
            <div style={{ padding: '18px 20px', borderTop: '1px solid var(--line)' }}>
              <div style={{
                fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
                letterSpacing: '0.07em', color: 'var(--muted)', marginBottom: 4,
              }}>
                {run.pricing.preliminary ? 'Allowed (preliminary)' : 'Allowed amount'}
              </div>
              <div style={{
                fontSize: 40, fontWeight: 800, color: 'var(--brand-deep)',
                lineHeight: 1, letterSpacing: '-1px',
              }}>
                {fmtUSD(run.pricing.allowed)}
              </div>
              <div style={{
                display: 'flex', flexWrap: 'wrap', gap: 32,
                marginTop: 14, paddingTop: 14, borderTop: '1px solid var(--line)',
              }}>
                {([
                  ['Member cost share', run.pricing.coinsurance, '#b85c00'],
                  ...(((run.pricing.primary_payment ?? 0) > 0)
                    ? [['Primary paid', run.pricing.primary_payment as number, '#5a4fcf'] as [string, number, string]] : []),
                  ['Net Payable by Plan', run.pricing.paid, '#0f7b3a'],
                ] as [string, number, string][]).map(([k, v, c]) => (
                  <div key={k} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                    <span style={{ fontSize: 11, fontWeight: 600, color: 'var(--muted)' }}>{k}</span>
                    <span style={{ fontSize: 19, fontWeight: 700, color: c }}>{fmtUSD(v)}</span>
                  </div>
                ))}
              </div>
              {run.pricing.preliminary && (
                <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 10 }}>
                  Preliminary — the claim reached a review/pending end state; resolve it before release.
                </div>
              )}
            </div>
          )}

          {/* Why this outcome */}
          {(run.walk_narrative || run.summary) && (
            <div style={{ padding: '16px 20px', borderTop: '1px solid var(--line)' }}>
              <div style={{
                fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
                letterSpacing: '0.07em', color: 'var(--muted)', marginBottom: 6,
              }}>
                Why this outcome
              </div>
              <div style={{
                fontSize: 13, color: 'var(--ink)', lineHeight: 1.65,
                whiteSpace: 'pre-wrap', maxWidth: 640,
              }}>
                {run.walk_narrative || run.summary}
              </div>
            </div>
          )}

          {/* Reviewer decision */}
          <div style={{ padding: '16px 20px', borderTop: '1px solid var(--line)' }}>
            <div style={{
              fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
              letterSpacing: '0.07em', color: 'var(--muted)', marginBottom: 12,
            }}>
              Reviewer decision
            </div>
            <ReviewerDecision
              editCount={editCount} changes={changes} onReasonChange={onReasonChange}
              reasonsComplete={reasonsComplete} pendingEdits={pendingEdits} locked={locked}
              review={review} busy={busy} onRecompute={onRecompute}
              onRevert={onRevert} onApprove={onApprove}
            />
          </div>
        </div>

        {/* ── Reasoning ── */}
        <div>
          <div style={{
            fontSize: 10.5, fontWeight: 700, textTransform: 'uppercase',
            letterSpacing: '0.07em', color: 'var(--muted)', marginBottom: 7,
          }}>
            Reasoning
          </div>
          <ReasoningCards traces={run.traces} flow={flow} onViewSource={onViewSource} />
        </div>

      </div>

    </div>
  );
}
