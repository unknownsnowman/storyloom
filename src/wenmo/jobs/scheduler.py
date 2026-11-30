"""后台任务调度（W0 骨架，W3/W4 复用）。

职责边界：

- `enqueue` 只登记（幂等），**不执行**——登记与执行分开，
  这样"章节定稿"这种业务动作不会因为抽取失败而回滚
- `run_pending` 把 `pending` 的任务逐个交给注册的 handler；
  失败按 `max_attempts` 保留可重试性
- handler 注册在 `wenmo/jobs/handlers.py`；W0 只带一个 `echo` 测试 handler，
  真正的抽取（W3）与文档入库（W4）在后面注册

首版是"同进程 + 后台线程"，换外部队列时只替换本模块的 worker 循环，
表结构与调用方都不变。
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import ApiError
from wenmo.models.usage import usage_scope
from wenmo.storage.models.jobs import Job, JobKind, JobStatus
from wenmo.storage.session import SessionLocal

logger = logging.getLogger(__name__)

JobHandler = Callable[[Session, Job], Mapping[str, Any]]


class JobNotImplemented(RuntimeError):
    """这个 kind 还没有 handler：任务保持 pending，等实现补齐（不设成 failed）。"""


@dataclass(frozen=True)
class EnqueueResult:
    job: Job
    created: bool


def enqueue(
    session: Session,
    *,
    kind: str,
    idempotency_key: str,
    project_id: uuid.UUID | None = None,
    target_type: str = "",
    target_id: str = "",
    payload: Mapping[str, Any] | None = None,
    max_attempts: int = 3,
) -> EnqueueResult:
    """登记一个后台任务。同 `(kind, idempotency_key)` 重复登记返回原任务。"""
    existing = session.scalars(select(Job).where(Job.kind == kind, Job.idempotency_key == idempotency_key)).first()
    if existing is not None:
        return EnqueueResult(job=existing, created=False)

    job = Job(
        kind=kind,
        idempotency_key=idempotency_key,
        project_id=project_id,
        target_type=target_type,
        target_id=target_id,
        status=JobStatus.pending,
        max_attempts=max_attempts,
        payload=dict(payload or {}),
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return EnqueueResult(job=job, created=True)


def get_job(session: Session, job_id: uuid.UUID) -> Job | None:
    return session.scalars(select(Job).where(Job.id == job_id)).first()


def list_jobs(session: Session, *, project_id: uuid.UUID | None = None, limit: int = 50) -> list[Job]:
    query = select(Job).order_by(Job.created_at.desc()).limit(limit)
    if project_id is not None:
        query = query.where(Job.project_id == project_id)
    return list(session.scalars(query).all())


def claim_next(session: Session, *, kinds: Collection[str] | None = None) -> Job | None:
    """取一个待跑任务并标 `running`（`FOR UPDATE SKIP LOCKED` 已足够单机使用）。"""
    query = select(Job).where(Job.status.in_([JobStatus.pending, JobStatus.needs_review]))
    if kinds is not None:
        query = query.where(Job.kind.in_(kinds))
    job = session.execute(query.order_by(Job.created_at).limit(1).with_for_update(skip_locked=True)).scalars().first()
    if job is None:
        return None
    job.status = JobStatus.running
    job.attempts += 1
    job.started_at = datetime.now(UTC)
    session.commit()
    session.refresh(job)
    return job


def run_one(session: Session, job: Job, handler: JobHandler) -> Job:
    """跑一个任务并把结果写回（成功 ok / 失败 failed 或 needs_review）。"""
    try:
        with usage_scope(job.project_id, job.kind, job.id):
            result = handler(session, job)
    except JobNotImplemented as exc:
        job.status = JobStatus.pending
        job.last_error = str(exc) or "not implemented yet"
        session.commit()
        session.refresh(job)
        return job
    except Exception as exc:  # handler 自己的异常都算"这次失败"
        book_api_error = job.kind == JobKind.analyze_book and isinstance(exc, ApiError)
        code = exc.context.get("error_code") if book_api_error else None
        request_rejected = code in (
            "content_filtered", "context_length_exceeded", "model_unavailable", "request_rejected",
        )
        logger.warning("任务 %s 在 %s 失败：%s", job.id, job.stage or "start", code or type(exc).__name__)
        job.last_error = str(exc) if book_api_error else f"{type(exc).__name__}: {exc}"
        job.status = JobStatus.failed if request_rejected or job.attempts >= job.max_attempts else JobStatus.pending
        job.ended_at = datetime.now(UTC)
        session.commit()
        session.refresh(job)
        return job

    job.result = dict(result)
    job.last_error = ""
    job.status = JobStatus.ok
    job.stage = str(result.get("stage", "done"))
    job.ended_at = datetime.now(UTC)
    session.commit()
    session.refresh(job)
    return job


def retry(session: Session, job_id: uuid.UUID) -> Job:
    """作者点"重试"：把失败任务放回队列（已经到上限也允许人工重来）。"""
    job = get_job(session, job_id)
    if job is None:
        from wenmo.core.errors import not_found

        raise not_found("任务", job_id)
    if job.status in {JobStatus.running, JobStatus.ok}:
        return job
    job.status = JobStatus.pending
    job.attempts = 0
    job.last_error = ""
    job.ended_at = None
    session.commit()
    session.refresh(job)
    return job


class JobWorker:
    """同进程后台 worker：单线程循环，处理 pending 任务。"""

    def __init__(self, handlers: Mapping[str, JobHandler], *, poll: float = 0.5) -> None:
        self._handlers = dict(handlers)
        self._poll = poll
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def register(self, kind: str, handler: JobHandler) -> None:
        self._handlers[kind] = handler

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="wenmo-jobs", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:  # pragma: no cover - 线程循环
        while not self._stop.is_set():
            try:
                ran = self.run_once()
            except Exception:
                logger.exception("任务循环异常")
                ran = False
            if not ran:
                time.sleep(self._poll)

    def run_once(self) -> bool:
        with SessionLocal() as session:
            job = claim_next(session, kinds=self._handlers.keys())
            if job is None:
                return False
            handler = self._handlers.get(job.kind)
            if handler is None:
                run_one(session, job, _missing_handler)
                return True
            run_one(session, job, handler)
            return True


def _missing_handler(session: Session, job: Job) -> Mapping[str, Any]:
    raise JobNotImplemented(f"这个任务类型还没有实现：{job.kind}")


__all__ = [
    "EnqueueResult",
    "JobHandler",
    "JobNotImplemented",
    "JobWorker",
    "claim_next",
    "enqueue",
    "get_job",
    "list_jobs",
    "retry",
    "run_one",
]
