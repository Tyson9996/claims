import { useState } from 'react';
import { X, FlaskConical } from 'lucide-react';
import { api } from '../api';
import type { InventoryRow } from '../types';

interface Props {
  open: boolean;
  onClose: () => void;
  dlps: InventoryRow[];
  onCreated: () => void;
}

export default function DemoSelectorModal({ open, onClose, dlps, onCreated }: Props) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [creating, setCreating] = useState(false);
  const [error, setError]       = useState<string | null>(null);

  function toggle(dlpId: string) {
    setSelected(s => {
      const n = new Set(s);
      n.has(dlpId) ? n.delete(dlpId) : n.add(dlpId);
      return n;
    });
  }

  async function handleCreate() {
    if (!selected.size) return;
    setCreating(true);
    setError(null);
    try {
      await api.createDemoCases([...selected]);
      setSelected(new Set());
      onCreated();
      onClose();
    } catch (e: any) {
      setError(String(e?.message ?? e));
    } finally {
      setCreating(false);
    }
  }

  if (!open) return null;

  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={e => e.stopPropagation()}
           style={{ maxWidth: 500, padding: 0, textAlign: 'left' }}>
        <button className="close" onClick={onClose}><X size={18} /></button>

        <div style={{ padding: '20px 24px 12px', display: 'flex', gap: 10, alignItems: 'flex-start' }}>
          <FlaskConical size={20} color="var(--brand)" style={{ marginTop: 1, flexShrink: 0 }} />
          <div>
            <div style={{ fontSize: 16, fontWeight: 700, color: 'var(--brand-deep)' }}>
              Create Demo Cases
            </div>
            <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 4, lineHeight: 1.5 }}>
              Select DLPs to simulate. One demo claim will be generated per DLP
              with representative data that exercises the decision flow.
            </div>
          </div>
        </div>

        <div style={{ padding: '0 24px 4px', maxHeight: 340, overflowY: 'auto', borderTop: '1px solid var(--line)' }}>
          {dlps.length === 0 ? (
            <div style={{ color: 'var(--muted)', fontSize: 13, padding: '16px 0' }}>
              No DLPs found in the inventory.
            </div>
          ) : (
            dlps.map(d => {
              const code = (d.dlp_name || d.title || '').split(/\s*[—–-]\s*/)[0].trim() || d.dlp_id;
              const on   = selected.has(d.dlp_id);
              return (
                <label
                  key={d.dlp_id}
                  style={{
                    display: 'flex', alignItems: 'center', gap: 12,
                    padding: '11px 0',
                    borderBottom: '1px solid var(--line)',
                    cursor: 'pointer',
                  }}
                >
                  <input
                    type="checkbox"
                    checked={on}
                    onChange={() => toggle(d.dlp_id)}
                    style={{ width: 16, height: 16, accentColor: 'var(--brand)', flexShrink: 0 }}
                  />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span style={{
                        fontFamily: 'ui-monospace, Menlo, monospace',
                        fontSize: 12, fontWeight: 700,
                        color: 'var(--brand-deep)',
                        background: 'var(--brand-soft)',
                        padding: '1px 6px', borderRadius: 4,
                      }}>
                        {code}
                      </span>
                      <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--ink)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {d.dlp_name || d.title}
                      </span>
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 2 }}>
                      {d.dlp_id} · v{d.current_version} · {d.status || 'New'}
                    </div>
                  </div>
                </label>
              );
            })
          )}
        </div>

        {error && (
          <div style={{
            margin: '8px 24px 0',
            background: '#fdecea', color: '#b3261e',
            padding: '8px 12px', borderRadius: 6, fontSize: 12.5,
          }}>
            {error}
          </div>
        )}

        <div style={{
          borderTop: '1px solid var(--line)',
          padding: '12px 24px',
          display: 'flex', justifyContent: 'flex-end', gap: 8,
        }}>
          <button className="btn" onClick={onClose} disabled={creating}>Cancel</button>
          <button
            className="btn solid-blue"
            onClick={handleCreate}
            disabled={creating || !selected.size}
          >
            {creating
              ? 'Creating…'
              : selected.size
                ? `Create ${selected.size} Demo Case${selected.size > 1 ? 's' : ''}`
                : 'Select a DLP first'}
          </button>
        </div>
      </div>
    </div>
  );
}
