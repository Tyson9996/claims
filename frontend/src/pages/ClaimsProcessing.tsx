import ScenariosPane from '../stage2/ScenariosPane';

export default function ClaimsProcessing() {
  return (
    <div className="workspace scroll">
      <div className="breadcrumb-row">
        <div className="breadcrumb-tab"><span>Claims Processing</span></div>
      </div>

      <ScenariosPane />

      <style>{`
        @keyframes spin { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
      `}</style>
    </div>
  );
}
