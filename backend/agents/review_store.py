"""
Reviewer approval store (REVIEWER FUNCTIONS).

Persists a reviewer's "Approve & Process Claim" commit: the corrected final state
(disposition, pricing, executed path) plus the reviewer's edits (value_overrides) and
decision toggles (provided_inputs). In-memory dict backed by a JSON file so a re-opened
claim shows its Processed state across requests and survives a backend restart.

Mirrors the lightweight store pattern used elsewhere in the backend (dlp_store audit,
escalation queue) — no database, just a JSON sidecar.
"""
from __future__ import annotations

import json
import pathlib
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional

_STORE_FILE = pathlib.Path(__file__).resolve().parent.parent / "agent" / "claim_reviews.json"
_LOCK = threading.Lock()
_REVIEWS: Dict[str, Dict[str, Any]] = {}


def _load() -> None:
    global _REVIEWS
    if _STORE_FILE.exists():
        try:
            _REVIEWS = json.loads(_STORE_FILE.read_text(encoding="utf-8")) or {}
        except Exception:
            _REVIEWS = {}
    else:
        _REVIEWS = {}


def _persist() -> None:
    try:
        _STORE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _STORE_FILE.write_text(json.dumps(_REVIEWS, indent=2, default=str), encoding="utf-8")
    except Exception:
        pass  # persistence is best-effort; in-memory copy is authoritative for the session


_load()


def record_approval(claim_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Record (or overwrite) the approval for a claim. Returns the stored record."""
    record = {
        "claim_id":        claim_id,
        "status":          "processed",
        "reviewer":        payload.get("reviewer") or "Reviewer",
        "processed_at":    datetime.now(timezone.utc).isoformat(),
        "disposition":     payload.get("disposition"),
        "final_summary":   payload.get("final_summary"),
        "pricing":         payload.get("pricing"),
        "executed_path":   payload.get("executed_path") or [],
        "provided_inputs": payload.get("provided_inputs") or {},
        "value_overrides": payload.get("value_overrides") or {},
        "changes":         payload.get("changes") or [],
        "note":            payload.get("note") or "",
    }
    with _LOCK:
        _REVIEWS[claim_id] = record
        _persist()
    return record


def get_approval(claim_id: str) -> Optional[Dict[str, Any]]:
    return _REVIEWS.get(claim_id)


def clear_approval(claim_id: str) -> None:
    with _LOCK:
        if claim_id in _REVIEWS:
            del _REVIEWS[claim_id]
            _persist()
