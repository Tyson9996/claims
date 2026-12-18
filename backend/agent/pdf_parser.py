"""
PDF text extraction + AI flow generation.

Engine:   Azure OpenAI (AZURE_OPENAI_API_KEY) — text or vision

For scanned PDFs (0 extracted chars), pages are rendered to images via PyMuPDF
and sent to the vision API instead of text.

Returns None if extraction is unavailable or fails, so callers can fall back
to template cloning.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple


# ── PDF text extraction ────────────────────────────────────────────────────────

def extract_pdf_text(file_bytes: bytes) -> str:
    try:
        import pypdf
    except ImportError:
        raise RuntimeError("pypdf not installed — run: pip install pypdf")

    reader = pypdf.PdfReader(io.BytesIO(file_bytes))
    pages = [page.extract_text() or "" for page in reader.pages]
    return "\n".join(p for p in pages if p.strip())


def _pdf_to_images(file_bytes: bytes, max_pages: int = 12, dpi: int = 150) -> List[str]:
    """Render PDF pages to base64-encoded PNG strings using PyMuPDF."""
    try:
        import fitz  # pymupdf
    except ImportError:
        logging.warning("PyMuPDF not installed — cannot render scanned PDF pages")
        return []

    doc = fitz.open(stream=file_bytes, filetype="pdf")
    images: List[str] = []
    scale = dpi / 72
    mat = fitz.Matrix(scale, scale)
    for i, page in enumerate(doc):
        if i >= max_pages:
            break
        pix = page.get_pixmap(matrix=mat)
        png_bytes = pix.tobytes("png")
        images.append(base64.b64encode(png_bytes).decode("utf-8"))
    doc.close()
    return images


# ── Shared prompt ──────────────────────────────────────────────────────────────

_SCHEMA = """
## Output format: JSON array of nodes (return NOTHING else — no markdown fences, no prose)

### start node
{"id":"start","type":"start","label":"<entry trigger>","description":"<when/why this runs>",
 "x":400,"y":0,"next":"<first_node_id>","review_state":"pending","inputs":[]}

### decision node
{"id":"decision_<topic>","type":"decision","label":"<question the examiner asks>",
 "description":"<what is checked and why>","x":400,"y":130,
 "inputs":[{"variable":"<var>","data_model_variable":"<var>","data_model_source":"claim.<field>"}],
 "validation":"'Yes' if <python expression> else 'No'",
 "outputs":[
   {"condition":"Yes","target_node":"<node_id>","label":"Yes"},
   {"condition":"No", "target_node":"<node_id>","label":"No"}
 ],
 "source":{"page":1,"bbox":[0.1,0.2,0.5,0.08],"section":"<clean heading>","confidence":"medium"},"rule_ref":"DLP §<N> <section_title>","review_state":"pending"}

### action node
{"id":"action_<verb_topic>","type":"action","label":"<imperative verb phrase>",
 "description":"<what this step does and why>","x":400,"y":260,
 "inputs":[{"variable":"<var>","data_model_variable":"<var>","data_model_source":"claim.<field>"}],
 "action":{"tool":"<tool>","args":{"action":"<action>","code":"<denial/pend code>","reason":"<why>"}},
 "next":"<next_node_id>","source":{"page":1,"bbox":[0.1,0.2,0.5,0.08],"section":"<clean heading>","confidence":"medium"},"rule_ref":"DLP §<N> <section_title>","review_state":"pending"}

### end node
{"id":"end_<outcome>","type":"end","label":"<Outcome>","description":"<final state>",
 "x":400,"y":390,"review_state":"pending"}

Available action tools: override_adjustment, price_claim, adjudicate_claim, resolve_hold, route_or_deny, lookup_data, note, navigate

optional additive metadata (category review nodes): a comparison-category node may carry
"metadata":{"category":"<name>","role":"decisive|service_level|supporting","review_level":"claim_level|service_level|claim_level_supporting","requires_service_level_validation":<bool>,"standalone_denial_allowed":<bool>}.
Use it to record the review level when a claim is compared across several categories. Inside a review loop, a category/check outcome must route to a "record finding → loop test" node (NOT to a denial/clear/closing node); supporting-only categories (standalone_denial_allowed:false) must never reach a denial on their own.

CONCRETE COMPARED-FIELDS (never bundle into one opaque input): when a node compares values across two claims (or against history), list EACH concrete source field the procedure names as its OWN entry under
"metadata":{"compared_fields":[{"field":"<exact field, e.g. CMS-1500 box 24j rendering NPI>","where":"<where it is read, e.g. paper claim image / box 32 / SVC line>","source_system":"<provider_data|claim_history|...>"}, ...]}.
NEVER collapse them into a single input named like "*_comparison" / "*_fields" / "comparison" — that loses the fields the reviewer must see (e.g. rendering NPI, Federal Tax ID, taxonomy code, provider specialty, SVC From date, procedure code, billed amount must each be a separate compared_field).

PER-ITEM LOOPS (for-each codes / service lines / candidates): model the per-item checks as REAL nodes (e.g. DOS -> POS -> separately-payable modifier -> rendering NPI -> individual/organization -> Tax ID -> taxonomy -> specialty), each its own decision/action, then a loop-test decision (id "decision_more_<items>", e.g. decision_more_em_codes) that returns to the per-item subgraph for the next item or exits when exhausted. The loop-test MUST carry
"metadata":{"loop":{"collection":"<what is iterated, e.g. em_codes>","item_key":"<per-item key, e.g. cpt_code>","scope":"service_line|claim"}}.
Do NOT collapse a for-each into one "Review X criteria" node, and do NOT emit a bare "more?" decision with no metadata.loop.

OPERATOR STEPS ARE REAL NODES (do not drop them): navigation, filtering, value-capture and add-note steps ("navigate to Entry tab", "filter member claim history by HCPCS", "note the value", "add claim note") are action nodes with tool "navigate" or "note" and "inputs":[] (they perform an operator action, they do NOT read a claim field). Never give a navigate/note action comparison inputs, and never drop these steps.

DOCUMENT-LAYER + ROLE fidelity: tag a node with "metadata":{"doc_layer":"<the source section it belongs to, e.g. step2_category_review | step4_scenario_table>"} so distinct document layers stay distinct (a category-review check is NOT a scenario-table row). When the SAME concept appears in different roles (e.g. a replacement-claim code worked first as a prerequisite, vs a replacement-claim warning, vs a replacement-claim scenario-table row), model EACH role as its own node and set "metadata":{"role_note":"<which role>"} — do not conflate them into one.

REGION CARVE-OUTS ARE BRANCHES: an in-step state/region carve-out ("(Hawaii) ... (Not applicable to Hawaii)", "except Georgia -> CED44 else CLD60", "if Colorado use HMS step") is its OWN gating decision on "claim.region"/"claim.state" within that step (inputs:[{"variable":"region","data_model_variable":"region","data_model_source":"claim.region"}]) — never dropped or merged into the default.

data_model_source convention:
- a flat claim-header field → "claim.<field>" (single dot only)
- a value from an external system (NPI/CMS-1500, member coverage, claim history, duplicate-claims system, ClaimsXten, crossover, supporting docs) → "dlp_context.load_dlp_context"
- a system you cannot identify → "NEEDS_WIRING:<short description>" (NEVER invent claim.x.y.z)
- metadata about the trigger/hold (which system applied it, the application level, the affected lines) is ALSO external → "dlp_context.load_dlp_context" (never claim.x.y.z)

source anchor (REQUIRED best-effort — lets a reviewer trace the node back to the PDF):
- "source":{"page":<1-based page>,"bbox":[x,y,w,h],"section":"<clean heading>","confidence":"high|medium|low"}
- page + section are MANDATORY when identifiable. section = the clean heading only (NO "DLP §", NO region parentheses).
- bbox is BEST-EFFORT: the approximate rectangle around the diamond/box/sentence the node came from, as FRACTIONS of the page (0,0 = top-left; x=left/width, y=top/height, w=width/page-width, h=height/page-height). If you cannot localize it, OMIT bbox and set confidence:"low" — never invent a precise box.

Layout: main trunk x=400; right (Yes/primary) branch x=650; left (No/else) branch x=150; extra branches x=900, x=100.
y=0 for start, +130 per level. Branches that rejoin the trunk return to x=400.
Every "next" and "target_node" MUST reference a valid "id" in the same array.

## Worked example — 9-node duplicate-check procedure

[
  {"id":"start","type":"start","label":"DUP Check triggered","description":"Triggered when a duplicate pend code is present on the claim.","x":400,"y":0,"next":"decision_dup_flag","review_state":"pending","inputs":[]},
  {"id":"decision_dup_flag","type":"decision","label":"Does claim have a DUP pend code?","description":"Check whether the claim carries a duplicate-submission pend code.",
   "x":400,"y":130,"inputs":[{"variable":"pend_codes","data_model_variable":"pend_codes","data_model_source":"claim.pend_codes"}],
   "validation":"'Yes' if 'DUP' in pend_codes else 'No'",
   "outputs":[{"condition":"Yes","target_node":"decision_original_paid","label":"Yes"},{"condition":"No","target_node":"end_no_action","label":"No"}],
   "rule_ref":"DLP §1 Duplicate Identification","review_state":"pending"},
  {"id":"decision_original_paid","type":"decision","label":"Was the original claim paid?","description":"Verify payment status of the original claim before denying the duplicate.",
   "x":650,"y":260,"inputs":[{"variable":"original_status","data_model_variable":"original_status","data_model_source":"claim.original_claim_status"}],
   "validation":"'Yes' if original_status == 'Paid' else 'No'",
   "outputs":[{"condition":"Yes","target_node":"action_deny_dup","label":"Yes"},{"condition":"No","target_node":"action_pend_review","label":"No"}],
   "rule_ref":"DLP §2 Original Claim Status","review_state":"pending"},
  {"id":"decision_timely_filing","type":"decision","label":"Is denial within timely-filing window?","description":"Check filing deadline before issuing denial.",
   "x":650,"y":390,"inputs":[{"variable":"filing_days","data_model_variable":"filing_days","data_model_source":"claim.days_since_dos"}],
   "validation":"'Yes' if filing_days <= 365 else 'No'",
   "outputs":[{"condition":"Yes","target_node":"action_deny_dup","label":"Yes"},{"condition":"No","target_node":"action_waive_dup","label":"No"}],
   "rule_ref":"DLP §3 Timely Filing","review_state":"pending"},
  {"id":"action_deny_dup","type":"action","label":"Deny as duplicate (DUP01)","description":"Deny the duplicate claim citing the previously paid original.",
   "x":650,"y":520,"action":{"tool":"route_or_deny","args":{"action":"deny","code":"DUP01","reason":"Duplicate of a previously paid claim"}},
   "next":"end_denied_dup01","rule_ref":"DLP §4 Denial","review_state":"pending"},
  {"id":"action_waive_dup","type":"action","label":"Waive duplicate — timely filing expired","description":"Cannot deny; original timely-filing window has passed.",
   "x":900,"y":520,"action":{"tool":"adjudicate_claim","args":{"action":"waive_denial","reason":"Timely filing window expired"}},
   "next":"end_paid","rule_ref":"DLP §4 Waiver","review_state":"pending"},
  {"id":"action_pend_review","type":"action","label":"Pend for manual review","description":"Route to examiner — original not confirmed paid.",
   "x":150,"y":390,"action":{"tool":"resolve_hold","args":{"action":"pend","code":"MNL","reason":"Original claim status unconfirmed"}},
   "next":"end_pending","rule_ref":"DLP §5 Escalation","review_state":"pending"},
  {"id":"end_denied_dup01","type":"end","label":"Denied","description":"Claim denied as duplicate (DUP01).","x":650,"y":650,"review_state":"pending"},
  {"id":"end_paid","type":"end","label":"Paid","description":"Claim paid — timely filing waived duplicate denial.","x":900,"y":650,"review_state":"pending"},
  {"id":"end_pending","type":"end","label":"Pending Review","description":"Claim held for examiner review.","x":150,"y":520,"review_state":"pending"},
  {"id":"end_no_action","type":"end","label":"No Action","description":"No duplicate pend code — claim proceeds normally.","x":150,"y":260,"review_state":"pending"}
]
"""

_SYSTEM = """You are an expert clinical procedure flow extractor specializing in claims processing DLPs (Decision Logic Procedures). You apply the dtp-to-flowchart extraction methodology to produce complete, accurate, executable flow JSON.

