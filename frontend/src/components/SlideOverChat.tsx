import { useEffect } from 'react';

interface Props {
  open:    boolean;
  onClose: () => void;
  width?:  number;          // px; defaults to 400
  children: React.ReactNode;
}

/**
 * Right-side slide-over drawer. Renders fixed-position over the workspace,
 * slides in from the right with a translateX transition. A semi-transparent
 * backdrop dims the rest of the screen and closes the drawer on click.
 *
 * The chat content lives inside `children` — typically <AIInsightsChat />.
 */
export default function SlideOverChat({ open, onClose, width = 400, children }: Props) {
  // Close on Esc
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  return (
    <>
      {/* Backdrop */}
      <div
        onClick={onClose}
        aria-hidden={!open}
        style={{
          position: 'fixed', inset: 0,
          background: 'rgba(20, 18, 30, 0.32)',
          opacity: open ? 1 : 0,
          pointerEvents: open ? 'auto' : 'none',
          transition: 'opacity 0.22s ease',
          zIndex: 60,
        }}
      />

      {/* Drawer */}
      <aside
        aria-hidden={!open}
        style={{
          position: 'fixed',
          top: 0, right: 0, bottom: 0,
          width,
          background: 'white',
          boxShadow: '-12px 0 30px rgba(0, 59, 113, 0.18)',
          transform: open ? 'translateX(0)' : `translateX(${width}px)`,
          transition: 'transform 0.26s cubic-bezier(.32,.72,.27,1)',
          zIndex: 61,
          display: 'flex',
          flexDirection: 'column',
          minHeight: 0,
        }}
      >
        {children}
      </aside>
    </>
  );
}
