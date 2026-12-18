import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Cell, ResponsiveContainer } from 'recharts';
import type { FlowDoc } from '../../types';

const COLORS = {
  Decisions: '#dcb800',
  Actions:   '#0b5ed7',
  Endpoints: '#0f7b3a',
};

interface Props { flow: FlowDoc; height?: number; }

export default function NodeTypeBar({ flow, height = 220 }: Props) {
  const ends = flow.nodes.filter(n => n.type === 'end').length;
  const data = [
    { name: 'Decisions', count: flow.summary.decision_nodes },
    { name: 'Actions',   count: flow.summary.action_nodes   },
    { name: 'Endpoints', count: ends                        },
  ];
  return (
    <ResponsiveContainer width="100%" height={height}>
      <BarChart data={data} margin={{ top: 12, right: 12, left: 0, bottom: 12 }}>
        <CartesianGrid strokeDasharray="3 3" stroke="#eef0f3" vertical={false} />
        <XAxis dataKey="name" tick={{ fontSize: 12, fill: '#5b6470' }} axisLine={{ stroke: '#e3e6ea' }} />
        <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: '#5b6470' }} axisLine={{ stroke: '#e3e6ea' }} />
        <Tooltip cursor={{ fill: '#f4f1fa' }} contentStyle={{ borderRadius: 6, fontSize: 12 }} />
        <Bar dataKey="count" radius={[4, 4, 0, 0]} isAnimationActive>
          {data.map(d => <Cell key={d.name} fill={COLORS[d.name as keyof typeof COLORS]} />)}
        </Bar>
      </BarChart>
    </ResponsiveContainer>
  );
}
