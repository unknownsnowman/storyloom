"""资料检索：先过滤、再向量 + 词法双路，最后 RRF 融合。

流程（规格 W4-3）：

```
过滤：只在这个作品的库里、未移除关联、未软删除、status=ready
  ├─ 向量路：order by embedding <=> :q   （余弦距离，精确排序；10 万 chunk 起再评估 HNSW）
  └─ 词法路：order by similarity(text, :q) desc   （pg_trgm）
融合：score = Σ 1/(60 + rank)  （RRF，k=60）
限流：同一文档最多 2 条，避免一份文档把结果吃掉
空结果：返回空列表 + 明确的 mode（不伪造"没找到相关内容"来自模型）
```

向量后端不可用（没配端点 / 没装本地模型）时**降级到纯词法**，并在 `mode` 里如实写
`lexical_only`——调用方（界面）据此提示"语义检索未启用"，而不是假装一切正常。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Float, cast, func, select
from sqlalchemy.orm import Session

from wenmo.core.errors import local_only_policy
from wenmo.core.text import content_hash
from wenmo.models.usage import usage_scope
from wenmo.references import embedding
from wenmo.storage.models.references import Chunk, Document, DocumentStatus, Library, LibraryDocument
from wenmo.storage.models.writing import Project
from wenmo.storage.vector import format_vector

RRF_K = 60
VECTOR_CANDIDATES = 40
LEXICAL_CANDIDATES = 40
DEFAULT_TOP_K = 8
PER_DOCUMENT_LIMIT = 2
MIN_SIMILARITY = 0.05  # 词法路的最低 trigram 相似度

# 向量路的最低余弦相似度：**按后端区分**。
# 不同模型的余弦尺度不一样，用同一个阈值必然一边漏召回、一边召回垃圾：
#   真实 bge-small-zh：无关中文短句约 0.14、相关约 0.6 → 取 0.35
#   fake（测试替身）：词法哈希，无关≈0、相关 0.3+ → 取 0.12
# 这个数值由 scripts/verify_real_embedding.py 的「无关查询无命中 / 语义查询命中」两项共同约束。
VECTOR_MIN_SIMILARITY_BY_BACKEND = {"local": 0.35, "openai": 0.30, "fake": 0.12}
VECTOR_MIN_SIMILARITY = 0.35


def vector_threshold(backend: str) -> float:
    """按后端给出向量召回的最低余弦阈值。"""
    return VECTOR_MIN_SIMILARITY_BY_BACKEND.get(backend, VECTOR_MIN_SIMILARITY)


@dataclass(frozen=True)
class SearchHit:
    document_id: uuid.UUID
    filename: str
    chunk_id: uuid.UUID
    index: int
    start: int
    end: int
    text: str
    score: float
    vector_rank: int | None = None
    lexical_rank: int | None = None
    similarity: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": str(self.document_id),
            "filename": self.filename,
            "chunk_id": str(self.chunk_id),
            "index": self.index,
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "text_hash": content_hash(self.text),
            "score": round(self.score, 6),
            "vector_rank": self.vector_rank,
            "lexical_rank": self.lexical_rank,
            "similarity": round(self.similarity, 4),
        }


@dataclass
class SearchResult:
    hits: list[SearchHit] = field(default_factory=list)
    mode: str = "vector_lexical"
    degraded_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "degraded_reason": self.degraded_reason,
            "hits": [hit.to_dict() for hit in self.hits],
        }


def search(
    session: Session,
    *,
    project_id: uuid.UUID,
    query: str,
    top_k: int = DEFAULT_TOP_K,
    per_document: int = PER_DOCUMENT_LIMIT,
) -> SearchResult:
    text = (query or "").strip()
    if not text:
        return SearchResult(hits=[], mode="empty")
    # 「仅本地」作品：查询文本也不许发到远程端点。
    # 放在"库不存在就早退"之前——拦的是"能不能发出去"，跟库里有没有资料无关。
    local_only = session.scalars(select(Project.local_only).where(Project.id == project_id)).first()
    if local_only and embedding.sends_data_offsite():
        raise local_only_policy(tool="embedding_search")

    library = session.scalars(select(Library).where(Library.project_id == project_id)).first()
    if library is None:
        return SearchResult(hits=[], mode="empty")

    base = (
        select(Chunk, Document)
        .join(Document, Document.id == Chunk.document_id)
        .join(LibraryDocument, LibraryDocument.document_id == Document.id)
        .where(
            LibraryDocument.library_id == library.id,
            LibraryDocument.removed_at.is_(None),
            Document.deleted_at.is_(None),
            Document.status == DocumentStatus.ready,
        )
    )

    # 索引一致性：库里向量的生成模型必须与当前模型一致，否则向量空间不可比
    expected_signature = embedding.model_signature()
    stale_models = sorted(
        {
            str(model or "")
            for model in session.scalars(
                select(Chunk.embedding_model)
                .join(Document, Document.id == Chunk.document_id)
                .join(LibraryDocument, LibraryDocument.document_id == Document.id)
                .where(
                    LibraryDocument.library_id == library.id,
                    LibraryDocument.removed_at.is_(None),
                    Document.deleted_at.is_(None),
                    Document.status == DocumentStatus.ready,
                    Chunk.embedding.is_not(None),
                )
                .distinct()
            ).all()
            if str(model or "") != expected_signature
        }
    )
    if stale_models:
        shown = "、".join(model or "（未知模型，迁移前的数据）" for model in stale_models)
        return SearchResult(
            hits=[],
            mode="model_mismatch",
            degraded_reason=(
                f"资料索引由「{shown}」生成，当前向量模型是「{expected_signature}」；"
                "两者不可比，请在资料库里对相关文档「重建索引」后再检索"
            ),
        )

    vector_hits: dict[uuid.UUID, tuple[int, Chunk, Document]] = {}
    mode = "vector_lexical"
    degraded: str | None = None
    try:
        with usage_scope(project_id, "reference_search"):
            query_vector = embedding.embed_query(text)
        # 必须 cast 成 float：`<=>` 表达式沿用列类型（vector），
        # 不 cast 会把距离套上 Vector 的结果解析器，变成 list 而不是数字
        distance = cast(Chunk.embedding.op("<=>")(format_vector(query_vector)), Float).label("distance")
        vector_rows = session.execute(
            base.where(Chunk.embedding.is_not(None)).add_columns(distance).order_by(distance).limit(VECTOR_CANDIDATES)
        ).all()
        rank = 0
        threshold = vector_threshold(embedding.active_backend())
        for chunk, document, dist in vector_rows:
            similarity = 1.0 - float(dist)
            if similarity < threshold:
                continue  # 近邻里也有完全不相关的：没有相关度就不召回
            rank += 1
            vector_hits[chunk.id] = (rank, chunk, document)
    except embedding.EmbeddingUnavailable as exc:
        mode = "lexical_only"
        degraded = str(exc)

    lexical_rows = session.execute(
        base.order_by(func.similarity(Chunk.text, text).desc(), Chunk.index)
        .where(func.similarity(Chunk.text, text) >= MIN_SIMILARITY)
        .limit(LEXICAL_CANDIDATES)
    ).all()
    lexical_hits: dict[uuid.UUID, tuple[int, Chunk, Document, float]] = {}
    for rank, (chunk, document) in enumerate(lexical_rows, start=1):
        score = float(session.execute(select(func.similarity(chunk.text, text))).scalar() or 0.0)
        lexical_hits[chunk.id] = (rank, chunk, document, score)

    fused: list[SearchHit] = []
    for chunk_id in {*vector_hits, *lexical_hits}:
        score = 0.0
        vector_rank: int | None = None
        lexical_rank: int | None = None
        similarity = 0.0
        if chunk_id in vector_hits:
            vector_rank, hit_chunk, hit_document = vector_hits[chunk_id]
            score += 1.0 / (RRF_K + vector_rank)
            chunk, document = hit_chunk, hit_document
        else:
            _lex_rank, chunk, document, similarity = lexical_hits[chunk_id]
            lexical_rank = _lex_rank
            score += 1.0 / (RRF_K + _lex_rank)
        if chunk_id in lexical_hits and vector_rank is not None:
            lexical_rank, _c, _d, similarity = lexical_hits[chunk_id]
            score += 1.0 / (RRF_K + lexical_rank)
        fused.append(
            SearchHit(
                document_id=document.id,
                filename=document.filename,
                chunk_id=chunk.id,
                index=chunk.index,
                start=chunk.start,
                end=chunk.end,
                text=chunk.text,
                score=score,
                vector_rank=vector_rank,
                lexical_rank=lexical_rank,
                similarity=similarity,
            )
        )

    fused.sort(key=lambda hit: (-hit.score, hit.index))
    limited: list[SearchHit] = []
    per_doc: dict[uuid.UUID, int] = {}
    for hit in fused:
        count = per_doc.get(hit.document_id, 0)
        if count >= per_document:
            continue
        per_doc[hit.document_id] = count + 1
        limited.append(hit)
        if len(limited) >= top_k:
            break

    return SearchResult(hits=limited, mode=mode if limited else "empty", degraded_reason=degraded)


__all__ = [
    "DEFAULT_TOP_K",
    "MIN_SIMILARITY",
    "PER_DOCUMENT_LIMIT",
    "RRF_K",
    "VECTOR_MIN_SIMILARITY",
    "VECTOR_MIN_SIMILARITY_BY_BACKEND",
    "SearchHit",
    "SearchResult",
    "search",
    "vector_threshold",
]
