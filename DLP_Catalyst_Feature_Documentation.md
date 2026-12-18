# DLP Catalyst — Feature Documentation

**Project:** ClaimsAdvisor Agent (KP_2)
**Stage:** Stage 1 of 2
**Version documented:** As-built, July 2026
**Purpose:** Baseline for UI/UX requirements planning

---

## 1. Overview

The DLP Catalyst is Stage 1 of the ClaimsAdvisor Agent application. A **Desk Level Procedure (DLP)** is a Kaiser Permanente internal policy document that defines exactly how a claims examiner should handle a specific hold code or claim scenario (e.g., AUH12 = Authorization Not Found, PRP10 = Manual Pricing).

The **Catalyst** is the AI-powered pipeline that converts a DLP PDF into a machine-executable decision graph, validates it, and promotes it to an active Knowledge Base so it can drive automated claim processing in Stage 2 (ClaimsWorkspace).

### Lifecycle

```
Upload PDF → AI Extraction (background) → Human Review → Promote to Active KB
```

1. Reviewer uploads a DLP PDF with metadata
2. AI agent pipeline extracts the decision logic into a typed node graph
3. Human reviewer edits and accepts each rule node
4. DLP is promoted to "Active" and becomes available for claim processing

---

## 2. Navigation Structure

| Route | Page |
|---|---|
| `/dtp-inventory` | DTP Inventory — master list of all DLPs |
| `/catalyst/:dlpId` | Catalyst Workspace — per-DLP review and editing |
| `/notifications` | Notification history for extraction jobs |

---

## 3. DTP Inventory Page

**Route:** `/dtp-inventory`

### 3.1 Table

Displays all DLPs (seeded + uploaded) with the following columns:

| Column | Details |
|---|---|
| Checkbox | Enables bulk selection for delete |
| URN | Unique reference number |
| DLP Name | Display name |
| DLP ID | Monospace code (e.g., PRP10, AUH12) |
| Version | Current version number |
| Created Date | Date of upload or seeding |
| DLP Status | Color-coded pill: New / In Progress / Pending Approval / Active / Superseded |
| Reviewer | Assigned reviewer name |

### 3.2 Header Controls

- **Search** — filters the table in real time
- **Delete** (bulk) — appears only when rows are checked; deletes selected DLPs (built-in seed DLPs are protected)
- **Reset Demo** — wipes all uploads, hides all seed DLPs except PRP10; restores a clean demo state
- **Load New DLP** — primary action button, opens the Upload DLP Modal

### 3.3 Auto-refresh

The table listens for a `ca-dlp-job-done` custom browser event emitted when a background extraction job completes, and refreshes automatically without requiring a page reload.

---

## 4. Upload DLP Modal

Triggered by "Load New DLP." A two-step modal flow.

### 4.1 Step 1 — File and Metadata

**PDF drop zone**
- Drag-and-drop or click to browse
- Accepts PDF only, max 25 MB
- Filename is shown after selection

**Form fields**

| Field | Type | Notes |
|---|---|---|
| DLP Name | Text | Auto-inferred from filename if it matches an existing DLP |
| DIN / URN | Text | Auto-inferred from filename; displays "will create new version" badge if a match is found |
| Region | Dropdown | All Markets / NCAL / SCAL / NW / MAS / CO / GA / HI |
| Line of Business | Dropdown | Commercial / Medicare / Medicaid / Medi-Cal / OHP / KPSA / KPSR |
| Reviewer | Text | Assigned reviewer name |
| Notes | Textarea | Optional free-text notes |

**"Detect sections" action**
- Calls `POST /api/dlp/scan-scope`
- Parses the PDF text to identify regional scope sections
- Transitions to Step 2

### 4.2 Step 2 — Scope Selection (ScopeModal)

- Lists detected regional sections from the PDF
- User selects which sections to include in the extraction
- "Confirm" submits the full upload request to `POST /api/dlps` (multipart form, 202 Accepted)
- Modal closes immediately; extraction runs in the background

---

## 5. Catalyst Workspace

**Route:** `/catalyst/:dlpId`

A two-panel resizable layout. Default split: left panel 32%, right panel 68%.

### 5.1 Header Bar

Persistent across the workspace:

