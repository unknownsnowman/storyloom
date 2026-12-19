"""Public task data shared by the HTTP API and in-process callers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

if TYPE_CHECKING:
    from wenmo.storage.models.jobs import Job


class JobOut(BaseModel):
    id: str
    kind: str
    status: str
    stage: str
    attempts: int
    max_attempts: int
    project_id: str | None
    target_type: str
    target_id: str
    last_error: str
    result: dict[str, Any] | None = None
    retryable: bool
    created_at: str
    started_at: str | None = None
    ended_at: str | None = None


def job_out(job: Job) -> JobOut:
    return JobOut(
        id=str(job.id),
        kind=job.kind,
        status=job.status,
        stage=job.stage,
        attempts=job.attempts,
        max_attempts=job.max_attempts,
        project_id=str(job.project_id) if job.project_id else None,
        target_type=job.target_type,
        target_id=job.target_id,
        last_error=job.last_error,
        result=job.result,
        retryable=job.status in {"failed", "needs_review", "cancelled"},
        created_at=job.created_at.isoformat(),
        started_at=job.started_at.isoformat() if job.started_at else None,
        ended_at=job.ended_at.isoformat() if job.ended_at else None,
    )
