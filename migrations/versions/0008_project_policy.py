"""迁移 008：作品隐私策略（W2「仅本地模型」）

Revision ID: 0008_project_policy
Revises: 0007_finalize_context

`projects.local_only=true` 时，该作品下一切 AI 调用只允许 `protocol=local` 的端点；
外部调用在**发出之前**就被拦下（`409 LOCAL_ONLY_POLICY`）。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_project_policy"
down_revision: str | None = "0007_finalize_context"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "projects",
        sa.Column("local_only", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("projects", "local_only")
