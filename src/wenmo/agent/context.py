"""上下文组装（W2）：按 token 预算纳入"近期完整轮次"与"显式引用"。

规则（规格 §2「记忆」+ W2 清单）：

1. **完整轮次**从最近往前取：只取 user + assistant 成对的整轮，
   不切半截（半截对话比没有更误导模型）
2. **显式引用**优先于历史：作者点名要引用的章节/选区一定进上下文；
   引用本身超预算时**明确报错**（`REFERENCE_TOO_LONG`），建议缩小范围，
   而不是静默截断——被悄悄截掉的引用会让模型答非所问
3. **省了什么要记下来**：`ContextPlan.sources` 带顺序、来源 ID、版本、是否省略，
   落进 `agent_runs.context_sources`，运行详情里能看到"凭什么这么答"

`budget_tokens` 是**估算**（`estimate_tokens`），用于量级判断；
真到要精确计费时换真分词器即可，接口不变。
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import reference_too_long
from wenmo.core.text import estimate_tokens
from wenmo.storage.models.agent import AgentMessage
from wenmo.storage.models.writing import Chapter
from wenmo.writing import chapters as chapter_service

DEFAULT_BUDGET_TOKENS = 6000


@dataclass(frozen=True)
class ContextSource:
    """一条进过（或被省略的）上下文来源。"""

    kind: str  # history_turn / chapter_reference / selection_reference
    order: int
    ref_id: str
    label: str
    revision: int | None = None
    chars: int = 0
    tokens: int = 0
    included: bool = True
    omitted_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "order": self.order,
            "ref_id": self.ref_id,
            "label": self.label,
            "revision": self.revision,
            "chars": self.chars,
            "tokens": self.tokens,
            "included": self.included,
            "omitted_reason": self.omitted_reason,
        }


@dataclass
class ContextPlan:
    """组装结果：消息数组 + 来源清单 + 预算使用情况。"""

    messages: list[dict[str, Any]]
    sources: list[ContextSource] = field(default_factory=list)
    budget_tokens: int = DEFAULT_BUDGET_TOKENS
    used_tokens: int = 0
    omitted_turns: int = 0
    # 结构化补充（M3：故事线 id / 快照版本 / 剧情截点），运行详情直接展示
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "budget_tokens": self.budget_tokens,
            "used_tokens": self.used_tokens,
            "omitted_turns": self.omitted_turns,
            "metadata": dict(self.metadata),
            "sources": [source.to_dict() for source in self.sources],
        }


@dataclass(frozen=True)
class ExplicitReference:
    """客户端点名的引用：章节（可带 revision）或章节选区（UTF-16 区间）。"""

    chapter_id: uuid.UUID
    revision: int | None = None
    selection_start: int | None = None
    selection_end: int | None = None
    label: str = ""


def build_context(
    session: Session,
    *,
    run_id: uuid.UUID,
    session_id: uuid.UUID,
    user_text: str,
    system_prompt: str,
    references: Iterable[ExplicitReference] = (),
    budget_tokens: int = DEFAULT_BUDGET_TOKENS,
    exclude_run_id: uuid.UUID | None = None,
    memory_block: str = "",
    memory_sources: Iterable[ContextSource] = (),
    storyline_block: str = "",
    storyline_sources: Iterable[ContextSource] = (),
    metadata: dict[str, Any] | None = None,
    handoff_summary: str = "",
    handoff_id: uuid.UUID | None = None,
) -> ContextPlan:
    """组装一次运行的消息序列。

    顺序：system → 已确认设定（资产）→ 故事线进度 → 交接摘要 → 显式引用 → 近期完整轮次 → 本次用户输入。

    为什么"设定"排在引用之前：设定是**背景事实**，引用是**这次要看的具体文本**；
    模型先知道"沈砚是谁"，再读他那段话，比反过来更容易保持一致。
    """
    refs = list(references)
    messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
    sources: list[ContextSource] = []
    used = estimate_tokens(system_prompt)

    # 0) 已确认的作品设定（只有 confirmed + 有效证据的资产才会出现在这里）
    extra_sources = list(memory_sources)
    if memory_block:
        block_tokens = estimate_tokens(memory_block)
        if used + block_tokens <= budget_tokens:
            messages.append({"role": "system", "content": memory_block})
            used += block_tokens
            for source in extra_sources:
                sources.append(
                    ContextSource(
                        kind=source.kind,
                        order=len(sources) + 1,
                        ref_id=source.ref_id,
                        label=source.label,
                        revision=source.revision,
                        chars=source.chars,
                        tokens=source.tokens,
                        included=True,
                        omitted_reason=None,
                    )
                )
        else:
            # 设定本身超预算：不截断（会误导），明确记成"省略"
            for source in extra_sources:
                sources.append(
                    ContextSource(
                        kind=source.kind,
                        order=len(sources) + 1,
                        ref_id=source.ref_id,
                        label=source.label,
                        revision=source.revision,
                        chars=source.chars,
                        tokens=source.tokens,
                        included=False,
                        omitted_reason="budget_exceeded",
                    )
                )

    # 0.3) 故事线进度（M3：已按目标章的剧情时点筛过）
    progress_sources = list(storyline_sources)
    if storyline_block:
        progress_tokens = estimate_tokens(storyline_block)
        if used + progress_tokens <= budget_tokens:
            messages.append({"role": "system", "content": storyline_block})
            used += progress_tokens
            sources.extend(_reorder(progress_sources, start=len(sources) + 1))
        else:
            # 整块进不去：行级来源保留原样（它可能本来就是"被省略"的），
            # 只有原本进了的条目改记为 budget_exceeded
            adjusted = [
                source
                if not source.included
                else ContextSource(
                    kind=source.kind,
                    order=0,
                    ref_id=source.ref_id,
                    label=source.label,
                    revision=source.revision,
                    chars=source.chars,
                    tokens=source.tokens,
                    included=False,
                    omitted_reason="budget_exceeded",
                )
                for source in progress_sources
            ]
            sources.extend(_reorder(adjusted, start=len(sources) + 1))

    # 0.5) 交接摘要（作者确认过、可移除的"上次聊到哪儿"）
    if handoff_summary:
        handoff_tokens = estimate_tokens(handoff_summary)
        if used + handoff_tokens <= budget_tokens:
            messages.append({"role": "system", "content": "[交接摘要]\n" + handoff_summary})
            used += handoff_tokens
            sources.append(
                ContextSource(
                    kind="handoff",
                    order=len(sources) + 1,
                    ref_id=str(handoff_id) if handoff_id else "",
                    label="交接摘要",
                    chars=len(handoff_summary),
                    tokens=handoff_tokens,
                )
            )

    # 1) 显式引用（作者点名要带上的东西，权重最高）
    for index, ref in enumerate(refs, start=1):
        text, revision, label = _render_reference(session, ref)
        tokens = estimate_tokens(text)
        if used + tokens > budget_tokens:
            raise reference_too_long(chars=tokens, budget=budget_tokens)
        messages.append({"role": "user", "content": f"[引用 {label} · revision {revision}]\n{text}"})
        used += tokens
        sources.append(
            ContextSource(
                kind="selection_reference" if ref.selection_start is not None else "chapter_reference",
                order=len(sources) + 1,
                ref_id=str(ref.chapter_id),
                label=label,
                revision=revision,
                chars=len(text),
                tokens=tokens,
            )
        )
        _ = index

    # 2) 近期完整轮次（从最近往前收，整轮进或整轮不进）
    turns = _recent_turns(session, session_id=session_id, exclude_run_id=exclude_run_id)
    accepted: list[tuple[str, str]] = []
    omitted = 0
    for user_part, assistant_part in reversed(turns):
        cost = estimate_tokens(user_part) + estimate_tokens(assistant_part)
        if used + cost + estimate_tokens(user_text) > budget_tokens:
            omitted = len(turns) - len(accepted)
            break
        accepted.append((user_part, assistant_part))
        used += cost
    for user_part, assistant_part in reversed(accepted):
        messages.append({"role": "user", "content": user_part})
        messages.append({"role": "assistant", "content": assistant_part})
        sources.append(
            ContextSource(
                kind="history_turn",
                order=len(sources) + 1,
                ref_id="",
                label="历史轮次",
                chars=len(user_part) + len(assistant_part),
                tokens=estimate_tokens(user_part) + estimate_tokens(assistant_part),
            )
        )

    # 3) 本次输入
    messages.append({"role": "user", "content": user_text})
    used += estimate_tokens(user_text)

    return ContextPlan(
        messages=messages,
        sources=sources,
        budget_tokens=budget_tokens,
        used_tokens=used,
        omitted_turns=max(0, omitted),
        metadata=dict(metadata or {}),
    )


def _reorder(sources: list[ContextSource], *, start: int) -> list[ContextSource]:
    """把外部来源的 `order` 按当前落位重排（来源清单的顺序就是进上下文的顺序）。"""
    out: list[ContextSource] = []
    for offset, source in enumerate(sources):
        out.append(
            ContextSource(
                kind=source.kind,
                order=start + offset,
                ref_id=source.ref_id,
                label=source.label,
                revision=source.revision,
                chars=source.chars,
                tokens=source.tokens,
                included=source.included,
                omitted_reason=source.omitted_reason,
            )
        )
    return out


def estimate_references_tokens(session: Session, references: Iterable[dict[str, Any]]) -> int:
    """登记运行前估算显式引用的大小（超预算就 422，而不是留一个必然失败的 run）。"""
    total = 0
    for raw in references:
        try:
            chapter_id = uuid.UUID(str(raw.get("chapter_id") or raw.get("id")))
        except (TypeError, ValueError):
            continue
        chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
        if chapter is None:
            continue
        revision = raw.get("revision")
        content = chapter_service.revision_content(
            session,
            chapter_id=chapter.id,
            revision=int(revision) if revision is not None else chapter.current_revision,
        )
        start = raw.get("selection_start")
        end = raw.get("selection_end")
        if start is not None and end is not None:
            from wenmo.core.text import utf16_slice

            content = utf16_slice(content, int(start), int(end))
        total += estimate_tokens(content)
    return total


def _render_reference(session: Session, ref: ExplicitReference) -> tuple[str, int, str]:
    chapter = session.scalars(select(Chapter).where(Chapter.id == ref.chapter_id)).first()
    if chapter is None:
        from wenmo.core.errors import not_found

        raise not_found("章节", ref.chapter_id)
    revision = ref.revision if ref.revision is not None else chapter.current_revision
    content = chapter_service.revision_content(session, chapter_id=chapter.id, revision=revision)
    label = ref.label or chapter.title
    if ref.selection_start is not None and ref.selection_end is not None:
        from wenmo.core.text import utf16_slice

        content = utf16_slice(content, ref.selection_start, ref.selection_end)
        label = f"{label}（选区 {ref.selection_start}–{ref.selection_end}）"
    return content, revision, label


def _recent_turns(
    session: Session,
    *,
    session_id: uuid.UUID,
    exclude_run_id: uuid.UUID | None = None,
    limit: int = 12,
) -> list[tuple[str, str]]:
    """取出可以成对的完整轮次（user + assistant），按时间升序。

    - 被标成 `excluded_from_context` 的中断回复不进上下文（W2：默认排除，可显式引用）
    - 只有 user 没有 assistant 的半个轮次直接丢掉
    """
    rows = list(
        session.scalars(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id)
            .order_by(AgentMessage.created_at.desc())
            .limit(limit * 2)
        ).all()
    )
    rows.reverse()

    turns: list[tuple[str, str]] = []
    pending_user: str | None = None
    for message in rows:
        if exclude_run_id is not None and message.run_id == exclude_run_id:
            continue
        text = _message_text(message)
        if text is None:
            continue
        if message.role == "user":
            pending_user = text
        elif message.role == "assistant" and pending_user is not None:
            turns.append((pending_user, text))
            pending_user = None
    return turns[-limit:]


def _message_text(message: AgentMessage) -> str | None:
    parts = message.parts or []
    for part in parts:
        if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
            if part.get("excluded_from_context"):
                return None
            return str(part["text"])
    return None


__all__ = [
    "DEFAULT_BUDGET_TOKENS",
    "ContextPlan",
    "ContextSource",
    "ExplicitReference",
    "build_context",
    "estimate_references_tokens",
]
