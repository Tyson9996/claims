"""
DLP Extraction Rubric — the GENERAL quality bar every extracted DLP flow must satisfy.

This is domain-agnostic: it applies to ANY DLP uploaded to the tool (pricing, COB, auth,
duplicate, transplant, …), not to any single procedure.  Each dimension is a general
extraction-quality requirement; the deterministic ones are enforced by the gate in
validation_agent, the semantic ones are judged by the Coverage Critic.

(The DUP01 review surfaced 16 concrete gaps — those were the *evidence* that exposed which
of these general dimensions the extractor was failing.  Each dimension lists, in
`example_gaps`, which of those DUP01 findings it would have caught, purely for traceability.
The rubric itself contains nothing DUP01-specific.)

Pure data + small pure helpers only.  Never imports the LLM layer or anything under qa/.
"""
from __future__ import annotations

import re
from typing import Dict, List, Set


# ── The general rubric ───────────────────────────────────────────────────────────
RUBRIC: List[Dict] = [
    {"id": "G1", "title": "Warnings / Notes / Tips modeled as logic", "mode": "semantic",
     "requires": "Every Warning/Note/Tip/Reminder callout's logic is modeled as nodes, not buried in prose "
                 "(including any 'cleared' / first-step warning conditions).",
     "example_gaps": [2, 3, 5]},
    {"id": "G2", "title": "Tables decomposed into branches", "mode": "semantic",
     "requires": "Every category/lookup/comparison table is expanded to one branch per row, not collapsed.",
     "example_gaps": [6]},
    {"id": "G3", "title": "External systems & data fields identified", "mode": "deterministic",
     "requires": "Every external system the source references is in the wiring manifest with the data "
                 "fields it reads/compares.",
     "example_gaps": [7, 8, 10, 11, 12, 13, 15]},
    {"id": "G4", "title": "Code dependencies resolved-first & routed", "mode": "deterministic",
     "requires": "Other hold/info codes that must be worked before this DLP are enumerated and each routes "
                 "to a real node (handoff). A dependency is a PREREQUISITE only when the code is the subject of a "
                 "'work first / must be resolved before' instruction; a DENIAL/OUTCOME code (one the procedure "
                 "applies as a result, e.g. CLD*/CED* used in 'deny ... with CODE') is never a prerequisite.",
     "example_gaps": [4]},
    {"id": "G5", "title": "Line-level vs header/claim scope", "mode": "semantic",
     "requires": "Where logic differs by scope, a decision distinguishes service-line from claim/header. Where both "
                 "apply, claim-level vs service/line-level is a REVIEW LENS (both used per item) distinct from the "
                 "final scope disposition — model lens and disposition as separate decisions.",
     "example_gaps": [1]},
    {"id": "G6", "title": "All scenarios / sub-scenarios / repeat cycles", "mode": "semantic",
     "requires": "Every distinct scenario, sub-scenario, special case, and repeat/loop is its own branch. A condition "
                 "on a compared/target item is evaluated per item inside the loop and continues to the remaining "
                 "items — never terminating the whole procedure. An in-loop check/category outcome (a deny code it "
                 "would indicate, a clear, a not-duplicate, a scope) is a RECORDED FINDING that returns to the loop "
                 "test, not a finalization that routes to the deny/clear/closing spine from inside the loop.",
     "example_gaps": [9, 14, 16]},
    {"id": "G7", "title": "Every decision fully branched", "mode": "deterministic",
     "requires": "Each decision enumerates all of its outputs (Yes/No or multi-way); no missing else path.",
     "example_gaps": []},
    {"id": "G8", "title": "Distinct outcome / denial codes modeled", "mode": "semantic",
     "requires": "Each distinct denial/info/disposition code gets its own end node, not a generic outcome.",
     "example_gaps": []},
    {"id": "G9", "title": "Handoffs & human steps end at end nodes", "mode": "semantic",
     "requires": "A handoff to another DLP/team/external system, or a branch needing human intervention, "
                 "terminates at an END node — no fabricated continuation.",
     "example_gaps": []},
    {"id": "GW", "title": "Wiring contract (no fabricated claim fields)", "mode": "deterministic",
     "requires": "No data_model_source is a fabricated nested claim.<...> path; external values come from a "
                 "context loader (mock, labeled) or are flagged NEEDS_WIRING.",
     "example_gaps": [7, 8, 10, 11, 12, 13, 15]},

    # ── Operational-fidelity dimensions (model the procedure AS IT RUNS, not as a sketch) ──
    {"id": "G10", "title": "Converge to the closing spine; only true handoffs terminate", "mode": "deterministic",
     "requires": "Intermediate outcomes (deny/adjust/clear a hold) route INTO the source's shared closing "
                 "sequence (e.g. add note -> work other codes -> resolve hold -> adjudicate -> accept); only a "
                 "handoff to another DLP/team or a hard stop is a terminal end. Only the post-aggregation final "
                 "disposition (after the review loop exhausts all items/categories, per-item findings are "
                 "consolidated, and any mandatory gates run) routes into the closing spine — an in-loop check/category "
                 "outcome must NOT reach the closing spine directly.",
     "example_gaps": []},
    {"id": "G11", "title": "Job aids are not processing steps", "mode": "deterministic",
     "requires": "A reference/helper tool (decision tree, job aid, matrix 'to help determine') is NOT modeled as "
                 "an operational node the flow opens/routes through; the real review/decision it informs is.",
     "example_gaps": []},
    {"id": "G12", "title": "Iterate over all applicable items (loops)", "mode": "semantic",
     "requires": "'Review all', 'each candidate', 'all applicable categories' is modeled as a loop/for-each, "
                 "not a single-select menu that exits after one choice. Nested iteration keeps OUTER = "
                 "items/candidates and INNER = categories/sub-checks — never flatten to one category pass plus an item list.",
     "example_gaps": []},
    {"id": "G13", "title": "Step order + prerequisite fidelity", "mode": "semantic",
     "requires": "Checks appear in the source's stated order; a check that needs earlier context (notes, history, "
                 "the item being compared) comes after that context is established.",
     "example_gaps": []},
    {"id": "G14", "title": "No over-generic decisions; decisive vs supporting", "mode": "deterministic",
     "requires": "Each decision keeps the source's specific criterion; distinct conditions are not collapsed into "
                 "one generic node; decisive triggers are distinguished from supporting/comparison factors. "
                 "Never fabricate a numeric-confidence decision (e.g. '>=98% certain?') absent a real source branch. "
                 "When a claim is compared across several review categories, tag each category decisive / "
                 "service-level / supporting-only (additive node metadata); a supporting-only comparison field "
                 "(provider, POS, diagnosis, billed charges, account number) must never be a standalone denial trigger.",
     "example_gaps": []},
    {"id": "G15", "title": "Mandatory gates before any disposition", "mode": "semantic",
     "requires": "A source-required step before an outcome (e.g. review supporting documentation, check an "
                 "exception) cannot be bypassed on any path to that outcome unless the source gives an immediate "
                 "outcome.",
     "example_gaps": []},
    {"id": "G16", "title": "Outcome/code trigger fidelity", "mode": "semantic",
     "requires": "Each outcome/denial code retains the specific source trigger that selects it; many code-rules "
                 "are not reduced to one generic dimension (a single scope split is one factor, not the whole).",
     "example_gaps": []},
    {"id": "G17", "title": "Keep separate scenarios separate", "mode": "semantic",
     "requires": "Scenarios the source treats as distinct (markets, coverage states, edit sources, region "
                 "subflows) stay as separate subflows that share only the common closing sequence. The system that "
                 "raised a hold/edit (Tapestry vs bot vs ClaimsXten) is metadata affecting scope, not a separate top-level subflow. "
                 "In-step region carve-outs ('(Hawaii) ... (Not applicable to Hawaii) ...', 'except Georgia') are their own "
                 "branch within the step, not dropped or merged into the default.",
     "example_gaps": []},
    {"id": "G18", "title": "Model exceptions / carve-outs", "mode": "semantic",
     "requires": "'Unless', 'except', 'do not apply when', 'other than' conditions get their own branch before "
                 "the default outcome. This includes carve-outs inside a SCENARIO-TABLE row (e.g. 'deny the partial "
                 "duplicate UNLESS the services were included in a case rate or DRG') — the 'unless' clause becomes a "
                 "decision ahead of that row's denial, not buried in the row text.",
     "example_gaps": []},
    {"id": "G19", "title": "Disambiguate a repeated term's roles", "mode": "semantic",
     "requires": "When the same concept appears in different roles (prerequisite vs warning vs routing scenario), "
                 "each role is modeled as its own node, not conflated.",
     "example_gaps": []},
]

