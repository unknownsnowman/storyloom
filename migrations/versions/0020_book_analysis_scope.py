"""Keep findings from selected chapter ranges separate from the whole-book report."""

import sqlalchemy as sa
from alembic import op

revision = "0020_book_analysis_scope"
down_revision = "0019_continuous_analysis"


def upgrade() -> None:
    for column in ("scope_start", "scope_end"):
        op.add_column("book_findings", sa.Column(column, sa.Integer(), nullable=False, server_default="0"))
    op.drop_constraint("uq_book_finding_identity", "book_findings", type_="unique")
    op.create_unique_constraint(
        "uq_book_finding_scope", "book_findings", ["project_id", "scope_start", "scope_end", "kind", "identity"]
    )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT 1 FROM book_findings WHERE scope_start <> 0 LIMIT 1")).first():
        raise RuntimeError("Chapter range findings exist and cannot be represented by the previous schema")
    op.drop_constraint("uq_book_finding_scope", "book_findings", type_="unique")
    op.create_unique_constraint("uq_book_finding_identity", "book_findings", ["project_id", "kind", "identity"])
    op.drop_column("book_findings", "scope_end")
    op.drop_column("book_findings", "scope_start")