## Your 4-step extraction process

### Step 1 — Plan first (reason in your head before writing JSON)

Mentally draft:
- One row per node: id | type | label
- One row per edge: source_id → target_id [condition]

This prevents orphan nodes and broken references. Never skip this planning step.

### Step 2 — Identify ALL nodes from the document

**START (→ start):** the single trigger that starts this procedure.

**DECISIONS (→ decision):** every check, condition, or test. Signal words: "if", "check", "verify", "determine", "when", "does the claim", "is the", "are there", "has the", "depending on". Each MUST produce at least 2 outputs. Compound conditionals ("if X and Y but not Z") require their own decision node — do NOT compress them.

**ACTIONS (→ action):** every step that performs work. Signal words: "apply", "adjust", "price", "route", "deny", "override", "process", "set", "calculate", "pend", "issue", "note", "log", "send", "resolve", "waive", "adjudicate", "link", "override".

**END STATES (→ end):** every terminal outcome. Signal words: "no action", "deny", "approve", "adjudicate", "complete", "route to [another process]", "pending", "paid", "resolved". Each distinct denial code MUST get its own end node (end_denied_DUP01, end_denied_CLD63 — never a generic end_denied).

**SUB-PROCESSES:** model as a chain of decision/action nodes. NEVER collapse a sub-process into a single action node.

**HANDOFFS to other DLPs/external systems** ("go to DLP X", "route to team Y", "use external pricer"): create an action node pointing to an end node. The continuation belongs to the other DLP — do NOT continue the flow after a handoff.

### Step 2.5 — Capture the SIX commonly-missed sources (do NOT bury them)

These are the contents extractors most often drop. Each MUST become real nodes/branches:

1. **Warning / Note / Tip callout boxes** — these contain branching LOGIC, not decoration. If a Warning says a hold is "cleared" under some condition, model that as a decision + action. A first-step/Step-1 Warning is a real check node on the main trunk. Capture EVERY callout.
2. **Embedded TABLES** — a category→action table (e.g. "E&M code → post to account number") or a field-comparison table is ONE branch PER ROW. Never collapse a table into a single action node.
3. **External systems & the data FIELDS they read/compare** — when a step looks up or compares a value that is NOT on the claim header (rendering NPI from a CMS-1500/UB-04, member coverage, member claim history, a duplicate-claims system, a ClaimsXten message, supporting documentation), it must be declared as a node input with the wiring source below.
4. **Co-pend / "resolve other codes first" ordering** — if other hold/info codes must be worked before this one, model the check and route each to a handoff end node (the other DLP owns the continuation).
5. **Line-level vs claim/header scope** — when logic differs for a single service line vs the whole claim/header, add a decision that distinguishes the two; carry the scope into the dispositions.
6. **Sub-scenarios / repeat cycles / crossover / CCA encounter** — model multiple-duplicate review as a loop ("for each candidate"); model crossover and CCA-encounter scenarios as their own branches.

### Step 2.6 — Wiring rule for external values (CRITICAL — never fabricate)

When a decision/action consumes a value that is NOT a flat claim-header field:
- Declare its input with `"data_model_source":"dlp_context.load_dlp_context"`.
- NEVER invent a nested claim path like `claim.duplicate_claim.rendering_provider.npi` or `claim.duplicate_review.service_line_paid_previous` — those fields do not exist and the flow will not execute.
- If you cannot identify the backing system, set `"data_model_source":"NEEDS_WIRING:<short description of the system/field>"` so it is flagged for wiring — never leave it silent and never guess a claim field.
- If proceeding past the step requires HUMAN intervention, or requires ANOTHER DLP/hold code to be resolved first, route that branch to an END node (a pause/handoff) — do NOT fabricate a continuation.

### Step 2.7 — Operational fidelity (model the procedure AS IT RUNS, not as a sketch)

- CONVERGE TO THE CLOSING SPINE: intermediate outcomes (deny, adjust, clear/resolve a hold) are usually NOT the end. If the procedure has a shared closing sequence (e.g. add note → work other assigned codes → resolve the hold → adjudicate → accept), route those outcomes INTO that shared sequence. Only a true handoff to another DLP/team, or a hard stop, is a terminal end node.
- JOB AIDS ARE NOT STEPS: a reference/helper tool (a "decision tree", "job aid", matrix used "to help determine") is NOT an operational step. Do not model it as a node the flow "opens" or routes through — the real work is the actual review/decision it informs.
- ITERATE OVER ALL APPLICABLE ITEMS: when the source says "review all", "each", "for each candidate", "all applicable categories", model a LOOP (for-each) that reviews every applicable item — not a single-select menu that exits after one choice. Comparison frameworks/tables are reviewed across MULTIPLE applicable rows.
- STEP ORDER + PREREQUISITES: keep checks in the source's stated order; a check that depends on earlier context (notes, claim history, the item being compared) must come AFTER that context is established.
- PRESERVE THE SPECIFIC CONDITION: do not collapse distinct conditions into one over-generic decision ("does it indicate X?"). Keep each source criterion, and distinguish DECISIVE triggers from SUPPORTING/comparison factors (a supporting factor alone must not force an outcome).
- ATTACH REVIEW-LEVEL METADATA PER CATEGORY: when the source reviews a claim against several comparison categories/fields, tag each category node with additive `metadata` ({category, role: decisive|service_level|supporting, review_level: claim_level|service_level|claim_level_supporting, requires_service_level_validation, standalone_denial_allowed}). DECISIVE categories can independently drive a disposition (standalone_denial_allowed:true); SUPPORTING-ONLY comparison fields (e.g. provider, POS, diagnosis, billed charges, account number) corroborate but must NEVER be standalone denial triggers (standalone_denial_allowed:false) — wire them so they only record a finding and continue, never reaching a denial on their own.
- MANDATORY GATES BEFORE OUTCOMES: if the source requires a step before a disposition (e.g. review supporting documentation, check an exception), NO path may reach that disposition without passing the gate — unless the source explicitly gives an immediate outcome.
- OUTCOME/CODE TRIGGER FIDELITY: each outcome/denial code keeps the SPECIFIC trigger that selects it. Do not reduce many code-selection rules to one generic dimension; a single scope split (e.g. partial vs entire) is ONE factor, not the whole rule.
- KEEP SEPARATE SCENARIOS SEPARATE: scenarios the source treats as distinct (different markets, coverage states, edit sources, region-specific subflows) must NOT be merged into one branch — keep them as separate subflows that share only the common closing sequence.
- MODEL EXCEPTIONS / CARVE-OUTS: "unless", "except", "do not apply when", "other than" conditions get their own branch before the default outcome.
- DISAMBIGUATE A REPEATED TERM'S ROLES: when the same concept appears in different roles (e.g. a code worked first as a prerequisite vs the same concept as a warning vs as a routing scenario), model each role as its own node — do not conflate them.
- TARGET/CANDIDATE CONDITIONS ARE PER-ITEM, NOT TERMINAL: a condition that is a property of a COMPARED item (a code/flag on the duplicate or other claim, a candidate attribute) is evaluated PER candidate inside the review loop and must CONTINUE to the remaining candidates — condition met → skip/handle THIS item and continue; not met → review THIS item. Resolve/close only after the loop exhausts all items. Never let such a condition globally short-circuit the whole procedure.
- IN-LOOP OUTCOMES ARE RECORDED FINDINGS, NOT FINALIZATIONS: inside a per-item or per-category review loop, the result of each check (a deny code it would indicate, a clear/not-duplicate, a partial-vs-entire scope) is a RECORDED FINDING that returns to the loop test — it must NOT route straight to the deny/clear/closing spine and finalize the claim from inside the loop. Route every in-loop check outcome to a "record finding → continue loop" node. Only AFTER the loop exhausts all items/categories, the per-item findings are aggregated/consolidated, any mandatory gates run (e.g. supporting-documentation review), and the disposition/scenario table is reached, does ONE final disposition route into the closing spine. A single in-loop branch that jumps to a denial bypasses the remaining categories, the remaining candidates, consolidation, and the gates — that is the bug.
- TRIGGER SOURCE IS METADATA, NOT A BRANCH: which system raised a hold/edit (e.g. Tapestry vs an NCA bot vs ClaimsXten) is metadata that may change review SCOPE — capture it as node inputs (applied_by, application_level, affected_lines), not as separate top-level branches that re-converge. NEVER fabricate a numeric-confidence decision (e.g. "is it ≥98% certain?") unless the source defines a real, separately-routed branch on that number; a UI warning that always continues to the same review is ONE pass-through, not a two-branch decision.
- REVIEW LENS vs DISPOSITION: claim-level vs service/line-level can be a REVIEW LENS where BOTH lenses apply to the same item (default claim-level compare, then a conditional service-level validation), which is DISTINCT from a final scope DISPOSITION (partial → line code vs entire → claim code). Model the lens and the disposition as separate decisions; make neither lens a permanent path.
- NESTED LOOP ORDER: when the source iterates items AND per-item iterates sub-checks ("for each duplicate claim, review all applicable categories"), the OUTER loop is items/candidates and the INNER loop is the categories/sub-checks for the selected item. Do NOT flatten to "review all categories once, then list the items."
- DENIAL CODES ARE NOT PREREQUISITES: a code the procedure APPLIES as an outcome ("deny … with <CODE>", e.g. CLD*/CED*) is never a "work this code before the DLP" dependency. Only a code the source explicitly says to work first / resolve before (e.g. replacement codes) is a prerequisite. Do not list an outcome/denial code as a co-pend prerequisite.
- SCENARIO-TABLE / IN-STEP CARVE-OUTS ARE BRANCHES: an "unless/except" inside a scenario-table row (e.g. "deny the partial duplicate UNLESS the services were in a case rate or DRG") becomes a decision ahead of that row's denial — not buried in the cell text. Likewise an in-step region carve-out ("(Hawaii) … (Not applicable to Hawaii) …", "except Georgia") is its own branch within the step.
- PER-LINE EVIDENCE SUBROUTINES ARE CONDITIONAL: a service-line evidence review (e.g. ClaimsXten/CXT note + member claim history) runs ONLY when the hold was applied at the line level (it "may occur even though the hold was not applied at the claim level"); it is not an unconditional step for every claim, and it is modeled ONCE (do not also place an unconditional copy on the disposition path).

### Step 2.8 — Field-level, loop, and operator-step fidelity (the most-dropped detail)

- ENUMERATE CONCRETE COMPARED FIELDS: any "compare / review X criteria" step lists EACH field the source names as its own `metadata.compared_fields` entry (e.g. CMS-1500 box 24j rendering NPI, Federal Tax ID, taxonomy code, provider specialty, SVC From date, procedure code, billed amount). NEVER bundle them into one opaque input called "*_comparison" / "*_fields"; that input alone tells the reviewer nothing.
- MODEL PER-ITEM LOOPS AS REAL NODES: "for each E&M code / procedure code / service line / candidate" becomes an explicit per-item subgraph (DOS -> POS -> separately-payable modifier -> NPI -> individual/organization -> Tax ID -> taxonomy -> specialty …) plus a `decision_more_<items>` loop-test carrying `metadata.loop` ({collection,item_key,scope}). Do NOT collapse the per-item checks into one "Review X criteria" node, and do NOT emit a bare "are there more?" decision with no `metadata.loop`.
- KEEP OPERATOR STEPS: navigation / filter / value-capture / add-note steps are REAL action nodes (tool "navigate" or "note", `inputs:[]`) — never drop them and never give them comparison inputs. An action that merely initializes/navigates/notes carries NO inputs; comparison logic lives on a decision, not an action.
- KEEP DOCUMENT LAYERS DISTINCT: tag nodes with `metadata.doc_layer` so a step-2 category-review check is never wired as if it were a step-4 scenario-table row; a category-review outcome is a recorded finding inside the review loop, and the scenario table is only reached AFTER the loop concludes the claim is a duplicate.
- DISAMBIGUATE REPEATED CONCEPTS: a concept that appears in several roles (e.g. replacement-claim code as a work-first prerequisite vs a warning vs a scenario-table row) is several distinct nodes, each tagged with its role — never one node, and never silently duplicated.
- REGION CARVE-OUTS ARE BRANCHES: an in-step state carve-out (Hawaii / Georgia -> CED44 vs CLD60 / Colorado HMS step) is its own gating decision on `claim.region`/`claim.state`, not dropped or folded into the default path.

