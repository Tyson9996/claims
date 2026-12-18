import type {
  AuditEntry, Claim, ClaimReview, DlpJob, EditNodeReq, FlowDoc, FlowNode, InventoryRow, RunResponse,
  ReviewerChange, ScopeSection, UploadDlpReq, ValueOverrides,
} from './types';
import { isVisibleClaim } from './visibleClaims';

const BASE = '';   // Vite proxies /api -> :8000

async function j<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${BASE}${path}`, init);
  if (!r.ok) throw new Error(`${r.status} ${r.statusText} on ${path}`);
  return r.json();
}

async function post<T>(path: string, body: unknown): Promise<T> {
  return j<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body:    JSON.stringify(body ?? {}),
  });
}

export const api = {
  // claims
  // POC demo: surface ONLY the primary MAS7012 claim everywhere this list is consumed (Landing
  // "Awaiting review" count, the claim-selector modal), and dedup by claim_id so a duplicated row
  // (e.g. a base claim also present as a playground inject) can't inflate the count.
  listClaims: ()           => j<{ claims: Claim[] }>(`${import.meta.env.BASE_URL}api/claims`).then(d => {
    const seen = new Set<string>();
    return d.claims.filter(c => {
      if (!isVisibleClaim(c.new_claim_id, c.claim_number, c.claim_id)) return false;
      if (seen.has(c.claim_id)) return false;
      seen.add(c.claim_id);
      return true;
    });
  }),
  getClaim:   (id: string) => j<Claim>(`${import.meta.env.BASE_URL}api/claims/${id}`),
  walkClaim:  (id: string, dlpId?: string, providedInputs?: Record<string, string>,
               valueOverrides?: ValueOverrides) =>
                j<RunResponse>(`${import.meta.env.BASE_URL}api/claims/${id}/walk${dlpId ? `?dlp_id=${encodeURIComponent(dlpId)}` : ''}`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body:    JSON.stringify({
                    provided_inputs: providedInputs ?? {},
                    value_overrides: valueOverrides ?? {},
                  }),
                }),
  // REVIEWER FUNCTIONS — commit the reviewer-corrected result.
  approveClaim: (id: string, dlpId: string | undefined, payload: {
                   reviewer?: string;
                   provided_inputs?: Record<string, string>;
                   value_overrides?: ValueOverrides;
                   changes?: ReviewerChange[];
                   note?: string;
                 }) =>
                j<ClaimReview>(`${import.meta.env.BASE_URL}api/claims/${id}/approve${dlpId ? `?dlp_id=${encodeURIComponent(dlpId)}` : ''}`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body:    JSON.stringify(payload),
                }),
  getClaimReview: (id: string) => j<ClaimReview>(`${import.meta.env.BASE_URL}api/claims/${id}/review`),

  // dlps
  listDlps:   ()              => j<{ dlps: InventoryRow[] }>(`${import.meta.env.BASE_URL}api/dlps`).then(d => d.dlps),
  getDlp:     (dlpId: string) => j<FlowDoc>(`${import.meta.env.BASE_URL}api/dlps/${dlpId}`),
  scanScope: (file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return j<{ sections: ScopeSection[]; total_chars: number }>(
      `${import.meta.env.BASE_URL}api/dlp/scan-scope`, { method: 'POST', body: fd },
    );
  },
  // Starts a BACKGROUND extraction job and returns immediately with the job handle.
  createDlp:  (req: UploadDlpReq, file?: File | null, supplement?: File | null) => {
    const fd = new FormData();
    if (file) fd.append('file', file);
    if (supplement) fd.append('supplement', supplement);
    fd.append('pend_code', req.pend_code ?? '');
    fd.append('dlp_name', req.dlp_name);
    fd.append('dlp_id',   req.dlp_id   ?? '');
    fd.append('region',   req.region   ?? 'All Markets');
    fd.append('lob',      req.lob      ?? 'Commercial');
    fd.append('reviewer', req.reviewer);
    fd.append('comment',  req.comment  ?? '');
    fd.append('scope',    JSON.stringify(req.scope ?? []));
    return j<DlpJob>(`${import.meta.env.BASE_URL}api/dlps`, { method: 'POST', body: fd });
  },
  listDlpJobs: () => j<{ jobs: DlpJob[] }>(`${import.meta.env.BASE_URL}api/dlps/jobs`).then(d => d.jobs),
  getDlpJob:   (jobId: string) => j<DlpJob>(`${import.meta.env.BASE_URL}api/dlps/jobs/${jobId}`),
  editNode:   (dlpId: string, nodeId: string, req: EditNodeReq) =>
                post<FlowDoc>(`${import.meta.env.BASE_URL}api/dlps/${dlpId}/nodes/${nodeId}`, req),
  undoNode:   (dlpId: string, nodeId: string, user: string) =>
                post<FlowDoc>(`${import.meta.env.BASE_URL}api/dlps/${dlpId}/nodes/${nodeId}/undo`, { user }),
  addNode:    (dlpId: string, node: Partial<FlowNode>, user: string, comment = '') =>
                post<FlowDoc>(`${import.meta.env.BASE_URL}api/dlps/${dlpId}/nodes`, { node, user, comment }),
  deleteNode: (dlpId: string, nodeId: string, user: string, comment = '') =>
                j<FlowDoc>(`${import.meta.env.BASE_URL}api/dlps/${dlpId}/nodes/${nodeId}`, {
                  method: 'DELETE',
                  headers: { 'Content-Type': 'application/json' },
                  body:    JSON.stringify({ user, comment }),
                }),
  convertFormula: (dlpId: string, nodeId: string, plainText: string,
                   variables?: string[], conditions?: string[]) =>
                post<{ expression: string; explanation: string; valid: boolean; warnings: string[]; used_llm: boolean }>(
                  `${import.meta.env.BASE_URL}api/dlps/${dlpId}/nodes/${nodeId}/formula`,
                  { plain_text: plainText, variables, conditions }),
  promoteDlp: (dlpId: string, user: string, comment = '') =>
                post<FlowDoc>(`${import.meta.env.BASE_URL}api/dlps/${dlpId}/promote`, { user, comment }),
  listAudit:  (dlpId: string) =>
                j<{ audit: AuditEntry[] }>(`${import.meta.env.BASE_URL}api/dlps/${dlpId}/audit`).then(d => d.audit),

  // demo
  resetDemo:       ()                  => post<{ ok: boolean; hidden_ids: string[] }>(`${import.meta.env.BASE_URL}api/demo/reset`, {}),
  createDemoCases: (dlpIds: string[])  => post<{ claims: Claim[] }>(`${import.meta.env.BASE_URL}api/demo/cases`, { dlp_ids: dlpIds }),
  deleteClaim:     (id: string)        => j<{ ok: boolean }>(`${import.meta.env.BASE_URL}api/claims/${id}`, { method: 'DELETE' }),
  deleteDlp:       (id: string)        => j<{ ok: boolean }>(`${import.meta.env.BASE_URL}api/dlps/${id}`, { method: 'DELETE' }),
};
