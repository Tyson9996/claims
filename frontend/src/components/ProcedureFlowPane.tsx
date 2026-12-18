import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import ReactFlow, { Background, Controls, MarkerType, Node, Edge, MiniMap, BackgroundVariant, useReactFlow } from 'reactflow';
import { FileCode, Maximize2, Search } from 'lucide-react';
import type { FlowDoc, FlowNode } from '../types';
import { NODE_TYPES, type NodeData } from './FlowNodes';
import { generateFlowHtml } from '../utils/generateFlowHtml';

interface Props {
  flow: FlowDoc;
  takenPath?: string[];
  selectedNodeId?: string;
  onNodeClick?: (id: string) => void;
  onMaximize?: () => void;
  fitView?: boolean;
  showHints?: boolean;
  showMinimap?: boolean;
  showNeedsWiring?: boolean;
}

export interface ProcedureFlowPaneRef {
  downloadPng: () => Promise<void>;
}

// Lives inside <ReactFlow> — stores fitView ref and runs an initial fit after layout settles
function FitViewCapture({ fitViewRef, doFit }: { fitViewRef: React.MutableRefObject<() => void>; doFit: boolean }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    fitViewRef.current = () => fitView({ duration: 0, padding: 0.12 });
  }, [fitView, fitViewRef]);
  // Delay the initial fitView by one animation frame so the container has its final size
  useEffect(() => {
    if (!doFit) return;
    const id = requestAnimationFrame(() => fitView({ duration: 0, padding: 0.18 }));
    return () => cancelAnimationFrame(id);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return null;
}

// Pans/zooms the canvas to center on the selected node (e.g. when a reviewer clicks a
// target-node link in the rule list). Runs slightly after the initial fitView so it wins.
function CenterOnNode({ selectedNodeId }: { selectedNodeId?: string }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    if (!selectedNodeId) return;
    const t = setTimeout(() => {
      try { fitView({ nodes: [{ id: selectedNodeId }], duration: 450, padding: 0.6, maxZoom: 1.1 }); }
      catch { /* node not in graph yet */ }
    }, 180);
    return () => clearTimeout(t);
  }, [selectedNodeId, fitView]);
  return null;
}

// After ELK layout is ready, snap the viewport to the start node so it is always visible
// on open/refresh — one frame delay lets ReactFlow measure node sizes first.
function FocusStartNode({ startNodeId, layoutReady }: { startNodeId?: string; layoutReady: boolean }) {
  const { fitView } = useReactFlow();
  useEffect(() => {
    if (!layoutReady || !startNodeId) return;
    const id = requestAnimationFrame(() => {
      try { fitView({ nodes: [{ id: startNodeId }], duration: 0, padding: 0.55, maxZoom: 1.0 }); }
      catch { /* ignore */ }
    });
    return () => cancelAnimationFrame(id);
  }, [layoutReady, startNodeId, fitView]);
  return null;
}

