"""Store optional inline formatting alongside each chapter revision."""

import sqlalchemy as sa
from alembic import op

revision = "0015_revision_formats"
down_revision = "0014_citation_anchor"


def upgrade() -> None:
    op.add_column("chapter_revisions", sa.Column("formats", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("chapter_revisions", "formats")
