import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Panel, PanelGroup, PanelResizeHandle } from 'react-resizable-panels';
import ProcedureFlowPane from '../components/ProcedureFlowPane';
import type { FlowDoc, FlowNode } from '../types';

// ── Node details right panel ─────────────────────────────────────────────────

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div style={{ marginBottom: 14 }}>
      <div style={{ fontSize: 11, fontWeight: 600, color: '#94a3b8', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 4 }}>
        {label}
      </div>
      <div style={{ color: '#334155', fontSize: 13 }}>{children}</div>
    </div>
  );
}

const TYPE_STYLE: Record<string, { background: string; color: string }> = {
  start:    { background: '#dcfce7', color: '#15803d' },
  action:   { background: '#dbeafe', color: '#1d4ed8' },
  decision: { background: '#fef3c7', color: '#b45309' },
  end:      { background: '#fee2e2', color: '#b91c1c' },
};

function NodeDetailsPanel({ node, allNodes, onSelect }: { node: FlowNode | null; allNodes: FlowNode[]; onSelect?: (id: string) => void }) {
  if (!node) {
    return (
      <div style={{ padding: 24, color: '#94a3b8', fontSize: 13, height: '100%', background: 'white', borderLeft: '1px solid #e2e8f0', boxSizing: 'border-box' }}>
        Click a step in the flowchart to see its details.
      </div>
    );
  }

  const ts = TYPE_STYLE[node.type] ?? { background: '#f1f5f9', color: '#475569' };

  // a clickable node reference — navigates the right panel to that node
  const NodeLink = ({ id, missingLabel }: { id?: string; missingLabel?: string }) => {
    if (!id) return <span style={{ color: '#94a3b8' }}>{missingLabel ?? '(no target)'}</span>;
    const t = allNodes.find(n => n.id === id);
    return (
      <span onClick={() => onSelect?.(id)} title={`Go to ${id}`}
        style={{ cursor: 'pointer', color: '#1d4ed8', fontWeight: 600, borderBottom: '1px dashed #93c5fd' }}>
        {t ? t.label : id}{t ? '' : ' (outside this view)'}
      </span>
    );
  };
  // nodes that flow INTO this one (inbound edges)
  const inbound = allNodes.filter(n =>
    (n.outputs ?? []).some(o => o.target_node === node!.id) || n.next === node!.id);

  return (
    <div style={{ height: '100%', overflow: 'auto', padding: '16px 20px', fontSize: 13, background: 'white', borderLeft: '1px solid #e2e8f0', boxSizing: 'border-box' }}>
      {/* Type badge + label */}
      <div style={{ marginBottom: 16 }}>
        <span style={{ ...ts, padding: '3px 11px', borderRadius: 999, fontWeight: 700, fontSize: 11, display: 'inline-block', marginBottom: 10 }}>
          {node.type.toUpperCase()}
        </span>
        <div style={{ fontWeight: 700, fontSize: 16, color: '#0f172a', lineHeight: 1.4 }}>{node.label}</div>
        {node.description && (
          <div style={{ color: '#64748b', marginTop: 8, lineHeight: 1.6 }}>{node.description}</div>
        )}
        {node.applicability && node.applicability.length > 0 && (
          <div style={{ marginTop: 12 }}>
            <div style={{ fontSize: 10, fontWeight: 700, textTransform: 'uppercase', letterSpacing: 0.05,
                          color: '#94a3b8', marginBottom: 6 }}>Applies to</div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {node.applicability.map((a, i) => {
                // kind → colour: exclude = red (⊘), restrict = amber (▲), scope_to = violet (◆).
                const st = a.kind === 'restrict' ? { bg: '#fef3c7', fg: '#92400e', mark: '▲' }
                  : a.kind === 'scope_to' ? { bg: '#ede9fe', fg: '#6d28d9', mark: '◆' }
                  : { bg: '#fee2e2', fg: '#b91c1c', mark: '⊘' };
                return (
                  <span key={i} title={`${a.kind}: ${a.raw}`}
                        style={{ display: 'inline-flex', alignItems: 'center', gap: 5, background: st.bg,
                                 color: st.fg, padding: '3px 9px', borderRadius: 6, fontSize: 11.5,
                                 fontWeight: 600, lineHeight: 1.4 }}>
                    <span style={{ fontSize: 11 }}>{st.mark}</span>{a.raw}
                  </span>
                );
              })}
            </div>
          </div>
        )}
      </div>

      <hr style={{ border: 'none', borderTop: '1px solid #e2e8f0', margin: '14px 0' }} />

      <Field label="ID">
        <code style={{ fontSize: 11, color: '#475569', background: '#f8fafc', padding: '2px 6px', borderRadius: 4 }}>{node.id}</code>
        {(node.level === 'claim' || node.level === 'line') && (
          <span style={{
            marginLeft: 6, fontSize: 10, fontWeight: 700, padding: '1px 6px', borderRadius: 4,
            background: node.level === 'claim' ? '#e0e7ff' : '#ccfbf1',
            color: node.level === 'claim' ? '#3730a3' : '#0f766e',
          }}>{node.level}</span>
        )}
      </Field>

      {node.action && (
        <Field label="Action tool">
          <code style={{ fontSize: 12 }}>{node.action.tool}</code>
        </Field>
      )}

      {node.validation && (
        <Field label="Validation expression">
          <code style={{ fontSize: 11, background: '#f8fafc', border: '1px solid #e2e8f0', padding: '6px 10px', borderRadius: 6, display: 'block', whiteSpace: 'pre-wrap', lineHeight: 1.5 }}>
            {node.validation}
          </code>
        </Field>
      )}

      {node.inputs && node.inputs.length > 0 && (
        <Field label={`Data it reads (${node.inputs.length})`}>
          {node.inputs.map((inp, i) => (
            <div key={i} style={{ marginBottom: 6, padding: '8px 10px', background: '#f8fafc', borderRadius: 6, borderLeft: '3px solid #cbd5e1' }}>
              <div style={{ fontWeight: 600, fontSize: 12 }}>{inp.variable}</div>
              <div style={{ color: '#64748b', fontSize: 11, marginTop: 2 }}>
                from {inp.data_model_source}{inp.data_model_variable ? ` · ${inp.data_model_variable}` : ''}
              </div>
            </div>
          ))}
        </Field>
      )}

      <Field label={`Comes from (${inbound.length})`}>
        {inbound.length === 0 ? (
          <span style={{ color: '#94a3b8', fontSize: 12 }}>{node.type === 'start' ? '(start — no inbound)' : '(none in this view)'}</span>
        ) : inbound.map((n, i) => {
          const via = (n.outputs ?? []).find(o => o.target_node === node!.id)?.condition;
          return (
            <div key={i} style={{ marginBottom: 6, padding: '8px 10px', background: '#eff6ff', borderRadius: 6, borderLeft: '3px solid #93c5fd' }}>
              <div style={{ fontSize: 12 }}>⬑ <NodeLink id={n.id} /></div>
              {via && <div style={{ color: '#64748b', fontSize: 11, marginTop: 2 }}>via "{via}"</div>}
            </div>
          );
        })}
      </Field>

      {node.outputs && node.outputs.length > 0 && (
        <Field label={`Goes to — branches (${node.outputs.length})`}>
          {node.outputs.map((out, i) => (
            <div key={i} style={{ marginBottom: 8, padding: '8px 10px', background: '#fffbeb', borderRadius: 6, borderLeft: '3px solid #fbbf24' }}>
              <div style={{ fontWeight: 600, fontSize: 12 }}>{out.condition}</div>
              <div style={{ fontSize: 11, marginTop: 3 }}>→ <NodeLink id={out.target_node} missingLabel="(no target — cross-task, resolved by assembler)" /></div>
            </div>
          ))}
        </Field>
      )}

      {node._calls && (
        <Field label="Sub task call">
          <span style={{
            display: 'inline-flex', alignItems: 'center', gap: 6,
            background: '#ede9fe', color: '#6d28d9',
            padding: '4px 10px', borderRadius: 6, fontSize: 12, fontWeight: 600,
          }}>↩ {node._calls}</span>
        </Field>
      )}

      {node._task_return && (
        <Field label="Returns to">
          <span style={{ fontSize: 13 }}>↩ <NodeLink id={node.next} missingLabel="(resume point)" /></span>
        </Field>
      )}

      {node.call_ref && (
        <Field label="Unresolved call (pre-assembly artifact)">
          <span style={{
            display: 'inline-flex', alignItems: 'center', gap: 6,
            background: '#fff7ed', color: '#c2410c',
            padding: '4px 10px', borderRadius: 6, fontSize: 12, fontWeight: 600,
          }}>→ {node.call_ref}</span>
        </Field>
      )}

      {node.next && !node._calls && !node.call_ref && !node._task_return && (
        <Field label="Goes to — next">
          <span style={{ fontSize: 13 }}>→ <NodeLink id={node.next} /></span>
        </Field>
      )}

      {node.end_kind && (
        <Field label="End kind">
          <span style={{
            padding: '2px 8px', borderRadius: 999, fontSize: 11, fontWeight: 600,
            background: node.end_kind === 'deny' ? '#fee2e2'
              : node.end_kind === 'handoff' ? '#f3e8ff'
              : node.end_kind === 'route' ? '#e0e7ff'
              : '#dcfce7',
            color: node.end_kind === 'deny' ? '#b91c1c'
              : node.end_kind === 'handoff' ? '#7c3aed'
              : node.end_kind === 'route' ? '#3730a3'
              : '#15803d',
          }}>{node.end_kind}</span>
        </Field>
      )}

      {node.rule_ref && <Field label="Rule reference">{node.rule_ref}</Field>}

      {node.source && (
        <Field label="Source">
          {node.source.section && <div>{node.source.section}</div>}
          {node.source.page && <div style={{ color: '#94a3b8', fontSize: 11, marginTop: 2 }}>p.{node.source.page}</div>}
          {node.source.confidence && (
            <div style={{ color: '#94a3b8', fontSize: 11 }}>confidence: {node.source.confidence}</div>
          )}
        </Field>
      )}

      {node.review_state && (
        <Field label="Review state">
          <span style={{
            padding: '2px 8px', borderRadius: 999, fontSize: 11, fontWeight: 600,
            background: node.review_state === 'accepted' ? '#dcfce7' : node.review_state === 'rejected' ? '#fee2e2' : '#f1f5f9',
            color: node.review_state === 'accepted' ? '#15803d' : node.review_state === 'rejected' ? '#b91c1c' : '#475569',
          }}>{node.review_state}</span>
        </Field>
      )}
    </div>
  );
}

