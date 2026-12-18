import type { TraceEvent, FlowNode, FlowDoc, SourceAnchor, ResolvedInput } from '../types';

export interface WalkStep {
  node_id: string;
  node: FlowNode;
  step: number;
  inputs_resolved: ResolvedInput[];
  decision?: string;
  operation?: string;   // plain "what is being checked / done" (Validation/Action row)
  rationale?: string;   // the layman "because" (Rationale row) — never the same as output
  output?: string;      // result-only effect for action nodes (Output row)
  action?: { tool: string; args: Record<string, unknown>; result_summary: string };
  result?: unknown;     // full raw action result — for specialized rendering (e.g. fee schedule trace)
  dlp_excerpt?: string | null;
  dlp_lines?: string | null;
  narrative?: string;
  next_node_id?: string | null;
  source?: SourceAnchor;   // source-PDF anchor for "View in DLP"
  per_line?: any[];        // per-held-line breakdown carried on the node_input trace (coverage step)
}

/** Group flat trace events into one record per node visit. */
export function buildWalkSteps(traces: TraceEvent[], flow: FlowDoc): WalkStep[] {
  const byId = new Map(flow.nodes.map(n => [n.id, n]));
  const steps: WalkStep[] = [];
  let current: WalkStep | null = null;

  for (const t of traces) {
    if (t.type === 'node_enter') {
      const node = byId.get(t.node_id);
      if (!node) continue;
      current = { node_id: t.node_id, node, step: t.step, inputs_resolved: [], source: node.source };
      steps.push(current);
    } else if (current && t.type === 'node_input') {
      current.inputs_resolved = t.inputs_resolved;
      if ((t as any).per_line) current.per_line = (t as any).per_line;
    } else if (current && t.type === 'node_decide') {
      current.decision = t.decision;
      current.operation = (t as any).operation;
      current.rationale = t.rationale;
      current.dlp_excerpt = t.dlp_excerpt;
      current.dlp_lines = t.dlp_lines;
      current.narrative = t.narrative;
    } else if (current && t.type === 'node_action') {
      current.action = { tool: t.tool, args: t.args, result_summary: t.result_summary };
      current.operation = (t as any).operation;
      current.output = (t as any).output;
      current.rationale = (t as any).rationale;   // the "because", distinct from output
      current.result = (t as any).result;          // full raw result for specialized rendering
      current.dlp_excerpt = t.dlp_excerpt;
      current.dlp_lines = t.dlp_lines;
      current.narrative = t.narrative;
    } else if (current && t.type === 'node_done') {
      current.next_node_id = t.next_node_id;
    }
  }
  return steps;
}

/** Ordered node ids actually traversed (for execution-path highlighting). */
export function takenPath(traces: TraceEvent[]): string[] {
  return traces.filter(t => t.type === 'node_enter').map(t => (t as any).node_id as string);
}

/**
 * Presentation-only demarcation of a resolved row: a value the step PRODUCED (`output`) vs. data it
 * READ (`input`). The backend's convention is that computed results carry the source
 * "Pricing (this claim)" (a handler may also suffix a source with "— output"); everything else is
 * read / source-system data. Derived from `source` alone — no trace/schema change — and kept here so
 * the recommendation tile and the detailed walkthrough classify identically.
 */
export function ioRole(source?: string): 'input' | 'output' {
  const s = (source || '').trim().toLowerCase();
  if (s.includes('pricing (this claim)') || s.endsWith('— output') || s.endsWith('- output')) return 'output';
  return 'input';
}

/** Split a step's resolved rows into what it read (inputs) and what it produced (outputs). */
export function splitIO<T extends { source?: string }>(rows: T[]): { inputs: T[]; outputs: T[] } {
  const inputs: T[] = [], outputs: T[] = [];
  for (const r of rows || []) (ioRole(r.source) === 'output' ? outputs : inputs).push(r);
  return { inputs, outputs };
}
