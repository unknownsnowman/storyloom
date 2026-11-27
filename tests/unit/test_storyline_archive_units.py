"""归档候选的纯逻辑：解析、合并校验、差异、逐条决定（不需要数据库/模型）。"""

from __future__ import annotations

import json
import uuid

from wenmo.storyline.archive import (
    apply_decisions,
    diff_entries,
    merge_ops,
    parse_ops,
)


def _base_entry(key: str, title: str, *, section: str = "happened", detail: str = "说明") -> dict:
    return {
        "key": key,
        "section": section,
        "section_label": "已发生",
        "title": title,
        "detail": detail,
        "plot": {"chapter_id": None, "chapter_index": None, "scene_order": 0},
        "plot_complete": False,
        "sources": [],
    }


# ---------------------------------------------------------------- parse_ops


def test_parse_ops_accepts_fenced_json_and_plain_list() -> None:
    fenced = json.dumps({"summary": "好", "ops": [{"op": "add", "title": "甲"}]}, ensure_ascii=False)
    summary, ops, problems = parse_ops(f"```json\n{fenced}\n```")
    assert summary == "好"
    assert [item["title"] for item in ops] == ["甲"]
    assert problems == []

    summary, ops, problems = parse_ops('[{"op": "add", "title": "乙"}]')
    assert summary == ""
    assert [item["title"] for item in ops] == ["乙"]
    assert problems == []


def test_parse_ops_reports_garbage_instead_of_crashing() -> None:
    summary, ops, problems = parse_ops("模型今天不想说话")
    assert (summary, ops) == ("", [])
    assert problems == ["模型输出不是 JSON"]

    summary, ops, problems = parse_ops('{"summary": "空", "ops": []}')
    assert problems == ["模型没有输出任何操作"]


def test_parse_ops_falls_back_to_entries_key() -> None:
    """有些模型直接给完整条目列表而不是操作。"""
    payload = json.dumps({"summary": "x", "entries": [{"title": "丙", "section": "open"}]}, ensure_ascii=False)
    _, ops, problems = parse_ops(payload)
    assert [item["title"] for item in ops] == ["丙"]
    assert problems == []


# ---------------------------------------------------------------- merge_ops


def test_merge_ops_applies_add_update_discard() -> None:
    chapter_id = str(uuid.uuid4())
    base = [
        _base_entry("剑的来历", "剑的来历", detail="旧说法"),
        _base_entry("旧计划", "旧计划", section="decided"),
    ]
    state = merge_ops(
        base_entries=base,
        ops=[
            {
                "op": "update",
                "key": "剑的来历",
                "section": "happened",
                "title": "剑的来历",
                "detail": "新说法",
                "plot": {"chapter_id": chapter_id},
                "sources": [],
            },
            {"op": "discard", "key": "旧计划"},
            {"op": "add", "section": "next_step", "title": "第 9 章收尾", "plot": {"chapter_id": chapter_id}},
        ],
        known_source_ids=set(),
        chapter_indexes={chapter_id: 8},
    )
    by_key = {entry["key"]: entry for entry in state.entries}
    assert by_key["剑的来历"]["detail"] == "新说法"
    assert by_key["旧计划"]["section"] == "discarded"
    assert by_key["第 9 章收尾"]["section"] == "next_step"
    # 章序一律由服务端算（模型给的 chapter_index 不作数）
    assert by_key["第 9 章收尾"]["plot"]["chapter_index"] == 8
    assert by_key["第 9 章收尾"]["plot_complete"] is True
    assert state.applied == 3
    assert state.problems == []


def test_merge_ops_rejects_fabricated_chapter_and_unknown_source() -> None:
    """模型编的章 ID 不算坐标；来源不在本批次里要丢掉并记问题。"""
    real_chapter = str(uuid.uuid4())
    state = merge_ops(
        base_entries=[],
        ops=[
            {
                "op": "add",
                "section": "happened",
                "title": "编出来的事",
                "plot": {"chapter_id": str(uuid.uuid4()), "chapter_index": 42},
                "sources": ["不存在的消息"],
            }
        ],
        known_source_ids={"真实的来源"},
        chapter_indexes={real_chapter: 3},
    )
    entry = state.entries[0]
    assert entry["plot"]["chapter_id"] is None
    assert entry["plot"]["chapter_index"] is None
    assert entry["plot_complete"] is False
    assert entry["sources"] == []
    assert any("缺少剧情坐标" in item for item in state.problems)
    assert any("不在本次选中的来源里" in item for item in state.problems)


def test_merge_ops_flags_conflicting_statements() -> None:
    chapter_id = str(uuid.uuid4())
    state = merge_ops(
        base_entries=[_base_entry("剑的来历", "剑的来历", detail="北境")],
        ops=[
            {
                "op": "add",
                "section": "happened",
                "title": "剑的来历",
                "detail": "南疆",
                "plot": {"chapter_id": chapter_id},
            }
        ],
        known_source_ids=set(),
        chapter_indexes={chapter_id: 1},
    )
    assert any("两种说法" in item for item in state.problems)
    assert len(state.entries) == 2  # 两条都留着，交作者裁决


def test_merge_ops_update_with_unknown_key_becomes_add() -> None:
    state = merge_ops(
        base_entries=[],
        ops=[{"op": "update", "key": "不存在的key", "section": "open", "title": "孤儿条目"}],
        known_source_ids=set(),
        chapter_indexes={},
    )
    assert [entry["key"] for entry in state.entries] == ["不存在的key"]
    assert any("按新增处理" in item for item in state.problems)


# ---------------------------------------------------------------- diff


def test_diff_entries_reports_added_updated_discarded() -> None:
    base = [
        _base_entry("甲", "甲", detail="旧"),
        _base_entry("乙", "乙"),
        _base_entry("丙", "丙"),
    ]
    candidate = [
        _base_entry("甲", "甲", detail="新"),
        _base_entry("乙", "乙"),
        {**_base_entry("丙", "丙"), "section": "discarded", "section_label": "已废弃"},
        _base_entry("丁", "丁"),
    ]
    diff = diff_entries(base, candidate)
    assert diff["added_count"] == 1
    assert diff["updated_count"] == 1
    assert diff["discarded_count"] == 1
    assert diff["unchanged"] == 1
    assert diff["updated"][0]["changed_fields"] == ["detail"]
    assert diff["added"][0]["key"] == "丁"


# ---------------------------------------------------------------- 逐条决定


def test_apply_decisions_reject_edit_and_implicit_accept() -> None:
    chapter_id = str(uuid.uuid4())
    entries = [
        {
            "key": "甲",
            "section": "happened",
            "title": "甲",
            "detail": "说明",
            "plot": {"chapter_id": chapter_id, "chapter_index": 1, "scene_order": 0},
        },
        {"key": "乙", "section": "open", "title": "乙", "detail": "", "plot": {}},
        {"key": "丙", "section": "decided", "title": "丙", "detail": "", "plot": {}},
    ]
    remaining, counts = apply_decisions(
        entries,
        [
            {"key": "乙", "action": "reject"},
            {"key": "丙", "action": "edit", "entry": {"title": "丙（改写）"}},
        ],
    )
    assert [entry["key"] for entry in remaining] == ["甲", "丙"]
    assert remaining[1]["title"] == "丙（改写）"
    assert counts == {"accepted": 1, "rejected": 1, "edited": 1}
