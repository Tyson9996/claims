# KP Claims Advisor POC — User Guide

*How to read this guide:* the POC is two linked workspaces — **DLP Catalyst** (build & govern the rules) and **Claims Processing** (run claims through them). This guide walks **every tab in both**, and for each tab answers the two questions raised in review:

- **Intended audience** — who the tab is for.
- **Expected use** — what they do there.

Because Claims Processors are production-based, a third line is added on the Claims side — **On the speed path?** — to make explicit which tabs a processor touches on a routine claim versus which exist only for exceptions, verification, or audit.

---

## 0. The speed principle (read this first)

> **The manager's concern:** "Claims processors are production-based, so we need the AI to be faster than a human processing."

The POC is designed so the **routine claim is a single glance, not a tour of tabs.** On a clean claim the processor path is:

1. Open the claim → the agent has **already walked it** (auto-processed on load; the result is cached so re-opening is instant).
2. Land on the **Recommendation** tab → read the disposition, the dollar amounts, and the handful of source-linked facts.
3. **Approve & Process.**

That is the whole fast path. **Every other tab on the right-hand screen is the "prove it / fix it / audit it" layer** — used only when a claim is unusual, disputed, sampled for QA, or being learned by a new processor. They are one click away, but they are *not* part of the per-claim speed loop.

So the AI beats manual processing on two fronts: it removes the lookup-and-calculate work entirely (pricing, fee schedules, contract reads, code checks are done before the processor looks), and it keeps the decision to a yes/approve on the normal case — while still holding the full reasoning, source evidence, and correction tools behind the recommendation for the cases that need them.

---

## 1. Getting around

**Landing page** — two tiles:
- **DLP Catalyst (Stage 1):** upload, parse, and validate the desk-level procedures the Claims Agent will follow.
- **Claims Processing (Stage 2):** walk pended claims through a validated DLP, reviewing each step before release.

**Side rail** (always available): **DLP Inventory** · **Document Queue** · **Notifications** · **Knowledge Base** · **Playground** (the claims queue).

| Rail item | Audience | Expected use |
|---|---|---|
| **DLP Inventory** | DLP authors, governance leads | The catalog of all DLPs and their status (New / In Progress / Pending Approval / Active / Superseded). Entry point into a Catalyst workspace. |
| **Document Queue** | DLP intake / ops | Incoming DLP documents waiting to be parsed into flows. |
| **Notifications** | Authors & reviewers | Work assigned to you — parses finished, approvals pending, changes to review. Shows an unread badge. |
| **Knowledge Base** | Everyone | The library of **Active** (promoted) DLPs the Claims Agent actually runs against. |
| **Playground** | Claims processors, demo | The list of pended claims awaiting review — the door into the Claims Processing workspace. |

---

# PART A — DLP Catalyst (Stage 1)

**What it is:** the authoring and governance workspace where a source desk-level procedure (DLP) is turned into the validated flow the Claims Agent executes. This is a **one-time-per-DLP cost that makes the processor fast** — the effort spent validating rules here is what lets Stage 2 auto-process a claim in one glance. It is not itself production-speed-sensitive.

**Who works here:** DLP authors / SMEs, clinical or pricing subject-matter reviewers, and governance (promotion approvers). *Not* production claims processors.

The workspace is a two-pane split. Each pane has its own tabs.

## Left pane

### DLP Document
- **Audience:** DLP author, SME reviewer.
- **Expected use:** Read the actual source procedure text side-by-side with the parsed flow. The **"Trace to source"** toggle switches this to a PDF region viewer that highlights where each flow node came from in the original PDF — so a reviewer can confirm a rule traces to real source language, not an AI invention.

### Procedure Flow
- **Audience:** Author, SME reviewer.
- **Expected use:** The visual graph of the parsed procedure — the structure the agent will execute. Click any node to select it (opens its rule in **Rule Validation**). The **"Wiring labels"** toggle (top bar) surfaces "needs wiring" markers so a reviewer can spot unconnected or incomplete nodes before promotion.

## Right pane

### Version Details
- **Audience:** Author, governance.
- **Expected use:** Version identity for this DLP — version number, effective date, status, source reference. The starting tab; confirms you are validating the right version.

