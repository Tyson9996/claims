import { useState } from 'react';
import type { FlowDoc, FlowInput, FlowNode } from '../types';

interface Props { flow: FlowDoc; }

// ── constants ─────────────────────────────────────────────────────────────────

const SOURCE_COLORS: Record<string, { accent: string; bg: string; badge: string }> = {
  claim:    { accent: '#0b5ed7', bg: '#f0f5ff', badge: '#dbeafe' },
  member:   { accent: '#0f7b3a', bg: '#f0fdf4', badge: '#bbf7d0' },
  provider: { accent: '#7c3aed', bg: '#faf5ff', badge: '#e9d5ff' },
  other:    { accent: '#5b6470', bg: '#f8f9fa', badge: '#e5e7eb' },
};

function sourceColor(src: string) {
  return SOURCE_COLORS[src.toLowerCase()] ?? SOURCE_COLORS.other;
}

const OUTCOME_RULES = [
  { pattern: /approv/i,                               icon: '✓', color: '#0f7b3a', bg: '#f0fdf4', border: '#86efac', label: 'Approved'  },
  { pattern: /deni/i,                                 icon: '✗', color: '#b3261e', bg: '#fef2f2', border: '#fca5a5', label: 'Denied'    },
  { pattern: /pend|suspend|hold/i,                    icon: '⏸', color: '#b85c00', bg: '#fffbeb', border: '#fcd34d', label: 'Pending'   },
  { pattern: /rout|forward|escalat|manual|review/i,   icon: '→', color: '#5b21b6', bg: '#f5f3ff', border: '#c4b5fd', label: 'Routed'    },
];

function classifyEnd(node: FlowNode) {
  for (const r of OUTCOME_RULES) if (r.pattern.test(node.label)) return r;
  return { icon: '·', color: '#5b6470', bg: '#f8f9fa', border: '#d1d5db', label: 'Other' };
}

// ── input data ────────────────────────────────────────────────────────────────

interface InputEntry { input: FlowInput; nodeCount: number; nodeLabels: string[]; }

function buildInputGroups(nodes: FlowNode[]): Map<string, InputEntry[]> {
  const map = new Map<string, InputEntry>();
  for (const node of nodes) {
    for (const inp of (node.inputs || [])) {
      const key = inp.data_model_variable || inp.variable;
      if (!key) continue;
      const e = map.get(key);
      if (e) {
        e.nodeCount++;
        if (!e.nodeLabels.includes(node.label)) e.nodeLabels.push(node.label);
      } else {
        map.set(key, { input: inp, nodeCount: 1, nodeLabels: [node.label] });
      }
    }
  }
  const grouped = new Map<string, InputEntry[]>();
  const SOURCE_ORDER = ['claim', 'member', 'provider'];
  for (const e of map.values()) {
    const src = (e.input.data_model_source || 'other').toLowerCase();
    if (!grouped.has(src)) grouped.set(src, []);
    grouped.get(src)!.push(e);
  }
  const sorted = new Map<string, InputEntry[]>();
  for (const s of SOURCE_ORDER) if (grouped.has(s)) sorted.set(s, grouped.get(s)!);
  for (const [k, v] of grouped) if (!sorted.has(k)) sorted.set(k, v);
  return sorted;
}

// ── tooltip ───────────────────────────────────────────────────────────────────

function FieldTooltip({ input, nodeLabels }: { input: FlowInput; nodeLabels: string[] }) {
  const lines: string[] = [];
  if (input.value_source) lines.push(`Source: ${input.value_source}`);
  if (input.variable && input.variable !== input.data_model_variable) lines.push(`Alias: ${input.variable}`);
  lines.push(`Used by: ${nodeLabels.slice(0, 3).join(', ')}${nodeLabels.length > 3 ? ` +${nodeLabels.length - 3} more` : ''}`);

  return (
    <div style={{
      position: 'absolute', zIndex: 100, bottom: 'calc(100% + 6px)', left: 0,
      background: '#1e293b', color: 'white', borderRadius: 7,
      padding: '8px 10px', fontSize: 11.5, lineHeight: 1.6,
      whiteSpace: 'nowrap', boxShadow: '0 4px 16px rgba(0,0,0,0.18)',
      pointerEvents: 'none',
    }}>
      {lines.map((l, i) => <div key={i}>{l}</div>)}
      <div style={{
        position: 'absolute', bottom: -5, left: 14,
        width: 10, height: 10, background: '#1e293b',
        transform: 'rotate(45deg)', borderRadius: 2,
      }} />
    </div>
  );
}

