"""Persist chapter reading notes and trace spans."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0019_continuous_analysis"
down_revision = "0018_analysis_modes"


def upgrade() -> None:
    op.add_column("book_findings", sa.Column("spans", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.create_table(
        "book_chapter_notes",
        sa.Column("chapter_id", sa.Uuid(), sa.ForeignKey("chapters.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("profile", sa.String(64), primary_key=True),
        sa.Column("notes", JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("book_chapter_notes")
    op.drop_column("book_findings", "spans")
