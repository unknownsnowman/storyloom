"""Storyline close preview and plot order checks."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.storage.models.storyline import (
    SECTION_LABELS,
    Storyline,
    StorylineSnapshot,
)
from wenmo.storage.models.writing import Chapter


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
    """列出将冻结的故事线条目及有变化的剧情坐标。"""
    entries = list(snapshot.entries or []) if snapshot is not None else []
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
        "promotable": [],
        "drifted": drift["drifted"],
    }


def _counts(entries: list[dict[str, Any]]) -> dict[str, int]:
    counts = {section: 0 for section in SECTION_LABELS}
    for entry in entries:
        section = str(entry.get("section") or "")
        if section in counts:
            counts[section] += 1
    return counts


__all__ = ["close_preview", "plot_drift"]