# ── Operational-fidelity vocabulary (shared by the Coverage Critic + the gate) ────
SPINE_TERMS     = ["add note", "work other", "other codes", "other assigned", "resolve dup",
                   "resolve the hold", "adjudicate", "accept"]
JOB_AID_TERMS   = ["job aid", "decision tree", "helper tool", "reference tool", "matrix to help",
                   "to help determine", "decision-tree"]
LOOP_TERMS      = ["for each", "each claim", "each candidate", "all applicable", "review all",
                   "every applicable", "each listed", "each duplicate"]
EXCEPTION_TERMS = ["unless", "except", "do not apply when", "other than", "not apply if", "excluding"]
GATE_TERMS      = ["supporting documentation", "review documentation", "documentation proves",
                   "documentation shows"]
DENIAL_TERMS    = ["deny", "denied", "denial"]
# In-step state/region carve-outs that must each be their own gating branch (G17/G18). Mixes
# region names with explicit carve-out phrasing so the Coverage Critic fires when the source
# carves out a state but the flow has no region/state branch at all (the DUP01 failure mode).
REGION_TERMS    = ["hawaii", "georgia", "colorado", "northwest", "mid-atlantic",
                   "not applicable to", "except georgia", "carve-out", "carve out"]

# An input variable whose name ends with one of these is an OPAQUE comparison bundle — it hides
# the concrete fields the reviewer must see. Such a node should instead enumerate metadata.compared_fields.
OPAQUE_INPUT_SUFFIXES = ("_comparison", "_fields", "comparison")
# Action tools that are pure operator steps (navigate/note/initialize) and must carry inputs:[].
OPERATOR_TOOLS = {"note", "navigate"}


