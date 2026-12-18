import { useState } from 'react';
import { X, Layers, ChevronDown, ChevronRight } from 'lucide-react';
import type { ScopeSection } from '../types';

interface Props {
  dlpName: string;
  sections: ScopeSection[];
  onConfirm: (selectedIds: string[]) => void;
  onBack: () => void;
}

export default function ScopeModal({ dlpName, sections, onConfirm, onBack }: Props) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  function toggle(id: string) {
    setSelected(prev => {
      const next = new Set(prev);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });
  }

  function toggleExpand(id: string) {
    setExpanded(prev => {
      const next = new Set(prev);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });
  }

  const noSections = sections.length === 0;
  const estimatedNodes = 15 + selected.size * 18;

  return (
    <div className="modal-bg" onClick={onBack}>
      <div
        className="modal"
        onClick={e => e.stopPropagation()}
        style={{ maxWidth: 560, padding: 0, textAlign: 'left' }}
      >
        <button className="close" onClick={onBack}><X size={18} /></button>

        {/* Header */}
        <div style={{ padding: '20px 24px 14px', borderBottom: '1px solid var(--line)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <Layers size={18} color="var(--brand)" />
            <h2 style={{ margin: 0, fontSize: 17, fontWeight: 700, color: 'var(--brand-deep)' }}>
              Select generation scope
            </h2>
          </div>
          <div style={{ fontSize: 12.5, color: 'var(--muted)', marginTop: 5 }}>
            {noSections
              ? 'No regional sections detected — the full document will be used.'
              : `${sections.length} regional section${sections.length !== 1 ? 's' : ''} found in ${dlpName}. Pick 1–2 for best results.`}
          </div>
        </div>

        {/* Main trunk — always included */}
        <div style={{ padding: '12px 24px 0' }}>
          <div style={{
            display: 'flex', alignItems: 'center', gap: 10,
            padding: '10px 14px', background: '#f0fdf4',
            border: '1px solid #bbf7d0', borderRadius: 8,
          }}>
            <input type="checkbox" checked readOnly style={{ accentColor: 'var(--brand)', width: 15, height: 15 }} />
            <div>
              <div style={{ fontWeight: 700, fontSize: 13, color: '#0f7b3a' }}>Main Trunk</div>
              <div style={{ fontSize: 11.5, color: '#4b7a5e', marginTop: 1 }}>
                Entry logic · contract language routing · modifier reductions — always included
              </div>
            </div>
          </div>
        </div>

        {/* Regional sections */}
        {sections.length > 0 && (
          <div style={{ padding: '12px 24px 4px', display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div style={{ fontSize: 11, fontWeight: 700, color: 'var(--muted)', textTransform: 'uppercase', letterSpacing: 0.05 }}>
              Regional scenarios
            </div>
            {sections.map(sec => {
              const checked = selected.has(sec.id);
              const open    = expanded.has(sec.id);
              return (
                <div key={sec.id} style={{
                  border: `1px solid ${checked ? 'var(--brand)' : 'var(--line)'}`,
                  borderRadius: 8,
                  background: checked ? 'var(--brand-soft)' : 'white',
                  transition: 'border-color 0.15s, background 0.15s',
                }}>
                  <div style={{
                    display: 'flex', alignItems: 'center', gap: 10,
                    padding: '10px 14px', cursor: 'pointer',
                  }} onClick={() => toggle(sec.id)}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggle(sec.id)}
                      onClick={e => e.stopPropagation()}
                      style={{ accentColor: 'var(--brand)', width: 15, height: 15, flexShrink: 0 }}
                    />
                    <div style={{ flex: 1 }}>
                      <div style={{ fontWeight: 600, fontSize: 13, color: 'var(--ink)' }}>{sec.name}</div>
                      {sec.scenarios.length > 0 && !open && (
                        <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 1 }}>
                          {sec.scenarios.slice(0, 2).map(s => s.label).join(' · ')}
                          {sec.scenarios.length > 2 && ` +${sec.scenarios.length - 2} more`}
                        </div>
                      )}
                    </div>
                    {sec.scenarios.length > 0 && (
                      <button
                        style={{ background: 'none', border: 'none', cursor: 'pointer', padding: 2, color: 'var(--muted)' }}
                        onClick={e => { e.stopPropagation(); toggleExpand(sec.id); }}
                        title={open ? 'Collapse' : 'Show scenarios'}
                      >
                        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                      </button>
                    )}
                  </div>
                  {open && sec.scenarios.length > 0 && (
                    <div style={{ borderTop: '1px solid var(--line)', padding: '8px 14px 10px 38px' }}>
                      {sec.scenarios.map(s => (
                        <div key={s.id} style={{ fontSize: 12, color: 'var(--muted)', padding: '2px 0' }}>
                          · {s.label}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {/* Tip + estimate */}
        <div style={{ padding: '10px 24px 4px' }}>
          <div style={{
            background: '#fff8e6', border: '1px solid #fce096', borderRadius: 7,
            padding: '8px 12px', fontSize: 12, color: '#7a4500',
            display: 'flex', alignItems: 'flex-start', gap: 8,
          }}>
            <span style={{ fontSize: 14, flexShrink: 0 }}>🧪</span>
            <span>
              <strong>Dev mode:</strong> scope limits the prompt fed to gpt-5.5, reducing token usage and generation time.
              {selected.size > 0
                ? ` Estimated ~${estimatedNodes} nodes for main trunk + ${selected.size} region${selected.size !== 1 ? 's' : ''}.`
                : ' Select 1–2 regions above, or generate from full document.'}
            </span>
          </div>
        </div>

        {/* Footer */}
        <div style={{
          borderTop: '1px solid var(--line)', marginTop: 14,
          padding: '12px 24px', display: 'flex', justifyContent: 'space-between', alignItems: 'center',
        }}>
          <button className="btn" onClick={onBack}>Back</button>
          <div style={{ display: 'flex', gap: 8 }}>
            {sections.length > 0 && (
              <button
                className="btn"
                onClick={() => onConfirm([])}
                title="Generate from the full document without scope limit"
              >
                Full document
              </button>
            )}
            <button
              className="btn solid-blue"
              onClick={() => onConfirm([...selected])}
            >
              {selected.size > 0
                ? `Generate (${selected.size} region${selected.size !== 1 ? 's' : ''})`
                : noSections ? 'Generate' : 'Main trunk only'}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
