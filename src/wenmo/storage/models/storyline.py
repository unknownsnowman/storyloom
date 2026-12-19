"""故事线域（M1）：故事线 / 章关联 / 归档批次 / 不可变快照。

设计要点（对应方案 §2）：

1. **作品即记忆空间**：每张表都带 `project_id`，所有查询从"这个作品"开始；
   标题在**作品内**唯一，所以两部作品可以有同名故事线而互不可见
2. **章关联存稳定章 ID**：`storyline_chapters.chapter_id` 是 UUID，章重排（改
   `global_index`）不会让关联指错章；`scene_order` 只在同一章内部需要精确先后时用
3. **快照不可变**：`storyline_snapshots` 只有插入，没有更新路径。作者确认一次归档，
   就追一个 `version`；`storylines.current_snapshot_version` 只是指针（与"正文只在
   chapter_revisions，chapters.current_revision 只是指针"同一条原则）
4. **归档时间 ≠ 剧情时间**：`archive_batches.created_at` 是"何时记录"，
   快照条目里的 `plot`（章 ID + 剧情序号 + 揭晓位置）是"第几章能用"

`archive_sources.excerpt` 有意冗余存一份归档时的原文：来源消息后来被改写或删除，
归档内容也不会跟着变（M5 验收"旧会话消息未随归档改写"）。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from wenmo.storage.base import Base


class StorylineStatus:
    """故事线状态：进行中 → 已结案 →（重新开启回到进行中）。"""

    active = "active"
    closed = "closed"


STORYLINE_STATUSES = (StorylineStatus.active, StorylineStatus.closed)

STATUS_LABELS = {
    StorylineStatus.active: "进行中",
    StorylineStatus.closed: "已结案",
}


class SnapshotSection:
    """快照条目的六个分区：已发生 / 已决定待写 / 备选 / 已废弃 / 未解决 / 下一步。"""

    happened = "happened"
    decided = "decided"
    alternative = "alternative"
    discarded = "discarded"
    open = "open"
    next_step = "next_step"


SNAPSHOT_SECTIONS = (
    SnapshotSection.happened,
    SnapshotSection.decided,
    SnapshotSection.alternative,
    SnapshotSection.discarded,
    SnapshotSection.open,
    SnapshotSection.next_step,
)

SECTION_LABELS = {
    SnapshotSection.happened: "已发生",
    SnapshotSection.decided: "已决定待写",
    SnapshotSection.alternative: "备选",
    SnapshotSection.discarded: "已废弃",
    SnapshotSection.open: "未解决",
    SnapshotSection.next_step: "下一步",
}


class ArchiveStatus:
    """归档批次状态。`needs_review` = 候选已生成、等作者审核。"""

    pending = "pending"
    running = "running"
    needs_review = "needs_review"
    applied = "applied"
    stale = "stale"
    failed = "failed"


ARCHIVE_STATUSES = (
    ArchiveStatus.pending,
    ArchiveStatus.running,
    ArchiveStatus.needs_review,
    ArchiveStatus.applied,
    ArchiveStatus.stale,
    ArchiveStatus.failed,
)

ARCHIVE_STATUS_LABELS = {
    ArchiveStatus.pending: "排队中",
    ArchiveStatus.running: "生成候选",
    ArchiveStatus.needs_review: "待审核",
    ArchiveStatus.applied: "已归档",
    ArchiveStatus.stale: "基础快照已过期",
    ArchiveStatus.failed: "失败",
}


class ArchiveSourceKind:
    """归档来源：会话消息（可跨会话）或章节修订（作为证据）。"""

    message = "message"
    chapter_revision = "chapter_revision"


ARCHIVE_SOURCE_KINDS = (ArchiveSourceKind.message, ArchiveSourceKind.chapter_revision)


class Storyline(Base):
    __tablename__ = "storylines"
    __table_args__ = (
        UniqueConstraint("project_id", "title", name="uq_storylines_project_title"),
        Index("ix_storylines_project_id", "project_id"),
        Index("ix_storylines_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'active'"))
    # 当前快照版本（指针；0 = 还没有任何快照）
    current_snapshot_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # 结案时冻结的那一版；重新开启后仍然记着"上次冻结在哪儿"
    closed_snapshot_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    chapters: Mapped[list[StorylineChapter]] = relationship(back_populates="storyline", cascade="all, delete-orphan")
    snapshots: Mapped[list[StorylineSnapshot]] = relationship(
        back_populates="storyline", cascade="all, delete-orphan", order_by="StorylineSnapshot.version"
    )


class StorylineChapter(Base):
    """故事线 ↔ 章（多对多）。一章可以关联多条线，一条线可以关联多章。"""

    __tablename__ = "storyline_chapters"
    __table_args__ = (
        UniqueConstraint("storyline_id", "chapter_id", name="uq_storyline_chapters_line_chapter"),
        Index("ix_storyline_chapters_storyline_id", "storyline_id"),
        Index("ix_storyline_chapters_chapter_id", "chapter_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    storyline_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("storylines.id", ondelete="CASCADE"), nullable=False
    )
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False
    )
    # 同一章内部需要精确先后时用（场景序号）；跨章一律按 chapters.global_index
    scene_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    note: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    storyline: Mapped[Storyline] = relationship(back_populates="chapters")


class ArchiveBatch(Base):
    """归档批次：一次"把这几条消息归到这条线"的动作，以及它的候选与审核记录。"""

    __tablename__ = "archive_batches"
    __table_args__ = (
        Index("ix_archive_batches_project_id", "project_id"),
        Index("ix_archive_batches_storyline_id", "storyline_id"),
        Index("ix_archive_batches_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    storyline_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("storylines.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'pending'"))
    # 生成候选时基于哪一版快照（确认时校验它仍是最新，防并发覆盖）
    base_snapshot_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # 候选条目（与当前快照的差异）以及逐条目的来源/剧情坐标
    candidate: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # 审核记录：每条的接受/编辑/拒绝，谁在什么时候定的
    review: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("''"))
    model_name: Mapped[str] = mapped_column(String(120), nullable=False, server_default=text("''"))
    error: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    applied_snapshot_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ArchiveSource(Base):
    """归档批次的来源：选中的会话消息 ID 或章节修订（可跨会话、可跨章）。"""

    __tablename__ = "archive_sources"
    __table_args__ = (
        Index("ix_archive_sources_batch_id", "batch_id"),
        Index("ix_archive_sources_message_id", "message_id"),
        Index("ix_archive_sources_chapter_id", "chapter_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("archive_batches.id", ondelete="CASCADE"), nullable=False
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("agent_sessions.id", ondelete="SET NULL"), nullable=True
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("agent_messages.id", ondelete="SET NULL"), nullable=True
    )
    chapter_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True
    )
    revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 归档当时的原文（来源后来被改写/删除，归档内容不变）
    excerpt: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    chars: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class StorylineSnapshot(Base):
    """不可变快照。只有插入，没有更新 —— 要改就再追一版。"""

    __tablename__ = "storyline_snapshots"
    __table_args__ = (
        UniqueConstraint("storyline_id", "version", name="uq_storyline_snapshots_line_version"),
        Index("ix_storyline_snapshots_storyline_id", "storyline_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    storyline_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("storylines.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # 由哪一版派生（重新开启时用冻结版；普通归档用基础版）
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 条目列表：section / title / detail / plot 坐标 / sources / 状态
    entries: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    character_graph: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    note: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_by: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'agent'"))
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("''"))
    model_name: Mapped[str] = mapped_column(String(120), nullable=False, server_default=text("''"))
    source_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("archive_batches.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    storyline: Mapped[Storyline] = relationship(back_populates="snapshots")


__all__ = [
    "ARCHIVE_SOURCE_KINDS",
    "ARCHIVE_STATUSES",
    "ARCHIVE_STATUS_LABELS",
    "SECTION_LABELS",
    "SNAPSHOT_SECTIONS",
    "STATUS_LABELS",
    "STORYLINE_STATUSES",
    "ArchiveBatch",
    "ArchiveSource",
    "ArchiveSourceKind",
    "ArchiveStatus",
    "SnapshotSection",
    "Storyline",
    "StorylineChapter",
    "StorylineSnapshot",
    "StorylineStatus",
]