// ── input group card ──────────────────────────────────────────────────────────

function InputGroup({ source, entries }: { source: string; entries: InputEntry[] }) {
  const [hoveredKey, setHoveredKey] = useState<string | null>(null);
  const c = sourceColor(source);

  return (
    <div style={{
      borderRadius: 9, background: c.bg,
      border: `1px solid ${c.accent}33`,
      borderLeft: `3px solid ${c.accent}`,
      overflow: 'visible',
    }}>
      {/* group header */}
      <div style={{
        padding: '6px 12px 5px',
        borderBottom: `1px solid ${c.accent}22`,
        display: 'flex', alignItems: 'center', gap: 7,
      }}>
        <span style={{ fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.07em', color: c.accent }}>
          {source}
        </span>
        <span style={{ fontSize: 10, padding: '1px 6px', borderRadius: 10, background: c.badge, color: c.accent, fontWeight: 600 }}>
          {entries.length}
        </span>
      </div>

      {/* chips */}
      <div style={{ padding: '8px 10px', display: 'flex', flexWrap: 'wrap', gap: 6 }}>
        {entries.map(({ input, nodeCount, nodeLabels }) => {
          const key   = input.data_model_variable || input.variable;
          const shown = hoveredKey === key;
          return (
            <div
              key={key}
              style={{ position: 'relative', display: 'inline-block' }}
              onMouseEnter={() => setHoveredKey(key)}
              onMouseLeave={() => setHoveredKey(null)}
            >
              <span style={{
                display: 'inline-flex', alignItems: 'center', gap: 4,
                padding: '3px 9px', borderRadius: 6, cursor: 'default',
                fontFamily: 'monospace', fontSize: 11.5, fontWeight: 600,
                color: shown ? c.accent : 'var(--ink)',
                background: shown ? c.badge : 'white',
                border: `1px solid ${shown ? c.accent : c.accent + '44'}`,
                transition: 'all 0.12s',
                userSelect: 'none',
              }}>
                {key}
                {nodeCount > 1 && (
                  <span style={{ fontSize: 9.5, color: c.accent, fontFamily: 'sans-serif', fontWeight: 700 }}>
                    {nodeCount}×
                  </span>
                )}
              </span>
              {shown && <FieldTooltip input={input} nodeLabels={nodeLabels} />}
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ── outcome group ─────────────────────────────────────────────────────────────

function OutcomeGroup({ label, icon, color, bg, border, nodes }: {
  label: string; icon: string; color: string; bg: string; border: string; nodes: FlowNode[];
}) {
  return (
    <div style={{
      borderRadius: 9,
      border: `1px solid ${border}`,
      background: bg,
      overflow: 'hidden',
    }}>
      <div style={{
        padding: '7px 12px 6px',
        borderBottom: `1px solid ${border}`,
        display: 'flex', alignItems: 'center', gap: 7,
      }}>
        <span style={{ fontSize: 13, color, lineHeight: 1 }}>{icon}</span>
        <span style={{ fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: '0.07em', color }}>
          {label}
        </span>
        <span style={{
          fontSize: 10, padding: '1px 6px', borderRadius: 10,
          background: `${color}22`, color, fontWeight: 600, marginLeft: 'auto',
        }}>
          {nodes.length}
        </span>
      </div>
      <div style={{ padding: '4px 0' }}>
        {nodes.map(n => (
          <div key={n.id} style={{ padding: '5px 12px' }}>
            <div style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ink)' }}>{n.label}</div>
            {n.description && (
              <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 1, lineHeight: 1.4 }}>
                {n.description}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}

function Empty({ text }: { text: string }) {
  return (
    <div style={{
      padding: '20px', borderRadius: 9, border: '1px solid var(--line)',
      background: '#fafbff', fontSize: 13, color: 'var(--muted)', textAlign: 'center',
    }}>
      {text}
    </div>
  );
}

// ── main component ────────────────────────────────────────────────────────────

export default function DataModelTab({ flow }: Props) {
  const inputGroups  = buildInputGroups(flow.nodes);
  const totalInputs  = [...inputGroups.values()].reduce((s, a) => s + a.length, 0);
  const endNodes     = flow.nodes.filter(n => n.type === 'end');

  // build outcome groups
  const outcomeMap = new Map<string, { rule: typeof OUTCOME_RULES[0]; nodes: FlowNode[] }>();
  const claimed    = new Set<string>();
  for (const rule of OUTCOME_RULES) {
    const matched = endNodes.filter(n => rule.pattern.test(n.label) && !claimed.has(n.id));
    matched.forEach(n => claimed.add(n.id));
    if (matched.length) outcomeMap.set(rule.label, { rule, nodes: matched });
  }
  const others = endNodes.filter(n => !claimed.has(n.id));
  if (others.length) {
    const r = { icon: '·', color: '#5b6470', bg: '#f8f9fa', border: '#d1d5db', label: 'Other', pattern: /x^/ };
    outcomeMap.set('Other', { rule: r, nodes: others });
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0, overflow: 'hidden' }}>
      <div style={{
        flex: 1, minHeight: 0,
        display: 'grid', gridTemplateColumns: '1fr 1px 1fr',
        overflow: 'hidden',
      }}>

        {/* ── LEFT: Inputs ── */}
        <div style={{ padding: '16px 16px', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 0 }}>
          <div style={{ marginBottom: 14 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 3 }}>
              <span style={{ fontSize: 13.5, fontWeight: 700, color: 'var(--ink)' }}>Input Fields</span>
              <span style={{
                fontSize: 11, padding: '2px 8px', borderRadius: 10,
                background: '#e0e7ff', color: '#3730a3', fontWeight: 600,
              }}>{totalInputs}</span>
            </div>
            <div style={{ fontSize: 11.5, color: 'var(--muted)', lineHeight: 1.5 }}>
              Fields the DLP reads to evaluate each decision node. Hover any field for details.
            </div>
          </div>

          {inputGroups.size === 0
            ? <Empty text="No input fields declared in this flow." />
            : <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {[...inputGroups.entries()].map(([src, entries]) => (
                  <InputGroup key={src} source={src} entries={entries} />
                ))}
              </div>
          }
        </div>

        {/* ── DIVIDER ── */}
        <div style={{ background: 'var(--line)' }} />

        {/* ── RIGHT: Outcomes ── */}
        <div style={{ padding: '16px 16px', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 0 }}>
          <div style={{ marginBottom: 14 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 3 }}>
              <span style={{ fontSize: 13.5, fontWeight: 700, color: 'var(--ink)' }}>Possible Outcomes</span>
              <span style={{
                fontSize: 11, padding: '2px 8px', borderRadius: 10,
                background: '#fce7f3', color: '#9d174d', fontWeight: 600,
              }}>{endNodes.length}</span>
            </div>
            <div style={{ fontSize: 11.5, color: 'var(--muted)', lineHeight: 1.5 }}>
              Terminal states this DLP can reach after processing a claim through the decision tree.
            </div>
          </div>

          {outcomeMap.size === 0
            ? <Empty text="No end nodes found in this flow." />
            : <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {[...outcomeMap.values()].map(({ rule, nodes }) => (
                  <OutcomeGroup
                    key={rule.label}
                    label={rule.label} icon={rule.icon}
                    color={rule.color} bg={rule.bg} border={rule.border}
                    nodes={nodes}
                  />
                ))}
              </div>
          }
        </div>

      </div>
    </div>
  );
}
