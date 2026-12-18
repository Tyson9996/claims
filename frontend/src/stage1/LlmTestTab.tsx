import type { FlowDoc } from '../types';
import { DownloadDiagnosticsButton } from './diagnostics';

interface LlmCall {
  call: number;
  provider: string;
  model: string;
  mode: string;
  fallback: boolean;
  status: 'success' | 'failed';
  nodes_generated: number;
  error?: string | null;
  ts: string;
  prompt_tokens?: number;
  completion_tokens?: number;
  reasoning_tokens?: number;
  total_tokens?: number;
  finish_reason?: string;
  truncated?: boolean;
  max_tokens_budget?: number;
}

interface ProcessStep {
  step: string;
  status: 'ok' | 'warn' | 'error' | 'skipped';
  detail: string;
  elapsed_ms?: number;
  ts?: string;
}

interface Props { flow: FlowDoc }

const STATUS_DOT: Record<string, string> = {
  ok:      '#0f7b3a',
  warn:    '#b85c00',
  error:   '#b3261e',
  skipped: '#8b919b',
  success: '#0f7b3a',
  failed:  '#b3261e',
};

const STATUS_BG: Record<string, string> = {
  ok:      '#e6f4ec',
  warn:    '#fff3e0',
  error:   '#fdecea',
  skipped: '#eef0f3',
  success: '#e6f4ec',
  failed:  '#fdecea',
};

function Dot({ status }: { status: string }) {
  return (
    <span style={{
      display: 'inline-block',
      width: 8, height: 8, borderRadius: '50%',
      background: STATUS_DOT[status] || '#8b919b',
      flexShrink: 0,
    }} />
  );
}

function Badge({ label, color, bg }: { label: string; color: string; bg: string }) {
  return (
    <span style={{
      display: 'inline-block', padding: '2px 9px', borderRadius: 999,
      fontSize: 11, fontWeight: 700, letterSpacing: 0.03,
      color, background: bg,
    }}>{label}</span>
  );
}

function TokenBar({ used, budget }: { used: number; budget: number }) {
  const pct = budget > 0 ? Math.min((used / budget) * 100, 100) : 0;
  const color = pct > 90 ? '#b3261e' : pct > 70 ? '#b85c00' : '#0b5ed7';
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
      <div style={{
        flex: 1, height: 6, background: '#eef0f3', borderRadius: 3, overflow: 'hidden',
      }}>
        <div style={{ width: `${pct}%`, height: '100%', background: color, borderRadius: 3, transition: 'width 0.3s' }} />
      </div>
      <span style={{ fontSize: 11, color: '#5b6470', whiteSpace: 'nowrap' }}>
        {used.toLocaleString()} / {budget.toLocaleString()}
      </span>
    </div>
  );
}

function formatTs(iso?: string) {
  if (!iso) return '—';
  try { return new Date(iso).toLocaleTimeString(); } catch { return iso; }
}

