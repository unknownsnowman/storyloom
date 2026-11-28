"""资料域（W4）：资料库、文档、分块、引用。

关系（规格 §2「资料」）：

```
projects ──1:1── libraries ──┬── library_documents ── documents ── chunks
                             │        （关联，可分别移除）      （分块 + 向量）
                             └── citations（引用四元组：文档/分块/章修订/UTF-16 区间）
```

关键约定：

- **作品与库一对一**（`libraries.project_id` 唯一）
- **文档按用户 + 内容哈希去重**（`unique(user_id, content_hash)`）：同一份文件传两次只解析/向量化一次
- **跨作品共享**：`library_documents` 是关联表；移除一个关联不影响其它作品
- 软删除：`documents.deleted_at` + `restore_until`（默认 30 天），到期由 `cleanup_documents` 物理清理
- `chunks.embedding` 是 `vector(512)`（`bge-small-zh-v1.5`），分块区间一律 **UTF-16**
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from wenmo.storage.base import Base
from wenmo.storage.vector import EMBEDDING_DIM, Vector


class DocumentStatus:
    uploaded = "uploaded"
    parsing = "parsing"
    chunking = "chunking"
    embedding = "embedding"
    ready = "ready"
    failed = "failed"
    deleted = "deleted"


class Library(Base):
    __tablename__ = "libraries"
    __table_args__ = (UniqueConstraint("project_id", name="uq_libraries_project_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("user_id", "content_hash", name="uq_documents_user_content_hash"),
        Index("ix_documents_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("'local'"))
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime: Mapped[str] = mapped_column(String(120), nullable=False, server_default=text("''"))
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # uploaded / parsing / chunking / embedding / ready / failed / deleted
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'uploaded'"))
    stage_note: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    error: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    # 规范化原文与它的版本（重新解析会 +1，分块跟着换版本）
    normalized_text: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    text_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # 整篇文档最近一次入库用的向量模型（如 local:bge-small-zh-v1.5），用于提示"该重建了"
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    restore_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="Chunk.index"
    )
    links: Mapped[list[LibraryDocument]] = relationship(back_populates="document", cascade="all, delete-orphan")


class LibraryDocument(Base):
    """作品库与文档的关联。移除是软移除，便于回看"它曾经在哪个作品里"。"""

    __tablename__ = "library_documents"
    __table_args__ = (
        UniqueConstraint("library_id", "document_id", name="uq_library_documents_library_document"),
        Index("ix_library_documents_document_id", "document_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    library_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("libraries.id", ondelete="CASCADE"), nullable=False
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    document: Mapped[Document] = relationship(back_populates="links")


class Chunk(Base):
    """文档分块：`[start, end)` 是 UTF-16 区间，`embedding` 是 512 维向量。"""

    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "version", "index", name="uq_chunks_document_version_index"),
        Index("ix_chunks_document_id", "document_id"),
        Index("ix_chunks_embedding_model", "embedding_model"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    index: Mapped[int] = mapped_column(Integer, nullable=False)
    start: Mapped[int] = mapped_column(Integer, nullable=False)
    end: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIM), nullable=True)
    # 生成这一行向量的模型标识：换模型后旧向量不可比，检索时要据此提示重建
    # 注意：本类有名为 `text` 的字段，会遮蔽 sqlalchemy.text，所以这里用 sa.text
    embedding_model: Mapped[str] = mapped_column(String(120), nullable=False, server_default=sa.text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    document: Mapped[Document] = relationship(back_populates="chunks")


class Citation(Base):
    """引用四元组：哪个文档的哪个分块的哪个区间，被哪一章的哪一版正文引用。"""

    __tablename__ = "citations"
    __table_args__ = (
        Index("ix_citations_project_id", "project_id"),
        Index("ix_citations_chapter_id", "chapter_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    document_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chunks.id", ondelete="SET NULL"), nullable=True
    )
    start: Mapped[int] = mapped_column(Integer, nullable=False)
    end: Mapped[int] = mapped_column(Integer, nullable=False)
    # 正文侧的锚点（可选）：作者"选中一段正文再引用"时记下那一版正文里的 UTF-16 区间，
    # 正文里的行内标记只按它画；没有锚点的引用不画（历史数据也走这条）
    chapter_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chapter_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    excerpt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


__all__ = [
    "Chunk",
    "Citation",
    "Document",
    "DocumentStatus",
    "Library",
    "LibraryDocument",
    "LibraryStats",
]


class LibraryStats:
    """配额口径（D15：单库 300 篇 / 20 万 chunk / 5 GB）。"""

    max_documents = 300
    max_chunks = 200_000
    max_bytes = 5 * 1024 * 1024 * 1024
    soft_delete_days = 30

    def as_dict(self) -> dict[str, Any]:
        return {
            "max_documents": self.max_documents,
            "max_chunks": self.max_chunks,
            "max_bytes": self.max_bytes,
            "soft_delete_days": self.soft_delete_days,
        }
