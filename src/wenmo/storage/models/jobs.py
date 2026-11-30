"""后台任务（W0 骨架 / W3–W4 使用）。

规则（规格 §2「任务」）：

- `idempotency_key` 由业务决定（如"章节定稿 → `extract:<chapter>:<revision>`"），
  同 kind + 同 key **只应有一个任务**：重复登记返回原任务
- 任务状态：`pending → running → ok | failed | needs_review | cancelled`
- 失败可重试：`attempts` 与 `max_attempts` 决定是否还能再跑

首版调度器是同进程的后台线程池（`wenmo/jobs/scheduler.py`）；
换成外部队列时只需要替换调度器，表结构不用动。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from wenmo.storage.base import Base


class JobStatus:
    pending = "pending"
    running = "running"
    ok = "ok"
    failed = "failed"
    needs_review = "needs_review"
    cancelled = "cancelled"


class JobKind:
    extract_assets = "extract_assets"
    ingest_document = "ingest_document"
    cleanup_documents = "cleanup_documents"
    archive_storyline = "archive_storyline"
    analyze_book = "analyze_book"


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("kind", "idempotency_key", name="uq_jobs_kind_key"),
        Index("ix_jobs_status", "status"),
        Index("ix_jobs_project_id", "project_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(120), nullable=False)
    project_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)
    target_type: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("''"))
    target_id: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("''"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'pending'"))
    stage: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("''"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


__all__ = ["Job", "JobKind", "JobStatus"]
