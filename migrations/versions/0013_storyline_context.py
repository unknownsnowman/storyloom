"""迁移 0013：把故事线接入运行（M3）

Revision ID: 0013_storyline_context
Revises: 0012_storyline

- `agent_sessions.storyline_id`：作者显式选定的故事线（可移除；为空则按目标章自动加载）
- `agent_runs.storyline_ids`：本次运行**冻结**使用哪几条线（`[]` = 这次不用故事线）
- `agent_runs.plot_cutoff_chapter_index`：剧情截点（目标章的 `global_index`）；
  组装上下文时据此过滤"目标章之后才发生/才揭晓"的条目

冻结的是"用哪几条线"，而不是快照版本：版本在组装上下文时现读，并写进
`agent_runs.context_sources`（运行详情里能看到"当时用的第几版、截点在哪"）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013_storyline_context"
down_revision: str | None = "0012_storyline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_sessions", sa.Column("storyline_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_agent_sessions_storyline_id_storylines",
        "agent_sessions",
        "storylines",
        ["storyline_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "agent_runs",
        sa.Column(
            "storyline_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("agent_runs", sa.Column("plot_cutoff_chapter_index", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_runs", "plot_cutoff_chapter_index")
    op.drop_column("agent_runs", "storyline_ids")
    op.drop_constraint("fk_agent_sessions_storyline_id_storylines", "agent_sessions", type_="foreignkey")
    op.drop_column("agent_sessions", "storyline_id")
