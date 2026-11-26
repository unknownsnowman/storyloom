"""后台任务路由：列表 / 详情 / 重试。

界面上的"任务状态"入口读这里：阶段、失败原因、可重试性与产物 ID。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query

from wenmo.api.deps import SessionDep
from wenmo.api.schemas import JobListOut, JobOut
from wenmo.core.errors import ApiError, not_found
from wenmo.jobs import scheduler
from wenmo.storage.models.jobs import Job, JobStatus

router = APIRouter(prefix="/jobs", tags=["jobs"])


def _uuid(raw: str, *, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ApiError(422, "INVALID_ID", f"{kind} id 不是合法 UUID", context={"id": raw}) from exc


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
        retryable=job.status in {JobStatus.failed, JobStatus.needs_review, JobStatus.cancelled},
        created_at=job.created_at.isoformat(),
        started_at=job.started_at.isoformat() if job.started_at else None,
        ended_at=job.ended_at.isoformat() if job.ended_at else None,
    )


@router.get("", response_model=JobListOut)
def list_jobs(
    session: SessionDep, project_id: str | None = Query(default=None), limit: int = Query(default=50, ge=1, le=200)
) -> JobListOut:
    rows = scheduler.list_jobs(
        session,
        project_id=_uuid(project_id, kind="作品") if project_id else None,
        limit=limit,
    )
    return JobListOut(jobs=[job_out(row) for row in rows])


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: str, session: SessionDep) -> JobOut:
    job = scheduler.get_job(session, _uuid(job_id, kind="任务"))
    if job is None:
        raise not_found("任务", job_id)
    return job_out(job)


@router.post("/{job_id}/retry", response_model=JobOut)
def retry_job(job_id: str, session: SessionDep) -> JobOut:
    return job_out(scheduler.retry(session, _uuid(job_id, kind="任务")))


__all__ = ["job_out", "router"]
