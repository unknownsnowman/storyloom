"""结案时的长期沉淀（M4）：把故事线条目转成全书资产候选，以及章重排后的坐标复核。

两件事都遵守同一条原则：**故事线不直接写全书资产**。结案只是把"值得长期留着"的条目
**提成候选**，仍然要走全书资产审核（`/api/assets/{id}/confirm`）确认后才参与写作，
所以"某条线结案了，全书事实就被悄悄改了"这种事不会发生。

条目 → 资产的映射（首版）：
| 条目 | 资产类型 |
|---|---|
| `happened` | `event`（已经写定的事件） |
| `decided` / `next_step` / `open` | `foreshadow`（要回收的伏笔/未决） |
| `alternative` | 不转（备选方案不是设定） |
| `discarded` | 不转 |

证据只从**正文**来：先在条目坐标章的定稿/当前修订里定位条目标题（≤40 字连续原文），
找不到就退一步用说明的前 40 字；都找不到就仍然建候选，但不带证据——
它会落进"待补证据"队列，作者自己决定是补还是拒（绝不假装它有据可查）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.memory import anchors as anchor_service
from wenmo.memory import assets as asset_service
from wenmo.storage.models.memory import AssetKind
from wenmo.storage.models.storyline import (
    SECTION_LABELS,
    SnapshotSection,
    Storyline,
    StorylineSnapshot,
)
from wenmo.storage.models.writing import Chapter
from wenmo.writing import chapters as chapter_service

PROMOTABLE_SECTIONS = (
    SnapshotSection.happened,
    SnapshotSection.decided,
    SnapshotSection.next_step,
    SnapshotSection.open,
)

SECTION_ASSET_KIND = {
    SnapshotSection.happened: AssetKind.event,
    SnapshotSection.decided: AssetKind.foreshadow,
    SnapshotSection.next_step: AssetKind.foreshadow,
    SnapshotSection.open: AssetKind.foreshadow,
}

MAX_ANCHOR = 40


@dataclass
class PromoteOutcome:
    created: int = 0
    versioned: int = 0
    missing_evidence: list[str] = field(default_factory=list)
    asset_ids: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def promotable_entries(snapshot: StorylineSnapshot | None) -> list[dict[str, Any]]:
    if snapshot is None:
        return []
    return [entry for entry in (snapshot.entries or []) if entry.get("section") in PROMOTABLE_SECTIONS]


def promote_entries(
    session: Session,
    *,
    storyline: Storyline,
    snapshot: StorylineSnapshot,
    entry_keys: list[str] | None = None,
    created_by: str = "author",
) -> PromoteOutcome:
    """把（默认全部可提的）条目提成全书资产候选。"""
    wanted = set(entry_keys or [])
    outcome = PromoteOutcome()
    for entry in snapshot.entries or []:
        if entry.get("section") not in PROMOTABLE_SECTIONS:
            outcome.skipped.append(str(entry.get("title") or ""))
            continue
        key = str(entry.get("key") or "")
        if wanted and key not in wanted:
            continue
        title = str(entry.get("title") or "").strip()
        if not title:
            outcome.skipped.append(key)
            continue
        kind = SECTION_ASSET_KIND.get(str(entry.get("section")), AssetKind.event)
        evidence = _locate_evidence(session, entry)
        result = asset_service.upsert_candidate(
            session,
            project_id=storyline.project_id,
            kind=kind,
            name=title[:120],
            fields={
                "故事线": storyline.title,
                "分区": SECTION_LABELS.get(str(entry.get("section")), ""),
                "剧情坐标": (entry.get("plot") or {}).get("chapter_index"),
                "条目": key,
            },
            summary=str(entry.get("detail") or "")[:300],
            evidence=[evidence] if evidence is not None else [],
            created_by=created_by,
        )
        outcome.asset_ids.append(str(result.asset.id))
        if result.created:
            outcome.created += 1
        else:
            outcome.versioned += 1
        if evidence is None:
            outcome.missing_evidence.append(title)
    return outcome


def _locate_evidence(session: Session, entry: dict[str, Any]) -> asset_service.EvidenceInput | None:
    """在条目坐标章的正文里定位一段原文当证据；找不到就返回 None（不编证据）。"""
    plot = entry.get("plot") or {}
    chapter_id = plot.get("chapter_id") or _first_source_chapter(entry)
    if not chapter_id:
        return None
    try:
        chapter_uuid = uuid.UUID(str(chapter_id))
    except ValueError:
        return None
    chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_uuid)).first()
    if chapter is None:
        return None
    revision = chapter.finalized_revision or chapter.current_revision
    if revision <= 0:
        return None
    content = chapter_service.revision_content(session, chapter_id=chapter.id, revision=revision)
    for candidate in _anchor_candidates(entry):
        hit = anchor_service.locate(content, candidate)
        if hit is not None:
            return asset_service.EvidenceInput(
                chapter_id=chapter.id,
                revision=revision,
                start=hit.start,
                end=hit.end,
                excerpt_hash=hit.excerpt_hash,
                anchor=candidate,
            )
    return None


def _anchor_candidates(entry: dict[str, Any]) -> list[str]:
    title = str(entry.get("title") or "").strip()
    detail = str(entry.get("detail") or "").strip()
    out = [title[:MAX_ANCHOR]] if title else []
    if detail:
        out.append(detail[:MAX_ANCHOR])
    return [anchor_service.clean_anchor(item) for item in out if item]


def _first_source_chapter(entry: dict[str, Any]) -> str | None:
    for source in entry.get("sources") or []:
        if isinstance(source, dict) and source.get("chapter_id"):
            return str(source["chapter_id"])
    return None


# ---------------------------------------------------------------- 章重排后的坐标复核


def plot_drift(session: Session, *, storyline: Storyline, snapshot: StorylineSnapshot | None) -> dict[str, Any]:
    """核对快照里的剧情坐标与**现在**的章序是否还对得上。

    快照不可变，所以这里不改快照，而是列出"受影响的条目"交作者复核：
    章被重排后，原来记的"第 8 章"可能已经变成第 10 章，条目还算不算数得人来定。
    """
    entries = list(snapshot.entries or []) if snapshot is not None else []
    current: dict[str, tuple[int, str]] = {}
    chapter_ids: list[uuid.UUID] = []
    for entry in entries:
        raw = (entry.get("plot") or {}).get("chapter_id")
        if not raw:
            continue
        try:
            chapter_ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    if chapter_ids:
        rows = session.execute(
            select(Chapter.id, Chapter.global_index, Chapter.title).where(Chapter.id.in_(chapter_ids))
        ).all()
        current = {str(row[0]): (int(row[1]), str(row[2])) for row in rows}

    drifted: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for entry in entries:
        plot = entry.get("plot") or {}
        raw = plot.get("chapter_id")
        if not raw:
            continue
        info = current.get(str(raw))
        if info is None:
            missing.append({"key": entry.get("key"), "title": entry.get("title"), "chapter_id": str(raw)})
            continue
        now_index, now_title = info
        recorded = plot.get("chapter_index")
        if recorded is not None and int(recorded) != now_index:
            drifted.append(
                {
                    "key": entry.get("key"),
                    "title": entry.get("title"),
                    "section": entry.get("section"),
                    "recorded_chapter_index": int(recorded),
                    "current_chapter_index": now_index,
                    "chapter_id": str(raw),
                    "chapter_title": now_title,
                }
            )
    return {
        "storyline_id": str(storyline.id),
        "snapshot_version": snapshot.version if snapshot is not None else 0,
        "drifted": drifted,
        "chapter_missing": missing,
        "ok": not drifted and not missing,
    }


# ---------------------------------------------------------------- 结案预览


def close_preview(session: Session, *, storyline: Storyline, snapshot: StorylineSnapshot | None) -> dict[str, Any]:
    """结案前给作者看：冻结哪些内容、哪些能转成全书资产候选。"""
    entries = list(snapshot.entries or []) if snapshot is not None else []
    promotable = []
    for entry in promotable_entries(snapshot):
        evidence = _locate_evidence(session, entry)
        promotable.append(
            {
                "key": entry.get("key"),
                "title": entry.get("title"),
                "section": entry.get("section"),
                "section_label": SECTION_LABELS.get(str(entry.get("section")), ""),
                "detail": entry.get("detail"),
                "plot": entry.get("plot") or {},
                "has_evidence": evidence is not None,
            }
        )
    drift = plot_drift(session, storyline=storyline, snapshot=snapshot)
    return {
        "storyline_id": str(storyline.id),
        "title": storyline.title,
        "status": storyline.status,
        "version": snapshot.version if snapshot is not None else 0,
        "counts": _counts(entries),
        "entries": [
            {
                "key": entry.get("key"),
                "title": entry.get("title"),
                "section": entry.get("section"),
                "section_label": SECTION_LABELS.get(str(entry.get("section")), ""),
                "detail": entry.get("detail"),
                "plot": entry.get("plot") or {},
            }
            for entry in entries
        ],
        "promotable": promotable,
        "drifted": drift["drifted"],
    }


def _counts(entries: list[dict[str, Any]]) -> dict[str, int]:
    counts = {section: 0 for section in SECTION_LABELS}
    for entry in entries:
        section = str(entry.get("section") or "")
        if section in counts:
            counts[section] += 1
    return counts


__all__ = [
    "PROMOTABLE_SECTIONS",
    "PromoteOutcome",
    "close_preview",
    "plot_drift",
    "promotable_entries",
    "promote_entries",
]
