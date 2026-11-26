"""章节正文写入（不可变修订 / 乐观并发 / 恢复旧稿 / 定稿）。

规则：

1. 正文**只**写进 `chapter_revisions`，同一 `(chapter_id, revision)` 唯一；
   `chapters.current_revision` 只是指针
2. 每次写入在事务内新增一条 revision 并移动指针
3. 写入必须带 `expected_revision`（客户端看到的版本号）：
   - 一致 → 新版本 = expected + 1
   - 不一致 → 409 `STALE_REVISION`，**一个字都不写**
4. **恢复旧稿不是回退**：把旧版内容再写一次，产生**新修订**（历史不可改写）
5. 定稿只是把 `status` 置 `final` 并记下 `finalized_revision`，不改正文

并发安全靠 `SELECT ... FOR UPDATE` 锁章行：两个请求带同一个 `expected_revision`
同时到达时，后拿到锁的那个会读到最新 `current_revision` 后判定过期。

`_apply_write` / `_lock_chapter` 是**不提交**的内部件：改稿候选的确认要把
"正文修订"与"候选状态"放进同一个事务（W1），所以提交由外层控制。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import ApiError, not_found, stale_revision
from wenmo.core.text import content_hash, count_words
from wenmo.storage.models.writing import Chapter, ChapterRevision

CHAPTER_STATUS_DRAFT = "draft"
CHAPTER_STATUS_FINAL = "final"


@dataclass(frozen=True)
class WriteOutcome:
    """一次成功写入的结果：新版本 + 刷新后的章行。"""

    chapter: Chapter
    revision: ChapterRevision


def lock_chapter(session: Session, chapter_id: uuid.UUID) -> Chapter:
    """取章行并加行锁（并发写的互斥点）。"""
    chapter = session.execute(select(Chapter).where(Chapter.id == chapter_id).with_for_update()).scalar_one_or_none()
    if chapter is None:
        raise not_found("章节", chapter_id)
    return chapter


def append_revision(session: Session, *, chapter: Chapter, content: str, created_by: str = "user") -> ChapterRevision:
    """在已锁定的章行上追加一版正文（不提交，由外层决定事务边界）。"""
    new_revision = chapter.current_revision + 1
    revision = ChapterRevision(
        chapter_id=chapter.id,
        revision=new_revision,
        content=content,
        content_hash=content_hash(content),
        word_count=count_words(content),
        created_by=created_by,
    )
    session.add(revision)
    chapter.current_revision = new_revision
    session.flush()
    return revision


def write_content(
    session: Session,
    *,
    chapter_id: uuid.UUID,
    content: str,
    expected_revision: int,
    created_by: str = "user",
) -> WriteOutcome:
    chapter = lock_chapter(session, chapter_id)
    if chapter.current_revision != expected_revision:
        raise stale_revision(expected=expected_revision, current=chapter.current_revision)

    revision = append_revision(session, chapter=chapter, content=content, created_by=created_by)
    session.commit()
    session.refresh(revision)
    session.refresh(chapter)
    return WriteOutcome(chapter=chapter, revision=revision)


def restore_revision(
    session: Session,
    *,
    chapter_id: uuid.UUID,
    revision: int,
    expected_revision: int,
    created_by: str = "restore",
) -> WriteOutcome:
    """恢复旧稿：把旧版内容作为**新修订**写回（历史保持不可变）。"""
    old = get_revision(session, chapter_id=chapter_id, revision=revision)
    return write_content(
        session,
        chapter_id=chapter_id,
        content=old.content,
        expected_revision=expected_revision,
        created_by=created_by,
    )


def get_revision(session: Session, *, chapter_id: uuid.UUID, revision: int) -> ChapterRevision:
    row = session.scalars(
        select(ChapterRevision).where(
            ChapterRevision.chapter_id == chapter_id,
            ChapterRevision.revision == revision,
        )
    ).first()
    if row is None:
        raise ApiError(
            404,
            "REVISION_NOT_FOUND",
            f"章节没有 revision={revision} 这一版",
            context={"chapter_id": str(chapter_id), "revision": revision},
        )
    return row


def revision_content(session: Session, *, chapter_id: uuid.UUID, revision: int) -> str:
    """取某一版正文；`revision=0` 表示"还没有正文"（空串）。"""
    if revision == 0:
        return ""
    return get_revision(session, chapter_id=chapter_id, revision=revision).content


def list_revisions(session: Session, *, chapter_id: uuid.UUID) -> list[ChapterRevision]:
    """按版本号升序返回全部历史版本（旧内容保持可读）。"""
    exists = session.scalars(select(Chapter.id).where(Chapter.id == chapter_id)).first()
    if exists is None:
        raise not_found("章节", chapter_id)
    return list(
        session.scalars(
            select(ChapterRevision)
            .where(ChapterRevision.chapter_id == chapter_id)
            .order_by(ChapterRevision.revision.desc())
        ).all()
    )


def finalize_chapter(session: Session, *, chapter_id: uuid.UUID) -> Chapter:
    """定稿：冻结"就是这一版"，供资产抽取按修订幂等（W3）。

    定稿不改变正文；已经定稿且修订未变时是**幂等**的。
    """
    chapter = lock_chapter(session, chapter_id)
    if chapter.current_revision == 0:
        raise ApiError(
            409,
            "CHAPTER_EMPTY",
            "这一章还没有正文，无法定稿",
            context={"chapter_id": str(chapter_id)},
        )
    chapter.status = CHAPTER_STATUS_FINAL
    chapter.finalized_revision = chapter.current_revision
    session.commit()
    session.refresh(chapter)
    return chapter


def reopen_chapter(session: Session, *, chapter_id: uuid.UUID) -> Chapter:
    """撤销定稿（作者改主意）：回到草稿，保留 `finalized_revision` 供审计。"""
    chapter = lock_chapter(session, chapter_id)
    chapter.status = CHAPTER_STATUS_DRAFT
    session.commit()
    session.refresh(chapter)
    return chapter


__all__ = [
    "CHAPTER_STATUS_DRAFT",
    "CHAPTER_STATUS_FINAL",
    "WriteOutcome",
    "append_revision",
    "finalize_chapter",
    "get_revision",
    "list_revisions",
    "lock_chapter",
    "reopen_chapter",
    "restore_revision",
    "revision_content",
    "write_content",
]
