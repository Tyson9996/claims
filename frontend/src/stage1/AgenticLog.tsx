import { CheckCircle2, AlertTriangle, XCircle, MinusCircle, Bot } from 'lucide-react';
import type { AgenticStep, FlowDoc } from '../types';
import { DownloadDiagnosticsButton } from './diagnostics';

interface Props {
  flow: FlowDoc;
}

export default function AgenticLog({ flow }: Props) {
  const steps = flow.processing_log || [];

  if (!steps.length) {
    return (
      <div style={{
        display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
        height: '100%', gap: 12, color: 'var(--muted)', textAlign: 'center', padding: 32,
      }}>
        <Bot size={36} style={{ opacity: 0.3 }} />
        <div style={{ fontSize: 14, fontWeight: 600, color: 'var(--ink)' }}>No Processing Log Available</div>
        <div style={{ fontSize: 12, maxWidth: 280, lineHeight: 1.5 }}>
          Agentic processing logs are captured when a DLP is uploaded via the&nbsp;
          <strong>Load New DLP</strong> modal. Pre-seeded DLPs do not have a log.
        </div>
      </div>
    );
  }

  const totalMs = steps[steps.length - 1]?.elapsed_ms;
  const okCount = steps.filter(s => s.status === 'ok').length;
  const warnCount = steps.filter(s => s.status === 'warn').length;
  const errCount = steps.filter(s => s.status === 'error').length;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      {/* Header strip */}
      <div style={{
        padding: '10px 18px',
        borderBottom: '1px solid var(--line)',
        background: '#fafbff',
        display: 'flex', alignItems: 'center', gap: 12,
        flexShrink: 0,
      }}>
        <Bot size={15} color="var(--brand-deep)" />
        <span style={{ fontSize: 13, fontWeight: 700, color: 'var(--brand-deep)' }}>
          Agentic Processing — {flow.dlp_id}
        </span>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 8, alignItems: 'center' }}>
          {okCount > 0 && (
            <span style={{ fontSize: 11, fontWeight: 700, color: '#0f7b3a', background: '#e6f4ec',
                           padding: '2px 8px', borderRadius: 999 }}>
              {okCount} OK
            </span>
          )}
          {warnCount > 0 && (
            <span style={{ fontSize: 11, fontWeight: 700, color: '#b85c00', background: '#fff3e0',
                           padding: '2px 8px', borderRadius: 999 }}>
              {warnCount} warn
            </span>
          )}
          {errCount > 0 && (
            <span style={{ fontSize: 11, fontWeight: 700, color: '#b3261e', background: '#fdecea',
                           padding: '2px 8px', borderRadius: 999 }}>
              {errCount} error
            </span>
          )}
          {totalMs !== undefined && (
            <span style={{ fontSize: 11, color: 'var(--muted)' }}>{totalMs}ms total</span>
          )}
          <DownloadDiagnosticsButton flow={flow} label="Download log JSON" />
        </div>
      </div>

      {/* Steps list */}
      <div style={{ flex: 1, overflowY: 'auto', padding: '20px 24px' }}>
        {steps.map((step, idx) => (
          <StepRow key={idx} step={step} isLast={idx === steps.length - 1} index={idx} />
        ))}
      </div>
    </div>
  );
}

function StepRow({ step, isLast, index }: { step: AgenticStep; isLast: boolean; index: number }) {
  const { Icon, color, bg, border } = STATUS_CONFIG[step.status] ?? STATUS_CONFIG.ok;

  return (
    <div style={{ display: 'flex', gap: 0 }}>
      {/* Timeline column */}
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', marginRight: 16, width: 32 }}>
        <div style={{
          width: 32, height: 32, borderRadius: '50%',
          background: bg, border: `2px solid ${border}`,
          display: 'flex', alignItems: 'center', justifyContent: 'center',
          flexShrink: 0, zIndex: 1,
        }}>
          <Icon size={14} color={color} strokeWidth={2.4} />
        </div>
        {!isLast && (
          <div style={{
            width: 2, flex: 1, minHeight: 16,
            background: 'var(--line)',
            margin: '4px 0',
          }} />
        )}
      </div>

      {/* Content column */}
      <div style={{ paddingBottom: isLast ? 0 : 24, paddingTop: 4, flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 8, marginBottom: 3 }}>
          <span style={{ fontSize: 13, fontWeight: 700, color: 'var(--ink)' }}>{step.step}</span>
          <span style={{
            fontSize: 10, fontWeight: 700, letterSpacing: 0.05, textTransform: 'uppercase',
            color: color, background: bg, border: `1px solid ${border}33`,
            padding: '1px 6px', borderRadius: 999,
          }}>
            {step.status}
          </span>
        </div>

        {step.detail && (
          <div style={{ fontSize: 12, color: 'var(--muted)', lineHeight: 1.45, marginBottom: 4 }}>
            {step.detail}
          </div>
        )}

        <div style={{ display: 'flex', gap: 12, fontSize: 11, color: '#9ba3ae' }}>
          {step.ts && (
            <span>{new Date(step.ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>
          )}
          {step.elapsed_ms !== undefined && (
            <span style={{ fontFamily: 'ui-monospace, Menlo, monospace' }}>+{step.elapsed_ms}ms</span>
          )}
          <span style={{ color: '#c8cdd3', userSelect: 'none' }}>Step {index + 1}</span>
        </div>
      </div>
    </div>
  );
}

const STATUS_CONFIG: Record<string, { Icon: React.ElementType; color: string; bg: string; border: string }> = {
  ok:      { Icon: CheckCircle2,  color: '#0f7b3a', bg: '#e6f4ec', border: '#0f7b3a' },
  warn:    { Icon: AlertTriangle, color: '#b85c00', bg: '#fff3e0', border: '#f59e0b' },
  error:   { Icon: XCircle,       color: '#b3261e', bg: '#fdecea', border: '#b3261e' },
  skipped: { Icon: MinusCircle,   color: '#8b919b', bg: '#eef0f3', border: '#c2c8d0' },
};
