import { HelpCircle, X } from 'lucide-react';
import type { PendingInput } from '../types';

interface Props {
  open: boolean;
  pending: PendingInput | null;
  claimLabel?: string;
  busy?: boolean;
  onAnswer: (choice: string) => void;
  onClose?: () => void;
}

/**
 * Human-in-the-loop dialog. The agent raises this when it reaches a branch it
 * cannot resolve on its own. The reviewer picks an option; the choice is sent
 * back and the walk resumes from where it paused.
 */
export default function InputRequestDialog({
  open, pending, claimLabel, busy, onAnswer, onClose,
}: Props) {
  if (!open || !pending) return null;

  return (
    <div className="modal-bg" onClick={onClose}>
      <div
        className="modal"
        onClick={e => e.stopPropagation()}
        style={{ maxWidth: 560, textAlign: 'left' }}
      >
        {onClose && (
          <button className="close" onClick={onClose}><X size={18} /></button>
        )}

        <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 4 }}>
          <HelpCircle size={22} color="var(--brand-deep, #003B71)" />
          <div style={{ fontSize: 12, fontWeight: 700, letterSpacing: 0.4,
                        textTransform: 'uppercase', color: 'var(--brand-deep, #003B71)' }}>
            Agent needs your input
          </div>
        </div>

        {claimLabel && (
          <div style={{ fontSize: 12, color: 'var(--muted)', marginBottom: 12 }}>
            Claim {claimLabel} · DLP {pending.dlp_id ?? ''}
          </div>
        )}

        <div style={{ fontSize: 15.5, fontWeight: 600, marginBottom: 8, lineHeight: 1.35 }}>
          {pending.question}
        </div>

        {pending.description && (
          <div style={{ fontSize: 13, color: 'var(--muted)', marginBottom: 12, lineHeight: 1.45 }}>
            {pending.description}
          </div>
        )}

        {pending.inputs_resolved && pending.inputs_resolved.length > 0 && (
          <div style={{ background: 'var(--surface-2, #f5f3f8)', borderRadius: 8,
                        padding: '10px 12px', marginBottom: 12 }}>
            <div style={{ fontSize: 11, fontWeight: 700, color: 'var(--muted)',
                          textTransform: 'uppercase', marginBottom: 6 }}>
              What the agent saw
            </div>
            {pending.inputs_resolved.map((i, k) => (
              <div key={k} style={{ fontSize: 12.5, marginBottom: 2 }}>
                <b>{i.variable}</b>: {i.value}
                <span style={{ color: 'var(--muted)' }}> &nbsp;({i.source})</span>
              </div>
            ))}
          </div>
        )}

        {pending.rationale && (
          <div style={{ fontSize: 12.5, color: 'var(--muted)', marginBottom: 14, lineHeight: 1.45 }}>
            {pending.rationale}
          </div>
        )}

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}>
          {pending.options.map(opt => {
            const isSuggested = pending.suggested === opt.condition;
            return (
              <button
                key={opt.condition}
                disabled={busy}
                onClick={() => onAnswer(opt.condition)}
                style={{
                  flex: '1 1 auto', minWidth: 140, padding: '10px 14px',
                  borderRadius: 8, cursor: busy ? 'wait' : 'pointer',
                  fontSize: 13.5, fontWeight: 600,
                  border: isSuggested ? '2px solid var(--brand-deep, #003B71)'
                                      : '1px solid var(--border, #d9d4e2)',
                  background: isSuggested ? 'var(--brand-deep, #003B71)' : '#fff',
                  color: isSuggested ? '#fff' : 'var(--text, #1c1726)',
                }}
              >
                {opt.label}
                {isSuggested && (
                  <span style={{ display: 'block', fontSize: 10.5, fontWeight: 500, opacity: 0.85 }}>
                    agent’s suggestion
                  </span>
                )}
              </button>
            );
          })}
        </div>

        <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 14 }}>
          Your choice is applied to this branch and the agent continues automatically.
        </div>
      </div>
    </div>
  );
}
