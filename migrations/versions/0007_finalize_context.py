"""迁移 007：定稿指针 + 运行上下文来源记录

Revision ID: 0007_finalize_context
Revises: 0006_jobs

- `chapters.finalized_revision`：定稿是"哪一版正文被定稿"，抽取任务按它幂等（W3）
- `agent_runs.context_sources`：进入模型的来源 ID / 版本 / 顺序 / 省略情况（W2 可审计）
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_finalize_context"
down_revision: str | None = "0006_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chapters", sa.Column("finalized_revision", sa.Integer(), nullable=True))
    op.add_column(
        "agent_runs",
        sa.Column(
            "context_sources",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("agent_runs", "context_sources")
    op.drop_column("chapters", "finalized_revision")
