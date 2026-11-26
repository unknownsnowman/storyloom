"""定稿（W1）：冻结"就是这一版"，并按修订幂等登记后台抽取任务。

为什么定稿要顺手登记任务：资产抽取只在定稿的正文上做（正文变了要重新抽）。
`idempotency_key = <chapter>:<finalized_revision>` 保证同一版只登记一次；
W3 的抽取 handler 接上后，重复点"定稿"不会重复消耗模型调用。
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from wenmo.jobs import scheduler
from wenmo.storage.models.jobs import Job, JobKind
from wenmo.storage.models.writing import Chapter
from wenmo.writing import chapters as chapter_service


def finalize(session: Session, *, chapter_id: uuid.UUID) -> tuple[Chapter, Job | None, bool]:
    """定稿并登记抽取任务。返回 (章, 任务, 是否新建任务)。"""
    chapter = chapter_service.finalize_chapter(session, chapter_id=chapter_id)
    assert chapter.finalized_revision is not None
    result = scheduler.enqueue(
        session,
        kind=JobKind.extract_assets,
        idempotency_key=f"{chapter.id}:{chapter.finalized_revision}",
        project_id=chapter.project_id,
        target_type="chapter",
        target_id=str(chapter.id),
        payload={
            "chapter_id": str(chapter.id),
            "revision": chapter.finalized_revision,
        },
    )
    return chapter, result.job, result.created


__all__ = ["finalize"]