# ── External-system vocabulary (GENERAL claims-processing systems) ────────────────
# Common external/reference systems any claims DLP may read. Used to (a) hint the
# extractor which systems to expect and (b) let the gate assert the wiring manifest is
# not silently empty when the source clearly references one. Not exhaustive, and the
# looks_like_external_field() detector below does NOT depend on this list.
SYSTEM_KEYWORDS: Dict[str, List[str]] = {
    "member_eligibility":       ["member eligibility", "eligibility", "benefits", "member coverage",
                                 "other coverage", "active coverage", "member coverages"],
    "claim_history":            ["claim history", "previously paid", "prior claim", "paid history",
                                 "history of claims", "paid on a previous", "paid on previous"],
    "provider_data":            ["cms-1500", "cms 1500", "ub-04", "ub04", "box 24j", "box 24 j",
                                 "rendering npi", "rendering provider", "national provider identifier",
                                 " npi ", "taxonomy", "provider file", "provider specialty"],
    "coordination_of_benefits": ["coordination of benefits", " cob ", "crossover", "cross-over",
                                 "primary payer", "other insurance", "medicare crossover"],
    "clinical_edits":           ["claimsxten", "claims xten", "clinical edit", "knowledgepack",
                                 "code edit", "ncci"],
    "fee_schedule":             ["fee schedule", "medicare pfs", "physician fee schedule",
                                 "allowed amount", "pricing rate", "rate manager"],
    "prior_authorization":      ["prior auth", "prior authorization", "authorization on file",
                                 "referral", "auth number"],
    "contract_cdid":            ["cdid", "contract pricing", "vendor contract", "pricing method",
                                 "contracted rate"],
    "duplicate_claims":         ["duplicate claim", "possible duplicate", "side-by-side", "side by side",
                                 "compare claim", "comparison component", "previously submitted claim",
                                 "original claim", "duplicate review"],
    "supporting_documentation": ["supporting documentation", "attachment", "rfi",
                                 "request for information", "paper form"],
}

