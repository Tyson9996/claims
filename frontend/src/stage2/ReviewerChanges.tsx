import type { ReviewerChange } from '../types';

interface Props {
  changes: ReviewerChange[];
  onReasonChange: (id: string, reason: string) => void;
  locked?: boolean;
}

/**
 * Reviewer-changes panel (REVIEWER FUNCTIONS). Lists every pending change the reviewer
 * made — an edited input value or a toggled decision path — and requires a reason for
 * each before the claim can be recomputed / approved.
 */
export default function ReviewerChanges({ changes, onReasonChange, locked }: Props) {
  if (locked || changes.length === 0) return null;
  const missing = changes.filter(c => !c.reason.trim()).length;

  return (
    <div style={{
      background: '#fff8e6', border: '1px solid #f5d98a', borderRadius: 8,
      padding: '12px 14px', display: 'flex', flexDirection: 'column', gap: 10,
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span style={{
          fontSize: 11, fontWeight: 700, textTransform: 'uppercase',
          letterSpacing: '0.06em', color: '#8a5a00',
        }}>
          Your changes — reason required
        </span>
        {missing > 0 && (
          <span style={{ marginLeft: 'auto', fontSize: 11, fontWeight: 700, color: '#b3261e' }}>
            {missing} reason{missing > 1 ? 's' : ''} needed
          </span>
        )}
      </div>

      {changes.map(c => (
        <div key={c.id} style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          <div style={{ fontSize: 12, color: 'var(--ink)' }}>
            <span style={{
              fontSize: 9.5, fontWeight: 700, textTransform: 'uppercase',
              padding: '1px 6px', borderRadius: 3, marginRight: 6,
              background: c.kind === 'path' ? '#ede9fe' : '#e0f2fe',
              color: c.kind === 'path' ? '#5b21b6' : '#075985',
            }}>
              {c.kind === 'path' ? 'Path' : 'Input'}
            </span>
            {c.label}
          </div>
          <input
            value={c.reason}
            onChange={e => onReasonChange(c.id, e.target.value)}
            placeholder="Why are you making this change? (required)"
            style={{
              width: '100%', boxSizing: 'border-box', fontSize: 12, padding: '5px 8px',
              borderRadius: 5, background: 'white',
              border: `1px solid ${c.reason.trim() ? 'var(--line)' : '#e5a33a'}`,
              color: 'var(--ink)',
            }}
          />
        </div>
      ))}
    </div>
  );
}
