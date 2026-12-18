import { useMemo, useState } from 'react';
import type { FlowDoc } from '../types';
import VersionCompareModal from './VersionCompareModal';

interface Props {
  flow: FlowDoc;
  onNext: () => void;
}

export default function VersionDetails({ flow, onNext }: Props) {
  const [showCompare, setShowCompare] = useState(false);
  const [selected, setSelected] = useState<Record<string, boolean>>(() => {
    const out: Record<string, boolean> = {};
    flow.versions.forEach(v => { if (v.selected_for_compare) out[v.version] = true; });
    return out;
  });
  const selectedVersions = useMemo(() =>
    flow.versions.filter(v => selected[v.version]), [flow, selected]);
  const [comments, setComments] = useState<Record<string, string>>(() => {
    const out: Record<string, string> = {};
    flow.versions.forEach(v => { out[v.version] = v.reviewer_comments || ''; });
    return out;
  });

  function toggle(v: string) {
    setSelected(s => {
      const n = { ...s, [v]: !s[v] };
      const count = Object.values(n).filter(Boolean).length;
      if (count > 2) return s; // cap at 2
      return n;
    });
  }

  const selectedCount = Object.values(selected).filter(Boolean).length;

  return (
    <div className="pane-body" style={{ paddingTop: 22 }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        <KvRow k="Preexisted in Knowledge base?" v={flow.preexisted_in_kb ? 'Yes' : 'No'} />
        <KvRow k="Are there multiple versions?"  v={flow.has_multiple_versions ? 'Yes' : 'No'} />
      </div>

      <div style={{ marginTop: 22, fontSize: 12, color: 'var(--muted)', textAlign: 'right', fontStyle: 'italic' }}>
        *Comparisons are limited to only 2 selections.
      </div>

      <table className="field-table" style={{ marginTop: 6 }}>
        <thead>
          <tr>
            <th style={{ width: 30 }}></th>
            <th>Version</th>
            <th>Effective Date</th>
            <th>Policy Status</th>
            <th>Preview Link</th>
            <th>Reviewer Comments</th>
          </tr>
        </thead>
        <tbody>
          {flow.versions.map(v => (
            <tr key={v.version}>
              <td><input type="checkbox" checked={!!selected[v.version]} onChange={() => toggle(v.version)} /></td>
              <td><b>Version {v.version}</b></td>
              <td>{v.effective_date}</td>
              <td>{v.policy_status === 'Active'
                    ? <span className="tag green">Active</span>
                    : <span className="tag" style={{ background: '#eef0f3' }}>Inactive</span>}
              </td>
              <td><a href={v.preview_link || '#'} style={{ color: 'var(--info)', textDecoration: 'underline' }}>Link</a></td>
              <td>
                <input
                  className="chat-input"
                  style={{ width: '100%', borderRadius: 6, padding: '4px 8px' }}
                  value={comments[v.version] || ''}
                  onChange={e => setComments(c => ({ ...c, [v.version]: e.target.value }))}
                  placeholder="Type here…"
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 12 }}>
        <button
          className="btn solid-blue"
          disabled={selectedCount !== 2}
          title={selectedCount !== 2 ? 'Select exactly 2 versions to compare' : 'Compare'}
          onClick={() => setShowCompare(true)}
        >Compare Selection</button>
      </div>

      <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 60 }}>
        <button className="btn solid-blue" onClick={onNext}>Next ›</button>
      </div>

      {selectedVersions.length === 2 && (
        <VersionCompareModal
          open={showCompare}
          onClose={() => setShowCompare(false)}
          versionA={selectedVersions[0]}
          versionB={selectedVersions[1]}
          auditTrail={flow.audit_trail || []}
          dlpName={flow.dlp_name || flow.title}
        />
      )}
    </div>
  );
}

function KvRow({ k, v }: { k: string; v: string }) {
  return (
    <div style={{ display: 'flex', gap: 28 }}>
      <span style={{ minWidth: 280, fontSize: 13.5 }}>{k}</span>
      <span style={{ color: 'var(--brand)', fontWeight: 700 }}>{v}</span>
    </div>
  );
}
