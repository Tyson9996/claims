import { X, ArrowRight, FileText } from 'lucide-react';
import type { AuditEntry, FlowVersion } from '../types';

interface Props {
  open: boolean;
  onClose: () => void;
  versionA: FlowVersion;        // older
  versionB: FlowVersion;        // newer
  auditTrail: AuditEntry[];
  dlpName: string;
}

const ACTION_COLOR: Record<string, { bg: string; fg: string }> = {
  'Created':       { bg: '#e7f0fb', fg: '#0b5ed7' },
  'Edited':        { bg: '#fff3e0', fg: '#b85c00' },
  'Saved version': { bg: '#E6F0F6', fg: '#003B71' },
  'Saved to KB':   { bg: '#e6f4ec', fg: '#0f7b3a' },
  'Approved':      { bg: '#e6f4ec', fg: '#0f7b3a' },
  'Rejected':      { bg: '#fdecea', fg: '#b3261e' },
};

export default function VersionCompareModal({ open, onClose, versionA, versionB, auditTrail, dlpName }: Props) {
  if (!open) return null;

  // Order so older = LEFT, newer = RIGHT
  const [older, newer] = (versionA.effective_date <= versionB.effective_date)
    ? [versionA, versionB]
    : [versionB, versionA];

  // Changes between them = audit entries with ts in (older.effective_date, newer.effective_date]
  const olderTs = `${older.effective_date}T00:00:00Z`;
  const newerTs = `${newer.effective_date}T23:59:59Z`;
  const changes = auditTrail
    .filter(e => e.ts >= olderTs && e.ts <= newerTs)
    .filter(e => e.action === 'Edited' || e.action === 'Saved version')
    .sort((a, b) => (a.ts < b.ts ? -1 : 1));

  const editsByNode = new Map<string, AuditEntry[]>();
  for (const e of changes) {
    if (e.action === 'Edited' && e.node_id) {
      if (!editsByNode.has(e.node_id)) editsByNode.set(e.node_id, []);
      editsByNode.get(e.node_id)!.push(e);
    }
  }

  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={e => e.stopPropagation()}
           style={{ maxWidth: 820, width: '92vw', maxHeight: '88vh', padding: 0, textAlign: 'left',
                    display: 'flex', flexDirection: 'column' }}>
        <button className="close" onClick={onClose}><X size={18} /></button>

        <div style={{ padding: '20px 24px 14px', borderBottom: '1px solid var(--line)' }}>
          <div style={{ fontSize: 11.5, letterSpacing: 0.05, textTransform: 'uppercase', color: 'var(--muted)', fontWeight: 700 }}>
            Comparing versions
          </div>
          <h2 style={{ margin: '4px 0 0', fontSize: 17, fontWeight: 700, color: 'var(--brand-deep)',
                       display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <FileText size={16} />
            {dlpName}
            <span style={{ flex: 1 }} />
            <span className="tag purple">v{older.version}</span>
            <ArrowRight size={14} color="var(--brand)" />
            <span className="tag purple">v{newer.version}</span>
          </h2>
        </div>

        {/* Side-by-side metadata */}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 0, borderBottom: '1px solid var(--line)' }}>
          <VersionCol v={older} side="left"  />
          <VersionCol v={newer} side="right" />
        </div>

        {/* Changes summary */}
        <div style={{ padding: '14px 24px 6px' }}>
          <div className="section-label" style={{ marginTop: 0 }}>What changed</div>
          {changes.length === 0 ? (
            <div style={{ background: 'var(--brand-soft)', borderRadius: 6, padding: '10px 14px', color: 'var(--muted)', fontSize: 13 }}>
              No edit-level changes recorded between these two versions.
            </div>
          ) : (
            <>
              <div style={{ display: 'flex', gap: 12, fontSize: 12.5, color: 'var(--muted)', marginBottom: 8 }}>
                <span><strong style={{ color: 'var(--ink)' }}>{editsByNode.size}</strong> node(s) edited</span>
                <span><strong style={{ color: 'var(--ink)' }}>{changes.filter(c => c.action === 'Edited').length}</strong> field change(s)</span>
                <span><strong style={{ color: 'var(--ink)' }}>{changes.filter(c => c.action === 'Saved version').length}</strong> version save(s)</span>
              </div>
            </>
          )}
        </div>

        {/* Changes table */}
        {changes.length > 0 && (
          <div style={{ flex: 1, minHeight: 0, overflowY: 'auto', padding: '0 24px 8px' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
              <thead style={{ position: 'sticky', top: 0, background: 'white', zIndex: 1 }}>
                <tr>
                  <th style={th}>When</th>
                  <th style={th}>Who</th>
                  <th style={th}>Action</th>
                  <th style={th}>Node</th>
                  <th style={th}>Field</th>
                  <th style={{ ...th, width: '28%' }}>Before</th>
                  <th style={{ ...th, width: '28%' }}>After</th>
                </tr>
              </thead>
              <tbody>
                {changes.map((e, i) => {
                  const c = ACTION_COLOR[e.action] || { bg: '#eef0f3', fg: '#5b6470' };
                  return (
                    <tr key={i} style={{ borderTop: '1px solid var(--line)' }}>
                      <td style={td}>{formatTs(e.ts)}</td>
                      <td style={td}>{e.user}</td>
                      <td style={td}>
                        <span style={{ background: c.bg, color: c.fg, padding: '2px 8px', borderRadius: 999, fontSize: 11, fontWeight: 700 }}>
                          {e.action}
                        </span>
                      </td>
                      <td style={td}>{e.node_id ? <code>{e.node_id}</code> : '—'}</td>
                      <td style={td}>{e.field ? <code>{e.field}</code> : '—'}</td>
                      <td style={{ ...td, background: '#fdecea50' }}><DiffCell value={e.before} /></td>
                      <td style={{ ...td, background: '#e6f4ec50' }}><DiffCell value={e.after} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <div style={{ borderTop: '1px solid var(--line)', padding: '12px 24px',
                      display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <button className="btn solid-blue" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}

function VersionCol({ v, side }: { v: FlowVersion; side: 'left' | 'right' }) {
  const isActive = v.policy_status === 'Active';
  return (
    <div style={{
      padding: '14px 20px',
      borderRight: side === 'left' ? '1px solid var(--line)' : 'none',
      background: side === 'left' ? '#fdecea25' : '#e6f4ec25',
    }}>
      <div style={{ fontSize: 11, color: 'var(--muted)', textTransform: 'uppercase', letterSpacing: 0.05, fontWeight: 700, marginBottom: 4 }}>
        {side === 'left' ? 'Older' : 'Newer'}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        <span style={{ fontSize: 19, fontWeight: 700, color: 'var(--brand-deep)' }}>v{v.version}</span>
        <span className={`tag ${isActive ? 'green' : ''}`} style={!isActive ? { background: '#eef0f3' } : undefined}>
          {v.policy_status}
        </span>
      </div>
      <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 6 }}>
        Effective {v.effective_date}
      </div>
      {v.reviewer_comments && (
        <div style={{ fontSize: 12.5, color: 'var(--ink)', marginTop: 8, fontStyle: 'italic' }}>
          “{v.reviewer_comments}”
        </div>
      )}
    </div>
  );
}

function DiffCell({ value }: { value: unknown }) {
  const text = value === undefined || value === null ? '—' : String(value);
  return (
    <code style={{ fontSize: 11.5, whiteSpace: 'pre-wrap', wordBreak: 'break-word', display: 'block' }}>
      {text}
    </code>
  );
}

function formatTs(iso?: string) {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(+d) ? iso : d.toLocaleDateString();
}

const th: React.CSSProperties = {
  textAlign: 'left', padding: '10px 12px', borderBottom: '2px solid var(--line)',
  background: '#fafbff', color: 'var(--brand-deep)', fontSize: 11, fontWeight: 700,
  textTransform: 'uppercase', letterSpacing: 0.04,
};
const td: React.CSSProperties = { padding: '10px 12px', verticalAlign: 'top' };
