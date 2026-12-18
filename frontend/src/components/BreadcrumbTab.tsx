import { ArrowLeft } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

interface Field {
  label: string;
  value: string;
}

interface Props {
  title: string;
  fields?: Field[];
  rightActions?: React.ReactNode;
}

export default function BreadcrumbTab({ title, fields = [], rightActions }: Props) {
  const nav = useNavigate();
  return (
    <div className="breadcrumb-row">
      <div className="breadcrumb-tab">
        <span className="back" onClick={() => nav(-1)}><ArrowLeft size={16} /></span>
        <span>{title}</span>
      </div>
      <div className="breadcrumb-meta">
        {fields.map(f => (
          <span key={f.label} className="kv">
            <span>{f.label}</span>
            <b>{f.value}</b>
          </span>
        ))}
        {rightActions}
      </div>
    </div>
  );
}
