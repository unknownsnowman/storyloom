"""资料域路由：上传 / 列表 / 检索 / 阅读 / 引用 / 软删除。

上传接口收**原始字节**（`Content-Type: application/octet-stream`，文件名走 `?filename=`），
不是 multipart：本机离线环境装不了 `python-multipart`，而原始字节上传同样能流式读
（`request.stream()` 分块读、边读边累加、超限立刻 413），桌面端也更好发。
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from wenmo.api.deps import SessionDep
from wenmo.api.schemas.references import (
    CitationCreate,
    CitationOut,
    CitationVerifyOut,
    DeleteReceiptOut,
    DocumentOut,
    EmbeddingStatusOut,
    LibraryOut,
    SearchOut,
    UploadOut,
    WindowOut,
)
from wenmo.core.errors import ApiError, not_found
from wenmo.references import documents as document_service
from wenmo.references import embedding as embedding_service
from wenmo.references import reader as reader_service
from wenmo.references import search as search_service
from wenmo.storage.models.references import Document, LibraryDocument

router = APIRouter(tags=["references"])

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
READ_CHUNK = 1024 * 1024


def _uuid(raw: str, *, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ApiError(422, "INVALID_ID", f"{kind} id 不是合法 UUID", context={"id": raw}) from exc


def document_out(document: Document, *, link: LibraryDocument | None = None, deduped: bool = False) -> DocumentOut:
    return DocumentOut(
        id=str(document.id),
        filename=document.filename,
        mime=document.mime,
        size_bytes=document.size_bytes,
        status=document.status,
        stage_note=document.stage_note,
        error=document.error,
        char_count=document.char_count,
        chunk_count=document.chunk_count,
        embedding_model=document.embedding_model,
        text_version=document.text_version,
        created_at=document.created_at.isoformat(),
        deleted_at=document.deleted_at.isoformat() if document.deleted_at else None,
        restore_until=document.restore_until.isoformat() if document.restore_until else None,
        link_id=str(link.id) if link is not None else None,
        deduped=deduped,
    )


async def _read_upload(request: Request) -> bytes:
    """流式读请求体：边读边累计，超过上限立刻拒绝（不把超大文件读进内存）。"""
    chunks: list[bytes] = []
    total = 0
    async for piece in _iter_body(request):
        total += len(piece)
        if total > MAX_UPLOAD_BYTES:
            raise ApiError(
                413,
                "UPLOAD_TOO_LARGE",
                f"单个文件上限 {MAX_UPLOAD_BYTES // (1024 * 1024)} MB",
                context={"limit": MAX_UPLOAD_BYTES},
            )
        chunks.append(piece)
    return b"".join(chunks)


async def _iter_body(request: Request) -> AsyncIterator[bytes]:
    async for piece in request.stream():
        if piece:
            yield piece


@router.get("/projects/{project_id}/library", response_model=LibraryOut)
def get_library(project_id: str, session: SessionDep) -> LibraryOut:
    project_uuid = _uuid(project_id, kind="作品")
    library = document_service.ensure_library(session, project_uuid)
    return LibraryOut(**document_service.library_stats(session, library))


@router.post("/projects/{project_id}/documents", response_model=UploadOut, status_code=201)
async def upload_document(
    project_id: str,
    session: SessionDep,
    request: Request,
    filename: str = Query(min_length=1, description="原始文件名（决定用哪个解析器）"),
) -> UploadOut:
    project_uuid = _uuid(project_id, kind="作品")
    data = await _read_upload(request)
    result = document_service.upload_document(
        session,
        project_id=project_uuid,
        filename=filename,
        data=data,
    )
    return UploadOut(
        document=document_out(result.document, link=result.link, deduped=result.deduped),
        job_id=result.job_id,
        job_created=result.job_created,
    )


@router.get("/projects/{project_id}/documents", response_model=list[DocumentOut])
def list_documents(project_id: str, session: SessionDep) -> list[DocumentOut]:
    library = document_service.ensure_library(session, _uuid(project_id, kind="作品"))
    return [
        document_out(document, link=link) for document, link in document_service.library_documents(session, library)
    ]


@router.get("/documents/{document_id}", response_model=DocumentOut)
def get_document(document_id: str, session: SessionDep) -> DocumentOut:
    document = session.scalars(select(Document).where(Document.id == _uuid(document_id, kind="文档"))).first()
    if document is None:
        raise not_found("文档", document_id)
    return document_out(document)


@router.delete("/projects/{project_id}/documents/{document_id}", response_model=DeleteReceiptOut)
def delete_document(project_id: str, document_id: str, session: SessionDep) -> DeleteReceiptOut:
    document, affected = document_service.soft_delete(
        session,
        project_id=_uuid(project_id, kind="作品"),
        document_id=_uuid(document_id, kind="文档"),
    )
    return DeleteReceiptOut(
        document_id=str(document.id),
        filename=document.filename,
        restore_until=document.restore_until.isoformat() if document.restore_until else None,
        affected_libraries=affected,
    )


@router.post("/projects/{project_id}/documents/{document_id}/restore", response_model=DocumentOut)
def restore_document(project_id: str, document_id: str, session: SessionDep) -> DocumentOut:
    document = document_service.restore(
        session,
        project_id=_uuid(project_id, kind="作品"),
        document_id=_uuid(document_id, kind="文档"),
    )
    return document_out(document)


@router.delete("/projects/{project_id}/documents/{document_id}/link", response_model=DocumentOut)
def unlink_document(project_id: str, document_id: str, session: SessionDep) -> DocumentOut:
    """只解开这个作品与文档的关联：其它共享它的作品仍可读。"""
    link = document_service.unlink(
        session,
        project_id=_uuid(project_id, kind="作品"),
        document_id=_uuid(document_id, kind="文档"),
    )
    document = session.scalars(select(Document).where(Document.id == link.document_id)).first()
    assert document is not None
    return document_out(document)


@router.get("/settings/embedding", response_model=EmbeddingStatusOut)
def embedding_status(deep: bool = Query(default=False)) -> EmbeddingStatusOut:
    """向量化配置与可用性。

    默认**快速探测**（依赖能否导入、模型目录能否解析），不加载权重；
    `?deep=true` 才真正加载模型自检（约十几秒），用于"配置完点一下确认"。
    """
    return EmbeddingStatusOut(**embedding_service.status(deep=deep).to_dict())


@router.post("/projects/{project_id}/documents/{document_id}/reindex", response_model=UploadOut)
def reindex_document(project_id: str, document_id: str, session: SessionDep) -> UploadOut:
    """重建索引：换过向量模型、或索引损坏时用。"""
    project_uuid = _uuid(project_id, kind="作品")
    job_id, created = document_service.reindex_document(
        session, project_id=project_uuid, document_id=_uuid(document_id, kind="文档")
    )
    document = session.scalars(select(Document).where(Document.id == _uuid(document_id, kind="文档"))).first()
    assert document is not None
    return UploadOut(document=document_out(document), job_id=job_id, job_created=created)


@router.get("/projects/{project_id}/search", response_model=SearchOut)
def search_documents(
    project_id: str,
    session: SessionDep,
    q: str = Query(min_length=1),
    top_k: int = Query(default=search_service.DEFAULT_TOP_K, ge=1, le=30),
) -> SearchOut:
    result = search_service.search(session, project_id=_uuid(project_id, kind="作品"), query=q, top_k=top_k)
    return SearchOut(**result.to_dict())


@router.get("/projects/{project_id}/documents/{document_id}/read", response_model=WindowOut)
def read_document(
    project_id: str,
    document_id: str,
    session: SessionDep,
    start: int = Query(default=0, ge=0),
    end: int | None = Query(default=None, ge=0),
    size: int = Query(default=reader_service.WINDOW_CHARS, ge=200),
) -> WindowOut:
    window = reader_service.read_window(
        session,
        project_id=_uuid(project_id, kind="作品"),
        document_id=_uuid(document_id, kind="文档"),
        start=start,
        end=end,
        size=size,
    )
    return WindowOut(**window.to_dict())


@router.post("/citations", response_model=CitationOut, status_code=201)
def create_citation(payload: CitationCreate, session: SessionDep) -> CitationOut:
    chapter_id = _uuid(payload.chapter_id, kind="章节")
    project_id = _chapter_project(session, chapter_id)
    citation = reader_service.create_citation(
        session,
        project_id=project_id,
        chapter_id=chapter_id,
        document_id=_uuid(payload.document_id, kind="文档"),
        chunk_id=_uuid(payload.chunk_id, kind="分块") if payload.chunk_id else None,
        start=payload.start,
        end=payload.end,
        note=payload.note,
        chapter_start=payload.chapter_start,
        chapter_end=payload.chapter_end,
    )
    document = session.scalars(select(Document).where(Document.id == citation.document_id)).first()
    return CitationOut(
        id=str(citation.id),
        chapter_id=str(citation.chapter_id),
        revision=citation.revision,
        document_id=str(citation.document_id),
        filename=document.filename if document is not None else "",
        chunk_id=str(citation.chunk_id) if citation.chunk_id else None,
        start=citation.start,
        end=citation.end,
        chapter_start=citation.chapter_start,
        chapter_end=citation.chapter_end,
        note=citation.note,
        created_at=citation.created_at.isoformat(),
    )


@router.get("/citations/{citation_id}/verify", response_model=CitationVerifyOut)
def verify_citation(citation_id: str, session: SessionDep) -> CitationVerifyOut:
    result = reader_service.verify(session, citation_id=_uuid(citation_id, kind="引用"))
    return CitationVerifyOut(**result)


@router.get("/projects/{project_id}/citations", response_model=list[CitationOut])
def list_citations(project_id: str, session: SessionDep) -> list[CitationOut]:
    rows = reader_service.list_citations(session, project_id=_uuid(project_id, kind="作品"))
    return [CitationOut(**row) for row in rows]


def _chapter_project(session: SessionDep, chapter_id: uuid.UUID) -> uuid.UUID:
    from wenmo.storage.models.writing import Chapter

    row = session.scalars(select(Chapter.project_id).where(Chapter.id == chapter_id)).first()
    if row is None:
        raise not_found("章节", chapter_id)
    return row


__all__ = ["document_out", "router"]
