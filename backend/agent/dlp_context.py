"""
Generic, manifest-driven MOCK context loader for uploaded DLPs.

Why this exists
---------------
The hand-built PRP10 flow has a bespoke `prp10_tools.load_prp10_context` that pre-fetches
real-ish mock data (CDID, fee schedule, member eligibility, …).  An *uploaded* DLP that
references external systems (a duplicate-claims system, member coverage, member claim
history, CMS-1500/NPI, ClaimsXten, crossover) has no such bespoke loader.

Per the agreed policy, instead of silently dropping those external values (which left the
extractor inventing nested `claim.x.y.z` fields that never resolve), we **mock the
functionality so the flow can proceed**, but label every value clearly as mock so it is
obvious a real system/file must be wired in later.  Branches that genuinely need human
intervention, or that depend on another DLP/hold code resolving first, are modeled as END
nodes by the extractor — so this loader never has to fabricate a continuation past them.

`load_dlp_context(dlp_id, claim, flow)` returns a FLAT dict of `var -> mock value` plus a
`_mock_context` map describing each mock (system + replace-when note).  The flow engine
merges this into `state` before the walk, so decision validation expressions resolve
(exactly like PRP10) instead of raising NameError and falling through to the lossy matcher.
"""
from __future__ import annotations

from typing import Any, Dict, List

try:
    from agents import extraction_rubric as rubric
except Exception:  # pragma: no cover - rubric is always importable in the backend
    rubric = None  # type: ignore


# Conservative mock default: an external "signal" is treated as NOT present, so most
# `'Yes' if <signal> else 'No'` decisions take the "continue normal processing" branch.
# This lets the flow PROCEED while being an obvious placeholder to replace with real data.
_MOCK_DEFAULT = False

# NPI-like string fields get a labeled mock identifier (still obviously a placeholder).
_NPI_HINTS = ("npi", "national_provider")


def _mock_value(field: str) -> Any:
    low = (field or "").lower()
    if any(h in low for h in _NPI_HINTS) and "missing" not in low and "present" not in low:
        return "MOCK-NPI-0000000000"
    return _MOCK_DEFAULT


def _is_external(src: str) -> bool:
    if not src:
        return False
    s = src.strip()
    if s.startswith("dlp_context") or s.startswith("NEEDS_WIRING:"):
        return True
    if rubric is not None:
        return rubric.looks_like_external_field(s)
    return s.lower().startswith("claim.") and s.count(".") >= 2


def _system_for(src: str) -> str:
    if rubric is not None:
        return rubric.system_for_source(src)
    return "external_system"


def load_dlp_context(dlp_id: str, claim: Dict, flow: Dict) -> Dict[str, Any]:
    """Build a flat context of labeled MOCK values for every external value an uploaded
    DLP's flow references.  Never raises — returns {} on any problem.

    Sources, in order:
      1. node inputs whose data_model_source is external/un-backed,
      2. any extra fields listed on the flow's wiring_manifest.
    """
    ctx: Dict[str, Any] = {}
    mock_meta: Dict[str, Dict] = {}

    # field -> system from the wiring manifest (authoritative attribution for labels).
    field_to_system: Dict[str, str] = {}
    for entry in (flow.get("wiring_manifest") or []):
        for f in (entry.get("fields") or []):
            field_to_system[str(f).split(".")[-1].strip()] = entry.get("system") or "external_system"

    try:
        nodes: List[Dict] = flow.get("nodes") or []
        for node in nodes:
            for inp in (node.get("inputs") or []):
                src = str(inp.get("data_model_source") or "")
                if not _is_external(src):
                    continue
                var = str(inp.get("data_model_variable") or inp.get("variable") or "").strip()
                if not var:
                    continue
                field = var.split(".")[-1]
                system = field_to_system.get(field) or _system_for(src)
                val = _mock_value(field)
                ctx[field] = val
                ctx[var] = val
                mock_meta[field] = {
                    "system": system,
                    "source": src,
                    "value": val,
                    "_mock": True,
                    "_replace_when_real_system_available": system,
                }

        # Manifest-declared fields the node scan may have missed.
        for entry in (flow.get("wiring_manifest") or []):
            system = entry.get("system") or "external_system"
            for f in (entry.get("fields") or []):
                field = str(f).split(".")[-1].strip()
                if not field or field in ctx:
                    continue
                val = _mock_value(field)
                ctx[field] = val
                mock_meta[field] = {
                    "system": system,
                    "value": val,
                    "_mock": True,
                    "_replace_when_real_system_available": system,
                }
    except Exception:
        return {}

    if mock_meta:
        ctx["_mock_context"] = mock_meta
    return ctx