# Concept token (from _EXTERNAL_CONCEPTS) -> canonical system, so the manifest folds loose
# concept matches into one clean system row instead of many.
_CONCEPT_TO_SYSTEM: Dict[str, str] = {
    "npi": "provider_data", "rendering_provider": "provider_data", "taxonomy": "provider_data",
    "cms1500": "provider_data",
    "duplicate": "duplicate_claims", "side_by_side": "duplicate_claims", "original_claim": "duplicate_claims",
    "coverage": "member_eligibility", "member_coverage": "member_eligibility", "eligibility": "member_eligibility",
    "claim_history": "claim_history", "history": "claim_history", "paid_previous": "claim_history",
    "previously_paid": "claim_history", "prior_claim": "claim_history",
    "claimsxten": "clinical_edits", "clinical_edit": "clinical_edits", "knowledgepack": "clinical_edits",
    "crossover": "coordination_of_benefits", "cob": "coordination_of_benefits",
    "fee_schedule": "fee_schedule", "authorization": "prior_authorization", "prior_auth": "prior_authorization",
    "supporting_doc": "supporting_documentation",
}

# data_model_source patterns that are legitimately backed (NOT "external & un-wired").
_BACKED_SOURCE_RE = re.compile(r"(load_\w*context|_tools\.load_|dlp_context\.|NEEDS_WIRING:)", re.I)

# Tokens that, when present in a data_model_source, signal the value is not a plain
# claim-header field but must come from an external/reference lookup. General to claims.
_EXTERNAL_CONCEPTS = (
    "npi", "rendering_provider", "taxonomy", "cms1500",
    "duplicate", "side_by_side", "original_claim",
    "coverage", "member_coverage", "eligibility",
    "claim_history", "history", "paid_previous", "previously_paid", "prior_claim",
    "claimsxten", "clinical_edit", "knowledgepack",
    "crossover", "cob",
    "fee_schedule", "authorization", "prior_auth", "supporting_doc",
)


def looks_like_external_field(data_model_source: str) -> bool:
    """True when a node input's data_model_source is an external / un-backed value that should
    be wired to a lookup rather than read as a flat claim field.

    This is the GENERAL detector — it does not depend on any system list. It catches the
    extractor's core failure mode: inventing nested claim paths (e.g.
    `claim.duplicate_claim.rendering_provider.npi`). Returns False for legitimately backed
    sources (a *context loader, a _tools.load_ layer, or a NEEDS_WIRING flag)."""
    if not data_model_source or not isinstance(data_model_source, str):
        return False
    src = data_model_source.strip()
    if _BACKED_SOURCE_RE.search(src):
        return False
    low = src.lower()
    # A nested claim path `claim.<a>.<b>` (>=2 dots after `claim`) is a fabricated sub-object.
    if low.startswith("claim.") and low.count(".") >= 2:
        return True
    # Any external concept embedded in the source string.
    return any(c in low for c in _EXTERNAL_CONCEPTS)


def expected_systems_for_text(text: str) -> Set[str]:
    """Scan DLP text (or, when text is sparse, concatenated node labels/descriptions) for
    references to external systems that should appear in the wiring manifest."""
    if not text:
        return set()
    low = " " + text.lower() + " "
    found: Set[str] = set()
    for system, kws in SYSTEM_KEYWORDS.items():
        if any(kw in low for kw in kws):
            found.add(system)
    return found


def system_for_source(data_model_source: str) -> str:
    """Best-effort: map an external data_model_source to a canonical system name. Loose
    concept matches fold into their canonical system so the wiring manifest stays clean."""
    low = (data_model_source or "").lower()
    norm = low.replace(" ", "_")
    for system, kws in SYSTEM_KEYWORDS.items():
        if any(kw in low or kw.replace(" ", "_") in norm for kw in kws):
            return system
    for c in _EXTERNAL_CONCEPTS:
        if c in low:
            return _CONCEPT_TO_SYSTEM.get(c, "external_system")
    return "external_system"


def rubric_ids() -> List[str]:
    return [r["id"] for r in RUBRIC]


def gap_class_map() -> Dict[int, List[str]]:
    """DUP01 example-gap number (1..16) -> rubric ids that would catch it. Traceability only."""
    out: Dict[int, List[str]] = {}
    for r in RUBRIC:
        for g in r.get("example_gaps", []):
            out.setdefault(g, []).append(r["id"])
    return out
