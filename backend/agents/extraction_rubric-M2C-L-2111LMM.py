"""
Extraction rubric helpers used by ValidationAgent.validate_flow_against_rubric.

Provides two deterministic checks:
  looks_like_external_field(src) — detects fabricated nested claim paths
  expected_systems_for_text(text) — returns systems mentioned in source text
"""
from __future__ import annotations

import re
from typing import Set

# ── Prefixes that are valid (not fabricated external paths) ───────────────────

_VALID_PREFIXES = (
    "dlp_context.",
    "NEEDS_WIRING:",
    "claim.claim_id",
    "claim.dos_",
    "claim.member_id",
    "claim.vendor_id",
    "claim.provider_id",
    "claim.region",
    "claim.lob",
    "claim.billed_amount",
    "claim.line_",
    "claim.hold_codes",
    "claim.claim_form",
    "claim.diag_",
    "claim.proc_",
    "claim.pos_",
    "claim.npi",
    "claim.tin",
    "claim.modifier",
    "claim.revenue_",
    "claim.admit_",
    "claim.discharge_",
    "claim.drg",
    "claim.cob",
    "claim.coordination",
    "context.",
    "state.",
    "flow.",
    "input.",
    "output.",
    "result.",
    "const:",
    "literal:",
    "env.",
)

# Patterns that strongly suggest an external nested path (deeper than top-level claim fields)
_EXTERNAL_PATTERNS = [
    re.compile(r"claim\.\w+\.\w+"),                     # claim.member.benefit_plan_id
    re.compile(r"\b(auth|authorization)_\w+\.\w+"),     # auth_system.auth_number
    re.compile(r"\b(provider|member|eligibility|pharmacy|facets|qnxt)\.\w+", re.I),
    re.compile(r"\b(external|remote|api|service|portal)\b", re.I),
]


def looks_like_external_field(src: str) -> bool:
    """
    Returns True if `src` (a data_model_source value) looks like a fabricated
    nested claim path that should instead come from a context loader or be
    flagged with NEEDS_WIRING.
    """
    if not src or not isinstance(src, str):
        return False
    src = src.strip()
    if not src:
        return False
    # Allow known-valid prefixes without further checks
    for prefix in _VALID_PREFIXES:
        if src.lower().startswith(prefix.lower()):
            return False
    # Suppress very short or clearly literal values
    if len(src) < 5 or "." not in src:
        return False
    for pattern in _EXTERNAL_PATTERNS:
        if pattern.search(src):
            return True
    return False


# ── System keyword detection ──────────────────────────────────────────────────

# Map of canonical system name → keywords to detect it in free text
_SYSTEM_KEYWORDS: dict[str, list[str]] = {
    "FACETS":           ["facets"],
    "QNXT":             ["qnxt"],
    "Cigna":            ["cigna"],
    "EDI":              ["edi ", " edi", "electronic data interchange"],
    "Eligibility":      ["eligibility service", "eligibility check", "270/271", "real-time elig"],
    "Authorization":    ["prior authorization", "pre-authorization", "auth lookup", "auth system", "auth service"],
    "ProviderPortal":   ["provider portal", "provider directory", "npi lookup", "npi registry"],
    "Pharmacy":         ["pharmacy", "formulary", "pbm"],
    "Clearinghouse":    ["clearinghouse", "clearing house", "claim scrubber"],
    "MemberPortal":     ["member portal", "member service", "enrollment system"],
    "ClinicalReview":   ["clinical review", "medical review", "utilization management", "um system"],
    "COB":              ["coordination of benefits", "cob system"],
    "DRG_Grouper":      ["drg grouper", "ms-drg", "apr-drg", "grouper"],
    "FeeSchedule":      ["fee schedule", "allowable amount", "allowed amount lookup"],
}


def expected_systems_for_text(text: str) -> Set[str]:
    """
    Scans `text` (PDF source or flow node blob) for known external-system
    references. Returns the set of canonical system names that appear.
    """
    if not text or not isinstance(text, str):
        return set()
    lower = text.lower()
    found: Set[str] = set()
    for system, keywords in _SYSTEM_KEYWORDS.items():
        if any(kw in lower for kw in keywords):
            found.add(system)
    return found