### Rule Validation *(the core SME step)*
- **Audience:** Subject-matter reviewer (e.g., a senior examiner or clinical reviewer).
- **Expected use:** Go node-by-node through the extracted rules and **Accept / Edit / Reject** each one, with the reviewer's name recorded. This is the human sign-off that turns an AI-parsed draft into a trustworthy flow. Selecting a node here highlights it on the Procedure Flow, and rule "target node" links jump you to that node.

### Summary
- **Audience:** Author, governance approver.
- **Expected use:** Roll-up of the DLP (total rules, accepted/edited/rejected, action vs decision nodes, status). Contains **Save to Knowledge Base** — promoting the current version to **Active** (older versions become Superseded). This is the governance gate before a DLP can be used in production.

### Audit Trail *(count shown on the tab)*
- **Audience:** Governance, compliance, audit.
- **Expected use:** Who changed what, when, and why — every edit/accept/reject with user, timestamp, field, before/after, and comment. The record that makes a promoted DLP defensible.

### Agentic Log
- **Audience:** Build/engineering team, technical reviewer.
- **Expected use:** Transparency into *how the extraction agent parsed the document* — the AI's own reasoning trace for building the flow. Used to diagnose extraction quality, not by SMEs day-to-day.

### 🧪 Token & Fallback
- **Audience:** Build/engineering team.
- **Expected use:** Model token usage and fallback-path testing — a cost/performance/reliability harness. An engineering tab, not a business-user tab.

### Data Model
- **Audience:** DLP author + integration / data team.
- **Expected use:** The claim, member, provider, and other data elements this flow depends on — effectively the **data contract**. This is the tab that answers "what fields does this DLP need to run?", which directly informs which steps the runtime AI can execute automatically versus which need a system integration.

### Catalyst top-bar actions
- **Wiring labels (On/Off)** — show/hide "needs wiring" markers across flow + rules.
- **JSON** — export the assembled flow (the artifact the flow reviews are run against).
- **Test with Claim** — run a real claim against *this* DLP without leaving Catalyst (a quick sanity check for authors).
- **AI Insights** — chat assistant scoped to this DLP: "why was this node edited?", "show source rule", "recent edits", "save & promote".

---

# PART B — Claims Processing / Claims Processor (Stage 2)

**What it is:** the production screen — "the claims AI." A pended claim opens, the agent has already walked it through the validated DLP, and the processor reviews and releases it. This is the screen the manager's speed question is about.

**Layout:** a resizable two-pane split.
- **Left pane** (collapsible): **Procedure Flow** and **Claims Data** — context and evidence.
- **Right pane** (the "right-hand screen"): **Recommendation** · **Detailed Walkthrough** · **Execution Path** · **Run Summary** — the AI's output and the tools to trust, correct, or audit it.
- Plus a slide-over **AI Insights** chat and, when needed, a **human-in-the-loop** question dialog.

---

## RIGHT-HAND SCREEN — the four tabs the review asked about

### 1. Recommendation  *(the default tab — the fast path)*
- **Intended audience:** **Claims processor** (production).
- **Expected use:** The single tab a processor needs on a clean claim. Shows the AI's **final disposition**, the **pricing breakdown** (allowed / coinsurance / primary paid / KP paid / denied), the key facts each with a **"verify in source system"** link, and the **Approve & Process** action. Read it, and if it looks right, approve.
- **On the speed path?** **Yes — this *is* the speed path.** A routine claim is: open → glance here → approve. Nothing else needs to be opened.

### 2. Detailed Walkthrough
- **Intended audience:** Processor on a claim they need to *understand*, and the **reviewer/lead** making a correction.
- **Expected use:** A plain-English narration of **every decision and action** the agent took, in order. This is also where the **reviewer functions** live: **edit an input value**, **toggle a decision path**, attach a **mandatory reason** to each change, then **Recompute** to re-walk the claim (or **Revert to AI** to discard edits). Includes **verify in source** and routing to **Secondary Review**.
- **On the speed path?** **No — exception path.** Opened when the recommendation needs to be understood, questioned, or corrected — not on a clean claim. This is the human-in-the-loop / correction surface, and every correction is captured with a reason for audit.

### 3. Execution Path
- **Intended audience:** Processor or reviewer who wants to see *which route* the claim took; trainers and QA.
- **Expected use:** Shows the actual path taken through the DLP flow — which nodes fired and which branches were chosen — so "why did it land here?" is answerable at a glance without reading the full narration.
- **On the speed path?** **No — verification/training.** A quick "show me the branch it took" view for unusual claims or for teaching a new processor how a DLP behaves.

