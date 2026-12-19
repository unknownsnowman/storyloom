"""Keep prior planning document versions for author-initiated recovery."""
import sqlalchemy as sa
from alembic import op

revision = "0026_planning_history"
down_revision = "0025_session_choices"


def upgrade():
    op.create_table(
        "planning_history",
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("planning_documents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("formats", sa.JSON(), nullable=True),
    )


def downgrade():
    op.drop_table("planning_history")
