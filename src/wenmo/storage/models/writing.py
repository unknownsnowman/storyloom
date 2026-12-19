"""作品 / 卷 / 章 / 章节版本（迁移 001）。

约定：
- 主键为 UUIDv4（应用侧生成，便于后续切换 UUIDv7 而不改表结构）
- 时间戳一律 timestamptz，由数据库 `now()` 兜底
- 章节正文只存在 `chapter_revisions`，`chapters` 持有 `current_revision` 指针
  （"不可变修订 + 指针"是乐观并发与历史恢复的基础）
- `chapters.status`：`draft` / `final`；定稿记下 `finalized_revision`
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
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
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from wenmo.storage.base import Base


class Project(Base):
    __tablename__ = "projects"

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # 迭代 1 暂用单用户；迭代后接账号体系时改成外键
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("'local'"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    # 作品隐私：true = 只允许本地/局域网模型端点，外部调用在发出前拦下（W2）
    local_only: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    volumes: Mapped[list[Volume]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="Volume.order_index"
    )
    chapters: Mapped[list[Chapter]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="Chapter.global_index"
    )


class Volume(Base):
    __tablename__ = "volumes"
    __table_args__ = (
        UniqueConstraint("project_id", "order_index", name="uq_volumes_project_order"),
        Index("ix_volumes_project_id", "project_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    project: Mapped[Project] = relationship(back_populates="volumes")
    chapters: Mapped[list[Chapter]] = relationship(
        back_populates="volume", cascade="all, delete-orphan", order_by="Chapter.order_index"
    )


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (
        UniqueConstraint("project_id", "global_index", name="uq_chapters_project_global_index"),
        UniqueConstraint("volume_id", "order_index", name="uq_chapters_volume_order"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    volume_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("volumes.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    global_index: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'draft'"))
    # 当前版本号；0 表示尚无正文
    current_revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # 定稿时"哪一版正文被定稿"：抽取任务按 (chapter, finalized_revision) 幂等（W3）
    finalized_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    project: Mapped[Project] = relationship(back_populates="chapters")
    volume: Mapped[Volume] = relationship(back_populates="chapters")
    revisions: Mapped[list[ChapterRevision]] = relationship(
        back_populates="chapter", cascade="all, delete-orphan", order_by="ChapterRevision.revision"
    )


class ChapterRevision(Base):
    __tablename__ = "chapter_revisions"
    __table_args__ = (
        UniqueConstraint("chapter_id", "revision", name="uq_chapter_revisions_chapter_revision"),
        Index("ix_chapter_revisions_chapter_id", "chapter_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    formats: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    word_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("'user'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    chapter: Mapped[Chapter] = relationship(back_populates="revisions")


class PlanningDocument(Base):
    __tablename__ = "planning_documents"
    __table_args__ = (
        CheckConstraint("kind IN ('outline', 'design')", name="ck_planning_documents_kind"),
        Index("ix_planning_documents_project_id", "project_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    formats: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class PlanningHistory(Base):
    __tablename__ = "planning_history"

    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("planning_documents.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text)
    formats: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)


__all__ = ["PlanningHistory", "Chapter", "ChapterRevision", "PlanningDocument", "Project", "Volume"]
