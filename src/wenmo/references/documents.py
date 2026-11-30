"""资料库与文档：上传、去重、解析、分块、向量化、软删除、清理。

一条上传的完整链路：

```
上传字节 → sha256 → 同用户已有同哈希？
    ├─ 有（ready）→ 只把文档关联进这个作品的库（**不再向量化一次**）
    ├─ 有（失败/未完成）→ 重新登记同一个 ingest 任务（幂等键 = 文档 id）
    └─ 无 → 建文档 + 关联 + 登记 ingest 任务
                │ worker
                ▼
        解析 → 规范化 → 分块（UTF-16 区间）→ 向量化 → ready
```

配额（D15）在**建关联之前**检查：300 篇 / 20 万 chunk / 5 GB。
软删除保留 30 天（`restore_until`），到期由 `cleanup_documents` 物理清理并返回删除回执。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from wenmo.core.config import settings
from wenmo.core.enums import LOCAL_USER_ID
from wenmo.core.errors import ApiError, local_only_policy, not_found
from wenmo.core.text import utf16_len
from wenmo.references import chunking, embedding, parsers
from wenmo.storage.models.references import (
    Chunk,
    Document,
    DocumentStatus,
    Library,
    LibraryDocument,
    LibraryStats,
)

EMBED_BATCH = 16


@dataclass(frozen=True)
class UploadResult:
    document: Document
    link: LibraryDocument
    deduped: bool
    job_id: str | None
    job_created: bool = False


def document_projects(session: Session, document_id: uuid.UUID) -> list[uuid.UUID]:
    """这份文档被哪些作品的库共享（用于在共享场景下判断"仅本地"策略）。"""
    rows = session.execute(
        select(Library.project_id)
        .join(LibraryDocument, LibraryDocument.library_id == Library.id)
        .where(LibraryDocument.document_id == document_id, LibraryDocument.removed_at.is_(None))
    ).all()
    return [row[0] for row in rows]


def enforce_local_only_embedding(
    session: Session,
    *,
    project_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
) -> None:
    """「仅本地」策略：会外发的向量化在**发出请求之前**拦下（入库、重试、查询都要过这一关）。"""
    if not embedding.sends_data_offsite():
        return
    from wenmo.storage.models.writing import Project

    project_ids = [project_id] if project_id is not None else []
    if not project_ids and document_id is not None:
        project_ids = document_projects(session, document_id)
    if not project_ids:
        return
    flags = session.scalars(select(Project.local_only).where(Project.id.in_(project_ids))).all()
    if any(flags):
        raise local_only_policy(tool="embedding")


def ensure_library(session: Session, project_id: uuid.UUID) -> Library:
    query = select(Library).where(Library.project_id == project_id)
    library = session.scalars(query).one_or_none()
    if library is not None:
        return library
    session.execute(
        insert(Library).values(project_id=project_id).on_conflict_do_nothing(index_elements=[Library.project_id])
    )
    session.commit()
    return session.scalars(query).one()


def library_stats(session: Session, library: Library) -> dict[str, Any]:
    """当前用量与配额（界面上的"容量"一栏）。"""
    documents = session.execute(
        select(func.count(Document.id), func.coalesce(func.sum(Document.size_bytes), 0))
        .join(LibraryDocument, LibraryDocument.document_id == Document.id)
        .where(
            LibraryDocument.library_id == library.id,
            LibraryDocument.removed_at.is_(None),
            Document.deleted_at.is_(None),
        )
    ).one()
    chunks = session.execute(
        select(func.coalesce(func.count(Chunk.id), 0))
        .join(Document, Document.id == Chunk.document_id)
        .join(LibraryDocument, LibraryDocument.document_id == Document.id)
        .where(
            LibraryDocument.library_id == library.id,
            LibraryDocument.removed_at.is_(None),
            Document.deleted_at.is_(None),
        )
    ).scalar_one()
    quota = LibraryStats()
    return {
        "library_id": str(library.id),
        "documents": int(documents[0]),
        "bytes": int(documents[1]),
        "chunks": int(chunks),
        "quota": quota.as_dict(),
        "chunks_ratio": round(int(chunks) / quota.max_chunks, 4),
        "bytes_ratio": round(int(documents[1]) / quota.max_bytes, 4),
    }


def upload_document(
    session: Session,
    *,
    project_id: uuid.UUID,
    filename: str,
    data: bytes,
    user_id: str = LOCAL_USER_ID,
) -> UploadResult:
    """登记上传。返回 `deduped=True` 表示这份内容之前已经处理过（不会重复向量化）。"""
    if not data:
        raise ApiError(422, "DOCUMENT_EMPTY", "文件是空的")
    digest = content_hash_bytes(data)
    library = ensure_library(session, project_id)

    existing = session.scalars(
        select(Document).where(Document.user_id == user_id, Document.content_hash == digest)
    ).first()

    if existing is not None:
        if existing.deleted_at is not None:
            # 作者重新上传一份删掉的文件：当作"恢复"，不再解析一次
            existing.deleted_at = None
            existing.restore_until = None
            existing.status = DocumentStatus.ready if existing.chunk_count > 0 else existing.status
        link = _ensure_link(session, library_id=library.id, document_id=existing.id)
        session.commit()
        session.refresh(existing)
        job_id, created = (None, False)
        if existing.status != DocumentStatus.ready:
            job_id, created = _enqueue_ingest(session, existing)
        return UploadResult(document=existing, link=link, deduped=True, job_id=job_id, job_created=created)

    enforce_local_only_embedding(session, project_id=project_id)
    _check_quota(session, library, incoming_bytes=len(data))
    document = Document(
        user_id=user_id,
        content_hash=digest,
        filename=filename[:255],
        size_bytes=len(data),
        status=DocumentStatus.uploaded,
    )
    session.add(document)
    session.flush()
    link = _ensure_link(session, library_id=library.id, document_id=document.id)
    session.commit()
    session.refresh(document)
    upload_path(document).write_bytes(data)
    job_id, created = _enqueue_ingest(session, document, project_id=project_id)
    return UploadResult(document=document, link=link, deduped=False, job_id=job_id, job_created=created)


def content_hash_bytes(data: bytes) -> str:
    """文件内容哈希（去重键）。"""
    import hashlib

    return hashlib.sha256(data).hexdigest()


def _check_quota(session: Session, library: Library, *, incoming_bytes: int) -> None:
    stats = library_stats(session, library)
    quota = stats["quota"]
    if stats["documents"] >= quota["max_documents"]:
        raise ApiError(
            409,
            "LIBRARY_QUOTA_EXCEEDED",
            f"这个资料库已经有 {stats['documents']} 篇文档（上限 {quota['max_documents']}）",
            context={"documents": stats["documents"], "limit": quota["max_documents"]},
        )
    if stats["bytes"] + incoming_bytes > quota["max_bytes"]:
        raise ApiError(
            409,
            "LIBRARY_QUOTA_EXCEEDED",
            "资料库容量已到上限（5 GB）",
            context={"bytes": stats["bytes"], "incoming": incoming_bytes},
        )


def _ensure_link(session: Session, *, library_id: uuid.UUID, document_id: uuid.UUID) -> LibraryDocument:
    link = session.scalars(
        select(LibraryDocument).where(
            LibraryDocument.library_id == library_id, LibraryDocument.document_id == document_id
        )
    ).first()
    if link is None:
        link = LibraryDocument(library_id=library_id, document_id=document_id)
        session.add(link)
        session.flush()
        return link
    if link.removed_at is not None:
        link.removed_at = None
        session.flush()
    return link


def upload_path(document: Document) -> Path:
    """原始字节的落盘位置（后台任务重试时重新读它）。"""
    base = Path(settings.uploads_dir)
    base.mkdir(parents=True, exist_ok=True)
    suffix = Path(document.filename).suffix.lower() or ".bin"
    return base / f"{document.id}{suffix}"


def upload_path_for(document_id: uuid.UUID) -> Path:
    """按文档 id 找回已落盘的原始文件（重试 / 验收用）。"""
    base = Path(settings.uploads_dir)
    for candidate in base.glob(f"{document_id}.*"):
        return candidate
    return base / f"{document_id}.bin"


def _enqueue_ingest(
    session: Session,
    document: Document,
    *,
    project_id: uuid.UUID | None = None,
    reindex: bool = False,
) -> tuple[str, bool]:
    from wenmo.jobs import scheduler
    from wenmo.storage.models.jobs import JobKind

    path = upload_path(document)
    key = f"doc:{document.id}" if not reindex else f"doc:{document.id}:reindex:{uuid.uuid4().hex[:8]}"
    job = scheduler.enqueue(
        session,
        kind=JobKind.ingest_document,
        idempotency_key=key,
        project_id=project_id,
        target_type="document",
        target_id=str(document.id),
        payload={
            "document_id": str(document.id),
            "path": str(path),
            **({"project_id": str(project_id)} if project_id else {}),
        },
    )
    return str(job.job.id), job.created


# ---------------------------------------------------------------- 库内查询


def get_library(session: Session, project_id: uuid.UUID) -> Library:
    library = session.scalars(select(Library).where(Library.project_id == project_id)).first()
    if library is None:
        raise not_found("资料库", project_id)
    return library


def library_documents(session: Session, library: Library) -> list[tuple[Document, LibraryDocument]]:
    rows = session.execute(
        select(Document, LibraryDocument)
        .join(LibraryDocument, LibraryDocument.document_id == Document.id)
        .where(
            LibraryDocument.library_id == library.id,
            LibraryDocument.removed_at.is_(None),
            Document.deleted_at.is_(None),
        )
        .order_by(Document.created_at.desc())
    ).all()
    return [(row[0], row[1]) for row in rows]


def document_in_library(session: Session, *, project_id: uuid.UUID, document_id: uuid.UUID) -> Document:
    """取文档并**校验它在这个作品的库里**（跨作品越权在这里拒绝）。"""
    document = session.scalars(select(Document).where(Document.id == document_id)).first()
    if document is None or document.deleted_at is not None:
        raise not_found("文档", document_id)
    library = session.scalars(select(Library).where(Library.project_id == project_id)).first()
    if library is None:
        # 这个作品还没有资料库：对调用方来说等同于"文档不在这里"
        raise ApiError(
            403,
            "DOCUMENT_NOT_IN_LIBRARY",
            "这份文档不在当前作品的资料库里（跨作品访问被拒绝）",
            context={"document_id": str(document_id), "project_id": str(project_id)},
        )
    link = session.scalars(
        select(LibraryDocument).where(
            LibraryDocument.library_id == library.id,
            LibraryDocument.document_id == document_id,
            LibraryDocument.removed_at.is_(None),
        )
    ).first()
    if link is None:
        raise ApiError(
            403,
            "DOCUMENT_NOT_IN_LIBRARY",
            "这份文档不在当前作品的资料库里（跨作品访问被拒绝）",
            context={"document_id": str(document_id), "project_id": str(project_id)},
        )
    return document


def unlink(session: Session, *, project_id: uuid.UUID, document_id: uuid.UUID) -> LibraryDocument:
    """从一个作品的库里移除关联：其它作品仍能读（共享是关联，不是复制）。"""
    library = get_library(session, project_id)
    link = session.scalars(
        select(LibraryDocument).where(
            LibraryDocument.library_id == library.id, LibraryDocument.document_id == document_id
        )
    ).first()
    if link is None or link.removed_at is not None:
        raise not_found("关联", document_id)
    link.removed_at = datetime.now(UTC)
    session.commit()
    session.refresh(link)
    return link


def soft_delete(session: Session, *, project_id: uuid.UUID, document_id: uuid.UUID) -> tuple[Document, list[str]]:
    """软删除文档（30 天可恢复）。返回文档与被解开的关联（删除回执）。"""
    document = document_in_library(session, project_id=project_id, document_id=document_id)
    now = datetime.now(UTC)
    document.deleted_at = now
    document.restore_until = now + timedelta(days=LibraryStats.soft_delete_days)
    document.status = DocumentStatus.deleted
    links = list(session.scalars(select(LibraryDocument).where(LibraryDocument.document_id == document.id)).all())
    affected = [str(link.library_id) for link in links if link.removed_at is None]
    for link in links:
        if link.removed_at is None:
            link.removed_at = now
    session.commit()
    session.refresh(document)
    return document, affected


def restore(session: Session, *, project_id: uuid.UUID, document_id: uuid.UUID) -> Document:
    document = session.scalars(select(Document).where(Document.id == document_id)).first()
    if document is None:
        raise not_found("文档", document_id)
    if document.deleted_at is None:
        return document
    if document.restore_until is not None and document.restore_until < datetime.now(UTC):
        raise ApiError(
            409,
            "DOCUMENT_PURGED",
            "恢复期已过（软删除保留 30 天），这份文档不能再恢复",
            context={"document_id": str(document_id)},
        )
    document.deleted_at = None
    document.restore_until = None
    document.status = DocumentStatus.ready if document.chunk_count > 0 else DocumentStatus.uploaded
    _ensure_link(session, library_id=get_library(session, project_id).id, document_id=document.id)
    session.commit()
    session.refresh(document)
    return document


def purge_expired(session: Session) -> dict[str, Any]:
    """清理到期文档：物理删除并给出删除回执。"""
    now = datetime.now(UTC)
    expired = list(
        session.scalars(select(Document).where(Document.deleted_at.is_not(None), Document.restore_until <= now)).all()
    )
    receipt = [
        {"document_id": str(document.id), "filename": document.filename, "content_hash": document.content_hash}
        for document in expired
    ]
    for document in expired:
        session.delete(document)
    session.commit()
    return {"purged": len(expired), "receipt": receipt}


# ---------------------------------------------------------------- 入库流水线


def ingest_document(
    session: Session,
    *,
    document_id: uuid.UUID,
    data: bytes | None = None,
    path: str | None = None,
    project_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """解析 → 分块 → 向量化。

    `data` 与 `path` 都为空时用库里已存的规范化原文重新分块（例如只换了 embedding 后端）。
    """
    # 行锁：同一份文档同时被入库/重试时串行执行，避免两个事务互相把状态改回 embedding
    document = session.execute(
        select(Document).where(Document.id == document_id).with_for_update()
    ).scalar_one_or_none()
    if document is None:
        raise ValueError(f"文档不存在：{document_id}")
    # 「仅本地」策略：远程向量化在发出请求前拦下（入库与重试都走这里）
    enforce_local_only_embedding(session, project_id=project_id, document_id=document.id)
    if data is None and path:
        candidate = Path(path)
        if candidate.exists():
            data = candidate.read_bytes()
        elif not document.normalized_text.strip():
            _fail(session, document, "原始文件已不在磁盘上（无法重新解析），请重新上传")
            return {"stage": "failed", "reason": "source_missing", "retryable": True}

    if data is not None:
        document.status = DocumentStatus.parsing
        document.stage_note = "解析中"
        session.commit()
        try:
            parsed = parsers.parse_document(document.filename, data)
        except parsers.UnsupportedFormat as exc:
            _fail(session, document, str(exc))
            return {"stage": "failed", "reason": str(exc), "retryable": False}
        document.normalized_text = parsed.text
        document.mime = parsed.mime
        document.text_version += 1
        document.char_count = utf16_len(parsed.text)

    text = document.normalized_text
    if not text.strip():
        _fail(session, document, "解析结果为空（文件可能只有图片或受保护）")
        return {"stage": "failed", "reason": "empty_text", "retryable": False}

    document.status = DocumentStatus.chunking
    document.stage_note = "分块中"
    session.commit()

    version = max(1, document.text_version)
    session.execute(delete(Chunk).where(Chunk.document_id == document.id))
    specs = chunking.split_chunks(text)
    rows: list[Chunk] = []
    for spec in specs:
        rows.append(
            Chunk(
                document_id=document.id,
                version=version,
                index=spec.index,
                start=spec.start,
                end=spec.end,
                text=spec.text,
                text_hash=spec.text_hash,
            )
        )
    session.add_all(rows)
    session.flush()

    document.status = DocumentStatus.embedding
    document.stage_note = f"向量化中（{len(rows)} 块）"
    document.chunk_count = len(rows)
    session.commit()

    signature = embedding.model_signature()
    embedded = 0
    try:
        for offset in range(0, len(rows), EMBED_BATCH):
            batch = rows[offset : offset + EMBED_BATCH]
            result = embedding.embed_texts([row.text for row in batch])
            for row, vector in zip(batch, result.vectors, strict=True):
                row.embedding = vector
                row.embedding_model = signature
            session.flush()
            embedded += len(batch)
            document.stage_note = f"向量化中（{embedded}/{len(rows)}）"
            session.commit()
    except embedding.EmbeddingUnavailable as exc:
        _fail(session, document, str(exc))
        return {
            "stage": "failed",
            "reason": str(exc),
            "retryable": True,
            "chunks": len(rows),
        }

    document.status = DocumentStatus.ready
    document.stage_note = "就绪"
    document.error = ""
    document.embedding_model = signature
    session.commit()

    # 收尾自检：确认状态真的落定、向量真的写进去了。
    # 之前的偶发现象是"返回 ready，但库里还停在 embedding、embedding 全为空"——
    # 与其让它静默变成"检索不到"，不如报失败让任务重试（jobs 有 attempts/max_attempts）。
    session.refresh(document)
    embedded = session.execute(
        select(func.count(Chunk.id)).where(Chunk.document_id == document.id, Chunk.embedding.is_not(None))
    ).scalar_one()
    if document.status != DocumentStatus.ready or int(embedded) != len(rows):
        raise RuntimeError(
            f"入库收尾自检失败：status={document.status}，已向量化 {embedded}/{len(rows)} 块；"
            "可能有并发入库或写入被回滚，已交给任务重试"
        )
    return {"stage": "ready", "chunks": len(rows), "chars": document.char_count, "text_version": version}


def _fail(session: Session, document: Document, message: str) -> None:
    document.status = DocumentStatus.failed
    document.error = message[:1000]
    document.stage_note = "失败"
    session.commit()


def reindex_document(session: Session, *, project_id: uuid.UUID, document_id: uuid.UUID) -> tuple[str, bool]:
    """重建索引：重新解析/分块/向量化（换模型或索引损坏时用）。"""
    document = document_in_library(session, project_id=project_id, document_id=document_id)
    enforce_local_only_embedding(session, project_id=project_id)
    document.status = DocumentStatus.uploaded
    document.stage_note = "等待重建"
    session.commit()
    return _enqueue_ingest(session, document, project_id=project_id, reindex=True)


def handle_ingest_job(session: Session, job: Any) -> dict[str, Any]:
    """`jobs` 里 `ingest_document` 的 handler。"""
    payload = job.payload or {}
    document_id = payload.get("document_id") or job.target_id
    if not document_id:
        raise ValueError("入库任务缺少 document_id")
    project_id = payload.get("project_id")
    return ingest_document(
        session,
        document_id=uuid.UUID(str(document_id)),
        path=str(payload["path"]) if payload.get("path") else None,
        project_id=uuid.UUID(str(project_id)) if project_id else None,
    )


def handle_cleanup_job(session: Session, job: Any) -> dict[str, Any]:
    """`jobs` 里 `cleanup_documents` 的 handler：清到期软删除文档。"""
    _ = job
    result = purge_expired(session)
    return {"stage": "purged", **result}


__all__ = [
    "EMBED_BATCH",
    "UploadResult",
    "content_hash_bytes",
    "document_in_library",
    "document_projects",
    "enforce_local_only_embedding",
    "ensure_library",
    "get_library",
    "handle_cleanup_job",
    "handle_ingest_job",
    "ingest_document",
    "library_documents",
    "library_stats",
    "purge_expired",
    "reindex_document",
    "restore",
    "soft_delete",
    "unlink",
    "upload_document",
    "upload_path",
    "upload_path_for",
]
