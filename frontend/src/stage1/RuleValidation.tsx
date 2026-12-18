import { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, Save, History as HistoryIcon,
         ChevronsDown, ChevronsUp, Search, Undo2, Plus, Trash2, Sparkles } from 'lucide-react';
import ProcedureFlowPane from '../components/ProcedureFlowPane';
import type { AuditEntry, FlowDoc, FlowInput, FlowNode, FlowOutput, NodeType, ReviewState } from '../types';
import { api } from '../api';

// Defined-selection dictionaries the dropdowns pick from
const NODE_TYPES: NodeType[] = ['start', 'decision', 'action', 'end'];
const TOOLS = [
  'cigna_check',
  'lookup_member_auths',
  'auth_exception_lookup',
  'referral_match',
  'link_referral',
  'route_or_deny',
  'declare_complete',
];

// Color dot per node type for at-a-glance scanning in the rule list.
const TYPE_DOT: Record<string, string> = {
  decision: '#dcb800', action: '#0b5ed7', start: '#003B71', end: '#0f7b3a',
};

interface Props {
  flow: FlowDoc;
  onBack: () => void;
  onNext: () => void;
  onFlowChanged: (flow: FlowDoc) => void;
  reviewer: string;
  selectedNodeId?: string | null;
  onSelectNode?: (id: string) => void;
  onNavigateToNode?: (id: string) => void;
  showNeedsWiring?: boolean;
}

type SubTab = 'json' | 'flow';

