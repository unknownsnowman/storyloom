"""Imported manuscript previews and published whole-book analysis."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from wenmo.storage.base import Base


class BookImport(Base):
    __tablename__ = "book_imports"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    chapters: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class BookFinding(Base):
    __tablename__ = "book_findings"
    __table_args__ = (
        UniqueConstraint("project_id", "scope_start", "scope_end", "kind", "identity", name="uq_book_finding_scope"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    identity: Mapped[str] = mapped_column(String(200), nullable=False)
    scope_start: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    scope_end: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    aliases: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    evidence: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)
    analysis_mode: Mapped[str] = mapped_column(String(12), nullable=False, server_default=text("'detailed'"))
    spans: Mapped[list[dict]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    corrected: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


class BookChapterNotes(Base):
    __tablename__ = "book_chapter_notes"

    chapter_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile: Mapped[str] = mapped_column(String(64), primary_key=True)
    notes: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)


class BookTraceBatch(Base):
    __tablename__ = "book_trace_batches"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True)
    scope_start: Mapped[int] = mapped_column(Integer, primary_key=True)
    scope_end: Mapped[int] = mapped_column(Integer, primary_key=True)
    profile: Mapped[str] = mapped_column(String(64), primary_key=True)
    batch_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    rows: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)


class BookCharacterBatch(Base):
    """Reusable role-event proposals for one immutable chapter revision."""

    __tablename__ = "book_character_batches"

    chapter_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    rows: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)
