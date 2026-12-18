import { useRef, useState } from 'react';
import { Panel, PanelGroup, PanelResizeHandle, ImperativePanelHandle } from 'react-resizable-panels';
import { Sparkles, ChevronLeft } from 'lucide-react';

interface RightApi { close: () => void; }

interface Props {
  storageKey?: string;
  left:   React.ReactNode;
  center: React.ReactNode;
  right:  (api: RightApi) => React.ReactNode;
  rightLabel?: string;
}

/**
 * Resizable 3-pane split. The right pane is collapsible — when collapsed
 * the other two flex to fill it (no voids). The right child is rendered as a
 * render-prop so it receives the close() handle and can show its own × button.
 */
export default function WorkspaceSplit({ storageKey, left, center, right, rightLabel = 'AI Insights' }: Props) {
  const rightRef = useRef<ImperativePanelHandle>(null);
  const [collapsed, setCollapsed] = useState(false);

  const close  = () => rightRef.current?.collapse();
  const expand = () => rightRef.current?.expand();

  return (
    <div style={{ position: 'relative', height: '100%', minHeight: 0, display: 'flex' }}>
      <PanelGroup
        direction="horizontal"
        autoSaveId={storageKey}
        style={{ flex: 1, height: '100%' }}
      >
        <Panel defaultSize={26} minSize={15} order={1}>
          <div style={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
            {left}
          </div>
        </Panel>

        <PanelResizeHandle className="kp-split-handle" />

        <Panel defaultSize={50} minSize={25} order={2}>
          <div style={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
            {center}
          </div>
        </Panel>

        <PanelResizeHandle
          className="kp-split-handle"
          style={collapsed ? { display: 'none' } : undefined}
        />

        <Panel
          ref={rightRef}
          order={3}
          defaultSize={24}
          minSize={18}
          maxSize={45}
          collapsible
          collapsedSize={0}
          onCollapse={() => setCollapsed(true)}
          onExpand={() => setCollapsed(false)}
        >
          <div style={{ height: '100%', minHeight: 0, display: collapsed ? 'none' : 'flex', flexDirection: 'column' }}>
            {right({ close })}
          </div>
        </Panel>
      </PanelGroup>

      {collapsed && (
        <button
          onClick={expand}
          title={`Show ${rightLabel}`}
          style={{
            position: 'absolute', top: 12, right: 0,
            background: 'var(--brand)',
            color: '#fff',
            border: 'none',
            padding: '10px 6px',
            borderRadius: '8px 0 0 8px',
            cursor: 'pointer',
            display: 'flex', alignItems: 'center', gap: 6,
            fontSize: 11.5, fontWeight: 700, letterSpacing: 0.05,
            writingMode: 'vertical-rl',
            transform: 'rotate(180deg)',
            zIndex: 4,
            boxShadow: '0 2px 10px rgba(0,59,113,0.35)',
          }}
        >
          <Sparkles size={12} />
          {rightLabel}
          <ChevronLeft size={12} />
        </button>
      )}
    </div>
  );
}
