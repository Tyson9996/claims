import type { ReactNode } from 'react';

interface Props<T extends string> {
  tabs: { id: T; label: string }[];
  active: T;
  onChange: (id: T) => void;
  variant?: 'pill' | 'underline';
  className?: string;
  actions?: ReactNode;
}

export default function PaneTabs<T extends string>({ tabs, active, onChange, variant = 'pill', className = '', actions }: Props<T>) {
  return (
    <div className={`pane-tabs ${className}`}>
      {tabs.map(t => (
        <button
          key={t.id}
          className={`pane-tab ${variant} ${t.id === active ? 'selected' : ''}`}
          onClick={() => onChange(t.id)}
          style={{ whiteSpace: 'nowrap' }}
        >
          {t.label}
        </button>
      ))}
      {actions && (
        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', flexShrink: 0 }}>
          {actions}
        </div>
      )}
    </div>
  );
}
