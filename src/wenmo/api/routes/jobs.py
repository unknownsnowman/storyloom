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
from wenmo.jobs.views import job_out
from wenmo.storage.models.jobs import JobKind
from wenmo.writing.analysis_service import analysis_service_for

router = APIRouter(prefix="/jobs", tags=["jobs"])


def _uuid(raw: str, *, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ApiError(422, "INVALID_ID", f"{kind} id 不是合法 UUID", context={"id": raw}) from exc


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
    parsed = _uuid(job_id, kind="任务")
    job = scheduler.get_job(session, parsed)
    if job is None:
        raise not_found("任务", parsed)
    if job.kind == JobKind.analyze_book and job.project_id is not None:
        return analysis_service_for(session).retry(job.project_id, parsed)
    return job_out(scheduler.retry(session, parsed))


__all__ = ["job_out", "router"]
