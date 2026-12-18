import { Download } from 'lucide-react';
import type { FlowDoc } from '../types';

// Builds the downloadable diagnostics bundle for a DLP: the agentic processing log,
// the LLM call log (token usage per call), and a token + fallback summary.
export function buildDiagnostics(flow: FlowDoc) {
  const llm: any[] = (flow as any).llm_call_log || [];
  const proc = flow.processing_log || [];
  const sum = (k: string) => llm.reduce((a, c) => a + (Number(c?.[k]) || 0), 0);

  const fallbackUsed = llm.some(c => c.fallback && c.status === 'success');
  const allFailed    = llm.length > 0 && llm.every(c => c.status === 'failed');
  const truncated    = llm.some(c => c.truncated || c.finish_reason === 'length');
  const successCall  = llm.find(c => c.status === 'success');

  return {
    dlp_id:      flow.dlp_id,
    dlp_name:    flow.dlp_name || flow.title,
    exported_at: new Date().toISOString(),
    token_summary: {
      calls:                   llm.length,
      total_prompt_tokens:     sum('prompt_tokens'),
      total_completion_tokens: sum('completion_tokens'),
      total_reasoning_tokens:  sum('reasoning_tokens'),
      total_tokens:            sum('total_tokens'),
    },
    fallback_summary: {
      fallback_used:        fallbackUsed,
      all_providers_failed: allFailed,
      truncated,
      successful_provider:  successCall ? successCall.provider : null,
      successful_model:     successCall ? successCall.model : null,
    },
    llm_call_log:   llm,
    processing_log: proc,
  };
}

export function downloadDiagnostics(flow: FlowDoc) {
  const data = buildDiagnostics(flow);
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const url  = URL.createObjectURL(blob);
  const a    = document.createElement('a');
  const stamp = new Date().toISOString().slice(0, 10);
  a.href = url;
  a.download = `${flow.dlp_id || 'dlp'}_agentic_log_${stamp}.json`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function DownloadDiagnosticsButton({ flow, label = 'Download JSON' }: { flow: FlowDoc; label?: string }) {
  const hasData = (flow.processing_log?.length || 0) > 0 || (((flow as any).llm_call_log || []).length > 0);
  return (
    <button
      className="btn ghost"
      onClick={() => downloadDiagnostics(flow)}
      disabled={!hasData}
      title={hasData
        ? 'Download the agentic log + token usage + fallback details as JSON'
        : 'No processing log for this DLP (pre-seeded DLPs have none)'}
      style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12 }}
    >
      <Download size={13} /> {label}
    </button>
  );
}