| Element | Behavior |
|---|---|
| DLP name + ID | Static display |
| Version tag | Current version number |
| Status badge | Current DLP status |
| Wiring labels toggle | On/Off — shows or hides "needs wiring" badges on nodes |
| JSON download | Downloads the full FlowDoc JSON |
| Test with Claim | Opens ClaimSelectorModal to run a live claim through this DLP |
| AI Insights | Opens the SlideOverChat panel |

**SlideOverChat (AI Insights)**
- Slides in from the right edge
- Pre-populated shortcut chips: "Why was this edited?", "Show source rule", "What does this validate?", "Recent edits", "Save & promote"
- Free-text input; submits to `POST /api/agent/chat` with `stage: 'catalyst'`
- Responses stream back in a conversation view

---

### 5.2 Left Panel — Two Tabs

#### Tab 1: DLP Document

Displays the source PDF for reference while reviewing rules.

**Standard view (default)**
- Renders the stored PDF in an `<iframe>` via `GET /api/dlps/{dlp_id}/document`
- Shows a placeholder if no PDF was stored

**Trace to Source mode (toggle)**
- Replaces the iframe with a PDF.js canvas renderer
- Each page is rendered on a `<canvas>` with transparent text-layer `<span>` overlays
- Hovering over PDF text fuzzy-matches it (word-overlap scoring) against all node labels and descriptions
- The matching node in the right panel is highlighted in real time
- A "rubberband" indicator bar at the top of the panel shows the matched node name

**Region highlight mode (via PdfRegionViewer)**
- When a node with `source.bbox` and `source.page` anchors is selected in the right panel
- Precise bounding-box highlights are drawn on the PDF canvas at the stored coordinates

#### Tab 2: Procedure Flow

- An interactive React Flow canvas rendering the entire decision-tree graph
- Nodes are color-coded by type (decision, action, router, etc.)
- Clicking a node selects it and switches the right panel to the Rule Validation tab, focused on that node

---

### 5.3 Right Panel — Seven Tabs

#### Tab 1: Version Details

- Shows `preexisted_in_kb` and `has_multiple_versions` flags
- Table of all versions with columns: Version Number, Effective Date, Status (Active / Inactive pill), Reviewer Comments (editable inline)
- Select exactly 2 versions to enable "Compare Selection" → opens VersionCompareModal

#### Tab 2: Rule Validation

The primary editing surface for the decision graph.

**Sub-tabs:** JSON Editor | Inferred Flow

**JSON Editor toolbar:**
- Text filter — filters nodes in real time by label or description
- Node type filter dropdown
- Review state filter dropdown (includes "needs wiring" filter)
- Collapse All / Expand All
- Add Node button

**Node list**
- Rendered in DFS-traversal flow order with depth indentation
- Branch-condition pills shown when a node is nested under a conditional branch
- Each row shows: type dot, label, review-state pill, "needs wiring" badge (when flagged), unsaved/saved flash indicators, source section citation

**Expanded node editor (accordion body)**

| Field | Type | Notes |
|---|---|---|
| Node type | Dropdown | Decision, Action, Router, etc. |
| Action / Tool | Dropdown | Specific action or tool called |
| Label | Text | Human-readable node name |
| Review state | Dropdown | Pending / Accepted / Edited / Rejected |
| Description | Textarea | Full description of what this node does |
| Input Variables | Editable table | Columns: variable name, data_model_variable, data_model_source |
| Validation Formula | Textarea + AI assist | Plain-language rule → "Generate" button → calls `/api/dlps/{id}/nodes/{nid}/formula` → fills textarea |
| Output Branches | Editable table | Condition + target_node dropdown + "↗" jump link (for conditional nodes) |
| Next | Single-target selector | Target node dropdown (for linear nodes) |
| Inbound Edges | List | Who routes to this node; add/remove wiring buttons |

**Node actions:** Save · Undo last save · Reset · Delete

Any content edit automatically transitions review_state from Pending or Accepted → Edited.

**Inferred Flow sub-tab**
- Displays the ProcedureFlowPane canvas for spatial context while in the editing tab

#### Tab 3: Summary