const ProcedureFlowPane = forwardRef<ProcedureFlowPaneRef, Props>(function ProcedureFlowPane({
  flow, takenPath, selectedNodeId, onNodeClick, onMaximize,
  fitView = true, showHints = true, showMinimap = true, showNeedsWiring = true,
}, ref) {
  const [search, setSearch] = useState('');
  const canvasRef = useRef<HTMLDivElement>(null);
  const fitViewRef = useRef<() => void>(() => {});
  const [positions, setPositions]   = useState<Map<string, { x: number; y: number }>>(new Map());
  const [layoutReady, setLayoutReady] = useState(false);

  // Recompute ELK layout only when the node list itself changes (not on search/selection)
  useEffect(() => {
    let cancelled = false;
    setLayoutReady(false);
    computeLayout(flow.nodes).then(pos => {
      if (!cancelled) { setPositions(pos); setLayoutReady(true); }
    });
    return () => { cancelled = true; };
  }, [flow.nodes]);

  async function downloadPng() {
    if (!canvasRef.current) return;
    fitViewRef.current();
    await new Promise(r => setTimeout(r, 150));
    const { toPng } = await import('html-to-image');
    const dataUrl = await toPng(canvasRef.current, { backgroundColor: '#f8f9fc', pixelRatio: 2 });
    const a = document.createElement('a');
    a.href = dataUrl;
    const code = (flow.dlp_name || flow.title || '').split(/\s*[—–-]\s*/)[0].trim();
    a.download = `${code}-${flow.dlp_id}-flow.png`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  }

  function downloadHtml() {
    const html = generateFlowHtml(flow);
    const blob = new Blob([html], { type: 'text/html' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const code = (flow.dlp_name || flow.title || '').split(/\s*[—–-]\s*/)[0].trim();
    a.download = `${code}-${flow.dlp_id}-flow.html`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }

  useImperativeHandle(ref, () => ({ downloadPng }));

  const startNodeId = useMemo(
    () => flow.nodes.find(n => n.type === 'start')?.id ?? flow.nodes[0]?.id,
    [flow.nodes],
  );

  const { nodes, edges } = useMemo(
    () => layoutReady
      ? buildGraph(flow, positions, takenPath, search, selectedNodeId, showNeedsWiring)
      : { nodes: [], edges: [] },
    [flow, positions, layoutReady, takenPath, search, selectedNodeId, showNeedsWiring],
  );

  // Count of nodes matching the current search (shown next to the search box).
  const matchCount = useMemo(() => {
    const q = search.trim().toLowerCase();
    if (!q) return null;
    return flow.nodes.filter(n => n.label.toLowerCase().includes(q) || n.id.toLowerCase().includes(q)).length;
  }, [flow.nodes, search]);


  return (
    <div style={{ height: '100%', display: 'flex', flexDirection: 'column', minHeight: 0 }}>
      {showHints && (
        <div style={{ padding: '10px 14px', borderBottom: '1px solid var(--line)',
                      display: 'flex', alignItems: 'center', gap: 8 }}>
          <span style={{ fontFamily: 'ui-monospace, Menlo, monospace', fontSize: 12.5, color: 'var(--brand-deep)', fontWeight: 700 }}>
            {flow.dlp_id}
          </span>
          <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 4, border: '1px solid var(--line)', borderRadius: 6, padding: '4px 8px' }}>
              <Search size={12} color="var(--muted)" />
              <input
                value={search}
                onChange={e => setSearch(e.target.value)}
                placeholder="Search ..."
                style={{ border: 0, outline: 0, fontSize: 12, width: 90, background: 'transparent' }}
              />
              {matchCount !== null && (
                <span style={{ fontSize: 11, color: 'var(--muted)', whiteSpace: 'nowrap', fontWeight: 600 }}>
                  {matchCount}/{flow.nodes.length}
                </span>
              )}
            </div>
            <button
              className="btn ghost"
              onClick={downloadHtml}
              title="Download flowchart as offline HTML"
              style={{ padding: '4px 8px', display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12 }}
            >
              <FileCode size={13} /> HTML
            </button>
            {onMaximize && (
              <button
                className="btn ghost"
                onClick={onMaximize}
                title="Open in full-screen"
                style={{ padding: '4px 8px', display: 'inline-flex', alignItems: 'center', gap: 4 }}
              >
                <Maximize2 size={13} />
              </button>
            )}
          </div>
        </div>
      )}
      {showHints && (
        <div style={{ padding: '8px 14px', display: 'flex', flexDirection: 'column', gap: 4 }}>
          <div className="rf-node note">For additional information on acronyms, refer to the <a href="#" style={{ color: 'var(--brand)' }}>Glossary</a></div>
          <div className="rf-node note">These are the {flow.dlp_id} resolution rules for the patient&apos;s claim</div>
        </div>
      )}
      <div ref={canvasRef} style={{ flex: 1, minHeight: 280, position: 'relative' }}>
        {!layoutReady && (
          <div style={{
            position: 'absolute', inset: 0, display: 'flex', alignItems: 'center',
            justifyContent: 'center', background: 'rgba(248,249,252,0.85)', zIndex: 10,
            fontSize: 13, color: '#94a3b8', fontWeight: 500, letterSpacing: 0.02,
          }}>
            Computing layout…
          </div>
        )}
        <ReactFlow
          nodes={nodes}
          edges={edges}
          onNodesChange={() => {}}
          onEdgesChange={() => {}}
          nodeTypes={NODE_TYPES}
          fitView={false}
          panOnDrag
          panOnScroll
          zoomOnScroll
          minZoom={0.08}
          maxZoom={1.6}
          onNodeClick={onNodeClick ? (_, node) => onNodeClick(node.id) : undefined}
          proOptions={{ hideAttribution: true }}
        >
          <FitViewCapture fitViewRef={fitViewRef} doFit={false} />
          <FocusStartNode startNodeId={startNodeId} layoutReady={layoutReady} />
          <CenterOnNode selectedNodeId={selectedNodeId} />
          <Background variant={BackgroundVariant.Dots} gap={18} size={1.4} color="#e1e3ea" />
          <Controls
            position="bottom-right"
            showInteractive={false}
            style={{ borderRadius: 8, boxShadow: '0 1px 3px rgba(0,0,0,0.1)' }}
          />
          {showMinimap && (
            <MiniMap
              position="bottom-left"
              pannable
              zoomable
              ariaLabel="Flow overview — drag to pan across the procedure flow"
              // Saturated fills so each node reads as a clear coloured mark even at overview scale
              // (the old pastel fills were invisible when the whole flow is shrunk to this box).
              nodeColor={(n) => {
                const d = n.data as NodeData;
                if (!d) return '#2563eb';
                if (d.taken) return '#c81e1e';        // taken path — strong red
                if (d.selected) return '#006BA6';     // selected — brand blue
                if (d.notTaken) return '#aab2bd';     // not taken — mid grey
                if (n.type === 'decision') return '#e6a700'; // decision — gold
                if (n.type === 'end') return '#149152';      // end — green
                return '#2563eb';                     // action — blue
              }}
              nodeStrokeColor="#334155"
              nodeStrokeWidth={3}
              nodeBorderRadius={3}
              // Light mask keeps the WHOLE flow visible (an overview should show every node); the
              // current viewport is marked by a crisp brand-blue outline instead of a heavy wash.
              maskColor="rgba(15,23,42,0.10)"
              maskStrokeColor="#006BA6"
              maskStrokeWidth={6}
              style={{
                width: 280, height: 190,
                background: '#f8fafc',
                border: '1px solid var(--line)',
                borderRadius: 10,
                boxShadow: '0 3px 14px rgba(0,0,0,0.18)',
              }}
            />
          )}
        </ReactFlow>

        {/* Floating legend */}
        <div style={{
          position: 'absolute', top: 12, right: 12, zIndex: 5,
          background: 'white', border: '1px solid var(--line)', borderRadius: 8,
          padding: '8px 12px', fontSize: 11, color: 'var(--muted)',
          boxShadow: '0 1px 3px rgba(0,0,0,0.06)',
          display: 'flex', flexDirection: 'column', gap: 5, minWidth: 140,
        }}>
          <LegendRow color="#fff5b3" border="#dcb800" label="Decision" />
          <LegendRow color="#cfe2ff" border="#0b5ed7" label="Action" />
          <LegendRow color="#e6f4ec" border="#0f7b3a" label="End state" />
          {takenPath && takenPath.length > 0 && <LegendRow color="transparent" border="#b3261e" label="Taken path" dashed />}
          {selectedNodeId && <LegendRow color="#E6F0F6" border="#006BA6" label="Selected" />}
        </div>
      </div>
    </div>
  );
});