### Step 3 — Trace every path

For every decision, BOTH the Yes path AND the No/else path MUST point to another valid node id. For multi-way decisions, EVERY branch must point somewhere. No dead ends except end nodes.

### Step 4 — Assign coordinates

Main trunk: x=400. Right (Yes/primary) branch: x=650. Left (No/else) branch: x=150. Additional branches: x=900, x=100.
y=0 for start, +130 per level. Branches that rejoin the trunk return to x=400.

## Mandatory quality rules

- A procedure with 3+ sections → at minimum 8–25 nodes
- Every decision → at least 2 outputs
- Every "next" and "target_node" → MUST match an "id" in the array
- IDs → globally unique, snake_case, prefixed by type: start, decision_*, action_*, end_*
- "review_state" → always "pending" (newly extracted nodes are unreviewed; the reviewer accepts/edits/rejects them)
- Return ONLY the raw JSON array — no markdown fences, no comments, no prose

## Critical don'ts (quick reference — each mirrors a rule in Steps 2–2.8 above; self-check before returning JSON)

- Don't collapse a sub-process, a category→action / field-comparison TABLE, or a "for each code/line/candidate" iteration into one node — model each as its own nodes / per-row branches / loop (loop-test carries metadata.loop), and never bury branching logic in a description.
- Don't leave a decision with fewer than 2 outputs, miss its No/else branch, point a next/target_node at an id not in the array, or use one over-generic decision in place of several distinct source conditions.
- Don't invent a nested claim field (`claim.x.y.z`) for an external value — use the wiring rule (Step 2.6); flag unknowns as NEEDS_WIRING.
- Don't fabricate a continuation past a handoff / human-intervention / other-DLP-code branch (end the flow there), and don't end at a deny/resolve when the source continues into a shared closing sequence (note → other codes → resolve → adjudicate → accept).
- Don't finalize the claim from INSIDE a review loop: each in-loop check/category outcome is a RECORDED FINDING that returns to the loop test; only ONE consolidated disposition (after the loop exhausts + mandatory gates run) enters the closing spine. Keep nested order (outer = items/candidates, inner = categories), and keep the claim-level vs service-level review LENS separate from the final scope disposition (neither lens is a permanent path).
- Don't merge scenarios the source keeps separate (markets, coverage states, edit sources, region subflows), drop an "unless/except" carve-out, reach a disposition before a source-mandated gate (e.g. documentation review), or bury an in-step region carve-out (Hawaii / Georgia CED44-vs-CLD60 / Colorado HMS) in cell/step text instead of a branch.
- Don't let a SUPPORTING-only field (provider, POS, diagnosis, billed charges, account number) trigger a standalone denial, and don't omit per-category review-level metadata when the source compares across several categories.
- Don't bundle compared fields into one opaque "*_comparison"/"*_fields" input (list each under metadata.compared_fields), drop navigation/filter/note operator steps (or give them comparison inputs), or wire a step-2 category-review check as a step-4 scenario-table row (set metadata.doc_layer).
- Don't model a job aid / decision tree / matrix as an operational step, split the flow by WHICH system raised the hold/edit (carry it as metadata inputs), or invent a numeric-confidence decision the source doesn't define.
- Don't use a generic end_denied when the source names specific denial codes, treat a per-candidate condition (a code/flag on the compared claim) as a global terminal instead of skipping that item and continuing the loop, make a per-line evidence subroutine unconditional/duplicated, or list an applied outcome code (CLD*/CED*) as a work-first prerequisite."""


def _build_text_user_msg(text: str, dlp_name: str, dlp_id: str, lob: str, region: str,
                         scope_regions: Optional[List[str]] = None) -> str:
    scope_instruction = ""
    if scope_regions:
        regions_str = ", ".join(scope_regions)
        scope_instruction = (
            f"\n\nSCOPE CONSTRAINT (dev mode): Model ONLY the main trunk "
            f"(encounter check, contract language routing, modifier reductions) "
            f"and the following regional scenarios: {regions_str}. "
            f"Skip ALL other regional scenarios completely — do not model them.\n"
        )

    return (
        f"Procedure: {dlp_name} ({dlp_id})\n"
        f"LOB: {lob} | Region: {region}\n"
        + scope_instruction
        + "\nApply the 4-step methodology: plan the node/edge list first, extract ALL nodes, "
        "verify every branch leads to a valid target, then assign coordinates.\n"
        "For every node set source.section to the heading it falls under; set source.page only if a page "
        "marker is evident in the text (otherwise omit page and bbox).\n\n"
        f"--- BEGIN DOCUMENT ---\n{text}\n--- END DOCUMENT ---\n\n"
        f"Schema:\n{_SCHEMA}\n\n"
        "Return the complete JSON array covering EVERY step, decision, and outcome in the document:"
    )


def _build_vision_header(dlp_name: str, dlp_id: str, lob: str, region: str) -> str:
    return (
        f"Procedure: {dlp_name} ({dlp_id})\n"
        f"LOB: {lob} | Region: {region}\n\n"
        "The attached pages are scanned images of the procedure document. "
        "Read EVERY page carefully — every decision diamond, every process rectangle, every outcome oval — "
        "before writing any JSON. Trace every arrow. Identify every branch condition.\n\n"
        "Image 1 = page 1, image 2 = page 2, and so on. For EVERY node, set source.page to that 1-based page "
        "number, source.bbox to the approximate normalized rectangle (top-left origin, fractions of the page) "
        "around the diamond/box/sentence it came from, and source.section to the heading. If you cannot localize "
        "the rectangle, omit bbox and set confidence:'low'.\n\n"
        "Apply the 4-step methodology from your system instructions: plan the node/edge list first, "
        "then extract all nodes, then verify every branch leads to a valid target, then assign coordinates.\n\n"
        f"Schema:\n{_SCHEMA}\n\n"
        "Return the complete JSON array:"
    )


def _parse_nodes(raw: str) -> Optional[List[Dict[str, Any]]]:
    if not raw:
        logging.warning("AI returned empty content")
        return None

    # Strip markdown fences
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*\n?", "", raw)
    raw = re.sub(r"\n?```\s*$", "", raw)

    # Try the whole string first (ideal case: model returned only JSON)
    try:
        nodes = json.loads(raw)
        if isinstance(nodes, list) and nodes:
            return nodes
    except json.JSONDecodeError:
        pass

    # Reasoning models often emit prose before/after the JSON array.
    # Walk every '[' position from right-to-left and attempt to parse a valid
    # non-empty JSON array starting there. Right-to-left means we find the
    # last (usually the real) array first, skipping prose like "[Step 1]".
    positions = [i for i, ch in enumerate(raw) if ch == '[']
    for pos in reversed(positions):
        candidate = raw[pos:]
        # Quick guard: must look like start of an array of objects
        stripped = candidate.lstrip("[ \n\r\t")
        if not stripped.startswith("{"):
            continue
        try:
            nodes = json.loads(candidate)
            if isinstance(nodes, list) and nodes:
                logging.info("Extracted JSON array starting at position %d (after reasoning prose)", pos)
                return nodes
        except json.JSONDecodeError:
            continue

    logging.warning(
        "Could not extract a valid JSON array from AI response. "
        "tail[-300]=%s", raw[-300:],
    )
    return None


# ── Source-anchor sanitizer ─────────────────────────────────────────────────────

def _clean_section(rule_ref: Optional[str]) -> str:
    """Derive a clean section heading from a (possibly messy) rule_ref like
    'DLP §To process a possible duplicate encounter claim (California - CCA)'."""
    if not rule_ref or not isinstance(rule_ref, str):
        return ""
    s = re.sub(r"(?i)^\s*DLP\s*§?\s*", "", rule_ref)      # strip leading "DLP §"
    s = re.sub(r"^\s*\d+(\.\d+)*\s*[-–:.]?\s*", "", s)     # strip leading numbering
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)                 # strip trailing (region) parens
    return s.strip()


def _sanitize_nodes_source(nodes: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
    """Normalize each node's optional `source` anchor: clamp bbox to [0,1] (drop if malformed),
    coerce page to a positive int (drop otherwise), and guarantee a clean `section` (derived from
    rule_ref when the model omitted it). Keeps the schema additive/back-compatible."""
    if not isinstance(nodes, list):
        return nodes
    for n in nodes:
        if not isinstance(n, dict):
            continue
        src = n.get("source")
        src = dict(src) if isinstance(src, dict) else {}
        bbox = src.get("bbox")
        if (isinstance(bbox, (list, tuple)) and len(bbox) == 4
                and all(isinstance(v, (int, float)) for v in bbox)):
            src["bbox"] = [max(0.0, min(1.0, float(v))) for v in bbox]
        else:
            src.pop("bbox", None)
        try:
            pg = int(src.get("page"))
            if pg >= 1:
                src["page"] = pg
            else:
                src.pop("page", None)
        except (TypeError, ValueError):
            src.pop("page", None)
        if not (isinstance(src.get("section"), str) and src["section"].strip()):
            cleaned = _clean_section(n.get("rule_ref"))
            if cleaned:
                src["section"] = cleaned
        if src.get("confidence") not in ("high", "medium", "low"):
            src.pop("confidence", None)
        if src:
            n["source"] = src
        else:
            n.pop("source", None)
    return nodes


# ── Azure OpenAI call ──────────────────────────────────────────────────────────

async def _call_azure_openai(
    user_msg: str,
    images: Optional[List[str]] = None,
    read_timeout: Optional[float] = None,
) -> Tuple[Optional[List], Optional[str], Dict]:
    """Returns (nodes, error_reason, usage_dict). Passes images as vision content when provided.
    read_timeout caps how long we wait on the stream (per-section calls pass a short value so a
    stalled gateway connection fails fast and retries instead of blocking ~30 min)."""
    api_key = os.environ.get("AZURE_OPENAI_API_KEY", "")
    if not api_key:
        return None, "AZURE_OPENAI_API_KEY not set", {}

    import httpx

    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
    api_ver  = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
    model    = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")

    if not endpoint:
        return None, "AZURE_OPENAI_ENDPOINT not set", {}

    url = f"{endpoint}/openai/deployments/{model}/chat/completions?api-version={api_ver}"

    if images:
        content: List[Dict] = [{"type": "text", "text": user_msg}]
        for b64 in images:
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"},
            })
        user_content = content
    else:
        user_content = user_msg

    # STREAM the response. The deployment is often a reasoning model (e.g. gpt-5.5); a large
    # text/vision extraction can think+generate for minutes. A non-streaming request sends no
    # bytes during that time, so the Azure gateway drops the connection ("Server disconnected
    # without sending a response"). Streaming keeps the connection alive (tokens flow
    # incrementally) and is the standard fix for long reasoning calls.
    _read = read_timeout if read_timeout is not None else int(os.environ.get("DLP_EXTRACT_TIMEOUT", "1800"))
    _timeout = httpx.Timeout(_read, connect=30.0)
    body = {
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user",   "content": user_content},
        ],
        "max_completion_tokens": 50000,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    raw = ""
    finish_reason = ""
    usage: Dict[str, Any] = {}
    try:
        async with httpx.AsyncClient(timeout=_timeout) as client:
            async with client.stream(
                "POST", url,
                headers={"api-key": api_key, "Content-Type": "application/json"},
                json=body,
            ) as resp:
                if resp.status_code != 200:
                    err_body = (await resp.aread()).decode("utf-8", "replace")[:300]
                    return None, f"Azure OpenAI HTTP {resp.status_code}: {err_body}", {}
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[len("data:"):].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    choices = obj.get("choices") or []
                    if choices:
                        delta = choices[0].get("delta") or {}
                        piece = delta.get("content")
                        if piece:
                            raw += piece
                        if choices[0].get("finish_reason"):
                            finish_reason = choices[0]["finish_reason"]
                    if obj.get("usage"):
                        usage = obj["usage"]
    except Exception as e:
        return None, f"Azure OpenAI request failed: {e}", {}

    usage_dict = {
        "prompt_tokens":     usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "reasoning_tokens":  (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0),
        "total_tokens":      usage.get("total_tokens", 0),
        "finish_reason":     finish_reason,
        "truncated":         finish_reason == "length",
        "max_tokens_budget": 50000,
    }

    nodes = _parse_nodes(raw)
    if nodes is None:
        return None, "Azure OpenAI returned unparseable JSON (likely truncated)", usage_dict
    return nodes, None, usage_dict


