import { useState } from 'react';

// Reviewer reference table (e.g. modifier × region rates). The backend attaches it as
// `audit.reference` on a node's result; it renders the rule note + a per-claim line inline,
// plus a "View full rate table" popup. Shared by the Detailed Walkthrough and the
// Recommendation reasoning tiles so both surface the same reference.
export interface RefTable {
  kind?: string;
  title?: string;
  subtitle?: string;
  note?: string;
  applies?: string;
  columns: string[];
  highlight_column?: string | null;
  rows: Record<string, string>[];
  footnotes?: string[];
}

/** Pull a RefTable off a WalkStep's raw action result, or null if none is present. */
export function referenceOf(result: unknown): RefTable | null {
  const ref = (result as any)?.audit?.reference;
  return ref && Array.isArray(ref.rows) && ref.rows.length > 0 ? (ref as RefTable) : null;
}

export default function ReferenceCell({ reference }: { reference: RefTable }) {
  const [open, setOpen] = useState(false);
  const cols = reference.columns || [];
  const hl = reference.highlight_column || null;
  return (
    <>
      {reference.note && (
        <div style={{ marginBottom: 6, fontSize: 12.5 }}>
          <b style={{ color: 'var(--brand-deep)' }}>Note:</b>{' '}
          <i>{reference.note}</i>
        </div>
      )}
      {reference.applies && (
        <div style={{ marginBottom: 6, fontSize: 12, color: 'var(--muted)' }}>{reference.applies}</div>
      )}
      <button className="btn" style={{ padding: '3px 10px', fontSize: 11 }} onClick={() => setOpen(true)}>
        ▦ View full rate table
      </button>

      {open && (
        <div className="modal-bg" style={{ zIndex: 70 }} onClick={() => setOpen(false)}>
          <div onClick={e => e.stopPropagation()}
               style={{ background: '#fff', borderRadius: 10, width: 'min(760px, 94vw)', maxHeight: '86vh',
                        display: 'flex', flexDirection: 'column', overflow: 'hidden', maxWidth: 'none' }}>
            <div style={{ padding: '10px 14px', borderBottom: '1px solid var(--line)', display: 'flex', alignItems: 'center', gap: 10 }}>
              <div>
                <div style={{ fontWeight: 700, color: 'var(--brand-deep)' }}>{reference.title}</div>
                {reference.subtitle && <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>{reference.subtitle}</div>}
              </div>
              <button className="btn ghost" style={{ marginLeft: 'auto' }} onClick={() => setOpen(false)}>Close</button>
            </div>
            <div style={{ padding: '12px 14px', overflow: 'auto' }}>
              {reference.note && (
                <div style={{ marginBottom: 10, padding: '8px 10px', background: '#FFF7E6',
                              border: '1px solid #F0D9A8', borderRadius: 6, fontSize: 12.5 }}>
                  <b>Note:</b> {reference.note}
                </div>
              )}
              <table className="field-table">
                <thead>
                  <tr>{cols.map(c => (
                    <th key={c} style={c === hl ? { background: 'var(--brand)', color: '#fff' } : undefined}>{c}</th>
                  ))}</tr>
                </thead>
                <tbody>
                  {reference.rows.map((row, i) => (
                    <tr key={i}>
                      {cols.map(c => (
                        <td key={c} style={{
                          fontWeight: c === 'Modifier' ? 600 : 400,
                          textAlign: c === 'Modifier' ? 'left' : 'center',
                          background: c === hl ? '#EAF3F8' : undefined,
                        }}>{row[c] ?? '—'}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
              {reference.applies && (
                <div style={{ marginTop: 10, fontSize: 12.5 }}><b>For this claim:</b> {reference.applies}</div>
              )}
              {Array.isArray(reference.footnotes) && reference.footnotes.length > 0 && (
                <div style={{ marginTop: 8, fontSize: 11, color: 'var(--muted)' }}>
                  {reference.footnotes.map((f, i) => <div key={i}>{f}</div>)}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}