- KPI tiles: Total Rules · Pending % · Accepted % · Edited · Rejected
- Donut chart: rule review state breakdown
- Bar chart: node type composition
- Full-size interactive flow canvas
- Footer action buttons: Back · Review & Approve · Save to Knowledge Base · Go to Case Inventory

#### Tab 4: Audit Trail

- Reverse-chronological table of every change made to the DLP
- Columns: Timestamp, User, Action badge, Node ID, Field, Before value (truncated code), After value (truncated code)
- "Before/After" cells are expandable as diff blocks
- Filterable by action type and by user
- CSV export button

#### Tab 5: Agentic Log

- Vertical timeline of every step executed by the extraction pipeline
- Each step shows: status icon (ok / warn / error / skipped), step name, detail text, timestamp
- Header shows total OK / warn / error counts
- "Download log JSON" button for diagnostics

#### Tab 6: Token & Fallback

- Table of every LLM API call made during extraction
- Columns: Provider, Model, Mode, Fallback flag, Status, Nodes generated, Tokens used (visual TokenBar), Finish reason, Truncated flag

#### Tab 7: Data Model

- Displays the data model reference for the DLP
- Used to cross-reference `data_model_variable` and `data_model_source` values while editing nodes

---

## 6. Background Job System

Manages asynchronous extraction jobs across the app.

### Job Polling

- `JobsProvider` wraps the entire application
- Polls `GET /api/dlps/jobs` every 4 seconds
- Reconciles job status into in-memory state and localStorage (`ca_notifications_v1`)

### Toasts

- Appear bottom-right of the screen
- Spinning icon while the job is processing
- Green on completion, red on failure
- Clicking a "done" toast navigates directly to `/catalyst/{dlp_id}`

### Notifications Page (`/notifications`)

- Full notification history
- Mark as read per notification
- Clear all button

---

## 7. AI Extraction Pipeline (Backend)

Runs asynchronously after a DLP is uploaded. Executed by `orchestrate_dlp_upload()` in `backend/agents/orchestrator.py`.

### Phase 1 — PDF Ingestion

- Extracts text from the PDF
- If text < 200 characters (scanned/image PDF): routes to vision mode using image transcription
- If text ≥ 200 characters (born-digital PDF): proceeds to text-based extraction

### Phase 2 — Flow Generation

Two pipeline options controlled by the `DLP_PIPELINE` environment variable:

**Mapped pipeline** (`DLP_PIPELINE=mapped`)
- One bounded LLM call builds a "document map" (scenarios + shared subprocesses + routers)
- A deterministic backbone graph is constructed
- Each scenario is filled separately with decomposition for large units
- Connectivity is guaranteed by construction

**Legacy single-pass extractor** (default)
- Full system prompt, 50k token budget
- Returns a flat list of nodes in one LLM call

### Phase 3 — Section-Aware Enrichment

- Splits source text into sections (auto-scales with document size)
- Each section is sent to the LLM with the current flow for a focused revision pass
- Accepted only if the revised flow is ≥ 80% the size of the prior flow

### Phase 4 — Verification Agents

| Agent | Output |
|---|---|
| WiringMapperAgent | `wiring_manifest` — external systems referenced, fields required |
| DependencySequencerAgent | `dependency_manifest` — other DLP codes that must resolve first |
| CoverageCriticAgent | `critic_gaps` — source content not captured in the extracted flow |
| Vision cross-check | Compares image-grounded draft against current flow; appends VISION-XCHECK gaps if >3 nodes are missing |
| Bounded verification re-read | One gap-driven LLM pass to close critic gaps; accepted if result ≥ 80% prior size |

### Phase 5 — Assembly

- Deterministic deduplication of identical nodes
- Merging of identical tails
- Re-runs wiring and dependency manifests on the cleaned graph

### Phase 6 — Mock Wiring

- Scans node inputs whose `data_model_source` references an external or unbacked field
- Known external system → `data_model_source = "dlp_context.load_dlp_context"`
- Unknown system → `data_model_source = "NEEDS_WIRING:<original>"`
- Node flagged with `needs_wiring = True` → shown as orange badge in Rule Validation

### Phase 7 — Store and Validate

