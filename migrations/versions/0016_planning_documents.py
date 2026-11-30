"""Add author-maintained outline and design documents."""

import sqlalchemy as sa
from alembic import op

revision = "0016_planning_documents"
down_revision = "0015_revision_formats"


def upgrade() -> None:
    op.create_table(
        "planning_documents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("content", sa.Text(), server_default="", nullable=False),
        sa.Column("formats", sa.JSON(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('outline', 'design')", name="ck_planning_documents_kind"),
    )
    op.create_index("ix_planning_documents_project_id", "planning_documents", ["project_id"])


def downgrade() -> None:
    op.drop_table("planning_documents")
