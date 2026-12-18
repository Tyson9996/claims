"""
Playground result cache.

Scenario runs go through the full orchestrated pipeline (and, with an LLM key
set, make a model call), so re-running every scenario on each page load is slow
and wasteful. We cache each scenario's last run result in memory so the
Playground can render instantly on open/refresh and only re-run on demand.

Cache is cleared when a DLP flow changes (node edit / promote) so stale results
are not served after the underlying rules are edited. In-memory only — a backend
restart drops the cache and the next load repopulates it.
"""
from __future__ import annotations

from typing import Dict, Optional

# scenario_id → run result dict
_CACHE: Dict[str, dict] = {}


def get_all() -> Dict[str, dict]:
    return dict(_CACHE)


def get(scenario_id: str) -> Optional[dict]:
    return _CACHE.get(scenario_id)


def put(scenario_id: str, result: dict) -> None:
    _CACHE[scenario_id] = result


def invalidate(scenario_id: Optional[str] = None) -> None:
    """Drop one scenario's cached result, or the whole cache when no id given."""
    if scenario_id:
        _CACHE.pop(scenario_id, None)
    else:
        _CACHE.clear()
