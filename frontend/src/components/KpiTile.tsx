import { LucideIcon } from 'lucide-react';

interface Props {
  label: string;
  value: number | string;
  delta?: string;
  Icon: LucideIcon;
  variant?: 'default' | 'green' | 'warn' | 'red' | 'blue';
}

export default function KpiTile({ label, value, delta, Icon, variant = 'default' }: Props) {
  const cls = variant === 'default' ? 'kpi-tile' : `kpi-tile ${variant}`;
  return (
    <div className={cls}>
      <div className="kpi-icon"><Icon size={18} /></div>
      <div>
        <div className="kpi-num">{value}</div>
        <div className="kpi-label">{label}</div>
        {delta && <div className="kpi-delta">{delta}</div>}
      </div>
    </div>
  );
}
