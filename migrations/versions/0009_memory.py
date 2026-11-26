"""迁移 009：记忆域（资产 / 版本 / 证据 / 交接快照）

Revision ID: 0009_memory
Revises: 0008_project_policy

W3 的数据底座。三个要点：

- `assets` 在作品内 `(kind, name)` 唯一：重复抽取走"新版本"，不重复建档
- `asset_evidence` 同时存区间（UTF-16）、摘录哈希与 `valid` 标记：
  正文重定稿后重验，失效证据置 `valid=false`
- `handoffs` 只传递上下文，不传递写入授权（`from_session_id` 仅作溯源）
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_memory"
down_revision: str | None = "0008_project_policy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "assets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "aliases", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("status", sa.String(length=16), server_default=sa.text("'candidate'"), nullable=False),
        sa.Column("current_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("note", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name="fk_assets_project_id_projects", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_assets"),
        sa.UniqueConstraint("project_id", "kind", "name", name="uq_assets_project_kind_name"),
    )
    op.create_index("ix_assets_project_id", "assets", ["project_id"])
    op.create_index("ix_assets_status", "assets", ["status"])

    op.create_table(
        "asset_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "fields", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("summary", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("created_by", sa.String(length=16), server_default=sa.text("'agent'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["assets.id"], name="fk_asset_versions_asset_id_assets", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_asset_versions"),
        sa.UniqueConstraint("asset_id", "version", name="uq_asset_versions_asset_version"),
    )

    op.create_table(
        "asset_evidence",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("asset_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("chapter_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("start", sa.Integer(), nullable=False),
        sa.Column("end", sa.Integer(), nullable=False),
        sa.Column("excerpt_hash", sa.String(length=64), nullable=False),
        sa.Column("anchor", sa.String(length=200), server_default=sa.text("''"), nullable=False),
        sa.Column("valid", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("invalid_reason", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["assets.id"], name="fk_asset_evidence_asset_id_assets", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["chapter_id"], ["chapters.id"], name="fk_asset_evidence_chapter_id_chapters", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_asset_evidence"),
    )
    op.create_index("ix_asset_evidence_asset_id", "asset_evidence", ["asset_id"])
    op.create_index("ix_asset_evidence_chapter_id", "asset_evidence", ["chapter_id"])

    op.create_table(
        "handoffs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("upto_run_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("title", sa.String(length=120), server_default=sa.text("''"), nullable=False),
        sa.Column("summary", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["project_id"], ["projects.id"], name="fk_handoffs_project_id_projects", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["from_session_id"],
            ["agent_sessions.id"],
            name="fk_handoffs_from_session_id_agent_sessions",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["upto_run_id"], ["agent_runs.id"], name="fk_handoffs_upto_run_id_agent_runs", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_handoffs"),
    )
    op.create_index("ix_handoffs_project_id", "handoffs", ["project_id"])

    op.add_column("agent_sessions", sa.Column("handoff_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_agent_sessions_handoff_id_handoffs",
        "agent_sessions",
        "handoffs",
        ["handoff_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_agent_sessions_handoff_id_handoffs", "agent_sessions", type_="foreignkey")
    op.drop_column("agent_sessions", "handoff_id")
    op.drop_index("ix_handoffs_project_id", table_name="handoffs")
    op.drop_table("handoffs")
    op.drop_index("ix_asset_evidence_chapter_id", table_name="asset_evidence")
    op.drop_index("ix_asset_evidence_asset_id", table_name="asset_evidence")
    op.drop_table("asset_evidence")
    op.drop_table("asset_versions")
    op.drop_index("ix_assets_status", table_name="assets")
    op.drop_index("ix_assets_project_id", table_name="assets")
    op.drop_table("assets")
