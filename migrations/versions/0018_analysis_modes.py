"""Track the strategy that produced each book finding."""

import sqlalchemy as sa
from alembic import op

revision = "0018_analysis_modes"
down_revision = "0017_import_and_analysis"


def upgrade() -> None:
    op.add_column("book_findings", sa.Column("analysis_mode", sa.String(12), nullable=False, server_default="detailed"))


def downgrade() -> None:
    op.drop_column("book_findings", "analysis_mode")
