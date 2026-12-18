import { PieChart, Pie, Cell, Tooltip, ResponsiveContainer, Legend } from 'recharts';
import type { FlowDoc } from '../../types';

const COLORS = {
  pending:  '#8b919b',
  accepted: '#0f7b3a',
  edited:   '#b85c00',
  rejected: '#b3261e',
};

interface Props { flow: FlowDoc; height?: number; }

export default function RuleReviewDonut({ flow, height = 220 }: Props) {
  const data = [
    { name: 'Pending',  value: flow.summary.pending ?? 0, key: 'pending'  as const },
    { name: 'Accepted', value: flow.summary.accepted, key: 'accepted' as const },
    { name: 'Edited',   value: flow.summary.edited,   key: 'edited'   as const },
    { name: 'Rejected', value: flow.summary.rejected, key: 'rejected' as const },
  ].filter(d => d.value > 0);
  const total = flow.summary.total_rules;
  return (
    <div style={{ position: 'relative', height }}>
      <ResponsiveContainer width="100%" height="100%">
        <PieChart>
          <Pie
            data={data}
            dataKey="value"
            nameKey="name"
            cx="50%" cy="50%"
            innerRadius={55}
            outerRadius={85}
            paddingAngle={3}
            isAnimationActive
          >
            {data.map(d => <Cell key={d.key} fill={COLORS[d.key]} />)}
          </Pie>
          <Tooltip
            formatter={(v: any, name: any) => {
              const num = Number(v);
              return [`${num} rules (${Math.round(num / total * 100)}%)`, String(name)];
            }}
            contentStyle={{ borderRadius: 6, fontSize: 12 }}
          />
          <Legend
            verticalAlign="bottom"
            iconType="circle"
            wrapperStyle={{ fontSize: 12 }}
          />
        </PieChart>
      </ResponsiveContainer>
      <div style={{
        position: 'absolute', inset: 0, display: 'flex',
        alignItems: 'center', justifyContent: 'center',
        flexDirection: 'column', pointerEvents: 'none',
        marginTop: -22,
      }}>
        <div style={{ fontSize: 24, fontWeight: 700, color: 'var(--brand-deep)' }}>{total}</div>
        <div style={{ fontSize: 10.5, color: 'var(--muted)', textTransform: 'uppercase', letterSpacing: 0.05 }}>Total rules</div>
      </div>
    </div>
  );
}
