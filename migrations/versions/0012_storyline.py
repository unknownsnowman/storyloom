"""迁移 0012：故事线域（故事线 / 章关联 / 归档批次 / 来源 / 不可变快照）

Revision ID: 0012_storyline
Revises: 0011_embedding_model

M1 的数据底座。四个要点：

- `storylines` 标题在**作品内**唯一（两部作品可以有同名故事线，互不可见）
- `storyline_chapters` 存**稳定章 ID** 的多对多：一章可属多条线，章重排不影响关联
- `archive_batches` 记基础快照版本与候选/审核记录：确认时靠它做版本冲突判定
- `storyline_snapshots` 只有插入（不可变）；`storylines.current_snapshot_version` 只是指针

`archive_sources.excerpt` 冗余保存归档当时的原文，避免来源改写后归档内容变化。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012_storyline"
down_revision: str | None = "0011_embedding_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "storylines",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'active'"), nullable=False),
        sa.Column("current_snapshot_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("closed_snapshot_version", sa.Integer(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name="fk_storylines_project_id_projects", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_storylines"),
        sa.UniqueConstraint("project_id", "title", name="uq_storylines_project_title"),
    )
    op.create_index("ix_storylines_project_id", "storylines", ["project_id"])
    op.create_index("ix_storylines_status", "storylines", ["status"])

    op.create_table(
        "storyline_chapters",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("storyline_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chapter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("scene_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("note", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name="fk_storyline_chapters_project_id_projects", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["storyline_id"],
            ["storylines.id"],
            name="fk_storyline_chapters_storyline_id_storylines",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["chapter_id"], ["chapters.id"], name="fk_storyline_chapters_chapter_id_chapters", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_storyline_chapters"),
        sa.UniqueConstraint("storyline_id", "chapter_id", name="uq_storyline_chapters_line_chapter"),
    )
    op.create_index("ix_storyline_chapters_storyline_id", "storyline_chapters", ["storyline_id"])
    op.create_index("ix_storyline_chapters_chapter_id", "storyline_chapters", ["chapter_id"])

    op.create_table(
        "archive_batches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("storyline_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("base_snapshot_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("candidate", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("review", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("prompt_version", sa.String(length=32), server_default=sa.text("''"), nullable=False),
        sa.Column("model_name", sa.String(length=120), server_default=sa.text("''"), nullable=False),
        sa.Column("error", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("applied_snapshot_version", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name="fk_archive_batches_project_id_projects", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["storyline_id"], ["storylines.id"], name="fk_archive_batches_storyline_id_storylines", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_archive_batches"),
    )
    op.create_index("ix_archive_batches_project_id", "archive_batches", ["project_id"])
    op.create_index("ix_archive_batches_storyline_id", "archive_batches", ["storyline_id"])
    op.create_index("ix_archive_batches_status", "archive_batches", ["status"])

    op.create_table(
        "archive_sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("message_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("chapter_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=True),
        sa.Column("excerpt", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("chars", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"], ["archive_batches.id"], name="fk_archive_sources_batch_id_archive_batches", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name="fk_archive_sources_project_id_projects", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["agent_sessions.id"],
            name="fk_archive_sources_session_id_agent_sessions",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["agent_messages.id"],
            name="fk_archive_sources_message_id_agent_messages",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["chapter_id"], ["chapters.id"], name="fk_archive_sources_chapter_id_chapters", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_archive_sources"),
    )
    op.create_index("ix_archive_sources_batch_id", "archive_sources", ["batch_id"])
    op.create_index("ix_archive_sources_message_id", "archive_sources", ["message_id"])
    op.create_index("ix_archive_sources_chapter_id", "archive_sources", ["chapter_id"])

    op.create_table(
        "storyline_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("storyline_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("base_version", sa.Integer(), nullable=True),
        sa.Column(
            "entries", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("summary", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("note", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("created_by", sa.String(length=16), server_default=sa.text("'agent'"), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), server_default=sa.text("''"), nullable=False),
        sa.Column("model_name", sa.String(length=120), server_default=sa.text("''"), nullable=False),
        sa.Column("source_batch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name="fk_storyline_snapshots_project_id_projects", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["storyline_id"],
            ["storylines.id"],
            name="fk_storyline_snapshots_storyline_id_storylines",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_batch_id"],
            ["archive_batches.id"],
            name="fk_storyline_snapshots_source_batch_id_archive_batches",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_storyline_snapshots"),
        sa.UniqueConstraint("storyline_id", "version", name="uq_storyline_snapshots_line_version"),
    )
    op.create_index("ix_storyline_snapshots_storyline_id", "storyline_snapshots", ["storyline_id"])


def downgrade() -> None:
    op.drop_index("ix_storyline_snapshots_storyline_id", table_name="storyline_snapshots")
    op.drop_table("storyline_snapshots")
    op.drop_index("ix_archive_sources_chapter_id", table_name="archive_sources")
    op.drop_index("ix_archive_sources_message_id", table_name="archive_sources")
    op.drop_index("ix_archive_sources_batch_id", table_name="archive_sources")
    op.drop_table("archive_sources")
    op.drop_index("ix_archive_batches_status", table_name="archive_batches")
    op.drop_index("ix_archive_batches_storyline_id", table_name="archive_batches")
    op.drop_index("ix_archive_batches_project_id", table_name="archive_batches")
    op.drop_table("archive_batches")
    op.drop_index("ix_storyline_chapters_chapter_id", table_name="storyline_chapters")
    op.drop_index("ix_storyline_chapters_storyline_id", table_name="storyline_chapters")
    op.drop_table("storyline_chapters")
    op.drop_index("ix_storylines_status", table_name="storylines")
    op.drop_index("ix_storylines_project_id", table_name="storylines")
    op.drop_table("storylines")
