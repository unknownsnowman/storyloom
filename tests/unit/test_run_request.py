"""桌面组装运行请求的纯逻辑用例（NEXT-WORK §1 复现点之一）。

漂移的根因是"发送时把当前浏览的章当成目标传上去"。
把这段抽成 `presentation.build_run_request` 之后，这里把规则钉死：

- 目标只取会话绑定的 `write_target_chapter_id`
- 浏览章（`chapter_id`）**永远不参与**，哪怕它和会话目标不同
- 会话没有目标时，payload 里不出现 `target_chapter_id`，并给出 `needs_target` 让界面提示
"""

from __future__ import annotations

from wenmo.desktop import presentation


def session_with_target() -> dict[str, object]:
    return {
        "id": "sess-1",
        "project_id": "proj-1",
        "chapter_id": "chapter-4",  # 作者正在浏览第四章
        "write_target_chapter_id": "chapter-3",  # 但写入目标绑在第三章
        "title": "测试会话",
    }


def test_target_comes_from_session_not_from_browsing_chapter() -> None:
    plan = presentation.build_run_request(
        session=session_with_target(),
        text="帮我给这一章写个收尾",
        request_key="key-1",
    )
    assert plan["target_chapter_id"] == "chapter-3"
    assert plan["session_id"] == "sess-1"
    assert plan["needs_target"] is False


def test_browsing_chapter_is_never_sent_as_target() -> None:
    """即使会话没有目标，也不能把浏览中的第四章塞进去。"""
    session_no_target = {
        "id": "sess-2",
        "project_id": "proj-1",
        "chapter_id": "chapter-4",
        "write_target_chapter_id": None,
    }
    plan = presentation.build_run_request(
        session=session_no_target,
        text="帮我给这一章写个收尾",
        request_key="key-2",
    )
    assert "target_chapter_id" not in plan
    assert plan["needs_target"] is True


def test_no_session_is_tolerated() -> None:
    plan = presentation.build_run_request(session=None, text="聊聊", request_key="key-3")
    assert plan["session_id"] == ""
    assert "target_chapter_id" not in plan
    assert plan["needs_target"] is True


def test_model_and_references_pass_through() -> None:
    plan = presentation.build_run_request(
        session=session_with_target(),
        text="续写",
        request_key="key-4",
        references=[{"chapter_id": "chapter-3", "revision": 2, "label": "第三章"}],
        model_name="deepseek-flash",
        credential_id="cred-9",
    )
    assert plan["model_name"] == "deepseek-flash"
    assert plan["credential_id"] == "cred-9"
    assert plan["references"] == [{"chapter_id": "chapter-3", "revision": 2, "label": "第三章"}]


def test_target_label_says_how_to_fix_when_unset() -> None:
    assert presentation.target_label("第三章") == "写入目标：第三章"
    unset = presentation.target_label(None)
    assert "未设置" in unset
    assert "从当前章节更新" in unset  # 给出可执行动作，而不是只说"未设置"


def test_failure_text_for_missing_target_is_actionable() -> None:
    text = presentation.failure_text("WRITE_TARGET_REQUIRED")
    assert "写入目标" in text
    assert "从当前章节更新" in text
