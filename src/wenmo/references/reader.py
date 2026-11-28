"""资料阅读与引用（W4-4）。

两件事：

1. **窗口化续读**：`read_window()` 按 UTF-16 区间取一段（默认 1200 字），
   返回窗口边界、命中区间与相邻窗口的偏移——界面据此"上一个/下一个窗口"翻页，
   不需要把整篇文档塞进内存或界面
2. **引用四元组**：`(document_id, chunk_id, revision, start, end, excerpt_hash)`；
   `verify()` 重新核对"正文这一点还是当年那段话吗"与"分块里还找得到吗"

引用校验失败要能说清是哪一半失效：正文改了 vs 来源撤回。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import ApiError, not_found
from wenmo.core.text import excerpt_hash, utf16_len, utf16_slice
from wenmo.references import documents as document_service
from wenmo.storage.models.references import Chunk, Citation, Document, LibraryDocument
from wenmo.storage.models.writing import Chapter
from wenmo.writing import structure as structure_service

WINDOW_CHARS = 1200
WINDOW_MAX = 6000


@dataclass(frozen=True)
class TextWindow:
    document_id: str
    total_length: int
    window_start: int
    window_end: int
    text: str
    highlight: tuple[int, int] | None = None
    prev_start: int | None = None
    next_start: int | None = None
    chunk_bounds: tuple[int, int] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "total_length": self.total_length,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "text": self.text,
            "highlight": list(self.highlight) if self.highlight else None,
            "prev_start": self.prev_start,
            "next_start": self.next_start,
            "chunk_bounds": list(self.chunk_bounds) if self.chunk_bounds else None,
        }


def read_window(
    session: Session,
    *,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    start: int = 0,
    end: int | None = None,
    size: int = WINDOW_CHARS,
) -> TextWindow:
    """取文档的一段窗口（越权在 `document_in_library` 里拒绝）。"""
    document = document_service.document_in_library(session, project_id=project_id, document_id=document_id)
    content = document.normalized_text
    total = utf16_len(content)
    window_size = max(200, min(WINDOW_MAX, size))

    target_start = max(0, min(start, max(0, total - 1)))
    target_end = end if end is not None else target_start + window_size
    target_end = max(target_start, min(target_end, total))

    win_start = max(0, target_start - window_size // 4)
    win_end = min(total, max(target_end + window_size // 4, win_start + window_size))
    text = utf16_slice(content, win_start, win_end)

    chunk_bounds = _chunk_bounds(session, document.id, target_start)
    prev_start = max(0, win_start - window_size) if win_start > 0 else None
    next_start = win_end if win_end < total else None
    highlight = (max(target_start, win_start), min(target_end, win_end)) if target_end > target_start else None
    return TextWindow(
        document_id=str(document.id),
        total_length=total,
        window_start=win_start,
        window_end=win_end,
        text=text,
        highlight=highlight,
        prev_start=prev_start,
        next_start=next_start,
        chunk_bounds=chunk_bounds,
    )


def _chunk_bounds(session: Session, document_id: uuid.UUID, position: int) -> tuple[int, int] | None:
    chunk = session.scalars(
        select(Chunk)
        .where(Chunk.document_id == document_id, Chunk.start <= position, Chunk.end >= position)
        .order_by(Chunk.index)
    ).first()
    if chunk is None:
        return None
    return (chunk.start, chunk.end)


# ---------------------------------------------------------------- 引用


def create_citation(
    session: Session,
    *,
    project_id: uuid.UUID,
    chapter_id: uuid.UUID,
    document_id: uuid.UUID,
    chunk_id: uuid.UUID | None = None,
    start: int | None = None,
    end: int | None = None,
    note: str = "",
    chapter_start: int | None = None,
    chapter_end: int | None = None,
) -> Citation:
    """登记一条引用：默认用所选分块的区间，也允许指定文档内的绝对区间。

    可选给正文锚点（`chapter_start/chapter_end`）：正文里的行内标记只能按它画，
    因为来源偏移与章节偏移是两个坐标系，混用会标错位置。
    """
    document = document_service.document_in_library(session, project_id=project_id, document_id=document_id)
    chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
    if chapter is None:
        raise not_found("章节", chapter_id)
    if chapter.project_id != project_id:
        raise ApiError(
            403,
            "CHAPTER_NOT_IN_PROJECT",
            "这一章不属于该作品",
            context={"chapter_id": str(chapter_id), "project_id": str(project_id)},
        )

    chunk: Chunk | None = None
    if chunk_id is not None:
        chunk = session.scalars(select(Chunk).where(Chunk.id == chunk_id, Chunk.document_id == document.id)).first()
        if chunk is None:
            raise not_found("分块", chunk_id)

    if start is None or end is None:
        if chunk is None:
            raise ApiError(422, "CITATION_RANGE_MISSING", "要么给分块，要么给文档内的区间")
        start, end = chunk.start, chunk.end
    if start >= end:
        raise ApiError(422, "CITATION_RANGE_INVALID", "引用区间为空")

    total = utf16_len(document.normalized_text)
    if start < 0 or end > total:
        raise ApiError(
            422,
            "CITATION_RANGE_INVALID",
            "引用区间超出文档范围",
            context={"start": start, "end": end, "length": total},
        )

    if (chapter_start is None) != (chapter_end is None):
        raise ApiError(422, "CITATION_ANCHOR_INVALID", "正文锚点要给就成对给（start 与 end）")
    if chapter_start is not None:
        chapter_text = structure_service.get_chapter_node(session, chapter_id).content
        chapter_length = utf16_len(chapter_text)
        if chapter_start < 0 or chapter_end is None or chapter_end > chapter_length or chapter_start >= chapter_end:
            raise ApiError(
                422,
                "CITATION_ANCHOR_INVALID",
                "正文锚点超出当前正文范围",
                context={"start": chapter_start, "end": chapter_end, "length": chapter_length},
            )

    excerpt = utf16_slice(document.normalized_text, start, end)
    citation = Citation(
        project_id=project_id,
        chapter_id=chapter_id,
        revision=chapter.current_revision,
        document_id=document.id,
        chunk_id=chunk.id if chunk is not None else None,
        start=start,
        end=end,
        chapter_start=chapter_start,
        chapter_end=chapter_end,
        excerpt_hash=excerpt_hash(excerpt),
        note=note,
    )
    session.add(citation)
    session.commit()
    session.refresh(citation)
    return citation


def verify(session: Session, *, citation_id: uuid.UUID) -> dict[str, Any]:
    """核对引用：来源是否还在、区间是否还指向同一段话。"""
    citation = session.scalars(select(Citation).where(Citation.id == citation_id)).first()
    if citation is None:
        raise not_found("引用", citation_id)

    document = session.scalars(select(Document).where(Document.id == citation.document_id)).first()
    if document is None:
        return {"ok": False, "reason": "document_missing", "message": "来源文档已被删除"}
    library_link = session.scalars(
        select(LibraryDocument).where(
            LibraryDocument.document_id == document.id,
            LibraryDocument.removed_at.is_(None),
        )
    ).first()
    if library_link is None:
        return {"ok": False, "reason": "source_withdrawn", "message": "来源已从资料库撤回"}
    if document.deleted_at is not None:
        return {"ok": False, "reason": "source_withdrawn", "message": "来源文档已被删除（30 天内可恢复）"}

    excerpt = utf16_slice(document.normalized_text, citation.start, citation.end)
    if not excerpt or excerpt_hash(excerpt) != citation.excerpt_hash:
        return {"ok": False, "reason": "excerpt_changed", "message": "来源原文已变，引用不再指向同一段话"}

    return {
        "ok": True,
        "reason": "ok",
        "message": "引用有效",
        "excerpt": excerpt,
        "document_id": str(document.id),
        "filename": document.filename,
        "start": citation.start,
        "end": citation.end,
    }


def list_citations(session: Session, *, project_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(Citation).where(Citation.project_id == project_id).order_by(Citation.created_at.desc())
    ).all()
    payload: list[dict[str, Any]] = []
    for row in rows:
        document = session.scalars(select(Document).where(Document.id == row.document_id)).first()
        payload.append(
            {
                "id": str(row.id),
                "chapter_id": str(row.chapter_id),
                "revision": row.revision,
                "document_id": str(row.document_id),
                "filename": document.filename if document is not None else "",
                "chunk_id": str(row.chunk_id) if row.chunk_id else None,
                "start": row.start,
                "end": row.end,
                "chapter_start": row.chapter_start,
                "chapter_end": row.chapter_end,
                "note": row.note,
                "created_at": row.created_at.isoformat(),
            }
        )
    return payload


__all__ = [
    "WINDOW_CHARS",
    "TextWindow",
    "create_citation",
    "list_citations",
    "read_window",
    "verify",
]
