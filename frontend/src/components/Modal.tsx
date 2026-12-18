import { CheckCircle2, X } from 'lucide-react';

interface Props {
  open: boolean;
  onClose: () => void;
  title?: string;
  body?: string;
  variant?: 'success' | 'info';
}

export default function Modal({ open, onClose, title, body, variant = 'success' }: Props) {
  if (!open) return null;
  const Icon = variant === 'success' ? CheckCircle2 : null;
  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={e => e.stopPropagation()}>
        <button className="close" onClick={onClose}><X size={18} /></button>
        {Icon && <Icon size={42} color="var(--ok, #0f7b3a)" style={{ display: 'block', margin: '0 auto 16px' }} />}
        {title && <div style={{ fontSize: 16, fontWeight: 600, marginBottom: 6 }}>{title}</div>}
        {body && <div style={{ fontSize: 13, color: 'var(--muted)' }}>{body}</div>}
      </div>
    </div>
  );
}
