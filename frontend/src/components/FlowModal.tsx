import { useRef } from 'react';
import { FileCode, X } from 'lucide-react';
import ProcedureFlowPane, { type ProcedureFlowPaneRef } from './ProcedureFlowPane';
import type { FlowDoc } from '../types';
import { generateFlowHtml } from '../utils/generateFlowHtml';

interface Props {
  open: boolean;
  onClose: () => void;
  flow: FlowDoc;
  takenPath?: string[];
  selectedNodeId?: string | null;
  onSelectNode?: (id: string) => void;
  showNeedsWiring?: boolean;
}

export default function FlowModal({ open, onClose, flow, takenPath, selectedNodeId, onSelectNode, showNeedsWiring = true }: Props) {
  const paneRef = useRef<ProcedureFlowPaneRef>(null);

  function downloadHtml() {
    const html = generateFlowHtml(flow);
    const blob = new Blob([html], { type: 'text/html' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const code = (flow.dlp_name || flow.title || '').split(/\s*[—–-]\s*/)[0].trim();
    a.download = `${code}-${flow.dlp_id}-flow.html`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  }

  if (!open) return null;
  return (
    <div className="modal-bg" onClick={onClose} style={{ alignItems: 'stretch' }}>
      <div
        onClick={e => e.stopPropagation()}
        style={{
          background: 'white',
          borderRadius: 12,
          margin: 24,
          width: '100%',
          maxWidth: 'none',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
          position: 'relative',
        }}
      >
        <div style={{
          padding: '14px 18px',
          borderBottom: '1px solid var(--line)',
          display: 'flex', alignItems: 'center', gap: 12,
        }}>
          <span style={{ fontFamily: 'ui-monospace, Menlo, monospace', fontSize: 13, color: 'var(--brand-deep)', fontWeight: 700 }}>
            {flow.dlp_id}
          </span>
          <span style={{ fontSize: 14, fontWeight: 600 }}>{flow.dlp_name || flow.title}</span>
          <span className="tag purple">v{flow.current_version}</span>
          <button
            className="btn ghost"
            onClick={downloadHtml}
            style={{ position: 'static', marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 10px', border: '1px solid var(--line)', borderRadius: 6, background: 'white' }}
            title="Download full flowchart as offline HTML"
          >
            <FileCode size={15} /> Download HTML
          </button>
          <button
            className="close"
            onClick={onClose}
            style={{ position: 'static', display: 'flex', alignItems: 'center', gap: 6, padding: '6px 10px', border: '1px solid var(--line)', borderRadius: 6, background: 'white' }}
            title="Close"
          >
            <X size={16} /> Close
          </button>
        </div>
        <div style={{ flex: 1, minHeight: 0 }}>
          <ProcedureFlowPane
            ref={paneRef}
            flow={flow}
            takenPath={takenPath}
            selectedNodeId={selectedNodeId || undefined}
            onNodeClick={onSelectNode}
            fitView
            showHints={false}
            showMinimap
            showNeedsWiring={showNeedsWiring}
          />
        </div>
      </div>
    </div>
  );
}
