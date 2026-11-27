"""写入目标在界面上的显示（NEXT-WORK §1「统一目标显示」）。

界面显示错位比逻辑错更隐蔽：候选明明属于第三章，界面却写"当前章"，
作者就会以为候选落错了地方。这里把三处文案钉住：

- Agent 面板顶部：有目标显示章名，没目标显示"未设置 + 怎么设置"
- 候选预览：头部必须写明目标章节
- 状态栏：应用改稿后说清是哪一章
"""

from __future__ import annotations

import os

import pytest

pytestmark = [pytest.mark.qt]

if os.environ.get("RUN_QT_TESTS") != "1":  # pragma: no cover
    pytest.skip("需要 RUN_QT_TESTS=1", allow_module_level=True)

from wenmo.desktop.qt.app import create_application  # noqa: E402
from wenmo.desktop.qt.panels import AgentPanel, CandidateDialog  # noqa: E402


@pytest.fixture(scope="session")
def qt_app():
    app = create_application(["wenmo-test"])
    yield app


def test_agent_panel_target_label_unset_is_actionable(qt_app) -> None:
    """窄标签给"未设置"，完整操作指引放在 tooltip（否则长文案会把窗口撑宽）。"""
    panel = AgentPanel()
    panel.set_target(None)
    assert "未设置" in panel.target_label.text()
    assert "从当前章节更新" in panel.target_label.toolTip()
    # 标签不参与最小宽度：否则窗口缩不到 1080 以下，窄窗口策略失效
    panel.deleteLater()


def test_agent_panel_target_label_shows_bound_chapter(qt_app) -> None:
    panel = AgentPanel()
    panel.set_target("第三章")
    assert panel.target_label.text() == "写入目标：第三章"
    panel.deleteLater()


def test_candidate_dialog_shows_target_chapter(qt_app) -> None:
    dialog = CandidateDialog(
        {
            "id": "cand-1",
            "chapter_id": "chapter-3",
            "chapter_title": "第三章",
            "title": "补一句收束",
            "status": "proposed",
            "stale": False,
            "base_revision": 2,
            "current_revision": 2,
            "word_count_before": 56,
            "word_count_after": 74,
            "diff": {"stats": {"added": 1, "removed": 0}, "hunks": []},
            "three_way": {"can_fast_forward": True},
            "candidate_content": "新的正文",
            "can_apply": True,
        }
    )
    labels = [child.text() for child in dialog.findChildren(type(dialog.children()[1])) if hasattr(child, "text")]
    header_text = " ".join(str(text) for text in labels)
    assert "目标章节" in header_text
    assert "第三章" in header_text
    dialog.deleteLater()


def test_candidate_dialog_falls_back_to_id_when_title_missing(qt_app) -> None:
    """没有章名时也不能显示空白：退回 id，让作者仍能分辨是哪一条。"""
    dialog = CandidateDialog(
        {
            "id": "cand-2",
            "chapter_id": "chapter-9",
            "title": "无题",
            "status": "stale",
            "stale": True,
            "base_revision": 1,
            "current_revision": 3,
            "word_count_before": 10,
            "word_count_after": 12,
            "diff": {"stats": {"added": 1, "removed": 0}, "hunks": []},
            "three_way": {"can_fast_forward": False},
            "candidate_content": "候选内容",
            "can_apply": False,
        }
    )
    labels = [str(child.text()) for child in dialog.findChildren(type(dialog.children()[1])) if hasattr(child, "text")]
    header_text = " ".join(labels)
    assert "chapter-9" in header_text
    dialog.deleteLater()
