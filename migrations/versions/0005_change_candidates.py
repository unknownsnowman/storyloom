"""迁移 005：改稿候选（W1）

Revision ID: 0005_change_candidates
Revises: 0004_run_runtime

候选与正文提交**分别留痕**：候选是"建议"，`chapter_revisions` 是"发生过的正文"。
`applied_revision` 让重复确认返回同一个提交结果。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_change_candidates"
down_revision: str | None = "0004_run_runtime"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chapter_candidates",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("chapter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("base_revision", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=24), server_default=sa.text("'replace_whole'"), nullable=False),
        sa.Column("selection_start", sa.Integer(), nullable=True),
        sa.Column("selection_end", sa.Integer(), nullable=True),
        sa.Column("replacement", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("content", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("title", sa.String(length=120), server_default=sa.text("''"), nullable=False),
        sa.Column("note", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("origin", sa.String(length=16), server_default=sa.text("'agent'"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'proposed'"), nullable=False),
        sa.Column("applied_revision", sa.Integer(), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["chapter_id"],
            ["chapters.id"],
            name="fk_chapter_candidates_chapter_id_chapters",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["agent_runs.id"],
            name="fk_chapter_candidates_run_id_agent_runs",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_chapter_candidates"),
    )
    op.create_index("ix_chapter_candidates_chapter_id", "chapter_candidates", ["chapter_id"])
    op.create_index("ix_chapter_candidates_run_id", "chapter_candidates", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_chapter_candidates_run_id", table_name="chapter_candidates")
    op.drop_index("ix_chapter_candidates_chapter_id", table_name="chapter_candidates")
    op.drop_table("chapter_candidates")