export default ProcedureFlowPane;

function LegendRow({ color, border, label, dashed }: { color: string; border: string; label: string; dashed?: boolean }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
      <div style={{ width: 14, height: 10, background: color, border: `1.5px ${dashed ? 'dashed' : 'solid'} ${border}`, borderRadius: 3 }} />
      <span>{label}</span>
    </div>
  );
}

// ── node dimensions (must match actual rendered sizes in FlowNodes.tsx) ────────
const NODE_DIMS: Record<string, { w: number; h: number }> = {
  decision: { w: 210, h: 135 },
  action:   { w: 230, h: 95  },
  start:    { w: 170, h: 54  },
  end:      { w: 190, h: 54  },
};

// ── Sugiyama-style tidy-tree layout (custom, deterministic) ───────────────────
// Roots at the start node, assigns BFS depth levels, budgets horizontal width per
// SUBTREE (so sibling branches never overlap), centres each parent over its children,
// and drops any islands (nodes unreachable from the start) into a stack BELOW the main
// flow. Always a clean top-down result regardless of graph complexity. Kept `async` so
// the caller's loading overlay + `.then()` wiring is unchanged.
async function computeLayout(nodes: FlowNode[]): Promise<Map<string, { x: number; y: number }>> {
  const pos = new Map<string, { x: number; y: number }>();
  if (nodes.length === 0) return pos;

  const byId = new Map(nodes.map(n => [n.id, n]));
  const dim  = (id: string) => NODE_DIMS[byId.get(id)!.type] ?? NODE_DIMS.action;
  const H_GAP = 46, V_GAP = 78, ISLAND_GAP = 150;

  // out-edges: a decision fans out via its outputs, everything else via `next` (deduped, no self-loops)
  const kids0 = new Map<string, string[]>(nodes.map(n => [n.id, [] as string[]]));
  const seenE = new Set<string>();
  for (const n of nodes) {
    const targets: string[] = n.type === 'decision' && n.outputs
      // `defer_layout` branches are NOT laid on the main spine — excluding them here leaves their
      // subtree unreached, so it stacks BELOW the spine (like islands). The edge is still drawn.
      ? n.outputs.filter(o => !o.defer_layout).map(o => o.target_node).filter((t): t is string => !!t && byId.has(t))
      : n.next && byId.has(n.next) ? [n.next] : [];
    for (const t of targets) {
      const k = `${n.id}->${t}`;
      if (n.id !== t && !seenE.has(k)) { seenE.add(k); kids0.get(n.id)!.push(t); }
    }
  }
  const indeg = new Map(nodes.map(n => [n.id, 0]));
  for (const ts of kids0.values()) for (const t of ts) indeg.set(t, (indeg.get(t) ?? 0) + 1);

  const visited = new Set<string>();

  // Lay out one BFS spanning-tree rooted at `rootId`, its top row at y = `yTop`.
  // Returns the tree's bottom y so the next island can be stacked beneath it.
  function layoutTree(rootId: string, yTop: number): number {
    const depth = new Map<string, number>([[rootId, 0]]);
    const kids  = new Map<string, string[]>(nodes.map(n => [n.id, [] as string[]]));
    visited.add(rootId);
    const q: string[] = [rootId];
    while (q.length) {
      const u = q.shift()!;
      for (const v of kids0.get(u)!)
        if (!visited.has(v)) { visited.add(v); depth.set(v, depth.get(u)! + 1); kids.get(u)!.push(v); q.push(v); }
    }
    // subtree width: a leaf takes its own width; a parent takes max(own, sum of its children's subtrees)
    const sub = new Map<string, number>();
    const widthOf = (id: string): number => {
      const ks = kids.get(id)!;
      const own = dim(id).w + H_GAP;
      const w = ks.length ? Math.max(own, ks.reduce((s, k) => s + widthOf(k), 0)) : own;
      sub.set(id, w); return w;
    };
    widthOf(rootId);
    // one Y per depth level (the tallest node in a level sets that row's height)
    const levelH = new Map<number, number>();
    for (const [id, d] of depth) levelH.set(d, Math.max(levelH.get(d) ?? 0, dim(id).h));
    const maxD = Math.max(...depth.values());
    const rowY = new Map<number, number>();
    let y = yTop;
    for (let d = 0; d <= maxD; d++) { rowY.set(d, y); y += (levelH.get(d) ?? NODE_DIMS.action.h) + V_GAP; }
    // place children left-to-right within their budget, then centre the parent over their span
    const place = (id: string, left: number): void => {
      const ks = kids.get(id)!, w = dim(id).w, d = depth.get(id)!;
      if (!ks.length) { pos.set(id, { x: left + (sub.get(id)! - w) / 2, y: rowY.get(d)! }); return; }
      let cx = left;
      for (const k of ks) { place(k, cx); cx += sub.get(k)!; }
      const a = pos.get(ks[0])!, b = pos.get(ks[ks.length - 1])!;
      const centre = (a.x + dim(ks[0]).w / 2 + b.x + dim(ks[ks.length - 1]).w / 2) / 2;
      pos.set(id, { x: centre - w / 2, y: rowY.get(d)! });
    };
    place(rootId, 0);
    return y;
  }

  const start = nodes.find(n => n.type === 'start') ?? nodes.find(n => indeg.get(n.id) === 0) ?? nodes[0];
  let bottom = layoutTree(start.id, 0);

  // islands = anything unreachable from the start → stacked below (clean-entry components first, then any cycle leftovers)
  const islandRoots = [
    ...nodes.filter(n => !visited.has(n.id) && indeg.get(n.id) === 0),
    ...nodes.filter(n => !visited.has(n.id)),
  ];
  for (const r of islandRoots)
    if (!visited.has(r.id)) bottom = layoutTree(r.id, bottom + ISLAND_GAP);

  return pos;
}

