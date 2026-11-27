"""迁移 011：记录向量模型，便于判断索引是否需要重建

Revision ID: 0011_embedding_model
Revises: 0010_references

为什么要在库里记模型名：
- 换模型（或换维度）之后，旧向量与新查询向量**不在同一空间**，
  继续检索只会返回垃圾。必须能判断"这批向量是谁生的"，并提示重建。

`chunks.embedding_model` 记录生成该向量的模型标识（如 `local:bge-small-zh-v1.5`）；
`documents.embedding_model` 记录整篇文档最近一次入库用的模型，便于列表里直接提示。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_embedding_model"
down_revision: str | None = "0010_references"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("embedding_model", sa.String(length=120), server_default=sa.text("''"), nullable=False),
    )
    op.add_column(
        "chunks",
        sa.Column("embedding_model", sa.String(length=120), server_default=sa.text("''"), nullable=False),
    )
    op.create_index("ix_chunks_embedding_model", "chunks", ["embedding_model"])


def downgrade() -> None:
    op.drop_index("ix_chunks_embedding_model", table_name="chunks")
    op.drop_column("chunks", "embedding_model")
    op.drop_column("documents", "embedding_model")
