"""Store role events together with the main storyline snapshot."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0023_character_storylines"
down_revision = "0022_book_trace_batches"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("storyline_snapshots", sa.Column("character_graph", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("storyline_snapshots", "character_graph")
