"""In-memory store for background DLP-extraction jobs."""
from __future__ import annotations
import uuid
from datetime import datetime, timezone
from typing import Any

_jobs: dict[str, dict] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_job(dlp_name: str, dlp_id: str, reviewer: str) -> dict:
    job_id = str(uuid.uuid4())
    job = {
        "job_id":     job_id,
        "status":     "pending",
        "dlp_name":   dlp_name,
        "dlp_id":     dlp_id,
        "reviewer":   reviewer,
        "created_at": _now(),
        "updated_at": _now(),
        "steps":      [],
        "flow":       None,
        "error":      None,
    }
    _jobs[job_id] = job
    return job


def list_jobs() -> list[dict]:
    return sorted(_jobs.values(), key=lambda j: j["created_at"], reverse=True)


def get(job_id: str) -> dict | None:
    return _jobs.get(job_id)


def add_step(job_id: str, step: str, status: str, detail: str) -> None:
    job = _jobs.get(job_id)
    if not job:
        return
    job["steps"].append({"step": step, "status": status, "detail": detail, "at": _now()})
    job["status"] = "running"
    job["updated_at"] = _now()


def set_done(job_id: str, flow: Any) -> None:
    job = _jobs.get(job_id)
    if not job:
        return
    job["status"] = "done"
    job["flow"] = flow
    job["updated_at"] = _now()


def set_error(job_id: str, error: str) -> None:
    job = _jobs.get(job_id)
    if not job:
        return
    job["status"] = "error"
    job["error"] = error
    job["updated_at"] = _now()
