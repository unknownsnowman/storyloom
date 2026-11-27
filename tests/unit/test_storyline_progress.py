"""剧情时点过滤的纯逻辑（不需要数据库/模型）。"""

from __future__ import annotations

import uuid

from wenmo.storyline.context import (
    OMIT_AFTER_TARGET,
    OMIT_DISCARDED,
    OMIT_MISSING_PLOT,
    OMIT_REVEALED_LATER,
    filter_entries,
)

CHAPTER_ID = str(uuid.uuid4())


def _entry(title: str, *, section: str = "happened", index: int | None = 8, reveal: int | None = None) -> dict:
    return {
        "key": title,
        "section": section,
        "section_label": section,
        "title": title,
        "detail": "",
        "plot": {
            "chapter_id": CHAPTER_ID if index is not None else None,
            "chapter_index": index,
            "scene_order": 0,
            "reveal_at_chapter_index": reveal,
        },
        "plot_complete": index is not None,
    }


def test_filter_keeps_only_progress_available_at_target_chapter() -> None:
    entries = [
        _entry("第 8 章已发生", index=8),
        _entry("第 10 章才发生", index=10),
        _entry("第 8 章的事实但第 11 章才揭晓", index=8, reveal=11),
        _entry("没有坐标", index=None),
        _entry("已废弃", section="discarded", index=8),
        _entry("计划写第 12 章", section="next_step", index=12),
    ]
    included, omitted = filter_entries(entries, cutoff=9)
    assert [item["title"] for item in included] == ["第 8 章已发生"]
    reasons = {item["title"]: reason for item, reason in omitted}
    assert reasons["第 10 章才发生"] == OMIT_AFTER_TARGET
    assert reasons["第 8 章的事实但第 11 章才揭晓"] == OMIT_REVEALED_LATER
    assert reasons["没有坐标"] == OMIT_MISSING_PLOT
    assert reasons["已废弃"] == OMIT_DISCARDED
    assert reasons["计划写第 12 章"] == OMIT_AFTER_TARGET


def test_filter_without_target_keeps_everything_dated() -> None:
    """没有目标章（还没定要写哪一章）时只挡住"无坐标"和"已废弃"。"""
    entries = [_entry("第 30 章的事", index=30), _entry("无坐标", index=None)]
    included, omitted = filter_entries(entries, cutoff=None)
    assert [item["title"] for item in included] == ["第 30 章的事"]
    assert [reason for _, reason in omitted] == [OMIT_MISSING_PLOT]


def test_filter_orders_facts_before_plans() -> None:
    entries = [
        _entry("备选", section="alternative", index=3),
        _entry("未解决", section="open", index=3),
        _entry("已发生", section="happened", index=3),
        _entry("下一步", section="next_step", index=3),
        _entry("已决定", section="decided", index=3),
    ]
    included, _ = filter_entries(entries, cutoff=9)
    assert [item["title"] for item in included] == ["已发生", "下一步", "已决定", "未解决", "备选"]


def test_reveal_at_same_chapter_is_not_a_spoiler() -> None:
    included, omitted = filter_entries([_entry("当章揭晓", index=9, reveal=9)], cutoff=9)
    assert len(included) == 1
    assert omitted == []
