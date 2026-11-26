"""迁移 004：运行事件日志 + 幂等键 + 冻结写入目标

Revision ID: 0004_run_runtime
Revises: 0003_agent_runtime

W0 定下契约（事件序号、重连快照），W1/W2 用它落地：
`request_key` 会话内唯一（同键同内容返回原 run），
`target_chapter_id` / `target_base_revision` 在发起运行时冻结。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_run_runtime"
down_revision: str | None = "0003_agent_runtime"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- 会话：浏览章节与写入目标分离 ---
    op.add_column("agent_sessions", sa.Column("write_target_chapter_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_agent_sessions_write_target_chapter_id_chapters",
        "agent_sessions",
        "chapters",
        ["write_target_chapter_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # --- 运行：幂等键 / 冻结目标 / 本次模型选择 / 结束原因 ---
    op.add_column("agent_runs", sa.Column("request_key", sa.String(length=64), nullable=True))
    op.add_column("agent_runs", sa.Column("request_fingerprint", sa.String(length=64), nullable=True))
    op.add_column("agent_runs", sa.Column("target_chapter_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("agent_runs", sa.Column("target_base_revision", sa.Integer(), nullable=True))
    op.add_column("agent_runs", sa.Column("model_name", sa.String(length=120), nullable=True))
    op.add_column("agent_runs", sa.Column("credential_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("agent_runs", sa.Column("note", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_agent_runs_target_chapter_id_chapters",
        "agent_runs",
        "chapters",
        ["target_chapter_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_agent_runs_credential_id_user_credentials",
        "agent_runs",
        "user_credentials",
        ["credential_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_unique_constraint("uq_agent_runs_session_request_key", "agent_runs", ["session_id", "request_key"])

    # --- 运行事件日志：重连按 seq 续读 ---
    op.create_table(
        "run_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(length=32), nullable=False),
        sa.Column(
            "payload", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["agent_runs.id"],
            name="fk_run_events_run_id_agent_runs",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_run_events"),
        sa.UniqueConstraint("run_id", "seq", name="uq_run_events_run_seq"),
    )
    op.create_index("ix_run_events_run_id", "run_events", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_run_events_run_id", table_name="run_events")
    op.drop_table("run_events")

    op.drop_constraint("uq_agent_runs_session_request_key", "agent_runs", type_="unique")
    op.drop_constraint("fk_agent_runs_credential_id_user_credentials", "agent_runs", type_="foreignkey")
    op.drop_constraint("fk_agent_runs_target_chapter_id_chapters", "agent_runs", type_="foreignkey")
    for column in (
        "note",
        "credential_id",
        "model_name",
        "target_base_revision",
        "target_chapter_id",
        "request_fingerprint",
        "request_key",
    ):
        op.drop_column("agent_runs", column)

    op.drop_constraint("fk_agent_sessions_write_target_chapter_id_chapters", "agent_sessions", type_="foreignkey")
    op.drop_column("agent_sessions", "write_target_chapter_id")