export default function LlmTestTab({ flow }: Props) {
  const llmLog: LlmCall[]     = (flow as any).llm_call_log     || [];
  const procLog: ProcessStep[] = (flow as any).processing_log   || [];

  const noData = llmLog.length === 0 && procLog.length === 0;

  return (
    <div style={{ padding: '16px 20px', overflowY: 'auto', height: '100%' }}>

      {/* Header + download */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 12 }}>
        <span style={{ fontSize: 13, fontWeight: 700, color: '#003B71' }}>
          Token &amp; Fallback — {flow.dlp_id}
        </span>
        <div style={{ marginLeft: 'auto' }}>
          <DownloadDiagnosticsButton flow={flow} label="Download log JSON" />
        </div>
      </div>

      {/* Banner */}
      <div style={{
        background: '#fff3e0', border: '1px solid #f0c080', borderRadius: 8,
        padding: '8px 14px', fontSize: 12, color: '#7a4200', marginBottom: 20,
        display: 'flex', alignItems: 'center', gap: 8,
      }}>
        <span style={{ fontSize: 15 }}>🧪</span>
        <span><strong>Temporary diagnostics tab</strong> — visible only in dev. Shows LLM call outcomes for the most recent DLP upload.</span>
      </div>

      {noData && (
        <div style={{
          padding: '40px 20px', textAlign: 'center', color: '#8b919b', fontSize: 13,
          background: '#fafbff', borderRadius: 10, border: '1px dashed #d0d4db',
        }}>
          No LLM call data yet. Upload a DLP via <strong>Load New DLP</strong> to see diagnostics.
        </div>
      )}

      {/* ── Upload Processing Log ───────────────────────────────────────────── */}
      {procLog.length > 0 && (
        <section style={{ marginBottom: 28 }}>
          <h3 style={{ fontSize: 12, fontWeight: 700, color: '#003B71', textTransform: 'uppercase', letterSpacing: 0.06, marginBottom: 10 }}>
            Upload Processing Steps
          </h3>
          <div style={{ background: 'white', border: '1px solid #e3e6ea', borderRadius: 10, overflow: 'hidden' }}>
            {procLog.map((s, i) => (
              <div key={i} style={{
                display: 'flex', alignItems: 'flex-start', gap: 12,
                padding: '10px 14px',
                borderTop: i > 0 ? '1px solid #f0f1f5' : 'none',
              }}>
                <Dot status={s.status} />
                <div style={{ flex: 1 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <span style={{ fontWeight: 600, fontSize: 12.5 }}>{s.step}</span>
                    <Badge
                      label={s.status.toUpperCase()}
                      color={STATUS_DOT[s.status]}
                      bg={STATUS_BG[s.status]}
                    />
                    {s.elapsed_ms !== undefined && (
                      <span style={{ fontSize: 11, color: '#8b919b', marginLeft: 'auto' }}>{s.elapsed_ms} ms</span>
                    )}
                  </div>
                  <div style={{ fontSize: 12, color: '#5b6470', marginTop: 2 }}>{s.detail}</div>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {/* ── LLM Call Log ────────────────────────────────────────────────────── */}
      {llmLog.length > 0 && (
        <section>
          <h3 style={{ fontSize: 12, fontWeight: 700, color: '#003B71', textTransform: 'uppercase', letterSpacing: 0.06, marginBottom: 10 }}>
            LLM API Calls
          </h3>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {llmLog.map((c, i) => {
              const budget   = c.max_tokens_budget || 0;
              const total    = c.total_tokens || 0;
              const reason   = c.finish_reason || '';
              const truncated = c.truncated || reason === 'length';
              return (
                <div key={i} style={{
                  background: 'white', border: `1px solid ${c.status === 'success' ? '#d0e8d8' : '#f0c4c4'}`,
                  borderRadius: 10, overflow: 'hidden',
                }}>
                  {/* Header */}
                  <div style={{
                    display: 'flex', alignItems: 'center', gap: 10,
                    padding: '10px 14px',
                    background: c.status === 'success' ? '#f4fbf6' : '#fff8f8',
                    borderBottom: '1px solid #f0f1f5',
                  }}>
                    <span style={{ fontWeight: 700, fontSize: 13, color: '#1a1a2e' }}>
                      Call {c.call} — {c.provider}
                    </span>
                    <Badge
                      label={c.status === 'success' ? '✓ SUCCESS' : '✗ FAILED'}
                      color={STATUS_DOT[c.status]}
                      bg={STATUS_BG[c.status]}
                    />
                    {c.fallback && (
                      <Badge label="FALLBACK" color="#b85c00" bg="#fff3e0" />
                    )}
                    {truncated && (
                      <Badge label="⚠ TRUNCATED" color="#b3261e" bg="#fdecea" />
                    )}
                    <span style={{ marginLeft: 'auto', fontSize: 11, color: '#8b919b' }}>{formatTs(c.ts)}</span>
                  </div>

                  {/* Body */}
                  <div style={{ padding: '12px 14px', display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '10px 24px' }}>
                    {/* Left col */}
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                      <Row label="Model"    value={c.model} mono />
                      <Row label="Mode"     value={c.mode} />
                      <Row label="Nodes generated" value={c.nodes_generated > 0 ? String(c.nodes_generated) : '—'} />
                      <Row label="Finish reason"   value={reason || '—'} highlight={truncated ? 'warn' : undefined} />
                    </div>

                    {/* Right col — token breakdown */}
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 7 }}>
                      <div style={{ fontSize: 11, fontWeight: 600, color: '#5b6470', textTransform: 'uppercase', letterSpacing: 0.05 }}>
                        Token Usage
                      </div>
                      {budget > 0 && (
                        <div>
                          <div style={{ fontSize: 11, color: '#7e8893', marginBottom: 3 }}>Total vs budget</div>
                          <TokenBar used={total} budget={budget} />
                        </div>
                      )}
                      <Row label="Prompt tokens"     value={c.prompt_tokens?.toLocaleString() ?? '—'} />
                      <Row label="Completion tokens" value={c.completion_tokens?.toLocaleString() ?? '—'} />
                      {(c.reasoning_tokens ?? 0) > 0 && (
                        <Row label="Reasoning tokens" value={c.reasoning_tokens!.toLocaleString()} highlight="info" />
                      )}
                      <Row label="Total tokens" value={total > 0 ? total.toLocaleString() : '—'} bold />
                      <Row label="Budget"       value={budget > 0 ? budget.toLocaleString() : '—'} />
                    </div>
                  </div>

                  {/* Error message */}
                  {c.error && (
                    <div style={{
                      margin: '0 14px 12px', padding: '8px 12px',
                      background: '#fdecea', borderRadius: 6, fontSize: 12,
                      color: '#7a1a1a', fontFamily: 'ui-monospace, Menlo, monospace',
                      wordBreak: 'break-all',
                    }}>
                      {c.error}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {/* ── Fallback summary ────────────────────────────────────────────────── */}
      {llmLog.length > 0 && (() => {
        const anySuccess   = llmLog.some(c => c.status === 'success');
        const fallbackUsed = llmLog.some(c => c.fallback && c.status === 'success');
        const allFailed    = llmLog.every(c => c.status === 'failed');
        const truncated    = llmLog.some(c => c.truncated);

        return (
          <div style={{
            marginTop: 20, padding: '12px 16px',
            background: allFailed ? '#fdecea' : fallbackUsed ? '#fff3e0' : '#e6f4ec',
            border: `1px solid ${allFailed ? '#f0c4c4' : fallbackUsed ? '#f0c080' : '#b0ddbf'}`,
            borderRadius: 8, fontSize: 12.5,
            color: allFailed ? '#7a1a1a' : fallbackUsed ? '#7a4200' : '#0f5c2e',
          }}>
            {allFailed && (
              <><strong>⚠ Both providers failed.</strong> Template cloning was used — the flow shown is a copy of the PRP10 template, not parsed from the uploaded PDF.</>
            )}
            {!allFailed && fallbackUsed && (
              <><strong>⚠ Azure OpenAI failed — Anthropic fallback succeeded.</strong> Flow nodes were generated by the Anthropic fallback.</>
            )}
            {!allFailed && !fallbackUsed && !truncated && (
              <><strong>✓ Azure OpenAI succeeded.</strong> Flow nodes were generated from the uploaded document.</>
            )}
            {!allFailed && !fallbackUsed && truncated && (
              <><strong>⚠ Azure OpenAI responded but output was truncated.</strong> Increase <code>max_completion_tokens</code> or simplify the document.</>
            )}
          </div>
        );
      })()}
    </div>
  );
}

function Row({ label, value, mono, bold, highlight }: {
  label: string; value: string; mono?: boolean; bold?: boolean; highlight?: 'warn' | 'info';
}) {
  return (
    <div style={{ display: 'flex', alignItems: 'baseline', gap: 6 }}>
      <span style={{ fontSize: 11, color: '#8b919b', whiteSpace: 'nowrap', minWidth: 110 }}>{label}</span>
      <span style={{
        fontSize: 12, fontWeight: bold ? 700 : 500,
        fontFamily: mono ? 'ui-monospace, Menlo, monospace' : undefined,
        color: highlight === 'warn' ? '#b85c00' : highlight === 'info' ? '#0b5ed7' : '#1a1a2e',
        background: highlight === 'warn' ? '#fff3e0' : highlight === 'info' ? '#e7f0fb' : undefined,
        padding: highlight ? '1px 6px' : undefined, borderRadius: highlight ? 4 : undefined,
      }}>{value}</span>
    </div>
  );
}
