"""资料域请求/响应模型（库 / 文档 / 检索 / 阅读 / 引用）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DocumentOut(BaseModel):
    id: str
    filename: str
    mime: str
    size_bytes: int
    status: str
    stage_note: str = ""
    error: str = ""
    char_count: int = 0
    chunk_count: int = 0
    text_version: int = 0
    embedding_model: str = ""
    created_at: str
    deleted_at: str | None = None
    restore_until: str | None = None
    link_id: str | None = None
    deduped: bool = False


class UploadOut(BaseModel):
    """上传结果：`deduped=true` 表示这份内容之前已经处理过（没有重新向量化）。"""

    document: DocumentOut
    job_id: str | None = None
    job_created: bool = False


class LibraryOut(BaseModel):
    library_id: str
    documents: int
    bytes: int
    chunks: int
    quota: dict[str, Any]
    chunks_ratio: float
    bytes_ratio: float


class EmbeddingStatusOut(BaseModel):
    """当前向量化配置：界面据此显示"本地/远程、可用/不可用、怎么修"。"""

    backend: str
    model: str
    signature: str
    dim: int
    local_only: bool
    available: bool
    hint: str = ""


class SearchHitOut(BaseModel):
    document_id: str
    filename: str
    chunk_id: str
    index: int
    start: int
    end: int
    text: str
    text_hash: str
    score: float
    vector_rank: int | None = None
    lexical_rank: int | None = None
    similarity: float = 0.0


class SearchOut(BaseModel):
    mode: str
    degraded_reason: str | None = None
    hits: list[SearchHitOut] = []


class WindowOut(BaseModel):
    document_id: str
    total_length: int
    window_start: int
    window_end: int
    text: str
    highlight: list[int] | None = None
    prev_start: int | None = None
    next_start: int | None = None
    chunk_bounds: list[int] | None = None


class CitationCreate(StrictModel):
    chapter_id: str
    document_id: str
    chunk_id: str | None = None
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    note: str = ""
    # 正文锚点（可选）：给了就能在正文里画行内标记
    chapter_start: int | None = Field(default=None, ge=0)
    chapter_end: int | None = Field(default=None, ge=0)


class CitationOut(BaseModel):
    id: str
    chapter_id: str
    revision: int
    document_id: str
    filename: str = ""
    chunk_id: str | None = None
    start: int
    end: int
    chapter_start: int | None = None
    chapter_end: int | None = None
    note: str = ""
    created_at: str


class CitationVerifyOut(BaseModel):
    ok: bool
    reason: str
    message: str = ""
    excerpt: str | None = None
    document_id: str | None = None
    filename: str | None = None
    start: int | None = None
    end: int | None = None


class DeleteReceiptOut(BaseModel):
    document_id: str
    filename: str
    restore_until: str | None = None
    affected_libraries: list[str] = []
