import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';
import type { TraceEvent } from '../../types';

const KIND_Y: Record<string, number> = {
  thinking: 4, node_enter: 3, node_input: 2,
  node_decide: 2, node_action: 2, node_done: 1, complete: 5, error: 0,
};

const KIND_COLOR: Record<string, string> = {
  thinking:    '#006BA6',
  node_enter:  '#0b5ed7',
  node_input:  '#7e8893',
  node_decide: '#dcb800',
  node_action: '#0b5ed7',
  node_done:   '#7e8893',
  complete:    '#0f7b3a',
  error:       '#b3261e',
};

interface Props { traces: TraceEvent[]; height?: number; }

export default function TraceTimeline({ traces, height = 160 }: Props) {
  if (!traces.length) return null;
  const data = traces.map(t => ({
    step: (t as any).step ?? 0,
    kind: t.type,
    y:    KIND_Y[t.type] ?? 2.5,
    label: describe(t),
  }));

  return (
    <ResponsiveContainer width="100%" height={height}>
      <LineChart data={data} margin={{ top: 12, right: 12, left: 0, bottom: 12 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#eef0f3" />
        <XAxis dataKey="step" tick={{ fontSize: 11 }} label={{ value: 'Step', position: 'insideBottom', offset: -2, fontSize: 11, fill: '#5b6470' }} />
        <YAxis hide domain={[0, 6]} />
        <Tooltip
          contentStyle={{ borderRadius: 6, fontSize: 12 }}
          formatter={(_v: any, _n, e: any) => [e.payload.label, e.payload.kind]}
          labelFormatter={(l: any) => `step ${l}`}
        />
        <Line
          type="monotone"
          dataKey="y"
          stroke="#006BA6"
          strokeWidth={2}
          isAnimationActive
          dot={(props: any) => {
            const { cx, cy, payload } = props;
            return <circle cx={cx} cy={cy} r={5} fill={KIND_COLOR[payload.kind] || '#5b6470'} stroke="white" strokeWidth={1.5} />;
          }}
        />
      </LineChart>
    </ResponsiveContainer>
  );
}

function describe(t: TraceEvent): string {
  switch (t.type) {
    case 'thinking':    return t.content.slice(0, 80);
    case 'node_enter':  return `Enter: ${t.label}`;
    case 'node_decide': return `Decide ${t.decision} — ${t.rationale.slice(0, 80)}`;
    case 'node_action': return `Action ${t.tool}: ${t.result_summary}`;
    case 'node_input':  return `Inputs (${t.inputs_resolved.length})`;
    case 'node_done':   return `→ ${t.next_node_id || 'end'}`;
    case 'complete':    return `Complete: ${t.final_disposition}`;
    case 'error':       return `Error: ${t.content}`;
    default:            return '';
  }
}
