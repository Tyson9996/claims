"""
Batch Scoring Agent
Pre-scores all claims through their DLP flows and caches results.
In production this would run nightly via a scheduler. Here it runs on-demand
and caches results in memory so the examiner queue loads instantly.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional

from agent import mock_systems as mocks
from agent.flow_engine import run_claim_through_flow

_HOLD_TO_DLP: Dict[str, str] = {
    "AUH12":  "DIN-01-200-115",
    "PRP10":  "DIN-01-400-109",
    "DUP01":  "DIN-01-300-201",
    "CLH130": "DIN-01-100-130",
}

_LABEL: Dict[str, str] = {
    "linked":     "Recommend: Link",
    "overridden": "Recommend: Override",
    "denied":     "Recommend: Deny",
    "routed":     "Recommend: Route",
    "unknown":    "Review Required",
}

_COLOR: Dict[str, str] = {
    "linked":     "#0f7b3a",
    "overridden": "#b85c00",
    "denied":     "#b00020",
    "routed":     "#460073",
    "unknown":    "#5b6470",
}

_BG: Dict[str, str] = {
    "linked":     "#e6f4ec",
    "overridden": "#fff3e0",
    "denied":     "#fdecea",
    "routed":     "#f4e4ff",
    "unknown":    "#eef0f3",
}

# Cache: claim_id → score record
_CACHE: Dict[str, Dict] = {}
_LAST_RUN: Optional[str] = None


def _infer_dlp(claim: Dict) -> str:
    if claim.get("scenario"):
        return claim["scenario"]
    holds = claim.get("hold_codes") or []
    if isinstance(holds, str):
        holds = [h.strip() for h in holds.split(";") if h.strip()]
    for h in holds:
        if h in _HOLD_TO_DLP:
            return _HOLD_TO_DLP[h]
    return "DIN-01-200-115"


def _score_one(claim: Dict) -> Dict:
    claim_id = claim.get("claim_id", "")
    dlp_id   = _infer_dlp(claim)
    try:
        state, _ = run_claim_through_flow(claim_id, dlp_id)
        disp = state.get("final_disposition", "unknown")
    except Exception as e:
        logging.warning("[BatchScoring] %s failed: %s", claim_id, e)
        disp = "unknown"

    return {
        "claim_id":    claim_id,
        "disposition": disp,
        "label":       _LABEL.get(disp, "Review Required"),
        "color":       _COLOR.get(disp, "#5b6470"),
        "bg":          _BG.get(disp, "#eef0f3"),
        "dlp_id":      dlp_id,
        "scored_at":   datetime.now(timezone.utc).isoformat(),
    }


def run_batch_sync() -> Dict[str, Dict]:
    """Score all claims synchronously. Updates the in-memory cache."""
    global _LAST_RUN
    claims = mocks.list_claims()
    results: Dict[str, Dict] = {}
    for claim in claims:
        rec = _score_one(claim)
        results[rec["claim_id"]] = rec
    _CACHE.update(results)
    _LAST_RUN = datetime.now(timezone.utc).isoformat()
    logging.info("[BatchScoring] Scored %d claims at %s", len(results), _LAST_RUN)
    return results


def get_cached_scores() -> Dict[str, Dict]:
    """Return the cached scores, running synchronously if cache is empty."""
    if not _CACHE:
        run_batch_sync()
    return dict(_CACHE)


def get_cache_meta() -> Dict:
    return {
        "cached_count": len(_CACHE),
        "last_run":     _LAST_RUN,
        "stale":        _LAST_RUN is None,
    }


def invalidate(claim_id: Optional[str] = None) -> None:
    """Invalidate one claim or the entire cache."""
    if claim_id:
        _CACHE.pop(claim_id, None)
    else:
        _CACHE.clear()
