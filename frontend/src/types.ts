// Types mirroring the backend's flow JSON + run-walk responses.

export type NodeType = 'start' | 'end' | 'decision' | 'action';
export type ReviewState = 'pending' | 'accepted' | 'edited' | 'rejected';

// ---- Reviewer functions (editable inputs + recompute + approve) --------------
// Where a reviewer's edit to an input value is re-driven in the engine.
export interface OverrideTarget {
  kind: 'claim' | 'state';
  key: string;                       // claim field or state key to override
  type: 'int' | 'float' | 'bool' | 'str';
}
export interface ResolvedInput {
  variable: string;
  value: string;
  source: string;
  override_target?: OverrideTarget;  // present ⇒ this Value cell is editable
}
// Payload sent on recompute/approve: reviewer edits grouped by target kind.
export interface ValueOverrides {
  claim?: Record<string, string>;
  state?: Record<string, string>;
}
// One reviewer change (an edited input value or a toggled decision path) + its reasoning.
export interface ReviewerChange {
  id: string;                        // "val:<kind>.<key>" or "path:<node_id>"
  kind: 'input' | 'path';
  node_id?: string;
  label: string;                     // human-readable description of the change
  reason: string;                    // required reviewer reasoning
}
export interface ClaimReview {
  claim_id: string;
  status: 'processed' | 'none';
  reviewer?: string;
  processed_at?: string;
  disposition?: string;
  final_summary?: string;
  pricing?: unknown;
  executed_path?: string[];
  provided_inputs?: Record<string, string>;
  value_overrides?: ValueOverrides;
  changes?: ReviewerChange[];
  note?: string;
}

export interface FlowInput {
  variable: string;
  value_source?: string;
  data_model_variable: string;
  data_model_source: string;
}

export interface FlowOutput {
  condition: string;
  target_node: string;
  label?: string;
  defer_layout?: boolean;   // viz-only: don't lay this branch on the main spine — stack its subtree below
}

export interface FlowNode {
  id: string;
  type: NodeType;
  label: string;
  description?: string;
  x: number;
  y: number;
  inputs?: FlowInput[];
  validation?: string;
  level?: 'claim' | 'line' | string;   // claim- vs line-level demarcation (task builder)
  outputs?: FlowOutput[];
  next?: string;
  action?: { tool: string; args?: Record<string, unknown> };
  rule_ref?: string;
  review_state?: ReviewState;
  needs_wiring?: boolean;   // mock-wired external input — labeled placeholder to replace with the real system
  source?: SourceAnchor;    // where this node came from in the source DLP PDF (region + section citation)
  end_kind?: string;        // 'deny'|'accept'|'pay'|'route'|'handoff' — terminal classification for end nodes
  _calls?: string;          // resolved sub_task_call: assembler inlined this callee; value = callee title
  call_ref?: string;        // raw builder marker (pre-assembly only); should not appear in assembled view
  _task_return?: boolean;   // assembler-demoted callee exit: sub-task finished, wired back to resume
  applicability?: { raw: string; kind: string }[];  // task-level eligibility clauses (e.g. "Not applicable to
                            // Choice Products"), carried on the task's ENTRY/begin node only — never the shared
                            // root start. kind ∈ exclude | restrict | scope_to.
}

// Per-node source-PDF anchor. bbox = [x,y,w,h] as fractions 0..1 of the page (origin top-left).
export interface SourceAnchor {
  page?: number;            // 1-based page in the source PDF
  bbox?: [number, number, number, number];
  section?: string;         // clean heading text (no "DLP §"/region parens)
  confidence?: 'high' | 'medium' | 'low';
}

export interface FlowVersion {
  version: string;
  effective_date: string;
  policy_status: 'Active' | 'Inactive';
  preview_link?: string;
  reviewer_comments?: string;
  selected_for_compare?: boolean;
}

export type DlpStatus = 'New' | 'In Progress' | 'Pending Approval' | 'Active' | 'Superseded';

export interface AuditEntry {
  ts: string;
  user: string;
  action: 'Created' | 'Edited' | 'Reverted' | 'Saved version' | 'Saved to KB' | 'Approved' | 'Rejected';
  node_id?: string;
  field?: string;
  before?: unknown;
  after?: unknown;
  comment?: string;
  edit_batch?: string;
}

export interface FlowDoc {
  urn?: string;
  dlp_id: string;
  dlp_name?: string;
  title: string;
  current_version: string;
  status?: DlpStatus;
  reviewer?: string;
  created_date?: string;
  effective_date: string;
  region: string;
  lob?: string;
  data_model_ref: string;
  source_doc_ref: string;
  preexisted_in_kb: boolean;
  has_multiple_versions: boolean;
  versions: FlowVersion[];
  audit_trail?: AuditEntry[];
  summary: {
    total_rules: number;
    accepted: number;
    edited: number;
    rejected: number;
    pending?: number;
    action_nodes: number;
    decision_nodes: number;
  };
  nodes: FlowNode[];
  processing_log?: AgenticStep[];
}