export default function RuleValidation({
  flow, onBack, onNext, onFlowChanged, reviewer, selectedNodeId, onSelectNode, onNavigateToNode,
  showNeedsWiring = true,
}: Props) {
  const [sub, setSub] = useState<SubTab>('json');
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const rowRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const [filterText, setFilterText] = useState('');
  const [filterType, setFilterType] = useState<'all' | 'decision' | 'action'>('all');
  const [filterStatus, setFilterStatus] = useState<'all' | 'pending' | 'accepted' | 'edited' | 'rejected' | 'needs_wiring'>('all');
  const [showAdd, setShowAdd] = useState(false);
  const [addType, setAddType] = useState<NodeType>('decision');
  const [addLabel, setAddLabel] = useState('');
  const [addDesc, setAddDesc] = useState('');
  const [addBusy, setAddBusy] = useState(false);

  async function createNode() {
    const slug = addLabel.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 40) || 'node';
    const existing = new Set(flow.nodes.map(n => n.id));
    let uid = `${addType}_${slug}`;
    for (let i = 2; existing.has(uid); i++) uid = `${addType}_${slug}_${i}`;
    const node: Partial<FlowNode> = {
      id: uid, type: addType, label: addLabel.trim() || 'New node',
      description: addDesc.trim() || undefined, x: 400, y: 0, review_state: 'pending',
      ...(addType === 'decision' ? { inputs: [], outputs: [], validation: '' }
        : addType === 'action' ? { inputs: [], next: '' }
        : addType === 'start' ? { next: '' } : {}),
    };
    setAddBusy(true);
    try {
      const updated = await api.addNode(flow.dlp_id, node, reviewer);
      onFlowChanged(updated);
      setShowAdd(false); setAddLabel(''); setAddDesc('');
      onSelectNode?.(uid);
    } finally {
      setAddBusy(false);
    }
  }

  // List of nodes that are review-eligible (decision + action only)
  const editableNodes = useMemo(
    () => flow.nodes.filter(n => n.type === 'decision' || n.type === 'action'),
    [flow.nodes],
  );

  // Filter → the rows actually shown, so a reviewer can narrow 100+ rules fast.
  const visibleNodes = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    return editableNodes.filter(n => {
      if (filterType !== 'all' && n.type !== filterType) return false;
      if (filterStatus === 'needs_wiring') { if (!n.needs_wiring) return false; }
      else if (filterStatus !== 'all' && (n.review_state || 'accepted') !== filterStatus) return false;
      if (q && !(n.label.toLowerCase().includes(q) || n.id.toLowerCase().includes(q))) return false;
      return true;
    });
  }, [editableNodes, filterText, filterType, filterStatus]);

  // Sequential flow order (DFS from start). A decision keeps its MAIN continuation on the same
  // level (so the trunk doesn't keep indenting) and nests only the true side branches one level
  // under it. The "main continuation" is the output that reaches the most nodes (i.e. leads back
  // into the spine); the rest are side branches. Each row also carries `via` — the branch
  // condition (Yes/No/…) that routed to it from its parent decision.
  const orderedAll = useMemo(() => {
    const byId = new Map(flow.nodes.map(n => [n.id, n]));

    // forward-reachable node count (cycle-safe, memoised) — used to pick a decision's primary branch
    const reachCache = new Map<string, number>();
    const reachCount = (id: string): number => {
      if (reachCache.has(id)) return reachCache.get(id)!;
      const seen = new Set<string>();
      const stack = [id];
      while (stack.length) {
        const x = stack.pop()!;
        if (seen.has(x)) continue;
        seen.add(x);
        const nx = byId.get(x);
        if (!nx) continue;
        if (nx.type === 'decision' && nx.outputs) for (const o of nx.outputs) stack.push(o.target_node);
        else if (nx.next) stack.push(nx.next);
      }
      reachCache.set(id, seen.size);
      return seen.size;
    };

    const visited = new Set<string>();
    const out: { node: FlowNode; depth: number; via?: string }[] = [];
    const start = flow.nodes.find(n => n.type === 'start') || flow.nodes[0];
    const visit = (id: string | undefined, depth: number, via?: string) => {
      if (!id || visited.has(id)) return;
      const n = byId.get(id);
      if (!n) return;
      visited.add(id);
      out.push({ node: n, depth, via });
      if (n.type === 'decision' && n.outputs && n.outputs.length) {
        // primary continuation = output that reaches the most nodes → stays flat; others nest +1
        let primaryIdx = 0, best = -1;
        n.outputs.forEach((o, i) => { const c = reachCount(o.target_node); if (c > best) { best = c; primaryIdx = i; } });
        n.outputs.forEach((o, i) =>
          visit(o.target_node, i === primaryIdx ? depth : depth + 1, o.label || o.condition));
      } else if (n.next) {
        visit(n.next, depth);                                  // linear → same level, no branch label
      }
    };
    if (start) visit(start.id, 0);
    for (const n of flow.nodes) if (!visited.has(n.id)) { out.push({ node: n, depth: 0 }); visited.add(n.id); }
    return out;
  }, [flow.nodes]);

  const visibleIds = useMemo(() => new Set(visibleNodes.map(n => n.id)), [visibleNodes]);
  // Reviewable rows (decision + action) in flow order, carrying nesting depth, filtered.
  const orderedRows = useMemo(
    () => orderedAll.filter(r => (r.node.type === 'decision' || r.node.type === 'action') && visibleIds.has(r.node.id)),
    [orderedAll, visibleIds],
  );

  const expandedCount = useMemo(
    () => visibleNodes.filter(n => open[n.id]).length,
    [visibleNodes, open],
  );
  const allExpanded  = visibleNodes.length > 0 && expandedCount === visibleNodes.length;
  const allCollapsed = expandedCount === 0;

  function expandAll()   { setOpen(s => { const o = { ...s }; visibleNodes.forEach(n => { o[n.id] = true; }); return o; }); }
  function collapseAll() { setOpen(s => { const o = { ...s }; visibleNodes.forEach(n => { o[n.id] = false; }); return o; }); }

  // When the parent selects a node (e.g., user clicked one on the flow), open + scroll its
  // accordion into view — and auto-collapse the node we just navigated off, so only the
  // current node stays expanded as you move between them.
  const prevSelRef = useRef<string | null>(null);
  useEffect(() => {
    if (!selectedNodeId) { prevSelRef.current = null; return; }
    setOpen(s => {
      const next = { ...s };
      const prev = prevSelRef.current;
      if (prev && prev !== selectedNodeId) next[prev] = false;
      next[selectedNodeId] = true;
      return next;
    });
    prevSelRef.current = selectedNodeId;
    setSub('json');
    const el = rowRefs.current[selectedNodeId];
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [selectedNodeId]);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div style={{
        display: 'flex', alignItems: 'center', gap: 8,
        padding: '8px 18px',
        borderBottom: '1px solid var(--line)',
        background: '#fff',
        flexShrink: 0,
        minWidth: 0,
      }}>
        {/* Sub-tabs on the left */}
        <div style={{
          display: 'flex', gap: 6,
          minWidth: 0, overflowX: 'auto',
          flexShrink: 1,
        }}>
          <button
            className={`pane-tab ${sub === 'json' ? 'selected' : ''}`}
            style={{ whiteSpace: 'nowrap' }}
            onClick={() => setSub('json')}
          >JSON Editor</button>
          <button
            className={`pane-tab ${sub === 'flow' ? 'selected' : ''}`}
            style={{ whiteSpace: 'nowrap' }}
            onClick={() => setSub('flow')}
          >Inferred Flow</button>
        </div>

        {/* Right-aligned toolbar on JSON Editor only */}
        {sub === 'json' && (
          <div style={{
            marginLeft: 'auto',
            display: 'flex', alignItems: 'center', gap: 8,
            flexShrink: 0,
          }}>
            <span style={{ fontSize: 12, color: 'var(--muted)', whiteSpace: 'nowrap' }}>
              <strong style={{ color: 'var(--ink)' }}>{visibleNodes.length}</strong>
              {visibleNodes.length !== editableNodes.length && <> of {editableNodes.length}</>} rule{editableNodes.length === 1 ? '' : 's'}
              {' · '}
              <strong style={{ color: 'var(--brand-deep)' }}>{expandedCount}</strong> expanded
            </span>
            <button
              className="btn"
              disabled={allCollapsed}
              onClick={collapseAll}
              style={{
                padding: '5px 10px', fontSize: 12,
                display: 'inline-flex', alignItems: 'center', gap: 4,
                opacity: allCollapsed ? 0.5 : 1,
                whiteSpace: 'nowrap',
              }}
              title="Collapse every rule"
            >
              <ChevronsUp size={13} /> Collapse all
            </button>
            <button
              className="btn solid-blue"
              disabled={allExpanded}
              onClick={expandAll}
              style={{
                padding: '5px 10px', fontSize: 12,
                display: 'inline-flex', alignItems: 'center', gap: 4,
                opacity: allExpanded ? 0.5 : 1,
                whiteSpace: 'nowrap',
              }}
              title="Expand every rule"
            >
              <ChevronsDown size={13} /> Expand all
            </button>
            <button
              className={`btn ${showAdd ? 'solid-blue' : ''}`}
              onClick={() => setShowAdd(v => !v)}
              style={{ padding: '5px 10px', fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 4, whiteSpace: 'nowrap' }}
              title="Add a new node to this DLP"
            >
              <Plus size={13} /> Add node
            </button>
          </div>
        )}
      </div>

      {sub === 'json' && showAdd && (
        <div style={{ display: 'flex', alignItems: 'flex-end', gap: 8, padding: '10px 18px',
                      borderBottom: '1px solid var(--line)', background: '#f4f7fb', flexShrink: 0, flexWrap: 'wrap' }}>
          <label style={{ fontSize: 11.5, color: 'var(--muted)' }}>Type
            <select value={addType} onChange={e => setAddType(e.target.value as NodeType)} style={{ ...cellStyle, display: 'block', minWidth: 110 }}>
              {NODE_TYPES.map(t => <option key={t} value={t}>{t}</option>)}
            </select>
          </label>
          <label style={{ fontSize: 11.5, color: 'var(--muted)', flex: 1, minWidth: 180 }}>Label
            <input value={addLabel} onChange={e => setAddLabel(e.target.value)} placeholder="Node label" style={{ ...cellStyle, display: 'block' }} />
          </label>
          <label style={{ fontSize: 11.5, color: 'var(--muted)', flex: 2, minWidth: 220 }}>Description
            <input value={addDesc} onChange={e => setAddDesc(e.target.value)} placeholder="What this node does" style={{ ...cellStyle, display: 'block' }} />
          </label>
          <button className="btn solid-blue" disabled={addBusy || !addLabel.trim()} onClick={createNode}
                  style={{ padding: '6px 12px', fontSize: 12 }}>{addBusy ? 'Adding…' : 'Create (pending)'}</button>
          <button className="btn" onClick={() => setShowAdd(false)} style={{ padding: '6px 12px', fontSize: 12 }}>Cancel</button>
          <div style={{ flexBasis: '100%', fontSize: 11, color: 'var(--muted)' }}>
            New node is created as <strong>pending</strong> and unwired — set its inputs / branches / next and accept it in its row below.
          </div>
        </div>
      )}

      {sub === 'json' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 18px',
                      borderBottom: '1px solid var(--line)', background: '#fafbfd', flexShrink: 0, flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, border: '1px solid var(--line)',
                        borderRadius: 6, padding: '4px 8px', background: '#fff' }}>
            <Search size={13} color="var(--muted)" />
            <input value={filterText} onChange={e => setFilterText(e.target.value)} placeholder="Filter rules…"
                   style={{ border: 0, outline: 0, fontSize: 13, width: 150, background: 'transparent' }} />
          </div>
          <select value={filterType} onChange={e => setFilterType(e.target.value as typeof filterType)} style={filterSelectStyle}>
            <option value="all">All types</option>
            <option value="decision">Decisions</option>
            <option value="action">Actions</option>
          </select>
          <select value={filterStatus} onChange={e => setFilterStatus(e.target.value as typeof filterStatus)} style={filterSelectStyle}>
            <option value="all">All statuses</option>
            <option value="pending">Pending</option>
            <option value="accepted">Accepted</option>
            <option value="edited">Edited</option>
            <option value="rejected">Rejected</option>
            <option value="needs_wiring">Needs wiring</option>
          </select>
          {(filterText || filterType !== 'all' || filterStatus !== 'all') && (
            <button className="btn ghost" style={{ padding: '4px 10px', fontSize: 12 }}
                    onClick={() => { setFilterText(''); setFilterType('all'); setFilterStatus('all'); }}>
              Clear
            </button>
          )}
        </div>
      )}

      <div style={{ flex: 1, overflowY: 'auto', minHeight: 0 }}>
        {sub === 'json' ? (
          <div>
            {orderedRows.map(({ node: n, depth, via }) => (
              <div key={n.id} ref={el => { rowRefs.current[n.id] = el; }}>
                <NodeRow
                  node={n}
                  depth={depth}
                  via={via}
                  flow={flow}
                  reviewer={reviewer}
                  open={!!open[n.id]}
                  selected={selectedNodeId === n.id}
                  showNeedsWiring={showNeedsWiring}
                  onToggle={() => {
                    setOpen(s => ({ ...s, [n.id]: !s[n.id] }));
                    onSelectNode?.(n.id);
                  }}
                  onFlowChanged={onFlowChanged}
                  onNavigateToNode={onNavigateToNode}
                />
              </div>
            ))}
            {orderedRows.length === 0 && (
              <div style={{ padding: 30, textAlign: 'center', color: 'var(--muted)', fontSize: 13 }}>
                No rules match the filter.
              </div>
            )}
          </div>
        ) : (
          <div style={{ height: '100%', minHeight: 360 }}>
            <ProcedureFlowPane
              flow={flow}
              fitView
              showHints={false}
              selectedNodeId={selectedNodeId || undefined}
              onNodeClick={onSelectNode}
              showNeedsWiring={showNeedsWiring}
            />
          </div>
        )}
      </div>

      <div style={{ borderTop: '1px solid var(--line)', padding: '12px 18px', display: 'flex', gap: 10, justifyContent: 'flex-end' }}>
        <button className="btn" onClick={onBack}>‹ Back</button>
        <button className="btn solid-blue" onClick={onNext}>Save &amp; Next ›</button>
      </div>
    </div>
  );
}

