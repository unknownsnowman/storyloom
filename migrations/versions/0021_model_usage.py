"""Track provider-reported token and cache usage by project."""

import sqlalchemy as sa
from alembic import op

revision = "0021_model_usage"
down_revision = "0020_book_analysis_scope"


def upgrade() -> None:
    op.create_table(
        "model_usage_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
        sa.Column("operation_id", sa.Uuid()),
        sa.Column("session_id", sa.Uuid()),
        sa.Column("model_name", sa.String(255), nullable=False),
        sa.Column("input_tokens", sa.BigInteger()),
        sa.Column("output_tokens", sa.BigInteger()),
        sa.Column("total_tokens", sa.BigInteger()),
        sa.Column("cached_input_tokens", sa.BigInteger()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_model_usage_project_category", "model_usage_records", ["project_id", "category"])
    op.create_index("ix_model_usage_project_operation", "model_usage_records", ["project_id", "operation_id"])
    op.create_index("ix_model_usage_project_session", "model_usage_records", ["project_id", "session_id"])


def downgrade() -> None:
    op.drop_table("model_usage_records")
