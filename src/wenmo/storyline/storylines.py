"""故事线：作品级记忆空间里的"篇章线"，以及它的章关联与不可变快照（M1）。

三条硬约束：

1. **作品隔离从查询开始**：每个入口要么带 `project_id` 过滤，要么用
   `assert_project` 校验归属；跨作品访问一律 404（不泄露别的作品有没有这条线）
2. **章关联存稳定章 ID**：章重排只改 `chapters.global_index`，关联本身不动；
   要按剧情先后展示时，用 `chapters_of()` 现算顺序
3. **快照只追加**：`create_snapshot()` 在故事线行锁内取下一版号，
   已有版本永不修改（要改就再追一版，历史永远可回看）

剧情坐标（`plot`）是快照条目的一部分：

```
{"chapter_id": "...", "chapter_index": 8, "scene_order": 0,
 "known_at_chapter_index": 8, "reveal_at_chapter_index": 8}
```

`chapter_index` 记的是**归档当时**的章序：章以后重排，快照里的"当时第几章"仍是史实；
要判断"现在算第几章"，用 `chapter_id` 回查 `chapters.global_index`（见 M3 的过滤）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wenmo.core.errors import (
    ApiError,
    storyline_chapter_mismatch,
    storyline_not_found,
    storyline_not_found_version,
    storyline_title_taken,
)
from wenmo.storage.models.storyline import (
    SECTION_LABELS,
    SNAPSHOT_SECTIONS,
    SnapshotSection,
    Storyline,
    StorylineChapter,
    StorylineSnapshot,
    StorylineStatus,
)
from wenmo.storage.models.writing import Chapter, Project

TITLE_MAX = 200
DETAIL_MAX = 2000
ENTRY_TITLE_MAX = 200
MAX_ENTRIES = 200

# 分区 → 是否代表"已经确定发生在正文里的事实"（M3 的剧情时点过滤要用）
FACT_SECTIONS = (SnapshotSection.happened,)
PLAN_SECTIONS = (SnapshotSection.decided, SnapshotSection.next_step, SnapshotSection.open)


# ---------------------------------------------------------------- 数据形状


@dataclass(frozen=True)
class ChapterLink:
    """一条章关联 + 章节的当前信息（顺序按 `global_index` 现算）。"""

    link: StorylineChapter
    chapter: Chapter

    def to_dict(self) -> dict[str, Any]:
        return {
            "chapter_id": str(self.chapter.id),
            "title": self.chapter.title,
            "global_index": self.chapter.global_index,
            "order_index": self.chapter.order_index,
            "volume_id": str(self.chapter.volume_id),
            "current_revision": self.chapter.current_revision,
            "finalized_revision": self.chapter.finalized_revision,
            "status": self.chapter.status,
            "scene_order": self.link.scene_order,
            "note": self.link.note,
        }


# ---------------------------------------------------------------- 故事线本体


def list_storylines(session: Session, *, project_id: uuid.UUID, status: str | None = None) -> list[Storyline]:
    """列出某部作品的故事线（**只**这个作品的）。"""
    query = select(Storyline).where(Storyline.project_id == project_id)
    if status:
        query = query.where(Storyline.status == status)
    return list(session.scalars(query.order_by(Storyline.created_at, Storyline.title)).all())


def get_storyline(session: Session, storyline_id: uuid.UUID) -> Storyline:
    row = session.scalars(select(Storyline).where(Storyline.id == storyline_id)).first()
    if row is None:
        raise storyline_not_found(storyline_id)
    return row


def get_storyline_in_project(session: Session, *, storyline_id: uuid.UUID, project_id: uuid.UUID) -> Storyline:
    """按作品取故事线：不属于这个作品就是"不存在"（对外 404，不用 403 泄露归属）。"""
    row = session.scalars(
        select(Storyline).where(Storyline.id == storyline_id, Storyline.project_id == project_id)
    ).first()
    if row is None:
        raise storyline_not_found(storyline_id)
    return row


def require_project(session: Session, project_id: uuid.UUID) -> Project:
    project = session.scalars(select(Project).where(Project.id == project_id)).first()
    if project is None:
        raise ApiError(404, "NOT_FOUND", "作品不存在", context={"project_id": str(project_id)})
    return project


def create_storyline(
    session: Session,
    *,
    project_id: uuid.UUID,
    title: str,
    description: str = "",
) -> Storyline:
    """新建故事线。同一作品内标题唯一（不同作品可以同名，互不可见）。"""
    require_project(session, project_id)
    clean_title = (title or "").strip()
    if not clean_title:
        raise ApiError(422, "STORYLINE_TITLE_EMPTY", "故事线标题不能为空")
    clean_title = clean_title[:TITLE_MAX]
    exists = session.scalars(
        select(Storyline.id).where(Storyline.project_id == project_id, Storyline.title == clean_title)
    ).first()
    if exists is not None:
        raise storyline_title_taken(title=clean_title, project_id=project_id)

    storyline = Storyline(
        project_id=project_id,
        title=clean_title,
        description=(description or "")[:DETAIL_MAX],
        status=StorylineStatus.active,
        current_snapshot_version=0,
    )
    session.add(storyline)
    session.commit()
    session.refresh(storyline)
    return storyline


def update_storyline(
    session: Session,
    *,
    storyline_id: uuid.UUID,
    title: str | None = None,
    description: str | None = None,
) -> Storyline:
    storyline = get_storyline(session, storyline_id)
    if title is not None:
        clean_title = title.strip()[:TITLE_MAX]
        if not clean_title:
            raise ApiError(422, "STORYLINE_TITLE_EMPTY", "故事线标题不能为空")
        if clean_title != storyline.title:
            taken = session.scalars(
                select(Storyline.id).where(
                    Storyline.project_id == storyline.project_id,
                    Storyline.title == clean_title,
                    Storyline.id != storyline.id,
                )
            ).first()
            if taken is not None:
                raise storyline_title_taken(title=clean_title, project_id=storyline.project_id)
            storyline.title = clean_title
    if description is not None:
        storyline.description = description[:DETAIL_MAX]
    session.commit()
    session.refresh(storyline)
    return storyline


def delete_storyline(session: Session, *, storyline_id: uuid.UUID) -> None:
    """删除故事线（连带章关联、快照、归档批次）。首版只给接口，界面暂不暴露。"""
    storyline = get_storyline(session, storyline_id)
    session.delete(storyline)
    session.commit()


# ---------------------------------------------------------------- 章关联（多对多）


def chapter_plot_index(session: Session, chapter_id: uuid.UUID) -> int | None:
    """章在作品里的当前剧情序号（= `chapters.global_index`），不存在返回 None。"""
    return session.scalars(select(Chapter.global_index).where(Chapter.id == chapter_id)).first()


def link_chapter(
    session: Session,
    *,
    storyline_id: uuid.UUID,
    chapter_id: uuid.UUID,
    scene_order: int = 0,
    note: str = "",
) -> StorylineChapter:
    """把一章关联到故事线。重复关联是幂等的（返回已有那条，只更新场景序号/备注）。"""
    storyline = get_storyline(session, storyline_id)
    chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
    if chapter is None:
        raise storyline_chapter_mismatch(chapter_id=chapter_id, reason="这一章不存在")
    if chapter.project_id != storyline.project_id:
        raise storyline_chapter_mismatch(chapter_id=chapter_id, reason="章属于另一个作品")

    existing = session.scalars(
        select(StorylineChapter).where(
            StorylineChapter.storyline_id == storyline.id, StorylineChapter.chapter_id == chapter.id
        )
    ).first()
    if existing is not None:
        existing.scene_order = int(scene_order)
        if note:
            existing.note = note[:DETAIL_MAX]
        session.commit()
        session.refresh(existing)
        return existing

    link = StorylineChapter(
        project_id=storyline.project_id,
        storyline_id=storyline.id,
        chapter_id=chapter.id,
        scene_order=int(scene_order),
        note=(note or "")[:DETAIL_MAX],
    )
    session.add(link)
    session.commit()
    session.refresh(link)
    return link


def unlink_chapter(session: Session, *, storyline_id: uuid.UUID, chapter_id: uuid.UUID) -> bool:
    """解除关联（不动章节本身）。返回是否真的删掉了一条。"""
    link = session.scalars(
        select(StorylineChapter).where(
            StorylineChapter.storyline_id == storyline_id, StorylineChapter.chapter_id == chapter_id
        )
    ).first()
    if link is None:
        return False
    session.delete(link)
    session.commit()
    return True


def chapters_of(session: Session, *, storyline_id: uuid.UUID) -> list[ChapterLink]:
    """按**当前**剧情顺序返回关联章节（章重排后顺序跟着变，关联仍指原章）。"""
    rows = session.execute(
        select(StorylineChapter, Chapter)
        .join(Chapter, Chapter.id == StorylineChapter.chapter_id)
        .where(StorylineChapter.storyline_id == storyline_id)
        .order_by(Chapter.global_index, StorylineChapter.scene_order)
    ).all()
    return [ChapterLink(link=link, chapter=chapter) for link, chapter in rows]


def linked_chapter_indexes(session: Session, *, storyline_id: uuid.UUID) -> list[int]:
    return [item.chapter.global_index for item in chapters_of(session, storyline_id=storyline_id)]


# ---------------------------------------------------------------- 快照（不可变）


def get_snapshot(session: Session, *, storyline_id: uuid.UUID, version: int) -> StorylineSnapshot:
    row = session.scalars(
        select(StorylineSnapshot).where(
            StorylineSnapshot.storyline_id == storyline_id, StorylineSnapshot.version == version
        )
    ).first()
    if row is None:
        raise storyline_not_found_version(storyline_id=storyline_id, version=version)
    return row


def current_snapshot(session: Session, *, storyline: Storyline) -> StorylineSnapshot | None:
    if storyline.current_snapshot_version <= 0:
        return None
    return get_snapshot(session, storyline_id=storyline.id, version=storyline.current_snapshot_version)


def list_snapshots(session: Session, *, storyline_id: uuid.UUID) -> list[StorylineSnapshot]:
    return list(
        session.scalars(
            select(StorylineSnapshot)
            .where(StorylineSnapshot.storyline_id == storyline_id)
            .order_by(StorylineSnapshot.version.desc())
        ).all()
    )


def create_snapshot(
    session: Session,
    *,
    storyline_id: uuid.UUID,
    entries: list[dict[str, Any]],
    base_version: int | None = None,
    created_by: str = "agent",
    prompt_version: str = "",
    model_name: str = "",
    source_batch_id: uuid.UUID | None = None,
    note: str = "",
    summary: str = "",
) -> StorylineSnapshot:
    """追加一版快照并把故事线指针移到它（行锁内取号，两个并发确认不会撞号）。"""
    storyline = (
        session.execute(select(Storyline).where(Storyline.id == storyline_id).with_for_update()).scalars().first()
    )
    if storyline is None:
        raise storyline_not_found(storyline_id)

    normalized, problems = normalize_entries(entries)
    if problems and not normalized:
        raise ApiError(
            422,
            "SNAPSHOT_EMPTY",
            "这次归档没有可写入的条目：" + "；".join(problems[:5]),
            context={"problems": problems[:10]},
        )

    version = storyline.current_snapshot_version + 1
    character_graph = None
    if base_version is not None:
        base = session.scalars(select(StorylineSnapshot).where(
            StorylineSnapshot.storyline_id == storyline.id, StorylineSnapshot.version == base_version,
        )).first()
        if base is not None and base.character_graph:
            keep = {row["key"] for row in normalized}
            graph_events = [
                event for event in base.character_graph["events"]
                if event["phase_key"] is None or event["phase_key"] in keep
            ]
            character_graph = {**base.character_graph, "events": graph_events}
    snapshot = StorylineSnapshot(
        project_id=storyline.project_id,
        storyline_id=storyline.id,
        version=version,
        base_version=base_version,
        entries=normalized,
        character_graph=character_graph,
        summary=(summary or "")[:DETAIL_MAX],
        note=(note or "")[:DETAIL_MAX],
        created_by=created_by[:16],
        prompt_version=prompt_version[:32],
        model_name=model_name[:120],
        source_batch_id=source_batch_id,
    )
    session.add(snapshot)
    storyline.current_snapshot_version = version
    session.commit()
    session.refresh(snapshot)
    return snapshot


# ---------------------------------------------------------------- 结案 / 重新开启（M4）


@dataclass
class CloseOutcome:
    storyline: Storyline
    frozen_version: int
    already_closed: bool = False


def close_storyline(
    session: Session,
    *,
    storyline_id: uuid.UUID,
    note: str = "",
) -> CloseOutcome:
    """结案：冻结当前快照、停止自动更新与常规召回。

    - 冻结的是"当前快照版"（记进 `closed_snapshot_version`），快照本身早就不可变
    - 已结案再点一次返回同一个冻结版
    """
    storyline = get_storyline(session, storyline_id)
    if storyline.status == StorylineStatus.closed:
        return CloseOutcome(
            storyline=storyline,
            frozen_version=storyline.closed_snapshot_version or 0,
            already_closed=True,
        )

    snapshot = current_snapshot(session, storyline=storyline)
    frozen_version = snapshot.version if snapshot is not None else 0
    storyline.status = StorylineStatus.closed
    storyline.closed_snapshot_version = frozen_version
    storyline.closed_at = datetime.now(UTC)
    if note:
        storyline.description = (storyline.description + "\n" + note)[:DETAIL_MAX]
    session.commit()
    session.refresh(storyline)

    return CloseOutcome(storyline=storyline, frozen_version=frozen_version)


def reopen_storyline(session: Session, *, storyline_id: uuid.UUID, note: str = "") -> StorylineSnapshot | None:
    """重新开启：从**冻结版本**派生下一版（不改冻结版），之后归档都基于新版。"""
    storyline = get_storyline(session, storyline_id)
    if storyline.status != StorylineStatus.closed:
        raise ApiError(
            409,
            "STORYLINE_NOT_CLOSED",
            "这条故事线没有结案，不需要重新开启",
            context={"storyline_id": str(storyline.id), "status": storyline.status},
        )
    frozen_version = storyline.closed_snapshot_version or 0
    frozen = get_snapshot(session, storyline_id=storyline.id, version=frozen_version) if frozen_version > 0 else None
    storyline.status = StorylineStatus.active
    storyline.closed_at = None
    session.commit()
    session.refresh(storyline)

    if frozen is None:
        return None
    derived = create_snapshot(
        session,
        storyline_id=storyline.id,
        entries=[dict(entry) for entry in (frozen.entries or [])],
        base_version=frozen.version,
        created_by="author",
        note=(note or f"重新开启：从冻结版 v{frozen.version} 派生")[:DETAIL_MAX],
        summary=frozen.summary,
    )
    return derived


# ---------------------------------------------------------------- 条目归一化


def normalize_entries(entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """把（可能来自模型的）条目整理成快照里的稳定形状；不合法条目进 `problems`。"""
    normalized: list[dict[str, Any]] = []
    problems: list[str] = []
    seen: set[str] = set()
    for raw in entries or []:
        if not isinstance(raw, dict):
            problems.append("条目不是对象")
            continue
        title = str(raw.get("title") or raw.get("name") or "").strip()
        if not title:
            problems.append("条目缺少标题")
            continue
        section = str(raw.get("section") or raw.get("status") or SnapshotSection.happened).strip().lower()
        if section not in SNAPSHOT_SECTIONS:
            problems.append(f"{title}：不认识的分区 {section}")
            section = SnapshotSection.happened
        key = str(raw.get("key") or "").strip() or _slug(title)
        if key in seen:
            key = f"{key}-{len(normalized) + 1}"
        seen.add(key)
        plot = normalize_plot(raw.get("plot"))
        item: dict[str, Any] = {
            "key": key[:120],
            "section": section,
            "section_label": SECTION_LABELS.get(section, section),
            "title": title[:ENTRY_TITLE_MAX],
            "detail": str(raw.get("detail") or raw.get("summary") or "").strip()[:DETAIL_MAX],
            "plot": plot,
            "plot_complete": plot["chapter_id"] is not None and plot["chapter_index"] is not None,
            "sources": _normalize_sources(raw.get("sources")),
        }
        if raw.get("confidence") in {"fact", "plan"}:
            item["confidence"] = raw["confidence"]
        normalized.append(item)
        if not item["plot_complete"]:
            problems.append(f"{title}：缺少剧情坐标（哪一章可开始使用）")
    if len(normalized) > MAX_ENTRIES:
        problems.append(f"条目过多（{len(normalized)} 条），只取前 {MAX_ENTRIES} 条")
        normalized = normalized[:MAX_ENTRIES]
    return normalized, problems


def normalize_plot(raw: Any) -> dict[str, Any]:
    """剧情坐标：章 ID + 归档时的章序 + 场景序号 + 角色获知/计划揭晓位置。"""
    data = raw if isinstance(raw, dict) else {}
    chapter_id = data.get("chapter_id")
    try:
        chapter_id = str(uuid.UUID(str(chapter_id))) if chapter_id else None
    except ValueError:
        chapter_id = None
    plot = {
        "chapter_id": chapter_id,
        "chapter_index": _as_int(data.get("chapter_index")),
        "scene_order": _as_int(data.get("scene_order")) or 0,
        "known_at_chapter_index": _as_int(data.get("known_at_chapter_index")),
        "reveal_at_chapter_index": _as_int(data.get("reveal_at_chapter_index")),
    }
    start, end = _as_int(data.get("start_chapter")), _as_int(data.get("end_chapter"))
    if start is not None and end is not None and 0 < start <= end:
        plot.update(start_chapter=start, end_chapter=end)
    return plot


def _normalize_sources(raw: Any) -> list[dict[str, Any]]:
    items = raw if isinstance(raw, list) else []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        out.append(
            {
                "kind": str(item.get("kind") or "")[:24],
                "id": str(item.get("id") or "")[:64],
                "session_id": str(item.get("session_id") or "")[:64] or None,
                "chapter_id": str(item.get("chapter_id") or "")[:64] or None,
                "excerpt": str(item.get("excerpt") or "")[:400],
            }
        )
    return out[:12]


def section_counts(entries: list[dict[str, Any]]) -> dict[str, int]:
    counts = {section: 0 for section in SNAPSHOT_SECTIONS}
    for entry in entries:
        section = str(entry.get("section") or SnapshotSection.happened)
        if section in counts:
            counts[section] += 1
    return counts


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


_SLUG_STRIP = "　 \t\r\n，。；：、！？（）()【】[]"


def _slug(title: str) -> str:
    """没有 key 时用标题当稳定标识（跨版本对同一条目时用到）。"""
    cleaned = "".join(ch for ch in title if ch not in _SLUG_STRIP)
    return cleaned[:60] or f"entry-{uuid.uuid4().hex[:8]}"


def count_storylines_by_status(session: Session, *, project_id: uuid.UUID) -> dict[str, int]:
    """作品记忆面板用：进行中 / 已结案各几条。"""
    rows = session.execute(
        select(Storyline.status, func.count()).where(Storyline.project_id == project_id).group_by(Storyline.status)
    ).all()
    counts = {StorylineStatus.active: 0, StorylineStatus.closed: 0}
    for status, count in rows:
        counts[str(status)] = int(count)
    return counts


__all__ = [
    "FACT_SECTIONS",
    "PLAN_SECTIONS",
    "ChapterLink",
    "CloseOutcome",
    "chapter_plot_index",
    "chapters_of",
    "close_storyline",
    "count_storylines_by_status",
    "create_snapshot",
    "create_storyline",
    "current_snapshot",
    "delete_storyline",
    "get_snapshot",
    "get_storyline",
    "get_storyline_in_project",
    "link_chapter",
    "linked_chapter_indexes",
    "list_snapshots",
    "list_storylines",
    "normalize_entries",
    "normalize_plot",
    "reopen_storyline",
    "require_project",
    "section_counts",
    "unlink_chapter",
    "update_storyline",
]
