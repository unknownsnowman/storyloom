"""迁移 0014：引用可锚到正文（E4 行内引用标记）

Revision ID: 0014_citation_anchor
Revises: 0013_storyline_context

背景：引用原来的四元组是"来源文档的哪一段"（`document_id` + `start/end` + 章节 + 修订），
**没有正文侧的锚点**。于是正文里画引用标记只能拿来源偏移去套章节文本，
偏移含义不同——标出来的位置是错的（写的时候整段按来源偏移落到了章节里）。

现在补两个可空列：
- `citations.chapter_start` / `chapter_end`：引用在**那一版正文**里的 UTF-16 区间
- 只有作者"选中一段正文再引用"时才有锚点；没锚点的引用不画标记（侧栏照常列出）

可空是刻意的：历史数据与"没选正文就引用"的用法都合法，只是不画行内标记。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_citation_anchor"
down_revision: str | None = "0013_storyline_context"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("citations", sa.Column("chapter_start", sa.Integer(), nullable=True))
    op.add_column("citations", sa.Column("chapter_end", sa.Integer(), nullable=True))
    # 有锚点时必须成对且有序（DB 层兜底：界面/接口都不该写进半个区间）
    op.create_check_constraint(
        "ck_citations_chapter_anchor",
        "citations",
        "(chapter_start IS NULL AND chapter_end IS NULL) "
        "OR (chapter_start IS NOT NULL AND chapter_end IS NOT NULL AND chapter_start < chapter_end)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_citations_chapter_anchor", "citations", type_="check")
    op.drop_column("citations", "chapter_end")
    op.drop_column("citations", "chapter_start")
