import { useNavigate } from 'react-router-dom';
import { CheckCircle2, AlertCircle, XCircle, ListChecks, Workflow, Zap, Clock } from 'lucide-react';
import ProcedureFlowPane from '../components/ProcedureFlowPane';
import KpiTile from '../components/KpiTile';
import RuleReviewDonut from '../components/charts/RuleReviewDonut';
import NodeTypeBar from '../components/charts/NodeTypeBar';
import type { FlowDoc } from '../types';

interface Props {
  flow: FlowDoc;
  onBack: () => void;
  onSaveToKB: () => void;
  onReviewApprove: () => void;
}

export default function Summary({ flow, onBack, onSaveToKB, onReviewApprove }: Props) {
  const nav = useNavigate();
  const s = flow.summary;
  const acceptPct = s.total_rules ? Math.round((s.accepted / s.total_rules) * 100) : 0;
  const pendingPct = s.total_rules ? Math.round(((s.pending ?? 0) / s.total_rules) * 100) : 0;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div className="pane-body" style={{ paddingTop: 22, flex: 1, overflowY: 'auto' }}>
        <div className="section-label" style={{ marginTop: 0 }}>Rule Summary</div>

        <div className="kpi-grid">
          <KpiTile label="Total Rules"   value={s.total_rules} Icon={ListChecks} />
          <KpiTile label="Pending"       value={s.pending ?? 0} delta={`${pendingPct}% to review`} Icon={Clock} />
          <KpiTile label="Accepted"      value={s.accepted}    delta={`${acceptPct}% acceptance`} Icon={CheckCircle2} variant="green" />
          <KpiTile label="Edited"        value={s.edited}      Icon={AlertCircle}                 variant="warn" />
          <KpiTile label="Rejected"      value={s.rejected}    Icon={XCircle}                     variant="red" />
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14 }}>
          <div style={{ background: 'white', border: '1px solid var(--line)', borderRadius: 10, padding: 16 }}>
            <div className="section-label" style={{ marginTop: 0 }}>Review breakdown</div>
            <RuleReviewDonut flow={flow} />
          </div>
          <div style={{ background: 'white', border: '1px solid var(--line)', borderRadius: 10, padding: 16 }}>
            <div className="section-label" style={{ marginTop: 0 }}>Node composition</div>
            <NodeTypeBar flow={flow} />
            <div style={{ display: 'flex', gap: 14, marginTop: 8, fontSize: 11.5, color: 'var(--muted)' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <Workflow size={12} color="#dcb800" /> {s.decision_nodes} decisions
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <Zap size={12} color="#0b5ed7" /> {s.action_nodes} actions
              </span>
            </div>
          </div>
        </div>

        <div className="section-label" style={{ marginTop: 24 }}>Overall Decision Tree</div>
        <div style={{ height: 460, border: '1px solid var(--line)', borderRadius: 10, overflow: 'hidden', background: 'white' }}>
          <ProcedureFlowPane flow={flow} fitView showHints={false} showMinimap={false} />
        </div>
      </div>

      <div style={{ borderTop: '1px solid var(--line)', padding: '12px 18px', display: 'flex', gap: 10, justifyContent: 'flex-end' }}>
        <button className="btn" onClick={onBack}>‹ Back</button>
        <button className="btn" onClick={onReviewApprove}>Review &amp; Approve</button>
        <button className="btn solid-blue" onClick={onSaveToKB}>Save to Knowledge Base</button>
        <button className="btn primary" onClick={() => nav('/inventory')}>Go to Case Inventory</button>
      </div>
    </div>
  );
}
