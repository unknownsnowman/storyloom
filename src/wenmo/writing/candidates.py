"""改稿候选（W1 的核心）。

一条候选 = 目标章节 + 基础修订 + 选区（可选）+ 替换文本 + 应用后的全文。
候选**不直接写正文**：作者在编辑器里看差异，确认后才落成新的不可变修订。

关键判定（对应 W1 验收「并发修改不能被旧候选覆盖」）：

- 生成时记录 `base_revision`；确认那一刻在**同一个事务**里锁章行，
  若 `chapters.current_revision != base_revision` → 409 `CANDIDATE_STALE`，
  并在 `context` 里带上三方差异所需的版本号，**一个字都不写**
- 同一候选重复确认 → 返回**同一个** `applied_revision`（幂等）
- 「手动合入」= 把作者改过的全文写回候选，再走同一条确认路径
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import (
    ApiError,
    candidate_not_applicable,
    candidate_not_found,
    candidate_stale,
    not_found,
    selection_invalid,
)
from wenmo.core.text import count_words, utf16_len, utf16_slice
from wenmo.storage.models.candidates import CandidateKind, CandidateStatus, ChapterCandidate
from wenmo.storage.models.writing import Chapter
from wenmo.writing import chapters as chapter_service
from wenmo.writing import diff as diff_service

CHANGE_PREVIEW_CHARS = 600


@dataclass(frozen=True)
class ApplyOutcome:
    candidate: ChapterCandidate
    chapter: Chapter
    revision: int
    already_applied: bool


def propose(
    session: Session,
    *,
    chapter_id: uuid.UUID,
    base_revision: int,
    content: str | None = None,
    replacement: str | None = None,
    selection_start: int | None = None,
    selection_end: int | None = None,
    run_id: uuid.UUID | None = None,
    title: str = "",
    note: str = "",
    origin: str = "agent",
) -> ChapterCandidate:
    """登记一条候选。整章替换与选区替换二选一。

    - 整章：`content` 必填，`selection_*` 为空
    - 选区：`replacement` + `selection_start/end` 必填，服务端算出应用后的全文
    """
    chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
    if chapter is None:
        raise not_found("章节", chapter_id)
    if base_revision < 0:
        raise ApiError(422, "INVALID_BASE_REVISION", "base_revision 不能为负")
    if run_id is not None:
        _require_run(session, run_id)

    base_content = chapter_service.revision_content(session, chapter_id=chapter_id, revision=base_revision)
    length = utf16_len(base_content)

    if selection_start is not None or selection_end is not None:
        if selection_start is None or selection_end is None:
            raise selection_invalid(
                reason="选区的起点与终点必须同时给出", start=selection_start or 0, end=selection_end or 0, length=length
            )
        if replacement is None:
            raise selection_invalid(
                reason="选区模式必须给出替换文本", start=selection_start, end=selection_end, length=length
            )
        if not 0 <= selection_start <= selection_end <= length:
            raise selection_invalid(
                reason="选区超出当前正文范围", start=selection_start, end=selection_end, length=length
            )
        kind = CandidateKind.replace_selection
        original = utf16_slice(base_content, selection_start, selection_end)
        new_content = (
            base_content[: _char_index(base_content, selection_start)]
            + replacement
            + _tail(base_content, selection_end)
        )
        candidate = ChapterCandidate(
            chapter_id=chapter_id,
            run_id=run_id,
            base_revision=base_revision,
            kind=kind,
            selection_start=selection_start,
            selection_end=selection_end,
            replacement=replacement,
            content=new_content,
            title=title,
            note=note or (f"选区（{selection_start}–{selection_end}）替换：{_ellipsis(original)}" if original else ""),
            origin=origin,
            status=CandidateStatus.proposed,
        )
    else:
        if content is None or not content.strip():
            raise ApiError(422, "CANDIDATE_EMPTY", "候选正文不能为空")
        candidate = ChapterCandidate(
            chapter_id=chapter_id,
            run_id=run_id,
            base_revision=base_revision,
            kind=CandidateKind.replace_whole,
            selection_start=None,
            selection_end=None,
            replacement=content,
            content=content,
            title=title,
            note=note,
            origin=origin,
            status=CandidateStatus.proposed,
        )

    session.add(candidate)
    session.commit()
    session.refresh(candidate)
    return candidate


def get_candidate(session: Session, candidate_id: uuid.UUID) -> ChapterCandidate:
    candidate = session.scalars(select(ChapterCandidate).where(ChapterCandidate.id == candidate_id)).first()
    if candidate is None:
        raise candidate_not_found(candidate_id)
    return candidate


def list_candidates(session: Session, *, chapter_id: uuid.UUID) -> list[ChapterCandidate]:
    return list(
        session.scalars(
            select(ChapterCandidate)
            .where(ChapterCandidate.chapter_id == chapter_id)
            .order_by(ChapterCandidate.created_at.desc())
        ).all()
    )


def view(session: Session, candidate: ChapterCandidate) -> dict[str, Any]:
    """给界面用的完整视图：三方文本 + 差异 + 过期标记。"""
    chapter = session.scalars(select(Chapter).where(Chapter.id == candidate.chapter_id)).first()
    if chapter is None:
        raise not_found("章节", candidate.chapter_id)
    base_content = chapter_service.revision_content(
        session, chapter_id=candidate.chapter_id, revision=candidate.base_revision
    )
    current_content = chapter_service.revision_content(
        session, chapter_id=candidate.chapter_id, revision=chapter.current_revision
    )
    stale = (
        candidate.status in {CandidateStatus.proposed, CandidateStatus.stale}
        and chapter.current_revision != candidate.base_revision
    )
    return {
        "id": str(candidate.id),
        "chapter_id": str(candidate.chapter_id),
        # 目标显示统一：候选卡、预览、确认界面都要能说清"这是哪一章的候选"
        "chapter_title": chapter.title,
        "run_id": str(candidate.run_id) if candidate.run_id else None,
        "kind": candidate.kind,
        "status": CandidateStatus.stale if stale else candidate.status,
        "base_revision": candidate.base_revision,
        "current_revision": chapter.current_revision,
        "selection_start": candidate.selection_start,
        "selection_end": candidate.selection_end,
        "title": candidate.title,
        "note": candidate.note,
        "origin": candidate.origin,
        "applied_revision": candidate.applied_revision,
        "created_at": candidate.created_at.isoformat(),
        "word_count_before": count_words(base_content),
        "word_count_after": count_words(candidate.content),
        "word_count_current": count_words(current_content),
        "stale": stale,
        "can_apply": candidate.status == CandidateStatus.proposed and not stale,
        "base_content": base_content,
        "current_content": current_content,
        "candidate_content": candidate.content,
        "diff": diff_service.diff_payload(base_content, candidate.content),
        "three_way": diff_service.three_way(base_content, current_content, candidate.content),
    }


def apply(
    session: Session,
    *,
    candidate_id: uuid.UUID,
    expected_chapter_revision: int | None = None,
    created_by: str = "agent",
) -> ApplyOutcome:
    """确认候选：在同一事务里写正文 + 改候选状态。

    `expected_chapter_revision` 是客户端看到的章节修订号（可选但推荐）；
    它与候选的 `base_revision` 都会参与过期判断。
    """
    candidate = get_candidate(session, candidate_id)
    chapter = chapter_service.lock_chapter(session, candidate.chapter_id)

    if candidate.status == CandidateStatus.applied:
        # 重复确认：返回同一个提交结果，不再写一版
        session.rollback()
        return ApplyOutcome(
            candidate=candidate,
            chapter=chapter,
            revision=int(candidate.applied_revision or chapter.current_revision),
            already_applied=True,
        )
    if candidate.status != CandidateStatus.proposed:
        raise candidate_not_applicable(status=candidate.status)

    if expected_chapter_revision is not None and expected_chapter_revision != candidate.base_revision:
        raise candidate_stale(base_revision=candidate.base_revision, current_revision=chapter.current_revision)
    if chapter.current_revision != candidate.base_revision:
        candidate.status = CandidateStatus.stale
        session.commit()
        raise candidate_stale(base_revision=candidate.base_revision, current_revision=chapter.current_revision)

    formats = None
    start, end = candidate.selection_start, candidate.selection_end
    if start is not None and end is not None and chapter.current_revision:
        old = chapter_service.get_revision(session, chapter_id=chapter.id, revision=chapter.current_revision)
        if old.content != candidate.content:
            shift = utf16_len(candidate.content) - utf16_len(old.content)
            formats = []
            for span in old.formats or ():
                if chapter_service.is_paragraph_format(span):
                    continue
                if span["start"] < start:
                    formats.append({**span, "end": min(span["end"], start)})
                if span["end"] > end:
                    formats.append({**span, "start": max(span["start"], end) + shift, "end": span["end"] + shift})

            formats.extend(chapter_service.remap_paragraph_formats(old, candidate.content))

    revision = chapter_service.append_revision(
        session, chapter=chapter, content=candidate.content, created_by=created_by, formats=formats
    )
    candidate.status = CandidateStatus.applied
    candidate.applied_revision = revision.revision
    candidate.applied_at = datetime.now(UTC)
    session.commit()
    session.refresh(candidate)
    session.refresh(chapter)
    session.refresh(revision)
    return ApplyOutcome(candidate=candidate, chapter=chapter, revision=revision.revision, already_applied=False)


def reject(session: Session, *, candidate_id: uuid.UUID) -> ChapterCandidate:
    candidate = get_candidate(session, candidate_id)
    if candidate.status == CandidateStatus.applied:
        raise candidate_not_applicable(status=candidate.status)
    candidate.status = CandidateStatus.rejected
    session.commit()
    session.refresh(candidate)
    return candidate


def merge(session: Session, *, candidate_id: uuid.UUID, content: str) -> ChapterCandidate:
    """手动合入：作者自己改好的全文覆盖候选，之后仍走确认路径。"""
    candidate = get_candidate(session, candidate_id)
    if candidate.status == CandidateStatus.applied:
        raise candidate_not_applicable(status=candidate.status)
    if not content.strip():
        raise ApiError(422, "CANDIDATE_EMPTY", "合入后的正文不能为空")
    chapter = session.scalars(select(Chapter).where(Chapter.id == candidate.chapter_id)).first()
    if chapter is None:
        raise not_found("章节", candidate.chapter_id)
    candidate.content = content
    candidate.kind = CandidateKind.replace_whole
    candidate.selection_start = None
    candidate.selection_end = None
    candidate.replacement = content
    # 手动合入 = 作者已经对着**当前正文**解决过冲突，所以基线前移到当前修订
    candidate.base_revision = chapter.current_revision
    candidate.status = CandidateStatus.proposed
    session.commit()
    session.refresh(candidate)
    return candidate


def display_payload(candidate: ChapterCandidate) -> dict[str, Any]:
    """工具卡片用的精简载荷（正文只给预览，避免把整章塞进对话流）。"""
    return {
        "kind": "diff",
        "label": "改稿候选",
        "target": "candidate",
        "candidate_id": str(candidate.id),
        "chapter_id": str(candidate.chapter_id),
        "base_revision": candidate.base_revision,
        "title": candidate.title,
        "selection_start": candidate.selection_start,
        "selection_end": candidate.selection_end,
        "word_count": count_words(candidate.content),
        "preview": _ellipsis(candidate.content, CHANGE_PREVIEW_CHARS),
    }


def _require_run(session: Session, run_id: uuid.UUID) -> None:
    from wenmo.storage.models.agent import AgentRun

    exists = session.scalars(select(AgentRun.id).where(AgentRun.id == run_id)).first()
    if exists is None:
        raise not_found("运行记录", run_id)


def _char_index(text: str, utf16_offset: int) -> int:
    """UTF-16 偏移 → Python 字符下标（用于切片拼接）。"""
    if utf16_offset <= 0:
        return 0
    offset = 0
    for index, char in enumerate(text):
        width = 2 if ord(char) > 0xFFFF else 1
        if offset + width > utf16_offset:
            return index
        offset += width
        if offset == utf16_offset:
            return index + 1
    return len(text)


def _tail(text: str, utf16_offset: int) -> str:
    return text[_char_index(text, utf16_offset) :]


def _ellipsis(text: str, limit: int = 60) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[:limit] + "…"


__all__ = [
    "ApplyOutcome",
    "apply",
    "display_payload",
    "get_candidate",
    "list_candidates",
    "merge",
    "propose",
    "reject",
    "view",
]