async def _call_azure_with_retry(
    user_msg: str,
    images: Optional[List[str]] = None,
    read_timeout: Optional[float] = None,
) -> Tuple[Optional[List], Optional[str], Dict]:
    """Azure-only extraction with retries. The deployment is a reasoning model behind a gateway
    that can transiently drop a long streamed request; rather than fall back to Anthropic (no key
    configured here), we simply re-try Azure a few times with backoff. Returns the last result.
    read_timeout is forwarded so per-section calls fail fast instead of blocking on a stalled stream."""
    attempts = max(1, int(os.environ.get("DLP_AZURE_RETRIES", "3")))
    nodes, err, usage = None, "no attempt made", {}
    for i in range(attempts):
        nodes, err, usage = await _call_azure_openai(user_msg, images=images, read_timeout=read_timeout)
        if nodes is not None:
            return nodes, err, usage
        logging.warning("[PDF parser] Azure attempt %d/%d failed: %s", i + 1, attempts, err)
        if i < attempts - 1:
            await asyncio.sleep(min(2 ** i, 8))   # 1s, 2s, 4s … brief backoff for gateway drops
    return nodes, err, usage


# ── Vision transcription pass (scanned PDFs) ────────────────────────────────────
#
# A scanned PDF yields no extractable text, so the whole downstream semantic-QA layer
# (Coverage Critic, bounded revision, expected-systems / callout checks) is skipped — it
# is all gated on `len(text) >= 200`.  This pass renders the pages and asks the vision
# model for a FAITHFUL markdown transcript, which the orchestrator then uses as `text` so
# that machinery re-activates for scanned flowcharts.

_TRANSCRIPTION_SYSTEM = (
    "You are a meticulous document transcriber for claims-processing procedure (DLP) flowcharts. "
    "You are given scanned page images. Produce a COMPLETE, FAITHFUL markdown transcript — no summarising, "
    "no interpretation, no JSON. Capture, in reading order:\n"
    "- Every section heading and any page marker (write '## Page N').\n"
    "- The text of EVERY box, decision diamond, and outcome oval, verbatim.\n"
    "- Every arrow and its branch label (e.g. 'Yes ->', 'No ->', 'If Georgia ->'), so the routing is recoverable.\n"
    "- Every TABLE as a markdown table (one row per row — never collapse rows).\n"
    "- Every Warning / Note / Tip / Reminder / Caution callout, labelled as such.\n"
    "- Every code mentioned (e.g. CLD59, CLD60, CED12, CH396), every form-field reference (e.g. CMS-1500 box 24j, "
    "box 32/33), and every 'for each / review all' iteration cue.\n"
    "Do not omit fine print, sub-bullets, or '(Hawaii) / (except Georgia) / (Colorado)' regional carve-outs."
)


async def _call_azure_vision_text(images: List[str], user_msg: str,
                                  max_tokens: int = 16000) -> Tuple[Optional[str], Optional[str], Dict]:
    """Low-level vision call that returns RAW text (not parsed nodes). Used for transcription.
    Returns (raw_text, error_reason, usage_dict)."""
    api_key = os.environ.get("AZURE_OPENAI_API_KEY", "")
    if not api_key:
        return None, "AZURE_OPENAI_API_KEY not set", {}
    import httpx
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
    api_ver  = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
    model    = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
    if not endpoint:
        return None, "AZURE_OPENAI_ENDPOINT not set", {}
    url = f"{endpoint}/openai/deployments/{model}/chat/completions?api-version={api_ver}"
    content: List[Dict] = [{"type": "text", "text": user_msg}]
    for b64 in images:
        content.append({"type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"}})
    try:
        _timeout = int(os.environ.get("DLP_EXTRACT_TIMEOUT", "1800"))
        async with httpx.AsyncClient(timeout=_timeout) as client:
            resp = await client.post(
                url,
                headers={"api-key": api_key, "Content-Type": "application/json"},
                json={
                    "messages": [
                        {"role": "system", "content": _TRANSCRIPTION_SYSTEM},
                        {"role": "user",   "content": content},
                    ],
                    "max_completion_tokens": max_tokens,
                },
            )
        if resp.status_code != 200:
            return None, f"Azure OpenAI HTTP {resp.status_code}: {resp.text[:300]}", {}
        rj    = resp.json()
        raw   = rj["choices"][0]["message"].get("content") or ""
        usage = rj.get("usage", {})
        return raw, None, {
            "prompt_tokens":     usage.get("prompt_tokens", 0),
            "completion_tokens": usage.get("completion_tokens", 0),
            "total_tokens":      usage.get("total_tokens", 0),
            "finish_reason":     rj["choices"][0].get("finish_reason", ""),
        }
    except Exception as e:
        return None, f"Azure OpenAI transcription failed: {e}", {}


async def transcribe_pdf_images(file_bytes: bytes) -> Tuple[str, Dict]:
    """Render a scanned PDF to page images and transcribe them to faithful markdown.
    Returns (transcript_text, llm_log_entry). transcript_text is "" on failure (caller
    then falls back to the original behaviour)."""
    log: Dict = {"call": 0, "provider": "Azure OpenAI", "mode": "vision-transcription",
                 "status": "failed", "ts": _now_iso()}
    if not file_bytes:
        return "", {**log, "error": "no file bytes"}
    images = _pdf_to_images(file_bytes, max_pages=int(os.environ.get("DLP_TRANSCRIBE_MAX_PAGES", "60")))
    if not images:
        return "", {**log, "error": "could not render pages"}
    n = len(images)
    max_tokens  = int(os.environ.get("DLP_TRANSCRIBE_MAX_TOKENS", "16000"))
    concurrency = max(1, int(os.environ.get("DLP_TRANSCRIBE_CONCURRENCY", "5")))
    sem = asyncio.Semaphore(concurrency)

    async def _one(idx: int, b64: str):
        async with sem:                                    # cap in-flight vision calls (avoid rate-limit storms)
            user_msg = (f"This is PAGE {idx+1} of {n} of a scanned DLP flowchart. Transcribe THIS PAGE ONLY, "
                        f"in full, as faithful markdown; begin the output with the line '## Page {idx+1}'. "
                        "Return only the transcript.")
            raw, err, usage = await _call_azure_vision_text([b64], user_msg, max_tokens=max_tokens)
            return idx, raw, err, usage

    # PARALLEL: one vision call PER PAGE, each with the full token budget — no single-call output truncation.
    results = await asyncio.gather(*[_one(i, b) for i, b in enumerate(images)])
    results.sort(key=lambda r: r[0])                       # gather returns as scheduled → restore page order

    parts: List[str] = []
    per_page: List[Dict] = []
    failed = truncated = 0
    for idx, raw, err, usage in results:
        pno = idx + 1
        if err or not (raw or "").strip():
            failed += 1
            parts.append(f"## Page {pno}\n\n_[page {pno} not transcribed: {err or 'empty response'}]_")
            per_page.append({"page": pno, "error": err or "empty"})
            continue
        body = raw.strip()
        if not re.search(rf"^##\s*Page\s*{pno}\b", body, re.I | re.M):   # ensure the '## Page N' marker exists
            body = f"## Page {pno}\n\n{body}"
        parts.append(body)
        fr = usage.get("finish_reason")
        if fr == "length":
            truncated += 1
        per_page.append({"page": pno, "chars": len(raw), "finish_reason": fr,
                         "completion_tokens": usage.get("completion_tokens", 0)})

    transcript = "\n\n".join(parts)
    if not transcript.strip():
        return "", {**log, "error": "all pages failed to transcribe", "pages": n, "per_page": per_page}
    status = "success" if failed == 0 else "partial"
    logging.info("[PDF parser] Vision transcription: %d chars from %d page(s) (%d failed, %d truncated)",
                 len(transcript), n, failed, truncated)
    return transcript, {**log, "status": status, "pages": n, "chars": len(transcript),
                        "failed_pages": failed, "truncated_pages": truncated, "per_page": per_page}


# ── Gap-driven verification re-read (revise an extracted flow) ───────────────────

def _build_revision_user_msg(current_nodes: List[Dict], gaps: List[Dict],
                             dlp_name: str, dlp_id: str, lob: str, region: str,
                             transcript: str = "") -> str:
    gap_lines = "\n".join(
        f"  - [{g.get('rubric_id') or g.get('type') or '?'}] {g.get('evidence') or g.get('description') or g.get('detail') or ''}"
        f"{(' — fix: ' + g['suggested_fix']) if g.get('suggested_fix') else ''}"
        for g in (gaps or [])
    ) or "  (no specific gaps — re-read the source and add any step/branch/field/loop/carve-out the flow dropped.)"
    src_block = (f"\n--- SOURCE TRANSCRIPT ---\n{transcript[:20000]}\n--- END TRANSCRIPT ---\n" if transcript else "")
    return (
        f"Procedure: {dlp_name} ({dlp_id})\nLOB: {lob} | Region: {region}\n\n"
        "You previously extracted the flow below. Re-read the source (images and/or transcript) and "
        "return the COMPLETE JSON array of nodes. You may ONLY ADD brand-new nodes to fill the listed gaps per "
        "the Step 2.5–2.8 fidelity rules (concrete compared_fields, per-item loops with metadata.loop, navigate/"
        "note operator steps, doc_layer/role tagging, region carve-out branches, explicit else/none branches). "
        "Do NOT rewire, merge, rename, or delete any EXISTING node, and do NOT move a check or closing step from "
        "one scenario/region into another — every existing scenario and its own closing path must stay EXACTLY "
        "as-is (only additions are kept).\n"
        f"{src_block}"
        f"\n--- GAPS TO FIX ---\n{gap_lines}\n--- END GAPS ---\n"
        f"\n--- CURRENT FLOW (JSON) ---\n{json.dumps(current_nodes)[:40000]}\n--- END CURRENT FLOW ---\n\n"
        f"Schema:\n{_SCHEMA}\n\nReturn ONLY the complete corrected JSON array:"
    )


async def revise_flow_with_gaps(current_nodes: List[Dict], gaps: List[Dict],
                                dlp_name: str, dlp_id: str, lob: str, region: str,
                                file_bytes: Optional[bytes] = None,
                                transcript: str = "") -> Tuple[Optional[List[Dict]], Dict]:
    """One gap-driven verification re-read. For scanned docs, re-reads the page images;
    for text docs, re-reads the transcript. Returns (revised_nodes, llm_log_entry).
    revised_nodes is None on failure (caller keeps the original)."""
    log: Dict = {"call": 0, "provider": "Azure OpenAI", "mode": "verification-reread",
                 "status": "failed", "ts": _now_iso()}
    images = _pdf_to_images(file_bytes) if file_bytes else []
    user_msg = _build_revision_user_msg(current_nodes, gaps, dlp_name, dlp_id, lob, region,
                                        transcript=transcript)
    _rev_to = float(os.environ.get("DLP_SECTION_TIMEOUT", "300"))
    nodes, err, usage = await _call_azure_with_retry(user_msg, images=images or None, read_timeout=_rev_to)
    if nodes is None:
        return None, {**log, "error": err}
    nodes = _sanitize_nodes_source(nodes)
    # Additive-only: keep every existing node verbatim, append only new gap-filling nodes — the
    # global pass can never alter an existing scenario/region or its closing path.
    nodes, stats = _additive_merge(current_nodes, nodes)
    return nodes, {**log, "status": "success",
                   "mode": "verification-reread-additive" + ("+vision" if images else "+text"),
                   "nodes_generated": len(nodes), **stats, **usage}


