"""Reuse character analysis across overlapping chapter ranges."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0024_book_character_batches"
down_revision = "0023_character_storylines"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "book_character_batches",
        sa.Column("chapter_id", sa.Uuid(), sa.ForeignKey("chapters.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("fingerprint", sa.String(64), primary_key=True),
        sa.Column("rows", postgresql.JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("book_character_batches")