export interface AgenticStep {
  step: string;
  status: 'ok' | 'warn' | 'error' | 'skipped';
  detail?: string;
  elapsed_ms?: number;
  ts?: string;
}

export interface InventoryRow {
  urn?: string;
  dlp_id: string;
  dlp_name?: string;
  title: string;
  current_version: string;
  status?: DlpStatus;
  reviewer?: string;
  created_date?: string;
  effective_date?: string;
  region?: string;
  deletable?: boolean;
  summary?: {
    total_rules?: number;
    accepted?: number;
    edited?: number;
    rejected?: number;
    pending?: number;
    action_nodes?: number;
    decision_nodes?: number;
  };
}

export interface UploadDlpReq {
  dlp_name: string;
  dlp_id?: string;
  region?: string;
  lob?: string;
  reviewer: string;
  comment?: string;
  scope?: string[];  // DEV: selected region ids for scope modal
  pend_code?: string; // for the supplemental FR document; defaults to the code in dlp_name
}

export interface ScopeSection {
  id: string;
  name: string;
  scenarios: { id: string; label: string }[];
}

// A background DLP-extraction job (Stage 1 upload runs asynchronously).
export type DlpJobStatus = 'processing' | 'done' | 'error';

export interface JobStep {
  step: string;                                   // milestone label, e.g. "Vision Transcription"
  status: 'ok' | 'warn' | 'error' | 'skipped';
  detail?: string;
  count?: number;                                 // collapsed repeats (e.g. wiring rows)
  ts?: string;
}

export interface DlpJob {
  job_id: string;
  status: DlpJobStatus;
  dlp_name: string;
  dlp_id: string;
  reviewer?: string;
  urn?: string | null;
  node_count?: number | null;
  error?: string | null;
  steps?: JobStep[];
  current_step?: string | null;
  created_at?: string;
  finished_at?: string | null;
}

// A user-facing notification (currently driven by DLP-extraction jobs).
export interface NotificationItem {
  id: string;                 // = job_id
  status: DlpJobStatus;
  title: string;
  body: string;
  dlp_id?: string;
  currentStep?: string | null;
  ts: string;
  read: boolean;
}

export interface EditNodeReq {
  field: string;
  value: unknown;
  user: string;
  comment?: string;
  edit_batch?: string;
}

// ---- Claim --------------------------------------------------------------

export interface Claim {
  claim_id: string;
  claim_number: string;
  new_claim_id?: string;              // Plan internal claim ref (e.g. "MAS7012")
  claim_form: string;
  dos_from: string;
  dos_to: string;
  billed_amount: number | string;
  region: string;
  lob: string;
  member_id: string;
  member_name: string;
  member_dob: string;
  vendor_id: string;
  vendor_name: string;
  provider_id: string;
  provider_name: string;
  pos_code: string;
  pos_zip: string;
  claim_trait: string;
  group_number: string;
  info_codes: string | string[];
  hold_codes: string | string[];
  line_cpt: string;
  line_rev_code?: string;
  line_units: string | number;
  line_charge: string | number;
  modifier_codes?: string | string[];
  // ── Service-line structure (multi-line claims; PRP10 may hold one line) ──
  num_lines?: number;                 // CH_Number_of_Lines
  lines?: ClaimLine[];                // CLAIM_LINE rows
  pend_lines?: PendLine[];            // CLAIM_SUSPEND rows (holds, incl. PRP10)
  scenario?: string;
  // ── New panel fields (all optional — additive) ────────────────────────────
  claim_status?: string;              // e.g. "Pending"
  received_date?: string;             // claim received date (separate from DOS)
  bill_type?: string;                 // UB bill type code (blank for professional)
  prior_auth_id?: string;             // prior auth number where applicable
  cob?: string;                       // COB indicator
  diagnosis_codes?: string[];         // ICD diagnosis codes
  network_status?: string;            // "In Network" | "Out of Network"
  tin?: string;                       // provider/vendor TIN (from CDID)
  npi?: string;                       // provider/vendor NPI (from CDID)
  provider_tin?: string;              // provider TIN as stored on the claim record (datafile1)
  provider_npi?: string;              // provider NPI as stored on the claim record (datafile1)
  place_of_service?: string;          // POS as a name (e.g. "Home") when the code slot isn't numeric
  vendor_specialty?: string;          // vendor specialty description
  // Member demographics (merged from mock_member.json, else scenarios._DEMO)
  member_state?: string;
  member_zip?: string;                // member residential ZIP (demographics)
  member_address?: string;            // member street address (demographics)
  relationship?: string;
  plan_start?: string;
  plan_end?: string;
  contracted?: boolean;               // provider contracted status (CH_Contracted_Non_Contracted)
  demographics?: {
    gender?: string;
    city?: string;
    state?: string;
    zip?: string;
    address_line1?: string;
    subscriber_relationship?: string;
    language_preference?: string;
  };
  // Member benefit / eligibility parameters (mock default assumptions for members not in the
  // eligibility system — used for the cost-share calc; not from the claim source file).
  eligibility?: {
    moop_met?: boolean;
    deductible_balance?: number;
    coinsurance_rate?: number;
    loa_on_file?: boolean;
  };
  // Header financials (populated from walk pricing result)
  header_allowed?: number;
  header_paid?: number;
  header_denied?: number;
  header_member_liability?: number;
}

