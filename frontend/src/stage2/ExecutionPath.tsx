import ProcedureFlowPane from '../components/ProcedureFlowPane';
import type { FlowDoc, RunResponse } from '../types';

interface Props {
  flow: FlowDoc;
  takenPath: string[];
  run?: RunResponse | null;
}

export default function ExecutionPath({ flow, takenPath }: Props) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100%', minHeight: 0 }}>
      <div style={{ padding: '12px 18px', display: 'flex', alignItems: 'center', gap: 10, borderBottom: '1px solid var(--line)' }}>
        <span style={{ color: 'var(--brand)', fontWeight: 600, fontSize: 13 }}>Detailed flow execution</span>
      </div>
      <div style={{ flex: 1, minHeight: 0 }}>
        <ProcedureFlowPane flow={flow} takenPath={takenPath} fitView showHints={false} />
      </div>
    </div>
  );
}
