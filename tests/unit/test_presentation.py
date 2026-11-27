"""桌面工作区的纯逻辑用例（不需要 Qt）。

覆盖 W0「展示文案与布局策略」与 W1「候选状态与差异摘要」里容易出错的部分。
"""

from __future__ import annotations

import pytest

from wenmo.desktop import presentation


def test_tool_card_four_states() -> None:
    assert presentation.tool_state(needs_confirmation=True, has_result=False, ok=None) == presentation.STATE_PREPARING
    assert presentation.tool_state(needs_confirmation=False, has_result=False, ok=None) == presentation.STATE_RUNNING
    assert presentation.tool_state(needs_confirmation=False, has_result=True, ok=True) == presentation.STATE_DONE
    assert presentation.tool_state(needs_confirmation=False, has_result=True, ok=False) == presentation.STATE_FAILED
    assert presentation.state_label(presentation.STATE_PREPARING) == "等待确认"


def test_failure_text_is_human_readable_and_coded() -> None:
    assert "未获授权" in presentation.failure_text("NOT_AUTHORIZED_FOR_TASK")
    assert "过期" in presentation.failure_text("CANDIDATE_STALE")
    assert "仅本地模型" in presentation.failure_text("LOCAL_ONLY_POLICY")
    # 未知错误码原样暴露，别伪造文案
    assert presentation.failure_text("SOMETHING_NEW") == "SOMETHING_NEW"
    assert presentation.failure_text(None) == ""


def test_run_status_includes_stopping_and_interrupted() -> None:
    assert presentation.run_status_text("running") == "正在生成"
    assert presentation.run_status_text("stopping") == "正在停止"
    assert "待核对" in presentation.run_status_text("interrupted")
    assert "停止" in presentation.run_status_text("stopped", "已按请求停止")


def test_save_states() -> None:
    assert presentation.save_label(presentation.SAVE_DIRTY) == "有未保存的修改"
    assert presentation.save_label(presentation.SAVE_SAVED) == "已保存"


def test_authorization_summary_says_write_granted_or_not() -> None:
    granted = presentation.describe_authorization(
        {"tier": "build", "intent": "write_content", "grants": {"write_content": True}, "allowed_tools": ["a", "b"]}
    )
    assert "已授予写正文" in granted
    denied = presentation.describe_authorization(
        {
            "tier": "review",
            "intent": "discuss",
            "grants": {"write_content": False},
            "allowed_tools": ["a"],
            "confirmed": False,
        }
    )
    assert "未授予写正文" in denied
    assert "保守" in denied


def test_candidate_states_and_actions() -> None:
    proposed = {"status": "proposed", "stale": False, "base_revision": 1, "current_revision": 1}
    assert presentation.candidate_state(proposed) == "proposed"
    assert presentation.candidate_actions(proposed)["apply"] is True

    stale = {"status": "stale", "stale": True, "base_revision": 1, "current_revision": 2}
    assert presentation.candidate_state(stale) == "stale"
    actions = presentation.candidate_actions(stale)
    assert actions["apply"] is False
    assert actions["manual_merge"] is True
    assert actions["regenerate"] is True
    assert "过期" in presentation.candidate_status_text(stale)

    applied = {"status": "applied", "stale": False}
    assert presentation.candidate_actions(applied)["apply"] is False
    assert presentation.candidate_actions(applied)["reject"] is False


def test_diff_summary_and_word_delta() -> None:
    payload = {"stats": {"added": 3, "removed": 1, "unchanged": 10}, "hunks": []}
    assert presentation.diff_summary(payload) == "+3 / -1 行"
    assert presentation.word_delta_text(120, 135) == "120 → 135 字（+15）"
    assert presentation.word_delta_text(120, 100) == "120 → 100 字（-20）"


def test_layout_mode_thresholds() -> None:
    assert presentation.layout_mode(900) == "narrow"
    assert presentation.layout_mode(1200) == "compact"
    assert presentation.layout_mode(1600) == "wide"


def test_clamp_ratio_protects_both_sides() -> None:
    assert presentation.clamp_ratio(0.05) == pytest.approx(0.2)
    assert presentation.clamp_ratio(0.95) == pytest.approx(0.6)
    assert presentation.clamp_ratio(0.36) == pytest.approx(0.36)


def test_format_args_truncates_long_content() -> None:
    long_text = "雨" * 400
    out = presentation.format_args({"content": long_text, "chapter_id": "abc"})
    assert "共 400 字" in out
    assert len(out) < 300
    assert presentation.format_args(None) == "（无参数）"


def test_event_kind_maps_every_event_type() -> None:
    for event_type in ("message.start", "tool.call", "tool.result", "text.delta", "text.final", "run.finished"):
        assert presentation.event_kind(event_type) != "unknown"


def test_embedding_status_text_shows_scope_and_health() -> None:
    ready = presentation.embedding_status_text(
        {"backend": "local", "model": "bge-small-zh-v1.5", "local_only": True, "available": True}
    )
    assert "local/bge-small-zh-v1.5" in ready
    assert "仅本地" in ready
    assert "就绪" in ready

    broken = presentation.embedding_status_text(
        {"backend": "local", "model": "bge-small-zh-v1.5", "local_only": True, "available": False}
    )
    assert "不可用" in broken


def test_embedding_status_text_marks_remote_risk() -> None:
    text = presentation.embedding_status_text(
        {"backend": "openai", "model": "text-embedding-3-small", "local_only": False, "available": True}
    )
    assert "可能外发" in text


def test_embedding_hint_only_when_unavailable() -> None:
    assert presentation.embedding_hint({"available": True, "hint": "x"}) == ""
    hint = presentation.embedding_hint({"available": False, "hint": "装 sentence-transformers"})
    assert "sentence-transformers" in hint