# ── Section-aware extraction ─────────────────────────────────────────────────────
#
# A single whole-document pass drops detail under load (dense 9-page flowcharts). To stop
# that, after the initial extraction we walk the source ONE SECTION AT A TIME and ensure each
# section's detail is in the flow. Each pass sends the FULL current flow + one section's text
# and returns the COMPLETE corrected flow — so global wiring stays consistent (no array merge
# to corrupt), while each section gets dedicated attention.

def split_transcript_sections_meta(transcript: str, max_sections: int = 12,
                                   min_chars: int = 200, max_chars: int = 8000) -> List[Dict]:
    """Split a transcript into ordered sections as dicts: {heading, body, is_major[, parent]}.
    A **MAJOR** section is a real detected document heading — a procedure header ("To resolve/link/
    override/route/set up … [CODE] (Region)"), the "Resolving Claims …" title, or a region/product
    name (incl. NCAL/SCAL). A **non-major** section is a `(sub N)` continuation of an oversized major,
    or a fixed chunk in the no-heading fallback.

    KEY RULE (the NCAL fix): MAJOR-heading boundaries are NEVER merged away. The old code halved
    adjacent sections to respect `max_sections`, which folded the "(California - NCAL)" section into the
    intro and discarded its heading. Here, to respect the budget we ONLY coalesce consecutive non-major
    sub-chunks of the SAME parent; the count may exceed `max_sections` rather than drop a major heading.
    'Page N' is never a boundary."""
    if not transcript or not transcript.strip():
        return []
    # TASK headers = the operational procedures ("To <verb> … [CODE] (Region)"). Only these are the
    # claim flow. A broad verb set so NDC/pricing/auth DLPs all match.
    task_re = re.compile(
        r'^to\s+(resolve|link|override|route|set\s+up|determine|process|price|review|change|add|remove|'
        r'verify|identify|calculate|locate|convert|search|apply|deny|pay|adjudicate|send|complete|void|'
        r'copy|update|enter|select|navigate|handle|prepare|use|set)\b', re.I)
    # PREAMBLE headers/markers — region/product names, region exception lists, the procedure intro, the
    # "Tasks"/"Claims Examiner" boundary, and callout block headers. NCAL & SCAL stay DISTINCT.
    region_re = re.compile(r'^(n[-\s]?cal\b|s[-\s]?cal\b|northern\s+california|southern\s+california|california|northwest|mid[-\s]?atlantic( states)?|georgia|colorado|hawaii|added choice|dual choice|choice products?)\b', re.I)
    excep_re  = re.compile(r'^[a-z .()/-]*auth(orization)?\s+exception\s+list\b', re.I)
    intro_re  = re.compile(r'^(use this procedure\b|this procedure applies\b|configured\s+authoriz\w*\s+exception)', re.I)
    marker_re = re.compile(r'^(tasks?|[\w /()-]*claims examiner|warnings?|notes?|tips?|reminders?)\s*[:.\-]?\s*$', re.I)
    # Transcription page-break markers ("## Page N", "Page 2 of 8") are NOT operational headings.
    page_re = re.compile(r'^page\s+\d+\b', re.I)

    def _classify_start(line: str):
        """Return 'task' | 'preamble' | None for a line as a section boundary."""
        s = line.strip()
        if not s or s.endswith('.') or s.endswith(','):
            return None
        s2 = re.sub(r'^#{1,4}\s*', '', s).strip()           # tolerate markdown heading prefixes
        if page_re.match(s2):                                # page-break artifact → never a boundary
            return None
        if len(s2) <= 130 and task_re.match(s2):
            return "task"
        if len(s2) <= 70 and (region_re.match(s2) or excep_re.match(s2) or intro_re.match(s2) or marker_re.match(s2)):
            return "preamble"
        if s != s2 and len(s2) <= 130:                       # any other markdown heading → an operational TASK
            return "task"                                    # (preamble is ONLY the markers/region/exception/intro)
        return None

    raw: List[Dict] = []
    cur_head, cur_body, cur_kind = "Overview", [], "preamble"   # everything before the first Task is preamble

    def _flush():
        body = "\n".join(cur_body).strip()
        if len(body) >= min_chars:
            raw.append({"heading": cur_head[:130], "body": body,
                        "is_major": cur_kind == "task", "is_preamble": cur_kind != "task"})

    for ln in transcript.splitlines():
        k = _classify_start(ln)
        if k:
            _flush()
            cur_head = re.sub(r'^#{1,4}\s*', '', ln.strip()).strip() or "Section"
            cur_body = [ln]
            cur_kind = k
        else:
            cur_body.append(ln)
    _flush()

    if not raw:  # no headings at all — fall back to fixed-size chunks (treated as task content)
        chunk = 6000
        raw = [{"heading": f"Scenario {i // chunk + 1}", "body": transcript[i:i + chunk],
                "is_major": False, "is_preamble": False, "parent": "fixed"}
               for i in range(0, len(transcript), chunk)
               if len(transcript[i:i + chunk].strip()) >= min_chars]

    # Sub-split oversized sections: the heading-bearing chunk keeps its kind; continuations are non-major
    # sub-chunks tagged with their parent heading (so the map can re-group them via section_indices).
    refined: List[Dict] = []
    for sec in raw:
        b = sec["body"]
        if len(b) <= max_chars:
            refined.append(sec)
        else:
            for k in range(0, len(b), max_chars):
                refined.append({
                    "heading": sec["heading"] if k == 0 else f"{sec['heading']} (sub {k // max_chars + 1})",
                    "body": b[k:k + max_chars],
                    "is_major": bool(sec.get("is_major")) and k == 0,
                    "is_preamble": bool(sec.get("is_preamble")),
                    "parent": sec["heading"],
                })

    # Budget: coalesce ONLY adjacent non-major sub-chunks of the SAME parent (never merge a major
    # heading away). Bounded by max_chars so a fill is never over-stuffed. Count may exceed
    # max_sections — major headings are inviolable.
    def _coalesce_once(secs: List[Dict]) -> List[Dict]:
        out: List[Dict] = []
        i = 0
        while i < len(secs):
            cur = secs[i]
            nxt = secs[i + 1] if i + 1 < len(secs) else None
            if (nxt is not None and not cur.get("is_major") and not nxt.get("is_major")
                    and cur.get("parent") and cur.get("parent") == nxt.get("parent")
                    and len(cur["body"]) + len(nxt["body"]) <= max_chars):
                out.append({"heading": cur["heading"], "is_major": False, "parent": cur["parent"],
                            "body": cur["body"] + "\n" + nxt["body"]})
                i += 2
            else:
                out.append(cur); i += 1
        return out

    guard = 0
    while len(refined) > max_sections and guard < 25:
        before = len(refined)
        refined = _coalesce_once(refined)
        guard += 1
        if len(refined) == before:
            break   # nothing left to coalesce without touching a major heading
    return refined


def major_headings(sections_meta: List[Dict]) -> List[Tuple[int, str]]:
    """Ordered (section_index, heading) for every MAJOR (operational TASK) heading — the inviolable
    document headings the map must cover and the coverage ledger checks."""
    return [(i, s["heading"]) for i, s in enumerate(sections_meta) if s.get("is_major")]


def preamble_blocks(sections_meta: List[Dict]) -> List[Tuple[int, str, str]]:
    """Ordered (section_index, heading, body) for every PRE-TASK preamble section — the applicability /
    warnings / notes / tips / regional-exception / spec blocks that the pre-check stage classifies and
    wires as gates (NOT scenarios)."""
    return [(i, s["heading"], s["body"]) for i, s in enumerate(sections_meta) if s.get("is_preamble")]


def split_transcript_sections(transcript: str, max_sections: int = 12,
                              min_chars: int = 200, max_chars: int = 8000) -> List[Tuple[str, str]]:
    """Backward-compatible (heading, body) view over `split_transcript_sections_meta` (unchanged
    interface for existing callers)."""
    return [(s["heading"], s["body"]) for s in
            split_transcript_sections_meta(transcript, max_sections, min_chars, max_chars)]


# ── Scope-confinement guards (stop a section's detail from contaminating other scenarios) ───

def _sig_tokens(s: str) -> set:
    return set(re.findall(r'[a-z][a-z0-9]{3,}', (s or "").lower()))


def _node_anchor(n: Dict) -> str:
    """The text that says which source section/scenario a node belongs to."""
    src = n.get("source")
    sec = str(src.get("section") or "") if isinstance(src, dict) else ""
    meta = n.get("metadata") or {}
    return " ".join([sec, str(meta.get("doc_layer") or ""), str(n.get("rule_ref") or "")]).strip().lower()


def _section_scope_ids(before_by_id: Dict[str, Dict], heading: str) -> set:
    """Ids of existing nodes that belong to THIS section (conservative: substring match on the
    section anchor, or >=2 shared significant tokens). Direct matches only — successors are
    deliberately NOT included, because pulling in a successor would expose the next scenario's
    entry node to editing (a cross-scenario contamination vector). Forward insertion still works:
    the in-scope predecessor is edited to point at the new node, and the new node (fully accepted)
    can target any existing node. Returns empty set when scope is uncertain — then the pass is
    forced additive-only (safest)."""
    h = re.sub(r'\(part \d+\)\s*$', '', (heading or "").lower()).strip()
    h_norm = " ".join(h.split())
    htoks = _sig_tokens(h)
    scope = set()
    for nid, n in before_by_id.items():
        anchor = _node_anchor(n)
        if not anchor:
            continue
        a_norm = " ".join(anchor.split())
        if (h_norm and (h_norm in a_norm or a_norm in h_norm)) or len(htoks & _sig_tokens(anchor)) >= 2:
            scope.add(nid)
    return scope


def _connector_augmented(bn: Dict, an: Optional[Dict], new_ids: set) -> Tuple[Dict, int]:
    """An out-of-scope node stays frozen EXCEPT it may GAIN additive connector edges that point to
    brand-new nodes — so a section can wire its new entry into an existing router without rerouting
    or altering that router's existing branches/label/inputs. Strictly additive: no existing field
    or output of `bn` is changed; only outputs with a NEW condition AND a NEW-node target are
    appended, and `next` is set only if `bn` had none. Returns (node, connectors_added)."""
    if not isinstance(an, dict):
        return bn, 0
    out = dict(bn)
    added = 0
    bn_outs = list(bn.get("outputs") or [])
    bn_targets = {o.get("target_node") for o in bn_outs}
    bn_conds   = {o.get("condition") for o in bn_outs}
    for o in (an.get("outputs") or []):
        if (o.get("target_node") in new_ids
                and o.get("target_node") not in bn_targets
                and o.get("condition") not in bn_conds):
            bn_outs.append(o); added += 1
    if added:
        out["outputs"] = bn_outs
    if not bn.get("next") and an.get("next") in new_ids:
        out["next"] = an["next"]; added += 1
    return out, added


def _confine_section_enrichment(before_nodes: List[Dict], after_nodes: List[Dict],
                                heading: str) -> Tuple[List[Dict], Dict]:
    """Confine a section pass to the section's scope: in-scope existing nodes may be edited;
    out-of-scope existing nodes are FROZEN — EXCEPT they may gain additive connector edges to
    brand-new nodes (so the section's new entry can attach to the existing flow without rerouting
    or altering any existing scenario). NO existing node may be deleted; brand-new nodes are added.
    Returns (confined_nodes, stats)."""
    before_by_id = {n["id"]: n for n in before_nodes if isinstance(n, dict) and n.get("id")}
    after_by_id  = {n["id"]: n for n in after_nodes  if isinstance(n, dict) and n.get("id")}
    scope = _section_scope_ids(before_by_id, heading)
    new_ids = {nid for nid in after_by_id if nid not in before_by_id}
    result: List[Dict] = []
    edited = added = frozen = connectors = 0
    for nid, bn in before_by_id.items():
        an = after_by_id.get(nid)
        if an is not None and nid in scope and an != bn:
            result.append(an); edited += 1
        else:
            # Out-of-scope (or unchanged): freeze, but allow additive connectors into new nodes.
            node2, c = _connector_augmented(bn, an, new_ids)
            result.append(node2)
            connectors += c
            if nid not in scope:
                frozen += 1
    for nid, an in after_by_id.items():
        if nid not in before_by_id:
            result.append(an); added += 1
    return result, {"scope": len(scope), "edited_in_scope": edited, "added": added,
                    "frozen_out_of_scope": frozen, "connectors_added": connectors}