// Pick the exit handle for a decision node edge based on where the target actually ended up.
// This is done after layout, so we use real coordinates — not guesswork.
function pickSourceHandle(
  srcPos: { x: number; y: number },
  tgtPos: { x: number; y: number },
  srcDims: { w: number; h: number },
  tgtDims: { w: number; h: number },
): 'b' | 'r' | 'l' {
  const srcCx = srcPos.x + srcDims.w / 2;
  const tgtCx = tgtPos.x + tgtDims.w / 2;
  const dx = tgtCx - srcCx;
  // Only route sideways if the target is clearly left or right (> half a node width away)
  if (dx >  srcDims.w * 0.55) return 'r';
  if (dx < -srcDims.w * 0.55) return 'l';
  return 'b';
}

// ── graph builder (sync — positions are already computed by computeLayout) ────
function buildGraph(
  flow: FlowDoc,
  positions: Map<string, { x: number; y: number }>,
  takenPath?: string[],
  search?: string,
  selectedNodeId?: string,
  showNeedsWiring = true,
): { nodes: Node[]; edges: Edge[] } {
  const taken   = new Set(takenPath || []);
  const hasTaken = (takenPath?.length || 0) > 0;
  const q        = (search || '').trim().toLowerCase();
  const nodeById = new Map(flow.nodes.map(n => [n.id, n]));

  const nodes: Node[] = flow.nodes.map((n: FlowNode) => {
    const matches = q ? n.label.toLowerCase().includes(q) || n.id.toLowerCase().includes(q) : true;
    const d = NODE_DIMS[n.type] ?? NODE_DIMS.action;
    return {
      id:       n.id,
      type:     n.type,
      position: positions.get(n.id) ?? { x: n.x ?? 0, y: n.y ?? 0 },
      width:    d.w,
      height:   d.h,
      data: {
        node: n,
        taken:         hasTaken && taken.has(n.id),
        notTaken:      hasTaken && !taken.has(n.id),
        selected:      n.id === selectedNodeId,
        showNeedsWiring,
        hovered:       false,
      } as NodeData,
      draggable:   false,
      selectable:  true,
      style: {
        opacity: matches ? 1 : 0.25,
        filter:  q && matches ? 'drop-shadow(0 0 7px rgba(0,107,166,0.75))' : undefined,
      },
    };
  });

  const edges: Edge[] = [];
  for (const n of flow.nodes) {
    if (n.type === 'decision' && n.outputs) {
      for (const o of n.outputs) {
        if (!o.target_node || !nodeById.has(o.target_node)) continue;
        const isTakenEdge = taken.has(n.id) && taken.has(o.target_node);
        const stroke      = isTakenEdge ? '#b3261e' : '#7e8893';
        const srcPos      = positions.get(n.id)          ?? { x: 0, y: 0 };
        const tgtPos      = positions.get(o.target_node) ?? { x: 0, y: 0 };
        const tgtDims     = NODE_DIMS[nodeById.get(o.target_node)?.type ?? 'action'] ?? NODE_DIMS.action;
        const srcHandle   = pickSourceHandle(srcPos, tgtPos, NODE_DIMS.decision, tgtDims);
        edges.push({
          id:           `${n.id}__${o.condition}__${o.target_node}`,
          source:       n.id,
          sourceHandle: srcHandle,
          target:       o.target_node,
          targetHandle: 't',
          type:         'step',
          label:        o.label || o.condition,
          labelBgPadding:      [5, 3] as [number, number],
          labelStyle:          { fontSize: 10, fontWeight: 700, fill: '#003B71' },
          labelBgStyle:        { fill: '#fff', fillOpacity: 0.97, stroke: '#dde1e7' },
          labelBgBorderRadius: 4,
          markerEnd: { type: MarkerType.ArrowClosed, color: stroke, width: 14, height: 14 },
          style: {
            stroke,
            strokeWidth:    isTakenEdge ? 2.4 : 1.5,
            strokeDasharray: isTakenEdge ? '6 4' : '0',
            animation:       isTakenEdge ? 'kp-flow-dash 1.2s linear infinite' : undefined,
          } as any,
        });
      }
    } else if ((n.type === 'action' || n.type === 'start') && n.next) {
      if (!nodeById.has(n.next)) continue;
      const isTakenEdge = taken.has(n.id) && taken.has(n.next);
      const stroke      = isTakenEdge ? '#b3261e' : '#7e8893';
      edges.push({
        id:           `${n.id}__${n.next}`,
        source:       n.id,
        sourceHandle: 'b',
        target:       n.next,
        targetHandle: 't',
        type:         'step',
        markerEnd: { type: MarkerType.ArrowClosed, color: stroke, width: 14, height: 14 },
        style: {
          stroke,
          strokeWidth:    isTakenEdge ? 2.4 : 1.5,
          strokeDasharray: isTakenEdge ? '6 4' : '0',
          animation:       isTakenEdge ? 'kp-flow-dash 1.2s linear infinite' : undefined,
        } as any,
      });
    }
  }
  return { nodes, edges };
}