interface NodeRowProps {
  node: FlowNode;
  depth?: number;
  via?: string;
  flow: FlowDoc;
  reviewer: string;
  open: boolean;
  selected?: boolean;
  onToggle: () => void;
  onFlowChanged: (flow: FlowDoc) => void;
  onNavigateToNode?: (id: string) => void;
  showNeedsWiring?: boolean;
}

function NodeRow({ node, depth = 0, via, flow, reviewer, open, selected, onToggle, onFlowChanged, onNavigateToNode, showNeedsWiring = true }: NodeRowProps) {
  const [label, setLabel] = useState(node.label);
  const [description, setDescription] = useState(node.description || '');
  const [validation, setValidation] = useState(node.validation || '');
  const [reviewState, setReviewState] = useState<ReviewState>(node.review_state || 'pending');
  const [nodeType, setNodeType] = useState<NodeType>(node.type);
  const [tool, setTool] = useState<string>(node.action?.tool || '');
  const [inputs, setInputs] = useState<FlowInput[]>(() => (node.inputs || []).map(i => ({ ...i })));
  const [outputs, setOutputs] = useState<FlowOutput[]>(() => (node.outputs || []).map(o => ({ ...o })));
  const [nextId, setNextId] = useState<string>(node.next || '');
  const [saving, setSaving] = useState(false);
  const [savedFlash, setSavedFlash] = useState(false);
  const [undoing, setUndoing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [addInSrc, setAddInSrc] = useState('');     // "Add input node": chosen source node id
  const [addInCond, setAddInCond] = useState('');   // condition/branch label (when source is a decision)
  const [inboundBusy, setInboundBusy] = useState(false);
  const [plainRule, setPlainRule] = useState('');
  const [genBusy, setGenBusy] = useState(false);
  const [genInfo, setGenInfo] = useState<{ explanation?: string; warnings?: string[]; used_llm?: boolean; valid?: boolean } | null>(null);

  const inputsJson  = JSON.stringify(inputs);
  const outputsJson = JSON.stringify(outputs);
  const origInputsJson  = JSON.stringify((node.inputs || []).map(i => ({ ...i })));
  const origOutputsJson = JSON.stringify((node.outputs || []).map(o => ({ ...o })));
  const allNodeIds = useMemo(() => flow.nodes.map(n => n.id), [flow.nodes]);
  // Target/next/source selectors show the human node NAME (option value stays the id, which is what
  // the flow stores) — a claims reviewer reads names, not ids.
  const nodeLabel = (id: string) => flow.nodes.find(n => n.id === id)?.label ?? id;
  // Inbound (previous) nodes: any node whose decision output target_node or action/start `next` points here.
  const inboundNodes = useMemo(
    () => flow.nodes
      .filter(n => n.type === 'decision'
        ? (n.outputs || []).some(o => o.target_node === node.id)
        : n.next === node.id)
      .map(n => ({
        id: n.id,
        label: n.label,
        type: n.type,
        conditions: (n.outputs || []).filter(o => o.target_node === node.id).map(o => o.condition),
      })),
    [flow.nodes, node.id]);

  const lastEdit = useMemo<AuditEntry | null>(() => {
    const entries = (flow.audit_trail || []).filter(e => e.node_id === node.id && (e.action === 'Edited' || e.action === 'Reverted'));
    return entries.length ? entries[entries.length - 1] : null;
  }, [flow, node.id]);

  // Content fields only (exclude review_state) — used to auto-mark the node as edited.
  const contentDirty = label !== node.label
             || description !== (node.description || '')
             || validation !== (node.validation || '')
             || nodeType !== node.type
             || tool !== (node.action?.tool || '')
             || inputsJson !== origInputsJson
             || outputsJson !== origOutputsJson
             || nextId !== (node.next || '');
  const dirty = contentDirty || reviewState !== (node.review_state || 'pending');

  // Any change to a content field auto-flips the review state pending/accepted -> edited (live in
  // the pill + dropdown, persisted on Save). A manual 'rejected' is never overridden.
  useEffect(() => {
    if (contentDirty && (reviewState === 'accepted' || reviewState === 'pending')) setReviewState('edited');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [contentDirty]);

  // Re-sync local field state when the SAVED node changes on the server (after Save / Undo /
  // external refresh) — without clobbering in-progress local typing (which doesn't change `node`).
  const syncedRef = useRef({ label: node.label, description: node.description || '', validation: node.validation || '',
                             reviewState: node.review_state || 'pending', nodeType: node.type, tool: node.action?.tool || '',
                             inputs: origInputsJson, outputs: origOutputsJson, next: node.next || '' });
  useEffect(() => {
    const s = syncedRef.current;
    const curInputs = JSON.stringify((node.inputs || []).map(i => ({ ...i })));
    const curOutputs = JSON.stringify((node.outputs || []).map(o => ({ ...o })));
    const serverChanged = s.label !== node.label
      || s.description !== (node.description || '')
      || s.validation !== (node.validation || '')
      || s.reviewState !== (node.review_state || 'pending')
      || s.nodeType !== node.type
      || s.tool !== (node.action?.tool || '')
      || s.inputs !== curInputs
      || s.outputs !== curOutputs
      || s.next !== (node.next || '');
    if (!serverChanged) return;
    setLabel(node.label);
    setDescription(node.description || '');
    setValidation(node.validation || '');
    setReviewState(node.review_state || 'pending');
    setNodeType(node.type);
    setTool(node.action?.tool || '');
    setInputs((node.inputs || []).map(i => ({ ...i })));
    setOutputs((node.outputs || []).map(o => ({ ...o })));
    setNextId(node.next || '');
    syncedRef.current = { label: node.label, description: node.description || '', validation: node.validation || '',
                          reviewState: node.review_state || 'pending', nodeType: node.type, tool: node.action?.tool || '',
                          inputs: curInputs, outputs: curOutputs, next: node.next || '' };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node]);

  // Undo is available when the node has a saved Edit batch that hasn't been reverted yet
  // (mirrors the backend's selection rule). Works after reload because it reads the audit trail.
  const canUndo = useMemo(() => {
    const audit = flow.audit_trail || [];
    const mine = audit.filter(e => e.node_id === node.id);
    const undone = new Set(mine.filter(e => e.action === 'Reverted' && e.edit_batch).map(e => e.edit_batch));
    const editedBatches = new Set(mine.filter(e => e.action === 'Edited' && e.edit_batch).map(e => e.edit_batch));
    for (const b of editedBatches) if (!undone.has(b)) return true;
    const looseEdits   = mine.filter(e => e.action === 'Edited'   && !e.edit_batch).length;
    const looseReverts = mine.filter(e => e.action === 'Reverted' && !e.edit_batch).length;
    return looseEdits > looseReverts;
  }, [flow, node.id]);

  async function undo() {
    setUndoing(true);
    try {
      const updated = await api.undoNode(flow.dlp_id, node.id, reviewer);
      onFlowChanged(updated);
    } finally {
      setUndoing(false);
    }
  }

  async function save() {
    if (!dirty) return;
    setSaving(true);
    // One batch id per Save so Undo can revert all of this Save's field-edits together.
    const batch = (typeof crypto !== 'undefined' && crypto.randomUUID)
      ? crypto.randomUUID()
      : `b-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    try {
      let updated = flow;
      if (label !== node.label) {
        updated = await api.editNode(flow.dlp_id, node.id, { field: 'label', value: label, user: reviewer, comment: 'Renamed node', edit_batch: batch });
      }
      if (description !== (node.description || '')) {
        updated = await api.editNode(flow.dlp_id, node.id, { field: 'description', value: description, user: reviewer, comment: 'Updated description', edit_batch: batch });
      }
      if (validation !== (node.validation || '')) {
        updated = await api.editNode(flow.dlp_id, node.id, { field: 'validation', value: validation, user: reviewer, comment: 'Updated validation rule', edit_batch: batch });
      }
      if (nodeType !== node.type) {
        updated = await api.editNode(flow.dlp_id, node.id, { field: 'type', value: nodeType, user: reviewer, comment: `Changed node type from ${node.type} to ${nodeType}`, edit_batch: batch });
      }
      if (tool !== (node.action?.tool || '')) {
        const newAction = { ...(node.action || {}), tool };
        updated = await api.editNode(flow.dlp_id, node.id, { field: 'action', value: newAction, user: reviewer, comment: `Changed action tool to ${tool}`, edit_batch: batch });
      }
      if (inputsJson !== origInputsJson) {
        updated = await api.editNode(flow.dlp_id, node.id, { field: 'inputs', value: inputs, user: reviewer, comment: 'Edited input variables', edit_batch: batch });
      }
      if (outputsJson !== origOutputsJson) {
        updated = await api.editNode(flow.dlp_id, node.id, { field: 'outputs', value: outputs, user: reviewer, comment: 'Edited output variables', edit_batch: batch });
      }
      if (nextId !== (node.next || '')) {
        updated = await api.editNode(flow.dlp_id, node.id, { field: 'next', value: nextId, user: reviewer, comment: 'Edited next target', edit_batch: batch });
      }
      if (reviewState !== (node.review_state || 'pending')) {
        updated = await api.editNode(flow.dlp_id, node.id, { field: 'review_state', value: reviewState, user: reviewer, comment: `Marked as ${reviewState}`, edit_batch: batch });
      }
      onFlowChanged(updated);
      setSavedFlash(true);
      setTimeout(() => setSavedFlash(false), 1400);
    } finally {
      setSaving(false);
    }
  }

  function reset() {
    setLabel(node.label);
    setDescription(node.description || '');
    setValidation(node.validation || '');
    setReviewState(node.review_state || 'pending');
    setNodeType(node.type);
    setTool(node.action?.tool || '');
    setInputs((node.inputs || []).map(i => ({ ...i })));
    setOutputs((node.outputs || []).map(o => ({ ...o })));
    setNextId(node.next || '');
  }

  async function deleteNode() {
    if (!confirm(`Delete node "${node.id}"? Inbound edges pointing to it will be removed. This writes to the DLP JSON.`)) return;
    setDeleting(true);
    try {
      const updated = await api.deleteNode(flow.dlp_id, node.id, reviewer);
      onFlowChanged(updated);
    } finally {
      setDeleting(false);
    }
  }

  // Add an INPUT node (inbound edge): wire the chosen SOURCE node to point at THIS node. An edge is
  // owned by its source, so this edits the source node's outputs (decision) or next (action/start).
  async function addInputNode() {
    const srcId = addInSrc;
    if (!srcId || srcId === node.id) return;
    const src = flow.nodes.find(n => n.id === srcId);
    if (!src) return;
    const batch = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : `b-${Date.now()}`;
    setInboundBusy(true);
    try {
      let updated = flow;
      if (src.type === 'decision') {
        const cond = addInCond.trim();
        if (!cond) { alert('Pick a branch condition for the decision source.'); setInboundBusy(false); return; }
        const exists = (src.outputs || []).some(o => o.target_node === node.id && o.condition === cond);
        if (exists) { setInboundBusy(false); return; }
        const newOutputs = [...(src.outputs || []), { condition: cond, target_node: node.id }];
        updated = await api.editNode(flow.dlp_id, srcId, { field: 'outputs', value: newOutputs, user: reviewer, comment: `Added inbound edge ${srcId}[${cond}] -> ${node.id}`, edit_batch: batch });
      } else {
        // action / start: single successor — adding here re-points its `next`.
        if (src.next && src.next !== node.id &&
            !confirm(`"${src.label || srcId}" already points to "${src.next}". Re-point its next to "${node.id}" instead?`)) {
          setInboundBusy(false); return;
        }
        updated = await api.editNode(flow.dlp_id, srcId, { field: 'next', value: node.id, user: reviewer, comment: `Re-pointed ${srcId}.next -> ${node.id}`, edit_batch: batch });
      }
      onFlowChanged(updated);
      setAddInSrc(''); setAddInCond('');
    } finally {
      setInboundBusy(false);
    }
  }

  // Remove an inbound edge: drop the matching output row (decision source) or clear next (action/start).
  async function removeInputNode(srcId: string, cond?: string) {
    const src = flow.nodes.find(n => n.id === srcId);
    if (!src) return;
    if (!confirm(`Remove the connection from "${src.label || srcId}" into "${node.id}"?`)) return;
    setInboundBusy(true);
    try {
      let updated;
      if (src.type === 'decision') {
        const newOutputs = (src.outputs || []).filter(o => !(o.target_node === node.id && (cond === undefined || o.condition === cond)));
        updated = await api.editNode(flow.dlp_id, srcId, { field: 'outputs', value: newOutputs, user: reviewer, comment: `Removed inbound edge ${srcId} -> ${node.id}` });
      } else {
        updated = await api.editNode(flow.dlp_id, srcId, { field: 'next', value: '', user: reviewer, comment: `Cleared ${srcId}.next (was ${node.id})` });
      }
      onFlowChanged(updated);
    } finally {
      setInboundBusy(false);
    }
  }

  // GenAI: turn the reviewer's plain-language rule into the node's executable `validation`
  // expression (scoped to the live inputs/conditions). Fills the textarea; the reviewer Saves.
  async function generateFormula() {
    setGenBusy(true);
    setGenInfo(null);
    try {
      const variables = inputs.map(i => i.variable).filter(Boolean);
      const conditions = outputs.map(o => o.condition).filter(Boolean);
      const r = await api.convertFormula(flow.dlp_id, node.id, plainRule, variables, conditions);
      if (r.expression) setValidation(r.expression);
      setGenInfo({ explanation: r.explanation, warnings: r.warnings, used_llm: r.used_llm, valid: r.valid });
    } finally {
      setGenBusy(false);
    }
  }

  const rowStyle = selected
    ? { background: 'linear-gradient(90deg, rgba(0,107,166,0.06), transparent 60%)', borderLeft: '3px solid #006BA6' }
    : undefined;

  return (
    <div className="accordion-row" style={rowStyle}>
      <div className="accordion-head" onClick={onToggle}
           style={{ paddingLeft: 18 + Math.min(depth, 6) * 20,
                    borderLeft: depth > 0 ? '2px solid var(--brand-soft)' : undefined }}>
        {open ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
        <span title={node.type} style={{ width: 9, height: 9, borderRadius: '50%', flexShrink: 0,
                                         background: TYPE_DOT[node.type] || '#999' }} />
        {via && (
          <span title={`Routed here via the "${via}" branch of the parent decision`}
                style={{ fontSize: 10.5, fontWeight: 700, color: 'var(--brand-deep)',
                         background: 'var(--brand-soft)', border: '1px solid #cfe0ee',
                         borderRadius: 999, padding: '1px 7px', whiteSpace: 'nowrap', flexShrink: 0 }}>
            {via}
          </span>
        )}
        <span style={{ fontWeight: 600 }}>{node.label}</span>
        <ReviewPill state={reviewState} />
        {node.needs_wiring && showNeedsWiring && (
          <span className="tag" style={{ background: '#fff3e0', color: '#b85c00', borderColor: '#ffd9a8' }}>needs wiring</span>
        )}
        {dirty && <span className="tag" style={{ background: '#fff3e0', color: '#b85c00' }}>unsaved</span>}
        {savedFlash && <span className="tag green">saved ✓</span>}
        {(node.source?.section || node.rule_ref) && (
          <span
            title="Where this node was extracted from in the source DLP. Open the DLP Document → Trace to source to highlight the region."
            style={{ marginLeft: 'auto', fontSize: 12, color: 'var(--muted)', display: 'inline-flex', alignItems: 'center', gap: 4, whiteSpace: 'nowrap' }}
          >
            <span style={{ fontSize: 11, fontWeight: 700, letterSpacing: 0.04, textTransform: 'uppercase' }}>Source:</span>
            {node.source?.section || node.rule_ref!.replace('§', 'Section ')}
            {node.source?.page ? ` · p.${node.source.page}` : ''}
          </span>
        )}
      </div>

      {open && (
        <div className="accordion-body">
          {lastEdit && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 12, padding: '6px 10px',
                          background: '#fff8ed', border: '1px solid #ffd9a8', borderRadius: 6,
                          fontSize: 12, color: '#7a3b00' }}>
              <HistoryIcon size={12} />
              Last edited by <strong>{lastEdit.user}</strong> on {formatTs(lastEdit.ts)}
              {lastEdit.field && <> — <code>{lastEdit.field}</code></>}
            </div>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, marginBottom: 12 }}>
            <Field label="Node Type">
              <select value={nodeType} onChange={e => setNodeType(e.target.value as NodeType)} style={selectStyle}>
                {NODE_TYPES.map(t => <option key={t} value={t}>{t}</option>)}
              </select>
            </Field>
            <Field label="Action / Tool">
              <select value={tool} onChange={e => setTool(e.target.value)} style={selectStyle}
                      disabled={nodeType !== 'action'}>
                <option value="">— (decision/start/end)</option>
                {TOOLS.map(t => <option key={t} value={t}>{t}</option>)}
              </select>
            </Field>
            <Field label="Label" value={label} onChange={setLabel} />
            <Field label="Review state">
              <select value={reviewState} onChange={e => setReviewState(e.target.value as ReviewState)}
                      style={selectStyle}>
                <option value="pending">pending</option>
                <option value="accepted">accepted</option>
                <option value="edited">edited</option>
                <option value="rejected">rejected</option>
              </select>
            </Field>
            <Field label="Description" full>
              <textarea value={description} onChange={e => setDescription(e.target.value)}
                        style={{ ...inputStyle, minHeight: 60, fontFamily: 'inherit', resize: 'vertical' }} />
            </Field>
          </div>

          <div className="section-label">Input variables</div>
          <table className="field-table">
            <thead>
              <tr><th>Variable</th><th>Data Model Variable</th><th>Data Model (Source)</th><th style={{ width: 36 }}></th></tr>
            </thead>
            <tbody>
              {inputs.map((inp, idx) => (
                <tr key={idx}>
                  <td><input style={cellStyle} value={inp.variable}
                             onChange={e => setInputs(arr => arr.map((x, i) => i === idx ? { ...x, variable: e.target.value } : x))} /></td>
                  <td><input style={cellStyle} value={inp.data_model_variable}
                             onChange={e => setInputs(arr => arr.map((x, i) => i === idx ? { ...x, data_model_variable: e.target.value } : x))} /></td>
                  <td><input style={cellStyle} value={inp.data_model_source}
                             onChange={e => setInputs(arr => arr.map((x, i) => i === idx ? { ...x, data_model_source: e.target.value } : x))} /></td>
                  <td><button className="btn ghost" title="Remove input" style={{ padding: '3px 6px' }}
                              onClick={() => setInputs(arr => arr.filter((_, i) => i !== idx))}><Trash2 size={12} /></button></td>
                </tr>
              ))}
              {inputs.length === 0 && <tr><td colSpan={4} style={{ color: 'var(--muted)', fontSize: 12 }}>No input variables.</td></tr>}
            </tbody>
          </table>
          <button className="btn" style={{ marginTop: 6, padding: '4px 10px', fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 4 }}
                  onClick={() => setInputs(arr => [...arr, { variable: '', data_model_variable: '', data_model_source: 'dlp_context.load_dlp_context' }])}>
            <Plus size={12} /> Add input
          </button>

          <div className="section-label">Validation formula</div>
          {nodeType === 'decision' && (
            <div style={{ background: '#fafbff', border: '1px solid var(--line)', borderRadius: 6, padding: 8, marginBottom: 8 }}>
              <div style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 4 }}>
                Describe the rule in plain language; AI converts it to a formula that returns one of:{' '}
                <strong>{outputs.map(o => o.condition).filter(Boolean).join(' / ') || '(add output branches first)'}</strong>
                {inputs.length > 0 && <> · using: {inputs.map(i => i.variable).filter(Boolean).join(', ')}</>}
              </div>
              <div style={{ display: 'flex', gap: 6, alignItems: 'flex-start' }}>
                <textarea value={plainRule} onChange={e => setPlainRule(e.target.value)}
                          placeholder="e.g. If the duplicate claim is pending, return Yes; otherwise No"
                          style={{ ...cellStyle, minHeight: 38, flex: 1, resize: 'vertical', fontFamily: 'inherit' }} />
                <button className="btn solid-blue" disabled={genBusy || !plainRule.trim()} onClick={generateFormula}
                        title="Convert the plain-language rule to a validation formula (GenAI)"
                        style={{ display: 'inline-flex', alignItems: 'center', gap: 4, whiteSpace: 'nowrap', padding: '6px 10px', fontSize: 12 }}>
                  <Sparkles size={13} /> {genBusy ? 'Generating…' : 'Generate'}
                </button>
              </div>
              {genInfo && (
                <div style={{ fontSize: 11.5, marginTop: 6, color: genInfo.valid ? 'var(--muted)' : '#b3261e' }}>
                  {genInfo.explanation && <div>{genInfo.explanation}</div>}
                  {!genInfo.valid && <div>⚠ Generated expression did not parse — review/edit before saving.</div>}
                  {(genInfo.warnings || []).map((w, i) => <div key={i} style={{ color: '#b85c00' }}>⚠ {w}</div>)}
                  <div style={{ color: 'var(--muted)' }}>{genInfo.used_llm ? 'Generated by AI — review before saving.' : 'AI unavailable — scaffold only; edit before saving.'}</div>
                </div>
              )}
            </div>
          )}
          <textarea value={validation} onChange={e => setValidation(e.target.value)}
                    placeholder="Python expression returning one of the output conditions, e.g. 'Yes' if x == True else 'No'"
                    style={{ ...inputStyle, minHeight: 50, fontFamily: 'ui-monospace, Menlo, monospace', fontSize: 12.5 }} />

          {/* Decisions carry editable `outputs` (condition → target); action/start carry a single `next`. */}
          {nodeType === 'decision' ? (
            <>
              <div className="section-label">Output node(s) — branches this node routes to</div>
              <table className="field-table">
                <thead><tr><th style={{ width: '38%' }}>Condition</th><th>Target node</th><th style={{ width: 36 }}></th></tr></thead>
                <tbody>
                  {outputs.map((o, idx) => {
                    const known = allNodeIds.includes(o.target_node);
                    return (
                      <tr key={idx}>
                        <td><input style={cellStyle} value={o.condition}
                                   onChange={e => setOutputs(arr => arr.map((x, i) => i === idx ? { ...x, condition: e.target.value } : x))} /></td>
                        <td>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <select style={cellStyle} value={o.target_node}
                                    onChange={e => setOutputs(arr => arr.map((x, i) => i === idx ? { ...x, target_node: e.target.value } : x))}>
                              <option value="">— select target —</option>
                              {!known && o.target_node && <option value={o.target_node}>{o.target_node} (unknown)</option>}
                              {allNodeIds.map(id => <option key={id} value={id}>{nodeLabel(id)}</option>)}
                            </select>
                            {known && onNavigateToNode && (
                              <a title="Show this node in the Procedure Flow" onClick={e => { e.stopPropagation(); onNavigateToNode(o.target_node); }}
                                 style={{ color: 'var(--brand)', cursor: 'pointer', flexShrink: 0 }}>↗</a>
                            )}
                          </div>
                        </td>
                        <td><button className="btn ghost" title="Remove branch" style={{ padding: '3px 6px' }}
                                    onClick={() => setOutputs(arr => arr.filter((_, i) => i !== idx))}><Trash2 size={12} /></button></td>
                      </tr>
                    );
                  })}
                  {outputs.length === 0 && <tr><td colSpan={3} style={{ color: 'var(--muted)', fontSize: 12 }}>No branches.</td></tr>}
                </tbody>
              </table>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginTop: 6 }}>
                <button className="btn" style={{ padding: '4px 10px', fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => setOutputs(arr => [...arr, { condition: '', target_node: '' }])}>
                  <Plus size={12} /> Add branch
                </button>
                {outputs.length < 2 && <span style={{ fontSize: 11.5, color: '#b85c00' }}>A decision needs at least 2 branches.</span>}
              </div>
            </>
          ) : (nodeType === 'action' || nodeType === 'start') ? (
            <>
              <div className="section-label">Output node (next)</div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, maxWidth: 380 }}>
                <select style={cellStyle} value={nextId} onChange={e => setNextId(e.target.value)}>
                  <option value="">— none —</option>
                  {nextId && !allNodeIds.includes(nextId) && <option value={nextId}>{nextId} (unknown)</option>}
                  {allNodeIds.map(id => <option key={id} value={id}>{nodeLabel(id)}</option>)}
                </select>
                {nextId && allNodeIds.includes(nextId) && onNavigateToNode && (
                  <a title="Show this node in the Procedure Flow" onClick={e => { e.stopPropagation(); onNavigateToNode(nextId); }}
                     style={{ color: 'var(--brand)', cursor: 'pointer', flexShrink: 0 }}>↗</a>
                )}
              </div>
            </>
          ) : null}

          {/* Input node(s) — editable inbound edges: which nodes route INTO this node */}
          <div className="section-label">Input node(s) — what routes into this node</div>
          {inboundNodes.length === 0 ? (
            <div style={{ color: 'var(--muted)', fontSize: 12 }}>No inbound edges yet (unreachable unless this is the start node).</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              {inboundNodes.map(src => (
                <div key={src.id} style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '5px 9px',
                                           background: '#fafbff', border: '1px solid var(--line)', borderRadius: 6 }}>
                  <span style={{ flex: 1, fontSize: 12 }}>
                    {src.label || src.id}
                    {src.conditions.length > 0 && <span style={{ color: 'var(--muted)' }}> · {src.conditions.join(', ')}</span>}
                  </span>
                  {onNavigateToNode && (
                    <a title="Show this node in the Procedure Flow" onClick={e => { e.stopPropagation(); onNavigateToNode(src.id); }}
                       style={{ color: 'var(--brand)', cursor: 'pointer', flexShrink: 0 }}>↗</a>
                  )}
                  <button className="btn ghost" title="Remove this inbound connection" disabled={inboundBusy}
                          style={{ padding: '3px 6px' }}
                          onClick={() => removeInputNode(src.id, src.conditions.length === 1 ? src.conditions[0] : undefined)}>
                    <Trash2 size={12} />
                  </button>
                </div>
              ))}
            </div>
          )}
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 6, flexWrap: 'wrap' }}>
            <select style={{ ...cellStyle, maxWidth: 240 }} value={addInSrc}
                    onChange={e => { setAddInSrc(e.target.value); setAddInCond(''); }}>
              <option value="">— add a source node —</option>
              {allNodeIds.filter(id => id !== node.id).map(id => <option key={id} value={id}>{nodeLabel(id)}</option>)}
            </select>
            {addInSrc && flow.nodes.find(n => n.id === addInSrc)?.type === 'decision' && (
              <input style={{ ...cellStyle, maxWidth: 170 }} placeholder="branch condition (e.g. Yes)"
                     value={addInCond} onChange={e => setAddInCond(e.target.value)} />
            )}
            <button className="btn" disabled={!addInSrc || inboundBusy}
                    style={{ padding: '4px 10px', fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 4 }}
                    onClick={addInputNode}>
              <Plus size={12} /> Add input node
            </button>
          </div>
          <div style={{ color: 'var(--muted)', fontSize: 11, marginTop: 3 }}>
            Adding an input node rewires the chosen source to point here — a decision source gains a branch (with the
            condition you enter); an action/start source has its single next set here.
          </div>

          <div style={{ marginTop: 12, display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <button className="btn" disabled={!canUndo || undoing || saving} onClick={undo}
                    title="Undo the last saved change to this node (reverts on the server; works after reload)"
                    style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginRight: 'auto' }}>
              <Undo2 size={13} /> {undoing ? 'Undoing…' : 'Undo last save'}
            </button>
            <button className="btn" disabled={deleting || saving} onClick={deleteNode}
                    title="Delete this node from the DLP (writes to the JSON)"
                    style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: '#b3261e', borderColor: '#f0c2bd' }}>
              <Trash2 size={13} /> {deleting ? 'Deleting…' : 'Delete node'}
            </button>
            <button className="btn" disabled={!dirty || saving} onClick={reset}>Reset</button>
            <button className="btn solid-blue" disabled={!dirty || saving} onClick={save}
                    style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <Save size={13} /> {saving ? 'Saving…' : 'Save'}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function Field({ label, value, onChange, readOnly, mono, full, children }:
  { label: string; value?: string; onChange?: (v: string) => void; readOnly?: boolean; mono?: boolean; full?: boolean; children?: React.ReactNode }) {
  return (
    <div style={{ gridColumn: full ? '1 / -1' : 'auto' }}>
      <div className="section-label" style={{ marginTop: 0 }}>{label}</div>
      {children ? children : (
        <input
          value={value ?? ''}
          readOnly={readOnly}
          onChange={e => onChange?.(e.target.value)}
          style={{
            ...inputStyle,
            fontFamily: mono ? 'ui-monospace, Menlo, monospace' : 'inherit',
            background: readOnly ? '#fafbff' : 'white',
          }}
        />
      )}
    </div>
  );
}

function ReviewPill({ state }: { state: ReviewState }) {
  return <span className={`review-pill ${state}`}>{state}</span>;
}

function formatTs(iso?: string) {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(+d) ? iso : d.toLocaleString();
}

const inputStyle: React.CSSProperties = {
  border: '1px solid var(--line)', borderRadius: 6, padding: '9px 12px',
  fontSize: 13, outline: 'none', width: '100%', background: 'white',
};
const selectStyle: React.CSSProperties = { ...inputStyle };
const cellStyle: React.CSSProperties = {
  border: '1px solid var(--line)', borderRadius: 5, padding: '5px 8px',
  fontSize: 12.5, outline: 'none', width: '100%', background: 'white',
};
const filterSelectStyle: React.CSSProperties = {
  border: '1px solid var(--line)', borderRadius: 6, padding: '5px 8px',
  fontSize: 12.5, background: '#fff', color: 'var(--ink)', cursor: 'pointer',
};