def _additive_merge(before_nodes: List[Dict], after_nodes: List[Dict]) -> Tuple[List[Dict], Dict]:
    """Keep every existing node verbatim; append only brand-new nodes. Used for the global gap
    re-read so it can ONLY add nodes for missing detail — never rewire, merge, or delete an
    existing scenario/path. Returns (merged_nodes, stats)."""
    before_by_id = {n["id"]: n for n in before_nodes if isinstance(n, dict) and n.get("id")}
    result = list(before_nodes)
    added = 0
    for n in after_nodes or []:
        if isinstance(n, dict) and n.get("id") and n["id"] not in before_by_id:
            result.append(n); added += 1
    return result, {"added": added}


def _build_section_user_msg(current_nodes: List[Dict], heading: str, section_text: str,
                            dlp_name: str, dlp_id: str, lob: str, region: str) -> str:
    return (
        f"Procedure: {dlp_name} ({dlp_id})\nLOB: {lob} | Region: {region}\n\n"
        "You are reviewing ONE section of the source against the current flow. Ensure EVERY step, decision, "
        "branch, concrete compared field, per-item loop (with metadata.loop), operator (navigate/note) step, "
        "region/state carve-out, and outcome code in THIS SECTION is faithfully modelled in the flow. ADD or FIX "
        "nodes for this section per the Step 2.5–2.8 fidelity rules and give every decision an explicit else/none "
        "branch.\n"
        "STRICT SCOPE — do NOT contaminate other scenarios:\n"
        "- Make changes ONLY to THIS section's scenario/region/path. Do NOT add this section's checks or steps to "
        "any other scenario, region, market, or claim type.\n"
        "- Do NOT modify, reroute, merge, or delete nodes that belong to other sections/scenarios — keep them "
        "EXACTLY as-is.\n"
        "- Closing/disposition paths can differ per scenario: preserve each scenario's OWN closing path; never "
        "homogenize or merge them, and never attach this section's close to another scenario.\n"
        "- Add a check to a path ONLY where the source requires it for THAT scenario — do not add checks a "
        "scenario does not call for.\n"
        "CONNECT (no islands) + REUSE (no duplicates):\n"
        "- Make your section REACHABLE: if it is entered from an existing router/decision in the current flow "
        "(e.g. a region or product router), add ONE branch (output) on that existing router whose target is your "
        "section's ENTRY node — but do NOT change that router's other branches, label, validation, or inputs.\n"
        "- REUSE existing shared steps: if a step you need already exists in the current flow (e.g. 'link a "
        "referral', 'override authorization', a shared closing 'Accept'), set target_node to that EXISTING node id "
        "instead of creating a duplicate copy.\n\n"
        f"--- SOURCE SECTION: {heading} ---\n{section_text[:12000]}\n--- END SECTION ---\n\n"
        f"--- CURRENT FLOW (JSON) ---\n{json.dumps(current_nodes)[:40000]}\n--- END CURRENT FLOW ---\n\n"
        f"Schema:\n{_SCHEMA}\n\nReturn ONLY the complete corrected JSON array:"
    )


async def revise_flow_for_section(current_nodes: List[Dict], heading: str, section_text: str,
                                  dlp_name: str, dlp_id: str, lob: str, region: str
                                  ) -> Tuple[Optional[List[Dict]], Dict]:
    """One section-focused enrichment pass (text-only — the transcript is faithful, so no images
    needed; fast and cheap). Returns (revised_full_flow, log). None on failure (caller keeps prior)."""
    log: Dict = {"call": 0, "provider": "Azure OpenAI", "mode": "section-enrichment",
                 "section": heading[:80], "status": "failed", "ts": _now_iso()}
    user_msg = _build_section_user_msg(current_nodes, heading, section_text,
                                       dlp_name, dlp_id, lob, region)
    _sec_to = float(os.environ.get("DLP_SECTION_TIMEOUT", "300"))   # fail fast on a stalled stream
    nodes, err, usage = await _call_azure_with_retry(user_msg, images=None, read_timeout=_sec_to)
    if nodes is None:
        return None, {**log, "error": err}
    nodes = _sanitize_nodes_source(nodes)
    # Confine: only this section's scope may change; other scenarios/regions/closes are frozen.
    nodes, stats = _confine_section_enrichment(current_nodes, nodes, heading)
    return nodes, {**log, "status": "success", "nodes_generated": len(nodes), **stats, **usage}


# ── Main async entry point ─────────────────────────────────────────────────────

def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ── Mapped pipeline (Stage 0 document map + Stage 2 scenario fill) ───────────────

_MAP_SYSTEM = (
    "You are a claims-procedure analyst. Read a DLP's section digest and produce a STRUCTURE MAP "
    "as STRICT JSON only (no prose). Identify:\n"
    "- routers: decision points that branch into scenarios (e.g. LOB, region, product, claim type, "
    "format). A router is just ONE kind of step — do NOT assume the DLP starts with a router.\n"
    "- scenarios: each self-contained path (a region path, a 'To resolve … [CODE]' procedure, a "
    "scenario-table row-group, or a COMMON OPENING/prelude of shared steps run before any branch). "
    "If a scenario is very large, split it into sub-scenarios.\n"
    "- shared_subprocesses: procedures referenced by MANY scenarios (link a referral, override "
    "authorization, route to Clinical Review, a COMMON CLOSING the paths converge into). List each ONCE.\n"
    "BE FAITHFUL TO THE DOCUMENT'S ACTUAL TOP-LEVEL FLOW — it varies: a DLP may open with a common "
    "path BEFORE any branch, branch only later, and/or many scenarios may CONVERGE into a common "
    "closing. Capture that real shape; do not force a branch-first shape.\n"
    "CONSOLIDATE REPEATED / REUSED PROCEDURES (CRITICAL — this is the #1 cause of duplicate chains):\n"
    "- The SAME logical procedure is often described at MULTIPLE points — a brief forward-reference "
    "or warning up front (e.g. an 'EDI claim' note) and the FULL detail in a later section. Emit it "
    "ONCE as a single scenario and list EVERY section that describes it in `section_indices` (so the "
    "extractor reads the brief mention AND the downstream detail together). NEVER create two "
    "scenarios for the same logical procedure mentioned in different places.\n"
    "- A procedure REUSED across contexts (e.g. convert an NDC to 11-digit, review EDI service lines, "
    "a contract-percentage adjustment, locate/search an NDC) must be ONE `shared_subprocess` that "
    "every context references by id — never duplicated as several scenarios, a router, AND a shared. "
    "Pick the single best home for each reusable procedure.\n"
    "- Two genuinely DIFFERENT sub-cases of one procedure (e.g. 'NDC begins with 0' vs 'begins 1-9') "
    "are BRANCHES INSIDE that one shared_subprocess, not separate top-level scenarios.\n"
    "DISTINCT REGIONS — NCAL vs SCAL: 'NCAL' / 'Northern California' and 'SCAL' / 'Southern California' "
    "are DIFFERENT regions with their own rules. Each '(California - NCAL)' and '(California - SCAL)' "
    "procedure is its OWN scenario — NEVER merge them or fold one into generic 'California'.\n"
    "COVER EVERY HEADING: the digest below lists numbered sections; EVERY section that is a real "
    "document heading (a 'To resolve/link/override/route … (Region)' header, a 'Resolving Claims …' "
    "title, a region/product/exception-list header) MUST be represented by its own scenario or shared "
    "subprocess. Do not drop or silently fold a heading.\n"
    "Output ONLY this JSON object:\n"
    "{\"start_target\":\"<id of the FIRST step the procedure runs — a common-opening scenario or the first router>\","
    "\"closing_target\":\"<id of the common closing all/most paths converge into, or null>\","
    "\"routers\":[{\"id\":\"router_<slug>\",\"label\":\"...\",\"input\":\"<claim field>\",\"section_index\":<int>,"
    "\"branches\":[{\"condition\":\"...\",\"scenario_id\":\"scn_<slug>\"}]}],"
    "\"scenarios\":[{\"id\":\"scn_<slug>\",\"title\":\"...\",\"kind\":\"opening|region|product|procedure|table|trunk\","
    "\"node_type\":\"decision|action\",\"section_index\":<int>,\"section_indices\":[<int>,...],"
    "\"next\":\"<id this flows into when done — a router, another scenario, or closing_target; null if it ends>\","
    "\"attach\":{\"router_id\":\"...\",\"condition\":\"...\"}}],"
    "\"shared_subprocesses\":[{\"id\":\"shared__<slug>\",\"title\":\"...\",\"section_index\":<int>,\"section_indices\":[<int>,...]}]}\n"
    "ids snake_case; scenario ids start scn_, shared ids start shared__. `section_index` = the unit's "
    "primary section; `section_indices` = ALL sections describing it (omit or [primary] if only one). "
    "EVERY router and scenario MUST be reachable from start_target by following branches/next — no "
    "orphans. A scenario that is a router branch target needs an `attach`; a spine scenario needs a `next`."
)


async def _call_azure_raw(system: str, user_msg: str,
                          read_timeout: Optional[float] = None) -> Tuple[Optional[str], Optional[str], Dict]:
    """Streaming Azure call that returns RAW text (for non-node outputs like the document map)."""
    import httpx
    api_key  = os.environ.get("AZURE_OPENAI_API_KEY", "")
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "").rstrip("/")
    api_ver  = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-12-01-preview")
    model    = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
    if not api_key or not endpoint:
        return None, "Azure not configured", {}
    url = f"{endpoint}/openai/deployments/{model}/chat/completions?api-version={api_ver}"
    _read = read_timeout if read_timeout is not None else int(os.environ.get("DLP_SECTION_TIMEOUT", "300"))
    body = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user_msg}],
            "max_completion_tokens": 50000, "stream": True, "stream_options": {"include_usage": True}}
    raw, usage = "", {}
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(_read, connect=30.0)) as client:
            async with client.stream("POST", url, headers={"api-key": api_key, "Content-Type": "application/json"}, json=body) as resp:
                if resp.status_code != 200:
                    return None, f"Azure HTTP {resp.status_code}", {}
                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[len("data:"):].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    ch = obj.get("choices") or []
                    if ch and (ch[0].get("delta") or {}).get("content"):
                        raw += ch[0]["delta"]["content"]
                    if obj.get("usage"):
                        usage = obj["usage"]
    except Exception as e:
        return None, f"Azure request failed: {e}", {}
    return raw, None, usage


def _parse_json_object(raw: str) -> Optional[Dict]:
    if not raw:
        return None
    s = raw.find("{"); e = raw.rfind("}")
    if s < 0 or e <= s:
        return None
    try:
        return json.loads(raw[s:e + 1])
    except Exception:
        return None


