import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { Search, RefreshCw, RotateCcw, Trash2 } from 'lucide-react';
import { api } from '../api';
import type { DlpStatus, InventoryRow } from '../types';
import UploadDLPModal from '../components/UploadDLPModal';

const STATUS_COLOR: Record<DlpStatus, { bg: string; fg: string }> = {
  'New':              { bg: '#eef0f3', fg: '#5b6470' },
  'In Progress':      { bg: '#fff3e0', fg: '#b85c00' },
  'Pending Approval': { bg: '#E6F0F6', fg: '#003B71' },
  'Active':           { bg: '#e6f4ec', fg: '#0f7b3a' },
  'Superseded':       { bg: '#eef0f3', fg: '#8b919b' },
};

export default function DTPInventory() {
  const [rows, setRows] = useState<InventoryRow[]>([]);
  const [search, setSearch] = useState('');
  const [showUpload, setShowUpload] = useState(false);
  const [selected, setSelected] = useState<Record<string, boolean>>({});

  async function refresh() {
    const d = await api.listDlps();
    setRows(d);
  }
  useEffect(() => { refresh().catch(console.error); }, []);

  // When a background extraction job finishes, a new DLP has landed — refresh the list.
  useEffect(() => {
    const onDone = () => refresh().catch(console.error);
    window.addEventListener('ca-dlp-job-done', onDone);
    return () => window.removeEventListener('ca-dlp-job-done', onDone);
  }, []);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter(r =>
      (r.urn || '').toLowerCase().includes(q) ||
      (r.dlp_name || r.title || '').toLowerCase().includes(q) ||
      (r.dlp_id || '').toLowerCase().includes(q) ||
      (r.reviewer || '').toLowerCase().includes(q)
    );
  }, [rows, search]);

  async function handleDemoReset() {
    if (!window.confirm('Reset demo? All DLPs except PRP10 will be removed from the inventory.')) return;
    await api.resetDemo();
    setSelected({});
    await refresh();
  }

  const selectedIds = useMemo(() => Object.keys(selected).filter(id => selected[id]), [selected]);

  async function handleDeleteSelected() {
    if (selectedIds.length === 0) return;
    if (!window.confirm(`Delete ${selectedIds.length} DLP(s)? This removes them from the tool and cannot be undone.`)) return;
    const failures: string[] = [];
    for (const id of selectedIds) {
      try { await api.deleteDlp(id); }
      catch { failures.push(id); }
    }
    setSelected({});
    await refresh();
    if (failures.length) {
      window.alert(`Could not delete ${failures.length} DLP(s) — built-in DLPs (e.g. PRP10) are protected:\n${failures.join(', ')}`);
    }
  }

  function onStarted() {
    // Extraction now runs in the background — just close the modal. The user keeps working and
    // gets a toast + notification when the flow is ready (then they can open it).
    setShowUpload(false);
  }

  return (
    <div className="workspace scroll">
      <div className="breadcrumb-row">
        <div className="breadcrumb-tab"><span>DLP Inventory</span></div>
        <div className="breadcrumb-meta" style={{ gap: 12 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, border: '1px solid var(--line)',
                        borderRadius: 999, padding: '5px 12px', background: 'white' }}>
            <Search size={13} color="var(--muted)" />
            <input
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder="Search ..."
              style={{ border: 0, outline: 0, fontSize: 13, width: 160, background: 'transparent' }}
            />
          </div>
          {selectedIds.length > 0 && (
            <button
              className="btn ghost"
              onClick={handleDeleteSelected}
              title="Delete the selected uploaded DLP(s) from the tool"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: '#b00020', border: '1px solid #f0c4c9' }}
            >
              <Trash2 size={13} /> Delete{selectedIds.length > 1 ? ` (${selectedIds.length})` : ''}
            </button>
          )}
          <button
            className="btn ghost"
            onClick={handleDemoReset}
            title="Remove all DLPs except PRP10 for a fresh demo"
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: 'var(--muted)', border: '1px solid var(--line)' }}
          >
            <RotateCcw size={13} /> Reset Demo
          </button>
          <button className="btn solid-blue" onClick={() => setShowUpload(true)}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
            <RefreshCw size={13} /> Load New DLP
          </button>
        </div>
      </div>

      <div style={{ background: 'white', border: '1px solid var(--line)', borderRadius: 12, overflow: 'hidden' }}>
        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
          <thead>
            <tr style={{ background: '#fafbff', color: 'var(--brand-deep)', fontSize: 12, letterSpacing: 0.04, textTransform: 'uppercase', fontWeight: 600 }}>
              <th style={{ ...thStyle, width: 36 }}>
                <input type="checkbox"
                       checked={(() => { const d = filtered.filter(r => r.deletable !== false); return d.length > 0 && d.every(r => selected[r.dlp_id]); })()}
                       onChange={(e) => {
                         const next: Record<string, boolean> = {};
                         if (e.target.checked) filtered.forEach(r => { if (r.deletable !== false) next[r.dlp_id] = true; });
                         setSelected(next);
                       }} />
              </th>
              <th style={thStyle}>URN</th>
              <th style={thStyle}>DLP Name</th>
              <th style={thStyle}>Version</th>
              <th style={thStyle}>Created Date</th>
              <th style={thStyle}>DLP Status</th>
              <th style={thStyle}>Reviewer</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 && (
              <tr><td colSpan={7} style={{ padding: 30, textAlign: 'center', color: 'var(--muted)' }}>
                No DLPs match the search. Try the <strong>Load New DLP</strong> button.
              </td></tr>
            )}
            {filtered.map(r => {
              const status = (r.status || 'New') as DlpStatus;
              const sc = STATUS_COLOR[status];
              return (
                <tr key={r.dlp_id} style={{ borderTop: '1px solid var(--line)', cursor: 'default' }}>
                  <td style={tdStyle}>
                    <input type="checkbox" disabled={r.deletable === false}
                           title={r.deletable === false ? 'Built-in DLP — cannot be deleted' : 'Select to delete'}
                           checked={!!selected[r.dlp_id]}
                           onChange={() => setSelected(s => ({ ...s, [r.dlp_id]: !s[r.dlp_id] }))} />
                  </td>
                  <td style={tdStyle}>
                    <Link to={`/catalyst/${r.dlp_id}`} style={{ color: 'var(--info)', textDecoration: 'underline', fontWeight: 600 }}>
                      {r.urn || '—'}
                    </Link>
                  </td>
                  <td style={tdStyle}>
                    <div style={{ fontWeight: 600 }}>{r.dlp_name || r.title}</div>
                    <div style={{ fontSize: 11, color: 'var(--muted)', fontFamily: 'ui-monospace, Menlo, monospace' }}>
                      {r.dlp_id}
                    </div>
                  </td>
                  <td style={tdStyle}>
                    <Link to={`/catalyst/${r.dlp_id}`} style={{ color: 'var(--brand-deep)', textDecoration: 'none', fontWeight: 600 }}>
                      <span className="tag purple">v{r.current_version}</span>
                    </Link>
                  </td>
                  <td style={{ ...tdStyle, color: 'var(--muted)' }}>{r.created_date || r.effective_date || '—'}</td>
                  <td style={tdStyle}>
                    <span style={{
                      display: 'inline-block', padding: '3px 12px', borderRadius: 999,
                      background: sc.bg, color: sc.fg, fontSize: 11.5, fontWeight: 700, letterSpacing: 0.04,
                    }}>{status}</span>
                  </td>
                  <td style={tdStyle}>{r.reviewer || '—'}</td>
                </tr>
              );
            })}
          </tbody>
        </table>

        <div style={{ borderTop: '1px solid var(--line)', padding: '10px 16px', display: 'flex',
                      alignItems: 'center', justifyContent: 'space-between', fontSize: 12, color: 'var(--muted)' }}>
          <div>{`Page 01 of 01 — ${filtered.length} ${filtered.length === 1 ? 'DLP' : 'DLPs'}`}</div>
          <div style={{ display: 'flex', gap: 4 }}>
            <button className="btn ghost" disabled>«</button>
            <button className="btn ghost" disabled>‹</button>
            <span className="tag">01</span>
            <button className="btn ghost" disabled>›</button>
            <button className="btn ghost" disabled>»</button>
          </div>
        </div>
      </div>

      <UploadDLPModal
        open={showUpload}
        onClose={() => setShowUpload(false)}
        onStarted={onStarted}
        existingDlps={rows}
      />
    </div>
  );
}

const thStyle: React.CSSProperties = {
  textAlign: 'left',
  padding: '12px 14px',
  borderBottom: '1px solid var(--line)',
};

const tdStyle: React.CSSProperties = {
  padding: '12px 14px',
  verticalAlign: 'middle',
};