// CLAIM_LINE (standard model)
export interface ClaimLine {
  line_number: number;                // CLAIM_LINE.line_number
  cpt: string;                        // CLAIM_LINE.cpt_code (CL_Procedure_Code)
  description?: string;               // CL_Procedure_Description (from source)
  modifiers?: string[];               // CLAIM_LINE.modifier_1/2 (CL_Modifier)
  billed?: number;                    // CLAIM_LINE.billed_amount
  pos?: string;                       // place of service
  units?: number;                     // CLAIM_LINE.units (CL_Days_or_Units)
  rev_code?: string | null;
  // ── New line-level fields (additive) ──────────────────────────────────────
  dos_from?: string;
  dos_to?: string;
  line_allowed?: number;
  line_paid?: number;
  line_denied?: number;
  line_copay?: number;
  line_deductible?: number;
  line_coinsurance?: number;
  line_diagnosis?: string;
}

// CLAIM_SUSPEND (standard model) — a hold/pend on the claim
export interface PendLine {
  hold_code: string;                  // CLAIM_SUSPEND.hold_code (CHL_Hold_Code)
  is_line: number;                    // CHL_IsLine (1 = line-level, 0 = header-level)
  line_number: number;                // CHL_Line_Number — which line the hold sits on
  info_indicator?: string;            // CHL_Hold_Informational_Indicator (PEND = actionable)
}

// ---- Run trace ---------------------------------------------------------

export type TraceEvent =
  | { type: 'thinking';    step: number; content: string }
  | { type: 'node_enter';  step: number; node_id: string; label: string; node_type: NodeType }
  | { type: 'node_input';  step: number; node_id: string;
                           inputs_resolved: ResolvedInput[] }
  | { type: 'node_action'; step: number; node_id: string; tool: string;
                           args: Record<string, unknown>;
                           result_summary: string; result: Record<string, unknown>;
                           operation?: string; output?: string; rationale?: string;
                           dlp_excerpt?: string | null; dlp_lines?: string | null; narrative?: string;
                           source?: SourceAnchor }
  | { type: 'node_decide'; step: number; node_id: string; node_label?: string;
                           decision: string; rationale: string; operation?: string;
                           decided_by?: 'engine' | 'human';
                           dlp_excerpt?: string | null; dlp_lines?: string | null; narrative?: string;
                           source?: SourceAnchor }
  | { type: 'node_done';   step: number; node_id: string; next_node_id: string | null }
  | { type: 'input_request'; step: number; node_id: string; question: string;
                           description?: string; suggested?: string; rationale?: string;
                           options: InputOption[];
                           inputs_resolved?: Array<{ variable: string; value: string; source: string }> }
  | { type: 'complete';    step: number; final_disposition: string; summary: string }
  | { type: 'error';       step: number; content: string };

export interface InputOption {
  condition: string;   // value sent back to the engine (e.g. "psi" / "Yes")
  label: string;       // human-readable label for the button
}

// A question the agent puts to the reviewer when it cannot resolve a branch.
export interface PendingInput {
  node_id: string;
  dlp_id?: string;
  question: string;
  description?: string;
  options: InputOption[];
  suggested?: string;                  // the engine's best-guess branch
  rationale?: string;
  inputs_resolved?: Array<{ variable: string; value: string; source: string }>;
}

export interface RunResponse {
  claim_id: string;
  final_disposition: string;
  summary: string;
  traces: TraceEvent[];
  foundry_used: boolean;
  // Human-in-the-loop
  status?: 'complete' | 'awaiting_input';
  pending_input?: PendingInput | null;
  assumptions?: PendingInput[];        // low-confidence calls the agent made on its own
  walk_narrative?: string;             // holistic "agent chatter" — why the claim routed as it did
  end_node_id?: string | null;         // the actual end node the walk reached
  end_node_label?: string | null;      // human label of the reached end state
  pricing?: {                          // financial breakdown (present whenever an amount was computed)
    allowed: number; coinsurance: number; deductible?: number;
    primary_payment?: number;          // COB: amount the primary payer already paid
    paid: number; denied: number;      // paid = Plan payable after COB
    preliminary?: boolean;             // true when the claim did not end in a clean 'priced' state
  } | null;
}
