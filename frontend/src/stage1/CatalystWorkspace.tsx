import { useEffect, useMemo, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { Panel, PanelGroup, PanelResizeHandle } from 'react-resizable-panels';
import { Download, Sparkles, FlaskConical, AlertCircle } from 'lucide-react';
import BreadcrumbTab from '../components/BreadcrumbTab';
import PaneTabs from '../components/PaneTabs';
import ProcedureFlowPane from '../components/ProcedureFlowPane';
import AIInsightsChat, { type ChatMsg, type Chip } from '../components/AIInsightsChat';
import VersionDetails from './VersionDetails';
import RuleValidation from './RuleValidation';
import Summary from './Summary';
import ParseAnimation from './ParseAnimation';
import AuditTrail from './AuditTrail';
import DlpDocPane from './DlpDocPane';
import PdfRegionViewer from '../components/PdfRegionViewer';
import AgenticLog from './AgenticLog';
import LlmTestTab from './LlmTestTab';
import DataModelTab from './DataModelTab';
import Modal from '../components/Modal';
import FlowModal from '../components/FlowModal';
import ClaimSelectorModal from '../components/ClaimSelectorModal';
import SlideOverChat from '../components/SlideOverChat';
import { api } from '../api';
import type { FlowDoc } from '../types';

type LeftTab  = 'dlp' | 'flow';
type RightTab = 'versions' | 'rules' | 'summary' | 'audit' | 'log' | 'llmtest' | 'datamodel';

const CURRENT_USER = 'Mehul Kamath';

export default function CatalystWorkspace() {
  const { dlpId = '' } = useParams();
  const [params] = useSearchParams();
  const startWithParse = params.get('parse') === '1';

  const [parsing, setParsing] = useState(startWithParse);
  const [flow,    setFlow]    = useState<FlowDoc | null>(null);
  const [leftTab,  setLeftTab]  = useState<LeftTab>('dlp');
  const [rightTab, setRightTab] = useState<RightTab>('versions');
  const [savedModal, setSavedModal] = useState(false);
  const [auditRefresh, setAuditRefresh] = useState(0);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [showFlowModal, setShowFlowModal] = useState(false);
  const [chatOpen, setChatOpen] = useState(false);
  const [rubberband, setRubberband] = useState(false);
  const [showClaimModal, setShowClaimModal] = useState(false);
  const [showNeedsWiring, setShowNeedsWiring] = useState(true);

  useEffect(() => {
    api.getDlp(dlpId).then(setFlow).catch(console.error);
  }, [dlpId]);

  function refreshFlow(updated: FlowDoc) {
    setFlow(updated);
    setAuditRefresh(k => k + 1);
  }

  async function saveToKB() {
    if (!flow) return;
    const updated = await api.promoteDlp(flow.dlp_id, CURRENT_USER, `Promoted v${flow.current_version} to Active.`);
    refreshFlow(updated);
    setSavedModal(true);
  }

  // Click on flow toggles selection; click again on the same node deselects.
  function selectFromFlow(id: string) {
    if (selectedNodeId === id) { setSelectedNodeId(null); return; }
    setSelectedNodeId(id);
    setRightTab('rules');
  }

  function selectFromAccordion(id: string) {
    setSelectedNodeId(id);
  }
  // Output "target node" link → jump to that node in the left Procedure Flow tab.
  function navigateToNode(id: string) {
    setLeftTab('flow');
    setSelectedNodeId(id);
  }

  const dlpCode = (flow?.dlp_name || flow?.title || '').split(/\s*[—–-]\s*/)[0].trim() || (flow?.dlp_id ?? '');

  function downloadJson() {
    const blob = new Blob([JSON.stringify(flow, null, 2)], { type: 'application/json' });
    const url  = URL.createObjectURL(blob);
    const a    = document.createElement('a');
    a.href     = url;
    a.download = `${flow!.dlp_id}_v${flow!.current_version}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  // ---- AI Insights chat content ---------------------------------------------

  const activeNode = useMemo(
    () => (flow?.nodes || []).find(n => n.id === selectedNodeId),
    [flow, selectedNodeId],
  );

  const initialChat: ChatMsg[] = useMemo(() => flow ? [
    { from: 'agent',
      body: `I have parsed ${flow.dlp_id} into ${flow.summary.total_rules} rules `
          + `(${flow.summary.action_nodes} actions, ${flow.summary.decision_nodes} decisions). `
          + `Pick a node on the flow or use a chip below.` },
  ] : [{ from: 'agent', body: 'Loading…' }], [flow]);

  const chips: Chip[] = useMemo(() => {
    if (!flow) return [];
    const node = activeNode;
    const out: Chip[] = [];

    if (node) {
      out.push({
        label: 'Why was this edited?',
        prompt: `Why was node "${node.label}" edited?`,
        reply: (() => {
          const audits = (flow.audit_trail || []).filter(a => a.node_id === node.id && a.action === 'Edited');
          if (!audits.length) return `No edits recorded for "${node.label}".`;
          const last = audits[audits.length - 1];
          return `Last edited by ${last.user} on ${formatTs(last.ts)}.\nField: ${last.field}\nFrom: ${String(last.before)}\nTo:   ${String(last.after)}\nNote: ${last.comment || '—'}`;
        })(),
      });
      out.push({
        label: 'Show source rule',
        prompt: `Where does "${node.label}" come from in the source DLP?`,
        reply: `Node "${node.label}" maps to ${node.rule_ref?.replace('§','Section ') || '(no rule_ref)'} in ${flow.source_doc_ref}.`,
      });
      out.push({
        label: 'What does this validate?',
        prompt: `What does node "${node.label}" actually do?`,
        reply: `${node.description || '(no description)'}\n\nValidation: ${node.validation || '(deterministic action — no validation expression)'}`,
      });
    } else {
      out.push({
        label: 'Show overall stats',
        prompt: 'How does this DLP look overall?',
        reply: `Total rules: ${flow.summary.total_rules}. Accepted ${flow.summary.accepted}, edited ${flow.summary.edited}, rejected ${flow.summary.rejected}. Action nodes ${flow.summary.action_nodes}, decision nodes ${flow.summary.decision_nodes}. Status: ${flow.status}.`,
      });
    }

    out.push({
      label: 'Recent edits',
      prompt: 'What has changed recently in this DLP?',
      reply: (() => {
        const recents = (flow.audit_trail || []).slice(-5).reverse();
        if (!recents.length) return 'No audit history yet.';
        return recents.map(a => `${formatTs(a.ts)} · ${a.user} · ${a.action}${a.node_id ? ` on ${a.node_id}` : ''}: ${a.comment || '—'}`).join('\n');
      })(),
    });

    out.push({
      label: 'Save & promote',
      prompt: 'Promote this DLP to the Knowledge Base.',
      reply: 'Click Save to Knowledge Base on the Summary tab. The current version becomes Active and older versions move to Superseded.',
    });

    return out;
  }, [flow, activeNode]);

  async function askAgent(question: string): Promise<string> {
    const r = await fetch(`${import.meta.env.BASE_URL}api/agent/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        stage: 'catalyst',
        message: question,
        dlp_id: flow?.dlp_id,
        node_id: selectedNodeId,
      }),
    });
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const j = await r.json();
    return j.reply || '(empty reply)';
  }

  // -------------------------------------------------------------------------

  if (!flow) return <div className="placeholder-page">Loading DLP…</div>;
  if (parsing) {
    return (
      <div className="workspace">
        <ParseAnimation onDone={() => setParsing(false)} />
      </div>
    );
  }

  return (
    <div className="workspace">
      <BreadcrumbTab
        title={`URN — ${flow.urn || '—'} / ${flow.dlp_id.replace('DIN-', '')}`}
        fields={[
          { label: 'URN',           value: flow.urn || '—' },
          { label: 'DLP',           value: flow.dlp_name || flow.title },
          { label: 'Version',       value: `v${flow.current_version}` },
          { label: 'Effective Date', value: flow.effective_date },
        ]}
      />

      <div className="workspace-card" style={{ flex: 1, minHeight: 0 }}>
        {/* Top header strip — meta + AI Insights button */}
        <div style={{
          padding: '8px 16px',
          display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 8,
          borderBottom: '1px solid var(--line)',
          fontSize: 12, color: 'var(--muted)',
          flexShrink: 0,
        }}>
          <span className="tag purple">v{flow.current_version}</span>
          <span style={{
            padding: '2px 10px', borderRadius: 999, fontSize: 11, fontWeight: 700,
            ...(STATUS_STYLE[flow.status || 'New']),
          }}>{flow.status || 'New'}</span>
          <button
            onClick={() => setShowNeedsWiring(v => !v)}
            title={showNeedsWiring ? 'Hide the "needs wiring" labels on the flow and rule list' : 'Show the "needs wiring" labels on the flow and rule list'}
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 6,
              padding: '4px 10px', fontSize: 12, fontWeight: 600,
              border: `1px solid ${showNeedsWiring ? 'var(--brand)' : 'var(--line)'}`,
              borderRadius: 6, cursor: 'pointer',
              background: showNeedsWiring ? 'var(--brand-soft)' : 'white',
              color: showNeedsWiring ? 'var(--brand-deep)' : 'var(--muted)',
              transition: 'all 0.15s',
            }}
          >
            <AlertCircle size={14} /> Wiring labels: {showNeedsWiring ? 'On' : 'Off'}
          </button>
          <button
            className="btn"
            onClick={downloadJson}
            title={`Download ${flow.dlp_id} v${flow.current_version} as JSON`}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
          >
            <Download size={14} /> JSON
          </button>
          <button
            className="btn"
            onClick={() => setShowClaimModal(true)}
            title="Process a claim against this DLP"
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
          >
            <FlaskConical size={14} /> Test with Claim
          </button>
          <button
            className="btn primary"
            onClick={() => setChatOpen(true)}
            style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginLeft: 4 }}
            title="Open AI Insights"
          >
            <Sparkles size={14} /> AI Insights
          </button>
        </div>

        {/* 2-pane split — each pane owns its own tabs */}
        <div style={{ flex: 1, minHeight: 0 }}>
          <PanelGroup
            direction="horizontal"
            autoSaveId={`catalyst-v3-${flow.dlp_id}`}
            style={{ height: '100%' }}
          >
            {/* LEFT — DLP Document / Procedure Flow */}
            <Panel defaultSize={32} minSize={18}>
              <div style={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                <div style={{ display: 'flex', alignItems: 'center' }}>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <PaneTabs
                      tabs={[
                        { id: 'dlp',  label: 'DLP Document'   },
                        { id: 'flow', label: 'Procedure Flow' },
                      ]}
                      active={leftTab}
                      onChange={setLeftTab}
                    />
                  </div>
                  {leftTab === 'dlp' && (
                    <button
                      onClick={() => setRubberband(r => !r)}
                      title={rubberband ? 'Switch to standard PDF view' : 'Trace nodes to their region in the source PDF'}
                      style={{
                        flexShrink: 0, marginRight: 8,
                        padding: '3px 10px', fontSize: 11, fontWeight: 600,
                        border: `1px solid ${rubberband ? 'var(--brand)' : 'var(--line)'}`,
                        borderRadius: 6, cursor: 'pointer',
                        background: rubberband ? 'var(--brand-soft)' : 'white',
                        color: rubberband ? 'var(--brand-deep)' : 'var(--muted)',
                        transition: 'all 0.15s',
                      }}
                    >
                      ◎ {rubberband ? 'Trace ON' : 'Trace to source'}
                    </button>
                  )}
                </div>
                <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                  {leftTab === 'dlp' && !rubberband && <DlpDocPane flow={flow} />}
                  {leftTab === 'dlp' &&  rubberband && (
                    <PdfRegionViewer
                      dlpId={flow.dlp_id}
                      nodes={flow.nodes}
                      selectedNodeId={selectedNodeId}
                      onSelectNode={selectFromFlow}
                    />
                  )}
                  {leftTab === 'flow' && (
                    <ProcedureFlowPane
                      flow={flow}
                      selectedNodeId={selectedNodeId || undefined}
                      onNodeClick={selectFromFlow}
                      onMaximize={() => setShowFlowModal(true)}
                      showNeedsWiring={showNeedsWiring}
                    />
                  )}
                </div>
              </div>
            </Panel>

            <PanelResizeHandle className="kp-split-handle" />

            {/* RIGHT — Versions / Rules / Summary / Audit */}
            <Panel defaultSize={68} minSize={32}>
              <div style={{ height: '100%', minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                <PaneTabs
                  tabs={[
                    { id: 'versions', label: 'Version Details' },
                    { id: 'rules',    label: 'Rule Validation' },
                    { id: 'summary',  label: 'Summary' },
                    { id: 'audit',    label: `Audit Trail${flow.audit_trail?.length ? ` (${flow.audit_trail.length})` : ''}` },
                    { id: 'log',       label: 'Agentic Log' },
                    { id: 'llmtest',   label: '🧪 Token & Fallback' },
                    { id: 'datamodel', label: 'Data Model' },
                  ]}
                  active={rightTab}
                  onChange={setRightTab}
                  variant="underline"
                />
                <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
                  {rightTab === 'versions' && <VersionDetails flow={flow} onNext={() => setRightTab('rules')} />}
                  {rightTab === 'rules'    && <RuleValidation flow={flow}
                                                              reviewer={CURRENT_USER}
                                                              onBack={() => setRightTab('versions')}
                                                              onNext={() => setRightTab('summary')}
                                                              onFlowChanged={refreshFlow}
                                                              selectedNodeId={selectedNodeId}
                                                              onSelectNode={selectFromAccordion}
                                                              onNavigateToNode={navigateToNode}
                                                              showNeedsWiring={showNeedsWiring} />}
                  {rightTab === 'summary'  && <Summary flow={flow}
                                                       onBack={() => setRightTab('rules')}
                                                       onSaveToKB={saveToKB}
                                                       onReviewApprove={() => alert('Routed for approval.')} />}
                  {rightTab === 'audit'    && <AuditTrail dlpId={flow.dlp_id} refreshKey={auditRefresh} />}
                  {rightTab === 'log'      && <AgenticLog flow={flow} />}
                  {rightTab === 'llmtest'   && <LlmTestTab flow={flow} />}
                  {rightTab === 'datamodel' && <DataModelTab flow={flow} />}
                </div>
              </div>
            </Panel>
          </PanelGroup>
        </div>
      </div>

      {/* Slide-over AI Insights chat */}
      <SlideOverChat open={chatOpen} onClose={() => setChatOpen(false)}>
        <AIInsightsChat
          agentName="Claims Agent"
          initialMessages={initialChat}
          chips={chips}
          onAsk={askAgent}
          onClose={() => setChatOpen(false)}
        />
      </SlideOverChat>

      <FlowModal
        open={showFlowModal}
        onClose={() => setShowFlowModal(false)}
        flow={flow}
        selectedNodeId={selectedNodeId}
        onSelectNode={selectFromFlow}
        showNeedsWiring={showNeedsWiring}
      />

      <Modal
        open={savedModal}
        onClose={() => setSavedModal(false)}
        title="Saved to Knowledge Base"
        body={`${flow.title} v${flow.current_version} is now Active. Older versions superseded.`}
      />

      <ClaimSelectorModal
        open={showClaimModal}
        onClose={() => setShowClaimModal(false)}
        dlpId={flow.dlp_id}
        dlpCode={dlpCode}
      />
    </div>
  );
}

function formatTs(iso?: string) {
  if (!iso) return '';
  const d = new Date(iso);
  return isNaN(+d) ? iso : d.toLocaleString();
}

const STATUS_STYLE: Record<string, React.CSSProperties> = {
  'New':              { background: '#eef0f3', color: '#5b6470' },
  'In Progress':      { background: '#fff3e0', color: '#b85c00' },
  'Pending Approval': { background: '#E6F0F6', color: '#003B71' },
  'Active':           { background: '#e6f4ec', color: '#0f7b3a' },
  'Superseded':       { background: '#eef0f3', color: '#8b919b' },
};
