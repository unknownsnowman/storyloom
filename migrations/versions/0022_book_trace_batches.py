"""Cache storyline transitions for continuous book analysis."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022_book_trace_batches"
down_revision = "0021_model_usage"


def upgrade() -> None:
    op.create_table(
        "book_trace_batches",
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("scope_start", sa.Integer(), primary_key=True),
        sa.Column("scope_end", sa.Integer(), primary_key=True),
        sa.Column("profile", sa.String(64), primary_key=True),
        sa.Column("batch_index", sa.Integer(), primary_key=True),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("rows", JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("book_trace_batches")