### 4. Run Summary
- **Intended audience:** **Reviewer / team lead / QA / audit.**
- **Expected use:** The metrics-and-evidence snapshot of the run: KPIs (nodes visited & coverage, decisions taken, actions applied, final result), the **pricing** breakdown, the **path taken** as node chips, and a **decision log** (each check with its Yes/No/verified outcome and each action). The compact record for QA sampling and audit.
- **On the speed path?** **No — QA/audit.** Not part of per-claim processing; used to sample, measure, and defend the AI's work in aggregate.

---

## LEFT-HAND PANE — context & evidence

### Procedure Flow (left)
- **Intended audience:** Processor, reviewer, trainer.
- **Expected use:** The DLP graph with the **taken path highlighted**. Click a node to select it (and ask AI Insights about it), or maximize it. Orientation and context — "where in the procedure are we?"
- **On the speed path?** **No — optional context.** Collapsible precisely so it stays out of the way on the fast path.

### Claims Data (left) — 5 sub-tabs
- **Intended audience:** Processor verifying a specific fact; reviewer.
- **Expected use:** The raw claim record behind the recommendation. When you click **"verify in source system"** on the Recommendation or Walkthrough, it jumps here and **highlights the exact row** the value came from. Sub-tabs:
  - **Claim Information** — header, dates, financials.
  - **Member Information** — eligibility/member demographics.
  - **Provider / Vendor** — billing/rendering provider, TIN.
  - **Hold Codes** — the pend/hold codes on the claim (e.g., PRP10).
  - **Service Lines** — per-line detail (codes, units, charges).
- **On the speed path?** **No — evidence lookup.** Opened only when a value is questioned or must be confirmed against the record.

---

## Cross-cutting features on the claims screen

### "Verify in source system" (source modals)
- **Audience:** Processor/reviewer who needs proof of a priced value.
- **Expected use:** Opens the **actual source workbook** a value was read from — the provider **CDID** contract, or the CMS fee-schedule files (Physician Fee Schedule / DMEPOS / rural-ZIP). For the live pipeline claim (MAS7012 / 208977012) these open the real files; other demo claims use mock values and say so. This is what lets a reviewer trust a number without re-doing the lookup.

### AI Insights (slide-over chat)
- **Audience:** Processor, reviewer.
- **Expected use:** Ask-anything about the run — "why this decision?", "show full trace summary", "show source rule for this node", or draft a CAT/UM request. On-demand explanation; never required to process a claim.
- **On the speed path?** **No — on demand.**

### Human-in-the-loop question dialog
- **Audience:** Reviewer (the person with authority to decide).
- **Expected use:** When the agent hits a decision it genuinely cannot resolve from the data, it **pauses and asks** rather than guessing; the reviewer answers and the walk resumes. Keeps a human on the genuinely ambiguous calls without slowing the clean ones.

### Reviewer functions (edit → reason → recompute → approve)
- **Audience:** Reviewer / team lead.
- **Expected use:** Correct an input value or flip a decision path, record **why** (a reason is required on every change), **Recompute** to re-run with the correction, and **Approve & Process**. Once processed, the claim **locks** with its corrections and reasons preserved — the governance/audit trail on the processing side.

---

## Appendix — audience-to-tab quick map

| If you are… | You mostly live in… |
|---|---|
| **DLP author / SME** | Catalyst → DLP Document, Procedure Flow, Rule Validation, Summary |
| **Governance / approver** | Catalyst → Version Details, Summary (promote), Audit Trail |
| **Build / engineering** | Catalyst → Agentic Log, Token & Fallback, Data Model; flow JSON export |
| **Claims processor (production)** | Claims → **Recommendation** (and Approve). That's it on a clean claim. |
| **Reviewer / lead (exceptions)** | Claims → Detailed Walkthrough (edit + reason + recompute), Claims Data, source verify |
| **QA / audit** | Claims → Run Summary, Execution Path; Catalyst → Audit Trail |

**The one-line answer for the manager:** on the Claims AI screen, the processor's production loop is **Recommendation → Approve**; the other right-hand tabs (Detailed Walkthrough, Execution Path, Run Summary) and the left pane (Procedure Flow, Claims Data) are the verify/correct/audit layer for exceptions and QA — deliberately off the fast path so the AI stays faster than manual processing on the routine claim while keeping full reasoning and evidence one click away.