- FlowDoc saved to `backend/agent/uploaded_dlps/<dlp_id>.flow.json`
- PDF saved to `backend/agent/uploaded_dlps/<dlp_id>.pdf`
- `ValidationAgent` runs structural and rubric checks
- Schema version, normalized code, and signature are stamped

---

## 8. Key API Endpoints

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/dlps` | List all DLPs |
| GET | `/api/dlps/jobs` | List extraction jobs |
| GET | `/api/dlps/{dlp_id}` | Get full FlowDoc JSON |
| PATCH | `/api/dlps/{dlp_id}/meta` | Update DLP name or description |
| DELETE | `/api/dlps/{dlp_id}` | Delete an uploaded DLP |
| POST | `/api/dlp/scan-scope` | Detect regional sections in a PDF |
| POST | `/api/dlps` | Upload PDF and start extraction (202) |
| POST | `/api/dlps/{dlp_id}/nodes/{node_id}` | Edit a node field |
| POST | `/api/dlps/{dlp_id}/nodes/{node_id}/undo` | Undo last save batch for a node |
| POST | `/api/dlps/{dlp_id}/nodes` | Add a new node |
| DELETE | `/api/dlps/{dlp_id}/nodes/{node_id}` | Delete a node |
| POST | `/api/dlps/{dlp_id}/nodes/{node_id}/formula` | AI: generate validation expression from plain language |
| POST | `/api/dlps/{dlp_id}/promote` | Promote DLP to Active status |
| GET | `/api/dlps/{dlp_id}/document` | Serve the stored PDF |
| GET | `/api/dlps/{dlp_id}/audit` | Return the audit trail |
| POST | `/api/demo/reset` | Reset demo state |

---

## 9. Data Model — FlowDoc

The core JSON structure produced by extraction and edited in the workspace.

| Field | Description |
|---|---|
| `nodes[]` | The decision graph — all rule nodes |
| `processing_log[]` | Per-step agent log (Agentic Log tab) |
| `llm_call_log[]` | Per-LLM-call metadata (Token & Fallback tab) |
| `wiring_manifest[]` | `[{system, status, fields[]}]` — external system dependencies |
| `dependency_manifest[]` | `[{code}]` — upstream DLP dependencies |
| `summary` | `{total_rules, accepted, edited, rejected, pending, action_nodes, decision_nodes}` |
| `structure_analysis` | Reachable/total nodes, unreachable, duplicates |
| `validation_summary` | Structural validation outcomes |
| `rubric_validation` | Rubric-gate outcomes |
| `audit_trail[]` | Chronological change log |

### Node fields

| Field | Description |
|---|---|
| `id` | Unique node identifier |
| `type` | decision / action / router / etc. |
| `label` | Human-readable name |
| `description` | Full node description |
| `review_state` | pending / accepted / edited / rejected |
| `needs_wiring` | Boolean — true if inputs are unbacked |
| `inputs[]` | `[{variable, data_model_variable, data_model_source}]` |
| `outputs[]` | `[{condition, target_node}]` (for decision nodes) |
| `next` | Single target node ID (for linear nodes) |
| `source` | `{section, bbox, page}` — PDF source anchor |

---

## 10. Seeded Reference DLPs

| DLP | Code | Description |
|---|---|---|
| PRP10 Pricing Claims | DIN-01-400-109 | Canonical demo DLP; protected from deletion |
| CLH130 | CLH130 | Seeded reference; protected from deletion |

---

## 11. Configuration

Environment variables in `backend/.env`:

| Variable | Default | Effect |
|---|---|---|
| `DLP_PIPELINE` | `legacy` | Set to `mapped` to enable scenario-map pipeline |
| `DLP_SECTION_AWARE` | `1` | Set to `0` to disable section-aware enrichment |
| `DLP_SECTION_MAX` | auto | Override section count |
| `DLP_DECOMPOSE_MIN` | `4000` | Min chars to trigger scenario decomposition |
| `DLP_ASSEMBLE` | `1` | Set to `0` to disable dedup/tail-merge assembly |
| `AZURE_OPENAI_API_KEY` | — | Enables Azure OpenAI (Foundry) |
| `ANTHROPIC_API_KEY` | — | Enables Anthropic Claude |

---

*Document baseline: July 2026. Use this as the starting point for UI/UX requirements.*
