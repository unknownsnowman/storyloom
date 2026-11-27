"""故事线快照条目的纯逻辑（不需要数据库）。"""

from __future__ import annotations

import uuid

from wenmo.storyline.storylines import normalize_entries, normalize_plot, section_counts


def test_normalize_plot_keeps_stable_chapter_id() -> None:
    chapter_id = str(uuid.uuid4())
    plot = normalize_plot(
        {
            "chapter_id": chapter_id,
            "chapter_index": 8,
            "scene_order": 2,
            "known_at_chapter_index": 8,
            "reveal_at_chapter_index": 11,
        }
    )
    assert plot == {
        "chapter_id": chapter_id,
        "chapter_index": 8,
        "scene_order": 2,
        "known_at_chapter_index": 8,
        "reveal_at_chapter_index": 11,
    }


def test_normalize_plot_tolerates_garbage() -> None:
    assert normalize_plot({"chapter_id": "not-a-uuid", "chapter_index": "八"}) == {
        "chapter_id": None,
        "chapter_index": None,
        "scene_order": 0,
        "known_at_chapter_index": None,
        "reveal_at_chapter_index": None,
    }
    assert normalize_plot(None)["chapter_id"] is None


def test_normalize_entries_flags_missing_plot_coordinate() -> None:
    """缺剧情坐标的条目要进待确认（problems），但仍然保留在快照里。"""
    chapter_id = str(uuid.uuid4())
    entries, problems = normalize_entries(
        [
            {
                "section": "happened",
                "title": "断剑归还",
                "detail": "顾青把剑放回桌上",
                "plot": {"chapter_id": chapter_id, "chapter_index": 8},
                "sources": [{"kind": "message", "id": "m1", "session_id": "s1", "excerpt": "他把剑放下"}],
            },
            {"section": "decided", "title": "雨夜伏击", "detail": "计划在第 10 章动手"},
            {"section": "unknown_section", "title": "杂项"},
            {"title": ""},
            "not-an-object",
        ]
    )
    assert [item["title"] for item in entries] == ["断剑归还", "雨夜伏击", "杂项"]
    assert entries[0]["plot_complete"] is True
    assert entries[0]["sources"][0]["excerpt"] == "他把剑放下"
    assert entries[1]["plot_complete"] is False
    assert entries[2]["section"] == "happened"  # 不认识的分区退化成"已发生"，并记问题
    assert any("雨夜伏击" in item for item in problems)
    assert any("不认识的分区" in item for item in problems)
    assert any("缺少标题" in item for item in problems)
    assert any("条目不是对象" in item for item in problems)


def test_normalize_entries_generates_stable_keys_and_dedupes() -> None:
    chapter_id = str(uuid.uuid4())
    plot = {"chapter_id": chapter_id, "chapter_index": 3}
    entries, _ = normalize_entries(
        [
            {"section": "happened", "title": "同一件事", "plot": plot},
            {"section": "happened", "title": "同一件事", "plot": plot},
            {"section": "open", "title": "有 key", "key": "custom-key", "plot": plot},
        ]
    )
    keys = [item["key"] for item in entries]
    assert keys[0] == "同一件事"
    assert keys[1] != keys[0]  # 重名不能撞 key，否则跨版本对不上
    assert keys[2] == "custom-key"


def test_section_counts_covers_all_sections() -> None:
    counts = section_counts(
        [
            {"section": "happened"},
            {"section": "happened"},
            {"section": "decided"},
            {"section": "next_step"},
            {"section": "不认识的"},
        ]
    )
    assert counts["happened"] == 2
    assert counts["decided"] == 1
    assert counts["alternative"] == 0
    assert sum(counts.values()) == 4  # 不认识的分区不计数（已在归一化时退化）
