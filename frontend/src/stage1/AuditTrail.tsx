import { useEffect, useMemo, useState } from 'react';
import { Download, Filter, ChevronDown, ChevronRight, History } from 'lucide-react';
import { api } from '../api';
import type { AuditEntry } from '../types';

const ACTION_COLOR: Record<string, { bg: string; fg: string }> = {
  'Created':       { bg: '#e7f0fb', fg: '#0b5ed7' },
  'Edited':        { bg: '#fff3e0', fg: '#b85c00' },
  'Saved version': { bg: '#E6F0F6', fg: '#003B71' },
  'Saved to KB':   { bg: '#e6f4ec', fg: '#0f7b3a' },
  'Approved':      { bg: '#e6f4ec', fg: '#0f7b3a' },
  'Rejected':      { bg: '#fdecea', fg: '#b3261e' },
};

interface Props { dlpId: string; refreshKey?: number; }

export default function AuditTrail({ dlpId, refreshKey }: Props) {
  const [entries, setEntries]           = useState<AuditEntry[]>([]);
  const [actionFilter, setActionFilter] = useState<string>('All');
  const [userFilter, setUserFilter]     = useState<string>('All');
  const [expanded, setExpanded]         = useState<Record<number, boolean>>({});

  useEffect(() => {
    api.listAudit(dlpId).then(setEntries).catch(console.error);
  }, [dlpId, refreshKey]);

  const users = useMemo(() => Array.from(new Set(entries.map(e => e.user))).sort(), [entries]);
  const actionCounts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const e of entries) c[e.action] = (c[e.action] || 0) + 1;
    return c;
  }, [entries]);

  const visible = entries.filter(e =>
    (actionFilter === 'All' || e.action === actionFilter) &&
    (userFilter === 'All'   || e.user   === userFilter)
  );

  function exportCsv() {
    const header = ['ts', 'user', 'action', 'node_id', 'field', 'before', 'after', 'comment'];
    const rows = entries.map(e => header.map(h => JSON.stringify((e as any)[h] ?? '')).join(','));
    const csv = [header.join(','), ...rows].join('\n');
    const blob = new Blob([csv], { type: 'text/csv' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = `${dlpId}-audit-trail.csv`; a.click();
    URL.revokeObjectURL(url);
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div style={{ padding: '12px 18px', display: 'flex', alignItems: 'center', gap: 10,
                    borderBottom: '1px solid var(--line)' }}>
        <History size={14} color="var(--brand)" />
        <span style={{ color: 'var(--brand)', fontWeight: 600, fontSize: 13 }}>Change history</span>

        <div style={{ marginLeft: 'auto', display: 'flex', gap: 8, alignItems: 'center' }}>
          <Filter size={12} color="var(--muted)" />
          <select value={actionFilter} onChange={e => setActionFilter(e.target.value)} style={selectStyle}>
            <option value="All">All actions ({entries.length})</option>
            {Object.keys(ACTION_COLOR).map(a => (
              <option key={a} value={a} disabled={!actionCounts[a]}>
                {a} {actionCounts[a] ? `(${actionCounts[a]})` : ''}
              </option>
            ))}
          </select>
          <select value={userFilter} onChange={e => setUserFilter(e.target.value)} style={selectStyle}>
            <option value="All">All users</option>
            {users.map(u => <option key={u} value={u}>{u}</option>)}
          </select>
          <button className="btn" onClick={exportCsv} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <Download size={12} /> Export CSV
          </button>
        </div>
      </div>

      <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
        {visible.length === 0 ? (
          <div className="placeholder-page" style={{ marginTop: 40 }}>
            <h2 style={{ fontSize: 16 }}>No entries</h2>
            <p>No audit history matching the current filters.</p>
          </div>
        ) : (
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5 }}>
            <thead style={{ position: 'sticky', top: 0, zIndex: 1 }}>
              <tr>
                <th style={{ ...thStyle, width: 28 }}></th>
                <th style={thStyle}>Timestamp</th>
                <th style={thStyle}>User</th>
                <th style={thStyle}>Action</th>
                <th style={thStyle}>Node</th>
                <th style={thStyle}>Field</th>
                <th style={thStyle}>Before</th>
                <th style={thStyle}>After</th>
                <th style={thStyle}>Comment</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((e, idx) => {
                const c = ACTION_COLOR[e.action] || { bg: '#eef0f3', fg: '#5b6470' };
                const hasDiff = !!(e.field && (e.before !== undefined || e.after !== undefined));
                const isOpen = !!expanded[idx];
                return (
                  <Row key={idx} entry={e} actionColor={c} hasDiff={hasDiff}
                       open={isOpen} toggle={() => setExpanded(s => ({ ...s, [idx]: !s[idx] }))} />
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      <div style={{ borderTop: '1px solid var(--line)', padding: '8px 18px', fontSize: 11.5, color: 'var(--muted)' }}>
        Showing {visible.length} of {entries.length} entries
      </div>
    </div>
  );
}

interface RowProps {
  entry: AuditEntry;
  actionColor: { bg: string; fg: string };
  hasDiff: boolean;
  open: boolean;
  toggle: () => void;
}
function Row({ entry, actionColor, hasDiff, open, toggle }: RowProps) {
  return (
    <>
      <tr style={{ borderTop: '1px solid var(--line)', cursor: hasDiff ? 'pointer' : 'default' }}
          onClick={hasDiff ? toggle : undefined}>
        <td style={tdStyle}>
          {hasDiff && (open ? <ChevronDown size={14} color="var(--muted)" /> : <ChevronRight size={14} color="var(--muted)" />)}
        </td>
        <td style={{ ...tdStyle, color: 'var(--muted)', whiteSpace: 'nowrap' }}>{formatTs(entry.ts)}</td>
        <td style={{ ...tdStyle, fontWeight: 600 }}>{entry.user}</td>
        <td style={tdStyle}>
          <span style={{ background: actionColor.bg, color: actionColor.fg, padding: '2px 8px',
                         borderRadius: 999, fontSize: 11, fontWeight: 700, whiteSpace: 'nowrap' }}>
            {entry.action}
          </span>
        </td>
        <td style={tdStyle}>{entry.node_id ? <code style={codeStyle}>{entry.node_id}</code> : '—'}</td>
        <td style={tdStyle}>{entry.field ? <code style={codeStyle}>{entry.field}</code> : '—'}</td>
        <td style={tdStyle}><Truncated value={entry.before} variant="before" /></td>
        <td style={tdStyle}><Truncated value={entry.after}  variant="after"  /></td>
        <td style={{ ...tdStyle, color: 'var(--muted)' }}>{entry.comment || '—'}</td>
      </tr>
      {hasDiff && open && (
        <tr style={{ background: '#fafbff' }}>
          <td></td>
          <td colSpan={8} style={{ padding: '10px 14px' }}>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
              <DiffBlock label="Before" value={entry.before} variant="before" />
              <DiffBlock label="After"  value={entry.after}  variant="after"  />
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

function Truncated({ value, variant }: { value: unknown; variant: 'before' | 'after' }) {
  const text = value === undefined || value === null ? '—' : String(value);
  if (text === '—') return <span style={{ color: 'var(--muted)' }}>—</span>;
  const short = text.length > 60 ? `${text.slice(0, 60)}…` : text;
  const bg = variant === 'before' ? '#fdecea60' : '#e6f4ec60';
  const fg = variant === 'before' ? '#7a1612'  : '#0a4a26';
  return (
    <code title={text} style={{
      ...codeStyle, background: bg, color: fg, display: 'inline-block', maxWidth: 220,
    }}>{short}</code>
  );
}

function DiffBlock({ label, value, variant }: { label: string; value: unknown; variant: 'before' | 'after' }) {
  const bg = variant === 'before' ? '#fdecea' : '#e6f4ec';
  const border = variant === 'before' ? '#f5b8b3' : '#b6e0c5';
  return (
    <div style={{ background: bg, border: `1px solid ${border}`, borderRadius: 6,
                  padding: '6px 10px', fontSize: 12 }}>
      <div style={{ fontWeight: 700, fontSize: 10.5, color: 'var(--muted)', marginBottom: 4,
                    textTransform: 'uppercase', letterSpacing: 0.04 }}>{label}</div>
      <code style={{ display: 'block', whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 12 }}>
        {String(value ?? '—')}
      </code>
    </div>
  );
}

function formatTs(iso?: string) {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(+d) ? iso : d.toLocaleString();
}

const thStyle: React.CSSProperties = {
  textAlign: 'left', padding: '10px 12px',
  borderBottom: '2px solid var(--line)',
  background: '#fafbff', color: 'var(--brand-deep)', fontSize: 11, fontWeight: 700,
  textTransform: 'uppercase', letterSpacing: 0.04, whiteSpace: 'nowrap',
};
const tdStyle: React.CSSProperties = { padding: '10px 12px', verticalAlign: 'top' };
const codeStyle: React.CSSProperties = {
  fontFamily: 'ui-monospace, Menlo, monospace', fontSize: 11.5,
  padding: '1px 5px', borderRadius: 4, background: '#eef0f3',
};
const selectStyle: React.CSSProperties = {
  border: '1px solid var(--line)', borderRadius: 6, padding: '4px 8px', fontSize: 12, background: 'white',
};
