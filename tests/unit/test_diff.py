"""行级差异的用例（短文本精确 + 长文本不退化）。

长章节走查时量到：1400 段、两版几乎相同，逐行精确匹配要 380ms。
所以 `diff_payload` 在超过 `LONG_TEXT_LINES` 行时启用 `autojunk`，
短文本仍走精确匹配——这里把两条路径的行为都钉住。
"""

from __future__ import annotations

import time

from wenmo.writing import diff

PARAGRAPH = "雨夜里，沈砚推门进来，斗笠上的水顺着门槛淌。他把断剑放在桌上，没说话。"


def test_short_text_replace_is_exact() -> None:
    old = "沈砚推门进来。\n他把断剑放在桌上。"
    new = "沈砚推门进来。\n他把断剑放在桌上，没说话。"
    payload = diff.diff_payload(old, new)
    assert payload["stats"]["added"] == 1
    assert payload["stats"]["removed"] == 1
    ops = [hunk["op"] for hunk in payload["hunks"]]
    assert diff.REPLACE in ops


def test_identical_text_has_no_changes() -> None:
    payload = diff.diff_payload("同一段。\n\n第二段。", "同一段。\n\n第二段。")
    assert payload["stats"]["added"] == 0
    assert payload["stats"]["removed"] == 0
    assert all(hunk["op"] == diff.EQUAL for hunk in payload["hunks"])


def test_empty_both_sides() -> None:
    payload = diff.diff_payload("", "")
    assert payload["stats"] == {"added": 0, "removed": 0, "unchanged": 0}
    assert payload["hunks"] == []


def test_long_text_stays_fast_and_reports_append() -> None:
    """超过 LONG_TEXT_LINES 行时启用 autojunk：必须在毫秒级完成。"""
    old = (PARAGRAPH + "\n\n") * 700  # 1400 行
    new = old + "\n\n新结尾。"
    assert len(old.split("\n")) > diff.LONG_TEXT_LINES

    started = time.perf_counter()
    payload = diff.diff_payload(old, new)
    elapsed_ms = (time.perf_counter() - started) * 1000

    assert elapsed_ms < 300, f"长文本差异仍然很慢：{elapsed_ms:.0f} ms"
    # 至少能看出"末尾多了东西"
    assert payload["stats"]["added"] >= 1


def test_long_text_still_marks_removal() -> None:
    """长文本里删掉一大段：统计不能为零（autojunk 只能降精度，不能瞎匹配）。"""
    base = (PARAGRAPH + "\n\n") * 700
    cut = base.replace(PARAGRAPH + "\n\n", "", 1)  # 少一段
    payload = diff.diff_payload(base, cut)
    assert payload["stats"]["removed"] >= 1


def test_three_way_marks_fast_forward() -> None:
    base = "第一段。\n第二段。"
    payload = diff.three_way(base, base, base + "\n第三段。")
    assert payload["can_fast_forward"] is True
    changed = diff.three_way(base, "第一段被改了。\n第二段。", base + "\n第三段。")
    assert changed["can_fast_forward"] is False
    assert changed["base_vs_current"]["stats"]["removed"] >= 1
