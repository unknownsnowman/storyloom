"""Database-backed implementation shared by the analysis page and Agent tools."""

from __future__ import annotations

import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from wenmo.core.config import settings
from wenmo.core.errors import ApiError, not_found
from wenmo.jobs import scheduler
from wenmo.jobs.views import JobOut, job_out
from wenmo.storage.models.jobs import Job, JobKind, JobStatus
from wenmo.writing import book_analysis, structure
from wenmo.writing.analysis_contract import (
    AnalysisBackend,
    AnalysisRequest,
    AnalysisTask,
    BookAnalysisOut,
    Finding,
    PublishedAnalysis,
)
from wenmo.writing.analysis_remote import RemoteAnalysisService


class AnalysisService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def submit(self, project_id: uuid.UUID, options: AnalysisRequest, *, request_id: uuid.UUID | None = None) -> JobOut:
        return job_out(
            book_analysis.queue_analysis(
                self.session,
                project_id,
                mode=options.mode,
                angles=set(options.angles) if options.angles is not None else None,
                character_arcs=options.character_arcs,
                start_chapter=options.start_chapter,
                end_chapter=options.end_chapter,
                request_id=request_id,
            )
        )

    def overview(self, project_id: uuid.UUID) -> BookAnalysisOut:
        structure.get_project(self.session, project_id)
        job = self._current_job(project_id)
        return BookAnalysisOut(
            job=job_out(job) if job else None,
            can_resume=bool(job and book_analysis.is_interrupted(job)),
            items=[Finding.model_validate(row) for row in book_analysis.list_findings(self.session, project_id)],
        )

    def _current_job(self, project_id: uuid.UUID) -> Job | None:
        return book_analysis.latest_job(
            self.session,
            project_id,
            active_only=True,
        ) or book_analysis.latest_job(self.session, project_id)

    def _job(self, project_id: uuid.UUID, job_id: uuid.UUID | None) -> Job:
        job = self._current_job(project_id) if job_id is None else scheduler.get_job(self.session, job_id)
        if job is None or job.project_id != project_id or job.kind != JobKind.analyze_book:
            raise not_found("作品分析任务", job_id or project_id)
        return job

    def _task(self, job: Job) -> AnalysisTask:
        result = job.result or {}
        scope = result.get("scope") or book_analysis.analysis_scope(job.payload)
        return AnalysisTask(
            job_id=job.id,
            mode=result.get("mode", job.payload.get("mode", "detailed")),
            scope=(scope[0], scope[1]),
            status=job.status,
            stage=job.stage,
            done=result.get("done", 0),
            total=result.get("total", len(job.payload.get("chapters", []))),
            last_error=job.last_error,
            retryable=job_out(job).retryable,
            main_storyline_id=result.get("main_storyline_id"),
        )

    def status(self, project_id: uuid.UUID, job_id: uuid.UUID | None = None) -> AnalysisTask:
        return self._task(self._job(project_id, job_id))

    def retry(self, project_id: uuid.UUID, job_id: uuid.UUID) -> JobOut:
        self._job(project_id, job_id)
        return job_out(scheduler.retry(self.session, job_id))

    def results(
        self, project_id: uuid.UUID, job_id: uuid.UUID, *, offset: int = 0, limit: int = 5
    ) -> PublishedAnalysis:
        job = self._job(project_id, job_id)
        task = self._task(job)
        if task.status != JobStatus.ok:
            raise ApiError(409, "BOOK_ANALYSIS_NOT_READY", "作品分析任务尚未完成", context={"status": task.status})
        rows = book_analysis.list_findings(
            self.session,
            project_id,
            scope=task.scope,
            visible_only=True,
            offset=offset,
            limit=limit + 1,
        )
        # Findings are mutable at the chapter-range level. Check after reading so
        # a concurrent publication cannot be reported under an older task ID.
        newer = self.session.scalar(
            select(Job.id)
            .where(
                Job.project_id == project_id,
                Job.kind == JobKind.analyze_book,
                Job.id != job_id,
                Job.result["scope"] == list(task.scope),
                or_(Job.status == JobStatus.ok, Job.payload["published"].as_boolean().is_(True)),
                Job.updated_at > (job.ended_at or job.updated_at),
            )
            .order_by(Job.updated_at.desc(), Job.id.desc())
            .limit(1)
        )
        if newer is not None:
            raise ApiError(
                409,
                "BOOK_ANALYSIS_SUPERSEDED",
                "同一章节范围已有更新的分析结果",
                context={"job_id": str(newer)},
            )
        return PublishedAnalysis(
            task=task,
            items=[Finding.model_validate(row) for row in rows[:limit]],
            next_offset=offset + limit if len(rows) > limit else None,
        )


def analysis_service_for(session: Session) -> AnalysisBackend:
    endpoint = settings.analysis_service_url.strip()
    if endpoint:
        return RemoteAnalysisService(session, endpoint, settings.analysis_service_token.get_secret_value())
    return AnalysisService(session)