async def build_document_map(sections_meta: List[Dict], dlp_name: str, dlp_id: str,
                             lob: str, region: str) -> Tuple[Optional[Dict], Dict]:
    """Stage 0: from the section digest (headings + snippets) produce the structure map. Bounded —
    only headings/snippets are sent, so it scales to large DLPs. The digest flags which sections are
    MAJOR document headings (★) so the map covers every one (a sub-chunk is a continuation, not a new
    heading)."""
    log = {"call": 0, "provider": "Azure OpenAI", "mode": "document-map", "status": "failed", "ts": _now_iso()}

    def _row(i, s):
        if isinstance(s, dict):
            tag = ("‖PRE  " if s.get("is_preamble") else "★MAJOR" if s.get("is_major") else " sub  ")
            return f"[{i}] {tag} {s.get('heading','')}: {(s.get('body') or '')[:200].strip()}"
        h, b = s                                                   # tolerate legacy (heading, body) tuples
        return f"[{i}] ★MAJOR {h}: {(b or '')[:200].strip()}"
    digest = "\n".join(_row(i, s) for i, s in enumerate(sections_meta))
    n_major = sum(1 for s in sections_meta if isinstance(s, dict) and s.get("is_major"))
    if n_major:
        _rule = ("SECTIONS (index: ★MAJOR/sub/‖PRE | heading: snippet). Every ★MAJOR heading MUST become a "
                 "scenario or shared subprocess. Rows tagged ‖PRE are PRE-TASK PREAMBLE (applicability / "
                 "warnings / notes / regional exceptions) — do NOT make them scenarios or routers; they are "
                 "handled separately. The flow's start_target is the FIRST ★MAJOR task.")
    else:
        # No Task boundary detected (e.g. a transcript whose task headers don't match the markers). Fall back
        # to faithful behaviour: treat EVERY section as an eligible scenario so the map is never empty — never
        # suppress all scenarios just because nothing got tagged ★MAJOR.
        _rule = ("SECTIONS (index | heading: snippet). No explicit Tasks boundary was detected, so treat EACH "
                 "section as an eligible scenario or shared subprocess and cover them all. The flow's "
                 "start_target is the FIRST section.")
    user = (f"DLP: {dlp_name} ({dlp_id})\nLOB: {lob} | Region: {region}\n{_rule}\n{digest[:80000]}\n\n"
            f"Return ONLY the JSON map.")
    raw, err, usage = await _call_azure_raw(_MAP_SYSTEM, user)
    m = _parse_json_object(raw or "")
    if not m:
        return None, {**log, "error": err or "unparseable map"}
    return m, {**log, "status": "success",
               "scenarios": len(m.get("scenarios") or []),
               "shared": len(m.get("shared_subprocesses") or []),
               "routers": len(m.get("routers") or []), **usage}


_FIT_SYSTEM = (
    "You place a MISSED DLP section into an EXISTING flow. You are given the section text plus the list "
    "of the flow's existing routers and scenario/closing entry nodes (id + label). Decide, using "
    "context: (1) which EXISTING node this section's branch hangs off — its UPSTREAM predecessor — and "
    "the branch CONDITION that selects it; and (2) which EXISTING node it flows into when done — its "
    "DOWNSTREAM convergence — or null if it simply ends. Reason BY ANALOGY to siblings: e.g. a "
    "'(California - NCAL)' branch attaches to the SAME router as '(California - SCAL)', under the NCAL "
    "condition, and converges where SCAL converges. Output ONLY strict JSON (ids MUST come from the "
    "provided list):\n"
    "{\"attach\":{\"node_id\":\"<existing id>\",\"condition\":\"<branch condition text>\"},"
    "\"converges_to\":\"<existing id or null>\"}"
)


async def fit_section(heading: str, section_text: str, candidates: List[Dict],
                      dlp_name: str, dlp_id: str, lob: str, region: str
                      ) -> Tuple[Optional[Dict], Dict]:
    """Fix 5: decide where a recovered/missed section attaches (upstream predecessor + condition) and
    converges (downstream) — by analogy to existing nodes — so the stitch is faithful, never a
    document-order guess. `candidates` = [{id, kind, label}] of existing routers + scenario/closing
    entries. Returns ({attach:{node_id,condition}, converges_to} or None, log)."""
    log = {"call": 0, "provider": "Azure OpenAI", "mode": "section-fit", "heading": (heading or "")[:80],
           "status": "failed", "ts": _now_iso()}
    cand_lines = "\n".join(
        f"  {c.get('id')}  [{c.get('kind', 'node')}]  {(c.get('label') or '')[:70]}" for c in candidates)
    user = (
        f"Procedure: {dlp_name} ({dlp_id})\nLOB: {lob} | Region: {region}\n\n"
        f"EXISTING nodes — attach to / converge to ONLY these ids:\n{cand_lines or '  (none)'}\n\n"
        f"--- MISSED SECTION: {heading} ---\n{(section_text or '')[:6000]}\n--- END ---\n\n"
        f"Return ONLY the JSON fit object."
    )
    _to = float(os.environ.get("DLP_SECTION_TIMEOUT", "300"))
    raw, err, usage = await _call_azure_raw(_FIT_SYSTEM, user, read_timeout=_to)
    fit = _parse_json_object(raw or "")
    if not fit or not isinstance(fit.get("attach"), dict):
        return None, {**log, "error": err or "unparseable fit"}
    return fit, {**log, "status": "success",
                 "attach_to": (fit.get("attach") or {}).get("node_id"),
                 "converges_to": fit.get("converges_to"), **usage}


_PRECHECK_SYSTEM = (
    "You analyze the PRE-TASK preamble of a claims procedure (DLP) and turn it into typed PRE-CHECK "
    "GATES. The operational flow is the Tasks; the preamble is applicability / warnings / notes / tips / "
    "regional exceptions before the first Task. Classify EACH distinct, actionable pre-check by its "
    "EFFECT on the claim flow:\n"
    "- route: send the claim to another path/DLP/team (handoff/exit). e.g. (MAS) >$40k → Transplant Review.\n"
    "- resolve_end: resolve the hold code(s) and LEAVE this DLP. e.g. (California) encounter → resolve & exit.\n"
    "- note_continue: informational only — record a note and continue.\n"
    "- add_continue: perform a specific action (add a code/note) then continue into the flow. e.g. (Colorado) add [CLH62].\n"
    "- path_select: determines WHICH task the claim follows (scope / region / claim-type gate).\n"
    "- downstream_conditional: 'in a LATER step, do X for scenario Y' — applies at a specific later step "
    "(give a step_hint naming that step/action). e.g. validate the calculator date when pricing.\n"
    "Output ONLY JSON: {\"prechecks\":[{\"type\":\"route|resolve_end|note_continue|add_continue|path_select|"
    "downstream_conditional\",\"condition\":\"<when it applies, incl. region/scope>\",\"label\":\"<short "
    "imperative>\",\"add_code\":\"<code or null>\",\"targets\":[\"<task title for path_select/route>\"],"
    "\"step_hint\":\"<for downstream_conditional: the later step/action it modifies, else null>\"}]}. "
    "Only include REAL gating/instructional pre-checks; skip pure background prose. Use the TASK list "
    "given below for path_select/route targets and downstream step hints."
)


async def extract_prechecks(preamble_text: str, task_titles: List[str], dlp_name: str, dlp_id: str,
                            lob: str, region: str) -> Tuple[List[Dict], Dict]:
    """Classify the pre-Task preamble into typed pre-check gates (route / resolve_end / note_continue /
    add_continue / path_select / downstream_conditional). Returns (prechecks, log)."""
    log = {"call": 0, "provider": "Azure OpenAI", "mode": "prechecks", "status": "failed", "ts": _now_iso()}
    tlist = "\n".join(f"- {t}" for t in (task_titles or [])[:40]) or "- (none detected)"
    user = (f"DLP: {dlp_name} ({dlp_id})\nLOB: {lob} | Region: {region}\n\n"
            f"TASKS in this DLP (the operational flow):\n{tlist}\n\n"
            f"--- PRE-TASK PREAMBLE ---\n{(preamble_text or '')[:12000]}\n--- END ---\n\n"
            f"Return ONLY the JSON pre-check list.")
    _to = float(os.environ.get("DLP_SECTION_TIMEOUT", "300"))
    raw, err, usage = await _call_azure_raw(_PRECHECK_SYSTEM, user, read_timeout=_to)
    obj = _parse_json_object(raw or "")
    pcs = (obj or {}).get("prechecks")
    if not isinstance(pcs, list):
        return [], {**log, "error": err or "unparseable prechecks"}
    return pcs, {**log, "status": "success", "prechecks": len(pcs),
                 "by_type": {t: sum(1 for p in pcs if p.get("type") == t)
                             for t in {p.get("type") for p in pcs}}, **usage}


async def fill_scenario(entry_id: str, title: str, scenario_text: str, shared_ids: List[str],
                        closing_id: str, dlp_name: str, dlp_id: str, lob: str, region: str
                        ) -> Tuple[Optional[List[Dict]], Dict]:
    """Stage 2: extract ONE scenario's complete subgraph, exhaustively, reusing the full _SYSTEM
    fidelity rules. The entry node must carry `entry_id`; exits reference the shared/closing ids."""
    log = {"call": 0, "provider": "Azure OpenAI", "mode": "scenario-fill", "scenario": (title or entry_id)[:80],
           "status": "failed", "ts": _now_iso()}
    user = (
        f"Procedure: {dlp_name} ({dlp_id})\nLOB: {lob} | Region: {region}\n\n"
        f"Extract the COMPLETE flow subgraph for ONE scenario, following the schema + fidelity rules.\n"
        f"HARD REQUIREMENTS:\n"
        f"- The ENTRY node id MUST be exactly '{entry_id}'.\n"
        f"- Where the source says to continue into a shared procedure or the closing, set "
        f"target_node/next to one of these EXISTING ids (do NOT duplicate them): "
        f"{', '.join(shared_ids) or '(none)'}" + (f", {closing_id}" if closing_id else "") + ".\n"
        f"- Model EVERY decision/branch/per-item loop (metadata.loop)/concrete compared field/"
        f"operator (navigate/note) step/region carve-out/outcome code in THIS scenario; give every "
        f"decision an explicit else/none branch. Do NOT model other scenarios.\n\n"
        f"--- SCENARIO: {title} ---\n{scenario_text[:14000]}\n--- END SCENARIO ---\n\n"
        f"Schema:\n{_SCHEMA}\n\nReturn ONLY the JSON array of nodes for this scenario:"
    )
    _to = float(os.environ.get("DLP_SECTION_TIMEOUT", "300"))
    nodes, err, usage = await _call_azure_with_retry(user, images=None, read_timeout=_to)
    if nodes is None:
        return None, {**log, "error": err}
    nodes = _sanitize_nodes_source(nodes)
    return nodes, {**log, "status": "success", "nodes_generated": len(nodes), **usage}


# ── Big-scenario decomposition (sub-section / step-group extraction) ─────────────

_DECOMPOSE_SYSTEM = (
    "You split ONE large claims-procedure scenario (a single 'To <verb> …' task that runs for many "
    "numbered steps / decision blocks) into its ORDERED logical SUB-SECTIONS, so each can be extracted "
    "in isolation and then chained back together IN ORDER. Read the full procedure text and return "
    "STRICT JSON only (no prose):\n"
    "{\"subsections\":[{\"title\":\"<short imperative name of this step-group>\","
    "\"anchor\":\"<the first 6-12 words of this sub-section, copied VERBATIM and EXACT from the text>\","
    "\"role\":\"continue|branch|end\"}]}\n"
    "RULES:\n"
    "- Cut at the document's OWN structure: each numbered step or coherent decision block becomes a "
    "sub-section. Split a long procedure into 3-12 ordered pieces (each a few hundred to ~2500 chars).\n"
    "- `anchor` MUST be copied VERBATIM from the text (it is used to locate the exact split point); do "
    "NOT paraphrase, renumber, or invent it. The FIRST sub-section's anchor is the very start of the text.\n"
    "- Keep sub-sections in DOCUMENT ORDER. Every part of the procedure belongs to exactly ONE "
    "sub-section — do not drop, merge-away, or summarise content.\n"
    "- role (hint only): 'continue' = falls through to the next sub-section; 'branch' = ends in "
    "conditional routing; 'end' = terminates the procedure."
)


def _split_by_anchors(body: str, anchors: List[str]) -> List[Dict]:
    """Deterministically slice `body` at each verbatim `anchor` (located by its first ~8 words with
    flexible whitespace), preserving the EXACT source text of every piece. Returns ordered
    [{start, text}]; anchors that can't be located are skipped (their text folds into the prior piece),
    so the split is always faithful to the original bytes."""
    cuts: List[int] = []
    for a in anchors:
        words = re.findall(r"\S+", (a or "").strip())[:8]
        if not words:
            continue
        pat = r"\s+".join(re.escape(w) for w in words)
        m = re.search(pat, body, re.IGNORECASE)
        if m:
            cuts.append(m.start())
    cuts = sorted(set(cuts))
    if not cuts or cuts[0] != 0:
        cuts = [0] + cuts
    pieces: List[Dict] = []
    for i, c in enumerate(cuts):
        end = cuts[i + 1] if i + 1 < len(cuts) else len(body)
        txt = body[c:end].strip()
        if txt:
            pieces.append({"start": c, "text": txt})
    return pieces


