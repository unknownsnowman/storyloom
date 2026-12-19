"""Persist chat model choices and name existing untitled sessions."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0025_session_choices"
down_revision = "0024_book_character_batches"


def upgrade():
    op.add_column("agent_sessions", sa.Column("model_override", JSONB(), nullable=True))
    op.execute("""
        WITH first_questions AS (
            SELECT DISTINCT ON (session_id) session_id,
                trim(regexp_replace(parts->0->>'text', '[[:space:]]+', ' ', 'g')) AS question
            FROM agent_messages WHERE role = 'user'
            ORDER BY session_id, created_at, id
        )
        UPDATE agent_sessions s SET title = left(question, 8) ||
            CASE WHEN length(question) > 8 THEN '…' ELSE '' END
        FROM first_questions f WHERE s.id = f.session_id AND question <> ''
            AND coalesce(s.title, '') IN ('', '新对话', '未命名会话')
    """)


def downgrade():
    op.drop_column("agent_sessions", "model_override")
