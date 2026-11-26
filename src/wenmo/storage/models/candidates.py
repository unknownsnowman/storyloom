"""改稿候选（W1）：绑定目标章节、基础修订、选区与替换文本。

为什么候选要独立成表，而不是"直接写正文让用户撤销"：

- 正文的每一次变化必须是**不可变修订**（`chapter_revisions`），
  候选是"还没被接受的建议"，写进去就再也分不清"作者写的"和"AI 提议的"
- 候选必须在确认那一刻重新校验**目标章节 / 基础修订 / 章节当前修订**，
  这正是"并发修改不能被旧候选覆盖"（W1 验收）的落点
- 过期候选要能展示三方差异：生成时原文（基础修订）、当前正文、AI 候选

`selection_start/end` 用 **UTF-16 code unit** 口径（与前端 JS `String.length` 一致，
全链路统一，见 docs/CONTRACTS.md）。`None` 表示整章替换。
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from wenmo.storage.base import Base


class CandidateStatus:
    """候选取值域（用常量而非 Enum，方便迁移与宽松比较）。"""

    proposed = "proposed"
    applied = "applied"
    rejected = "rejected"
    stale = "stale"


class CandidateKind:
    replace_whole = "replace_whole"
    replace_selection = "replace_selection"
    insert = "insert"


class ChapterCandidate(Base):
    __tablename__ = "chapter_candidates"
    __table_args__ = (
        Index("ix_chapter_candidates_chapter_id", "chapter_id"),
        Index("ix_chapter_candidates_run_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    # 生成时依据的修订号：确认时与 chapters.current_revision 比对，不等即过期
    base_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'replace_whole'"))
    # 选区（UTF-16 区间）；整章替换时两个字段都是 NULL
    selection_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    selection_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 替换文本（选区模式）或候选全文（整章模式，服务端已经算好）
    replacement: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    # 应用后正文会变成什么；整章/选区两种模式都在生成时就定下来，确认时不重算
    content: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    title: Mapped[str] = mapped_column(String(120), nullable=False, server_default=text("''"))
    note: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    origin: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'agent'"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'proposed'"))
    # 被接受后落成的那一版正文（重复确认要返回同一个结果）
    applied_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


__all__ = ["CandidateKind", "CandidateStatus", "ChapterCandidate"]
