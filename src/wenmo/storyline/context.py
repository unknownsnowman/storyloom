"""按目标章节的剧情时点组装故事线进度（M3）。

核心是**两个时间轴不能混**：

- 归档时间（`archive_batches.created_at`）回答"什么时候记下的"
- 剧情坐标（条目里的 `plot`）回答"第几章、什么场景可以用"

写给第 9 章时，只该看到第 9 章**之前**已经成立的事实与已知进度；第 11 章才揭晓的
内容默认不送进上下文（否则模型会写出"早就知道结局"的情节）。判定规则：

| 情况 | 处理 |
|---|---|
| 条目没有剧情坐标（`plot_complete=false`） | 不注入，记为 `missing_plot_position`（作者审核时补坐标） |
| `plot.chapter_index > 目标章` | 不注入，记为 `after_target` |
| `reveal_at_chapter_index > 目标章` | 不注入，记为 `revealed_after_target`（**剧透保护**） |
| 已废弃（`discarded`） | 永不注入 |
| 其余 | 注入，按"已发生 → 已决定 → 下一步 → 未解决 → 备选"排队，预算不够就省 |

选线规则（`resolve_storylines`）：

1. 会话显式选定（`agent_sessions.storyline_id`）优先，**已结案**也照用（作者明确要了）
2. 否则按目标章关联的**进行中**线自动加载；多条都加载（一章可关联多条线）
3. 都没有 → 本次不用故事线（不报错，正常写作）

省略什么必须能被看见：每条被省略的条目都会进 `context_sources`（`included=false` +
`omitted_reason`），运行详情里能回看"为什么这条没送进去"。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.text import estimate_tokens
from wenmo.storage.models.storyline import (
    SECTION_LABELS,
    SnapshotSection,
    Storyline,
    StorylineChapter,
    StorylineSnapshot,
    StorylineStatus,
)
from wenmo.storage.models.writing import Chapter

# 进度块最多占用多少 token（额度再多也不该把正文和历史挤掉）
PROGRESS_BUDGET_TOKENS = 1800

# 注入顺序：先"必须保持一致"的事实，再计划，最后备选
SECTION_PRIORITY = {
    SnapshotSection.happened: 0,
    SnapshotSection.next_step: 1,
    SnapshotSection.decided: 2,
    SnapshotSection.open: 3,
    SnapshotSection.alternative: 4,
}

OMIT_MISSING_PLOT = "missing_plot_position"
OMIT_AFTER_TARGET = "after_target"
OMIT_REVEALED_LATER = "revealed_after_target"
OMIT_BUDGET = "budget_exceeded"
OMIT_DISCARDED = "discarded"

OMIT_LABELS = {
    OMIT_MISSING_PLOT: "缺少剧情坐标",
    OMIT_AFTER_TARGET: "发生在目标章之后",
    OMIT_REVEALED_LATER: "计划在目标章之后才揭晓",
    OMIT_BUDGET: "超出本次上下文预算",
    OMIT_DISCARDED: "已废弃",
}


@dataclass(frozen=True)
class ProgressSource:
    """一条要记进 `context_sources` 的来源（与 Agent 层的结构对齐）。"""

    kind: str
    ref_id: str
    label: str
    chars: int = 0
    tokens: int = 0
    included: bool = True
    omitted_reason: str | None = None
    revision: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "order": 0,
            "ref_id": self.ref_id,
            "label": self.label,
            "revision": self.revision,
            "chars": self.chars,
            "tokens": self.tokens,
            "included": self.included,
            "omitted_reason": self.omitted_reason,
        }


@dataclass
class ProgressContext:
    block: str = ""
    sources: list[ProgressSource] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- 选线


def resolve_storylines(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    target_chapter_id: uuid.UUID | None,
    explicit_storyline_id: uuid.UUID | None = None,
) -> list[Storyline]:
    """这次运行要用哪几条故事线（显式 > 目标章关联的进行中线）。"""
    if project_id is None:
        return []
    if explicit_storyline_id is not None:
        row = session.scalars(
            select(Storyline).where(Storyline.id == explicit_storyline_id, Storyline.project_id == project_id)
        ).first()
        # 显式选中但已经被删/不属于本作品：静默不用（不因为一条记忆线挡住写作）
        return [row] if row is not None else []
    if target_chapter_id is None:
        return []
    rows = session.execute(
        select(Storyline)
        .join(StorylineChapter, StorylineChapter.storyline_id == Storyline.id)
        .where(
            StorylineChapter.chapter_id == target_chapter_id,
            Storyline.project_id == project_id,
            Storyline.status == StorylineStatus.active,
        )
        .order_by(Storyline.created_at)
    ).scalars()
    return list(rows)


def _load_storylines(session: Session, *, project_id: uuid.UUID | None, storyline_ids: list[str]) -> list[Storyline]:
    """按冻结的 id 列表取线（仍然只在本作品内取，跨作品的 id 直接忽略）。"""
    if project_id is None or not storyline_ids:
        return []
    wanted: list[uuid.UUID] = []
    for raw in storyline_ids:
        try:
            wanted.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if not wanted:
        return []
    rows = session.execute(
        select(Storyline).where(Storyline.id.in_(wanted), Storyline.project_id == project_id)
    ).scalars()
    order = {str(item): index for index, item in enumerate(wanted)}
    return sorted(rows, key=lambda item: order.get(str(item.id), len(order)))


def target_chapter_index(session: Session, chapter_id: uuid.UUID | None) -> int | None:
    if chapter_id is None:
        return None
    return session.scalars(select(Chapter.global_index).where(Chapter.id == chapter_id)).first()


# ---------------------------------------------------------------- 过滤


def filter_entries(
    entries: list[dict[str, Any]], *, cutoff: int | None
) -> tuple[list[dict[str, Any]], list[tuple[dict[str, Any], str]]]:
    """按剧情时点切开：能用的 / 被省略的（含原因）。"""
    included: list[dict[str, Any]] = []
    omitted: list[tuple[dict[str, Any], str]] = []
    for entry in entries:
        section = str(entry.get("section") or SnapshotSection.happened)
        if section == SnapshotSection.discarded:
            omitted.append((entry, OMIT_DISCARDED))
            continue
        plot = entry.get("plot") or {}
        index = _as_int(plot.get("chapter_index"))
        reveal = _as_int(plot.get("reveal_at_chapter_index"))
        if not entry.get("plot_complete") or index is None:
            omitted.append((entry, OMIT_MISSING_PLOT))
            continue
        if cutoff is not None:
            if index > cutoff:
                omitted.append((entry, OMIT_AFTER_TARGET))
                continue
            if reveal is not None and reveal > cutoff:
                omitted.append((entry, OMIT_REVEALED_LATER))
                continue
        included.append(entry)
    included.sort(
        key=lambda item: (
            SECTION_PRIORITY.get(str(item.get("section")), 9),
            _as_int((item.get("plot") or {}).get("chapter_index")) or 0,
        )
    )
    return included, omitted


# ---------------------------------------------------------------- 组装


def build_progress_context(
    session: Session,
    *,
    project_id: uuid.UUID | None,
    target_chapter_id: uuid.UUID | None,
    explicit_storyline_id: uuid.UUID | None = None,
    storyline_ids: list[str] | None = None,
    cutoff: int | None = None,
    budget_tokens: int = PROGRESS_BUDGET_TOKENS,
) -> ProgressContext:
    """把可用的故事线进度拼成给模型看的一段，并给出完整的来源清单。

    `storyline_ids` / `cutoff` 给定时按**冻结值**来（运行期间作者改绑定也不影响这一次），
    否则现算（显式绑定 > 目标章关联的进行中线）。
    """
    if storyline_ids is not None:
        storylines = _load_storylines(session, project_id=project_id, storyline_ids=storyline_ids)
        if cutoff is None and target_chapter_id is not None:
            cutoff = target_chapter_index(session, target_chapter_id)
    else:
        storylines = resolve_storylines(
            session,
            project_id=project_id,
            target_chapter_id=target_chapter_id,
            explicit_storyline_id=explicit_storyline_id,
        )
        cutoff = target_chapter_index(session, target_chapter_id)
    if not storylines:
        return ProgressContext(metadata={"storyline_ids": [], "plot_cutoff": cutoff, "entries": 0})

    sources: list[ProgressSource] = []
    blocks: list[str] = []
    used = 0
    total_included = 0
    total_omitted: dict[str, int] = {}
    versions: dict[str, int] = {}

    for storyline in storylines:
        snapshot = _current_snapshot(session, storyline=storyline)
        entries = list(snapshot.entries or []) if snapshot is not None else []
        versions[str(storyline.id)] = snapshot.version if snapshot is not None else 0
        included, omitted = filter_entries(entries, cutoff=cutoff)
        for _, reason in omitted:
            total_omitted[reason] = total_omitted.get(reason, 0) + 1

        header = _header(storyline, snapshot=snapshot, cutoff=cutoff)
        picked: list[dict[str, Any]] = []
        dropped: list[tuple[dict[str, Any], str]] = []
        for entry in included:
            cost = estimate_tokens(_render_entry(entry))
            if used + cost > budget_tokens:
                dropped.append((entry, OMIT_BUDGET))
                continue
            picked.append(entry)
            used += cost
        dropped.extend(omitted)
        for _, reason in dropped:
            if reason == OMIT_BUDGET:
                total_omitted[OMIT_BUDGET] = total_omitted.get(OMIT_BUDGET, 0) + 1

        if picked:
            body = "\n".join(_render_entry(entry) for entry in picked)
            blocks.append(f"{header}\n{body}")
            total_included += len(picked)
        elif entries:
            # 线在、但一条都不能用：明确写一句，避免"以为加载了其实没有"
            blocks.append(f"{header}\n（这一版没有任何可以在此处使用的进度条目）")

        sources.append(
            ProgressSource(
                kind="storyline",
                ref_id=str(storyline.id),
                label=f"{storyline.title} v{versions[str(storyline.id)]}",
                chars=sum(len(_render_entry(entry)) for entry in picked),
                tokens=sum(estimate_tokens(_render_entry(entry)) for entry in picked),
                included=bool(picked),
                omitted_reason=None if picked else ("empty_snapshot" if not entries else OMIT_AFTER_TARGET),
                revision=versions[str(storyline.id)],
            )
        )
        for entry, reason in dropped:
            sources.append(
                ProgressSource(
                    kind="storyline_entry",
                    ref_id=str(entry.get("key") or ""),
                    label=f"{storyline.title}／{entry.get('title') or entry.get('key')}",
                    chars=len(_render_entry(entry)),
                    included=False,
                    omitted_reason=reason,
                    revision=versions[str(storyline.id)],
                )
            )

    if not blocks:
        return ProgressContext(
            sources=sources,
            metadata={
                "storyline_ids": [str(item.id) for item in storylines],
                "storyline_versions": versions,
                "plot_cutoff": cutoff,
                "entries": 0,
                "omitted": total_omitted,
            },
        )

    head = "【故事线进度（按本次目标章的剧情时点筛过）】"
    tail = _omitted_footnote(total_omitted)
    block = "\n\n".join([head, *blocks] + ([tail] if tail else []))
    return ProgressContext(
        block=block,
        sources=sources,
        metadata={
            "storyline_ids": [str(item.id) for item in storylines],
            "storyline_versions": versions,
            "plot_cutoff": cutoff,
            "entries": total_included,
            "omitted": total_omitted,
        },
    )


def _current_snapshot(session: Session, *, storyline: Storyline) -> StorylineSnapshot | None:
    if storyline.current_snapshot_version <= 0:
        return None
    return session.scalars(
        select(StorylineSnapshot).where(
            StorylineSnapshot.storyline_id == storyline.id,
            StorylineSnapshot.version == storyline.current_snapshot_version,
        )
    ).first()


def _header(storyline: Storyline, *, snapshot: StorylineSnapshot | None, cutoff: int | None) -> str:
    pieces = [f"【{storyline.title}】"]
    if storyline.status == StorylineStatus.closed:
        pieces.append(f"（已结案，冻结在第 {storyline.closed_snapshot_version or 0} 版）")
    else:
        pieces.append(f"（快照 v{snapshot.version if snapshot is not None else 0}）")
    if cutoff is not None:
        pieces.append(f"写第 {cutoff} 章时可用")
    return "".join(pieces)


def _render_entry(entry: dict[str, Any]) -> str:
    plot = entry.get("plot") or {}
    section = str(entry.get("section") or SnapshotSection.happened)
    label = SECTION_LABELS.get(section, section)
    where = f"第 {plot.get('chapter_index')} 章" if plot.get("chapter_index") is not None else "坐标待补"
    reveal = plot.get("reveal_at_chapter_index")
    if reveal is not None and reveal != plot.get("chapter_index"):
        where += f"，计划第 {reveal} 章揭晓"
    detail = str(entry.get("detail") or "").strip()
    title = str(entry.get("title") or "")
    line = f"- {label}｜{title}（{where}）"
    if detail:
        line += f"：{detail}"
    return line


def _omitted_footnote(omitted: dict[str, int]) -> str:
    if not omitted:
        return ""
    parts = [f"{OMIT_LABELS.get(reason, reason)} {count} 条" for reason, count in sorted(omitted.items())]
    return "（为守住剧情时点，本次省略：" + "、".join(parts) + "）"


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


__all__ = [
    "OMIT_AFTER_TARGET",
    "OMIT_BUDGET",
    "OMIT_DISCARDED",
    "OMIT_LABELS",
    "OMIT_MISSING_PLOT",
    "OMIT_REVEALED_LATER",
    "PROGRESS_BUDGET_TOKENS",
    "ProgressContext",
    "ProgressSource",
    "build_progress_context",
    "filter_entries",
    "resolve_storylines",
    "target_chapter_index",
]