// ── Main page ────────────────────────────────────────────────────────────────

export default function StandaloneFlow() {
  const [params] = useSearchParams();
  const url = params.get('url');
  const [flow, setFlow] = useState<FlowDoc | null>(null);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!url) { setError('Missing ?url= parameter — pass the sandbox flow_doc endpoint URL.'); return; }
    fetch(url)
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status} from ${url}`); return r.json(); })
      .then(setFlow)
      .catch(e => setError(String(e)));
  }, [url]);

  if (error) {
    return (
      <div style={{ padding: 32, fontFamily: 'system-ui', color: '#b91c1c' }}>
        <b>Could not load flow</b><br />{error}
      </div>
    );
  }
  if (!flow) {
    return <div style={{ padding: 32, fontFamily: 'system-ui', color: '#64748b' }}>Loading flow…</div>;
  }

  const activeNode = flow.nodes.find(n => n.id === selectedNodeId) ?? null;
  const nodeCount = flow.nodes.length;
  const actions = flow.nodes.filter(n => n.type === 'action').length;
  const decisions = flow.nodes.filter(n => n.type === 'decision').length;
  const ends = flow.nodes.filter(n => n.type === 'end').length;

  return (
    <div style={{ height: '100%', display: 'flex', flexDirection: 'column', background: '#f8f9fc' }}>
      {/* Compact header */}
      <div style={{
        padding: '8px 16px',
        borderBottom: '1px solid #e2e8f0',
        display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0,
        background: 'white', fontSize: 12,
      }}>
        <span style={{ fontWeight: 700, fontSize: 14, color: '#0f172a' }}>{flow.dlp_name || flow.dlp_id}</span>
        <span style={{ color: '#94a3b8' }}>·</span>
        <span style={{ color: '#64748b', flex: 1, minWidth: 0, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{flow.title}</span>
        <span style={{ color: '#94a3b8', fontSize: 11, flexShrink: 0 }}>
          {nodeCount} nodes · {actions} action · {decisions} decision · {ends} end
          {flow.region && flow.region !== 'all markets' ? ` · ${flow.region}` : ''}
        </span>
      </div>

      {/* Two-pane: left = flow, right = node details */}
      <PanelGroup direction="horizontal" style={{ flex: 1, minHeight: 0 }}>
        <Panel defaultSize={62} minSize={35}>
          <ProcedureFlowPane
            flow={flow}
            selectedNodeId={selectedNodeId ?? undefined}
            onNodeClick={id => setSelectedNodeId(prev => prev === id ? null : id)}
            showNeedsWiring={false}
          />
        </Panel>
        <PanelResizeHandle style={{ width: 5, background: '#e2e8f0', cursor: 'col-resize', flexShrink: 0 }} />
        <Panel defaultSize={38} minSize={22}>
          <NodeDetailsPanel node={activeNode} allNodes={flow.nodes} onSelect={setSelectedNodeId} />
        </Panel>
      </PanelGroup>
    </div>
  );
}