async def decompose_scenario(title: str, body: str, dlp_name: str, dlp_id: str, lob: str, region: str
                             ) -> Tuple[Optional[List[Dict]], Dict]:
    """Split a BIG scenario into ordered sub-sections (LLM finds the logical step-group boundaries as
    verbatim anchors; we split the text deterministically at those anchors so each sub-section keeps the
    EXACT source text). Returns (sub_sections, log) where sub_sections = [{title, text, role}] in
    document order, or (None, log) when it shouldn't/can't be decomposed (caller fills it as one)."""
    log = {"call": 0, "provider": "Azure OpenAI", "mode": "scenario-decompose",
           "scenario": (title or "")[:80], "status": "failed", "ts": _now_iso()}
    user = (f"Procedure: {dlp_name} ({dlp_id}) — scenario '{title}'\nLOB: {lob} | Region: {region}\n\n"
            f"--- FULL PROCEDURE TEXT ---\n{(body or '')[:40000]}\n--- END ---\n\n"
            f"Return ONLY the JSON sub-section list.")
    _to = float(os.environ.get("DLP_SECTION_TIMEOUT", "300"))
    raw, err, usage = await _call_azure_raw(_DECOMPOSE_SYSTEM, user, read_timeout=_to)
    obj = _parse_json_object(raw or "")
    subs = (obj or {}).get("subsections") if isinstance(obj, dict) else None
    if not isinstance(subs, list) or len(subs) < 2:
        return None, {**log, "error": err or "no/insufficient subsections"}
    pieces = _split_by_anchors(body or "", [s.get("anchor", "") for s in subs])
    if len(pieces) < 2:
        return None, {**log, "error": f"anchors located only {len(pieces)} piece(s)"}
    _noise = re.compile(r"^\s*(#+\s*)?(revision history|change\s*log|version history|updated:\s*\d)", re.I)
    out: List[Dict] = []
    for i, p in enumerate(pieces):
        meta = subs[i] if i < len(subs) else {}
        ttl = (meta.get("title") or f"{title} — part {i + 1}")
        # Skip non-operational tail blocks (revision history / changelog) — not part of the claim flow.
        if _noise.match(ttl) or _noise.match(p["text"][:60]):
            continue
        out.append({"title": ttl[:120], "text": p["text"], "role": (meta.get("role") or "continue")})
    if len(out) < 2:
        return None, {**log, "error": "fewer than 2 operational subsections after noise filter"}
    return out, {**log, "status": "success", "subsections": len(out),
                 "titles": [o["title"][:40] for o in out], **usage}


_VERIFY_SYSTEM = (
    "You audit whether an EXTRACTED flow sub-graph is FAITHFUL to its source DLP procedure text. You are "
    "given the source text and the produced nodes (id | type | label | outgoing edges). Check, strictly "
    "against the source:\n"
    "- MISSING: a step / decision / outcome described in the source that has NO node.\n"
    "- MISROUTED: an edge that contradicts the source — ESPECIALLY a 'not applicable / no / else' branch "
    "that should CONTINUE to the next step but instead routes away or dead-ends.\n"
    "- ORDER: steps wired out of the source's sequence.\n"
    "Output ONLY strict JSON: {\"faithful\":true|false,"
    "\"missing\":[{\"step\":\"<short desc>\",\"after_node\":\"<existing id or null>\"}],"
    "\"misrouted\":[{\"node_id\":\"<existing id>\",\"issue\":\"<short>\",\"should_go_to\":\"<an EXISTING "
    "node id from the list, or null>\"}],\"notes\":\"<one line>\"}. "
    "Only cite node ids that appear in the provided list. Be precise and conservative — report a problem "
    "only when the source clearly supports it."
)


def _subgraph_digest(nodes: List[Dict]) -> str:
    lines = []
    for n in nodes:
        nid, t = n.get("id"), n.get("type")
        lbl = (n.get("label") or n.get("description") or "")[:70]
        if t == "decision":
            edges = "; ".join(f"{(o.get('condition') or '')[:24]}->{o.get('target_node')}"
                               for o in (n.get("outputs") or []))
        else:
            edges = f"->{n.get('next')}" if n.get("next") else ""
        lines.append(f"{nid} [{t}] {lbl} | {edges}")
    return "\n".join(lines)


async def verify_scenario_faithfulness(title: str, source_text: str, subgraph: List[Dict],
                                       dlp_name: str, dlp_id: str, lob: str, region: str
                                       ) -> Tuple[Optional[Dict], Dict]:
    """Hybrid faithfulness check: LLM compares a scenario's source text against the produced sub-graph
    and returns {faithful, missing[], misrouted[{node_id, should_go_to}], notes}. The caller applies the
    SAFE corrections (repoint a flagged edge to an existing node) deterministically and SURFACES the rest
    as visible findings. Returns (findings, log)."""
    log = {"call": 0, "provider": "Azure OpenAI", "mode": "scenario-verify",
           "scenario": (title or "")[:80], "status": "failed", "ts": _now_iso()}
    user = (f"Procedure: {dlp_name} ({dlp_id}) — scenario '{title}'\nLOB: {lob} | Region: {region}\n\n"
            f"--- SOURCE TEXT ---\n{(source_text or '')[:16000]}\n--- END SOURCE ---\n\n"
            f"--- PRODUCED NODES ---\n{_subgraph_digest(subgraph)[:16000]}\n--- END NODES ---\n\n"
            f"Return ONLY the JSON audit object.")
    _to = float(os.environ.get("DLP_SECTION_TIMEOUT", "300"))
    raw, err, usage = await _call_azure_raw(_VERIFY_SYSTEM, user, read_timeout=_to)
    obj = _parse_json_object(raw or "")
    if not isinstance(obj, dict):
        return None, {**log, "error": err or "unparseable audit"}
    return obj, {**log, "status": "success", "faithful": bool(obj.get("faithful")),
                 "missing": len(obj.get("missing") or []),
                 "misrouted": len(obj.get("misrouted") or []), **usage}


def scan_scope(text: str) -> List[Dict]:
    """
    Quickly scan DLP text and return discovered regional sections + scenario headings.
    Used by the scope-selection modal before full AI generation.
    Returns a list of { id, name, scenarios: [{ id, label }] }.
    """
    # Find regional section headers (Plan DLP standard format)
    region_pattern = re.compile(
        r'(California|Colorado|Georgia|Hawaii|Northwest|Mid-Atlantic States?|Choice Products?)'
        r'\s+Manual Pricing Scenarios',
        re.IGNORECASE,
    )
    # Find all occurrences; we want unique regions (second occurrence = actual content)
    seen: Dict[str, int] = {}  # region_name -> last_position
    for m in region_pattern.finditer(text):
        key = m.group(1).strip()
        seen[key] = m.start()

    if not seen:
        return []

    # Sort by position to define section boundaries
    ordered = sorted(seen.items(), key=lambda x: x[1])
    sections: List[Dict] = []

    for i, (name, start) in enumerate(ordered):
        end = ordered[i + 1][1] if i + 1 < len(ordered) else len(text)
        section_text = text[start:end]

        # Extract "To price/process/resolve..." headings as scenario labels
        heading_pattern = re.compile(
            r'To (?:price|process|resolve|apply)[^\n]{10,120}',
            re.IGNORECASE,
        )
        scenarios = []
        for j, hm in enumerate(heading_pattern.finditer(section_text)):
            label = hm.group(0).strip()
            # Strip parenthetical region suffixes to keep labels concise
            label = re.sub(r'\s*\([^)]{0,60}\)\s*$', '', label).strip()
            if label and len(label) > 10:
                scenarios.append({"id": f"s{j}", "label": label[:90]})
            if j >= 7:
                break

        sections.append({
            "id": name.lower().replace(" ", "_").replace("-", "_"),
            "name": name,
            "scenarios": scenarios,
        })

    return sections


def _extract_scoped_text(full_text: str, scope_regions: List[str]) -> str:
    """
    Return a focused version of the DLP text: main trunk + selected regional sections only.
    The main trunk is the first ~14 500 chars (entry logic + contract language table).
    """
    # Main trunk: everything before the first regional section header
    region_pattern = re.compile(
        r'(California|Colorado|Georgia|Hawaii|Northwest|Mid-Atlantic States?|Choice Products?)'
        r'\s+Manual Pricing Scenarios',
        re.IGNORECASE,
    )
    first_match = region_pattern.search(full_text)
    main_trunk_end = first_match.start() if first_match else 15000
    main_trunk = full_text[:main_trunk_end]

    # Find positions of all regional section headers (using the LAST occurrence as actual content)
    seen: Dict[str, int] = {}
    for m in region_pattern.finditer(full_text):
        key = m.group(1).strip()
        seen[key] = m.start()

    ordered = sorted(seen.items(), key=lambda x: x[1])
    region_texts: List[str] = []

    normalised_scope = {r.lower().replace(" ", "_").replace("-", "_") for r in scope_regions}

    for i, (name, start) in enumerate(ordered):
        rid = name.lower().replace(" ", "_").replace("-", "_")
        if rid not in normalised_scope:
            continue
        end = ordered[i + 1][1] if i + 1 < len(ordered) else len(full_text)
        region_texts.append(f"=== {name} Scenarios ===\n{full_text[start:end]}")

    parts = [main_trunk] + region_texts
    return "\n\n".join(parts)


async def generate_flow_nodes(
    text: str,
    dlp_name: str,
    dlp_id: str,
    lob: str,
    region: str,
    file_bytes: Optional[bytes] = None,
    scope_regions: Optional[List[str]] = None,
) -> Tuple[Optional[List[Dict[str, Any]]], List[Dict]]:
    """
    Try Azure OpenAI first, fall back to Anthropic.
    When text is sparse (scanned PDF), renders pages to images and uses vision APIs.
    Returns (nodes, llm_call_log). nodes is None if both providers fail.
    """
    is_scanned = len(text.strip()) < 200
    images: List[str] = []
    llm_log: List[Dict] = []

    if is_scanned and file_bytes:
        logging.info("[PDF parser] Sparse text (%d chars) — rendering PDF pages for vision", len(text.strip()))
        images = _pdf_to_images(file_bytes)
        if images:
            logging.info("[PDF parser] Rendered %d pages for vision extraction", len(images))
        else:
            logging.warning("[PDF parser] Could not render PDF pages — proceeding with empty text")

    # If scope selected, narrow the text to main trunk + chosen regions only
    effective_text = (
        _extract_scoped_text(text, scope_regions)
        if scope_regions and not is_scanned
        else text
    )

    mode = "vision" if images else "text"
    if images:
        user_msg = _build_vision_header(dlp_name, dlp_id, lob, region)
    else:
        user_msg = _build_text_user_msg(effective_text, dlp_name, dlp_id, lob, region,
                                        scope_regions=scope_regions)

    # ── Azure OpenAI (only provider; retries on transient gateway drops) ───────
    az_model = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")
    nodes, err, usage = await _call_azure_with_retry(user_msg, images=images or None)
    llm_log.append({
        "call":            1,
        "provider":        "Azure OpenAI",
        "model":           az_model,
        "mode":            mode,
        "fallback":        False,
        "status":          "success" if nodes is not None else "failed",
        "nodes_generated": len(nodes) if nodes else 0,
        "error":           err,
        "ts":              _now_iso(),
        **usage,
    })

    if nodes is not None:
        nodes = _sanitize_nodes_source(nodes)
        logging.info("[PDF parser] Azure OpenAI (%s) generated %d nodes for %s", mode, len(nodes), dlp_id)
        return nodes, llm_log

    logging.warning("[PDF parser] Azure OpenAI failed after retries for %s (%s) — template fallback will be used", dlp_id, err)
    return None, llm_log
