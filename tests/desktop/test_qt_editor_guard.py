"""编辑器与对话面板的两条产品级约束（NEXT-WORK §4 的"未保存稿 / 流式不抢滚动"）。

这两条都是"界面上看起来正常、实际会丢数据或打断阅读"的问题：

1. **未保存草稿时不能定稿**：定稿冻结的是**已保存的修订**。作者改了没保存就点定稿，
   冻住的会是上一版——他会以为定稿的是屏幕上的内容
2. **流式输出不抢滚动**：作者往上翻着读，新消息不该把他拽回底部；只有本来就在底部附近才跟随
"""

from __future__ import annotations

import os

import pytest

pytestmark = [pytest.mark.qt]

if os.environ.get("RUN_QT_TESTS") != "1":  # pragma: no cover
    pytest.skip("需要 RUN_QT_TESTS=1", allow_module_level=True)

from wenmo.desktop.qt.app import create_application  # noqa: E402
from wenmo.desktop.qt.panels import AgentPanel, EditorPanel  # noqa: E402

CHAPTER = {
    "id": "c-1",
    "title": "第一章",
    "current_revision": 2,
    "status": "draft",
    "content": "雨夜里，沈砚推门进来。",
}


@pytest.fixture(scope="session")
def qt_app():
    app = create_application(["wenmo-test"])
    yield app


def test_fresh_chapter_is_not_dirty(qt_app) -> None:
    panel = EditorPanel()
    panel.load_chapter(CHAPTER)
    assert panel.is_dirty() is False
    assert panel.finalize_button.isEnabled() is True
    panel.deleteLater()


def test_dirty_draft_disables_finalize(qt_app) -> None:
    panel = EditorPanel()
    panel.load_chapter(CHAPTER)
    panel.body.setPlainText(CHAPTER["content"] + "\n\n作者刚加的一句。")
    assert panel.is_dirty() is True
    assert panel.finalize_button.isEnabled() is False
    assert "先保存" in panel.finalize_button.toolTip()
    panel.deleteLater()


def test_switching_chapter_clears_dirty(qt_app) -> None:
    """切到另一章后不该仍被当成"脏"（否则定稿按钮会被误禁用）。"""
    panel = EditorPanel()
    panel.load_chapter(CHAPTER)
    panel.body.setPlainText("改动")
    assert panel.is_dirty() is True

    panel.load_chapter(
        {"id": "c-2", "title": "第二章", "current_revision": 1, "status": "draft", "content": "另一章。"}
    )
    assert panel.is_dirty() is False
    assert panel.finalize_button.isEnabled() is True
    panel.deleteLater()


def test_saved_chapter_reenables_finalize(qt_app) -> None:
    panel = EditorPanel()
    panel.load_chapter(CHAPTER)
    panel.body.setPlainText("改过的正文。")
    assert panel.finalize_button.isEnabled() is False

    panel.apply_saved({**CHAPTER, "current_revision": 3, "content": "改过的正文。"})
    assert panel.is_dirty() is False
    assert panel.finalize_button.isEnabled() is True
    panel.deleteLater()


def _fill_history(panel: AgentPanel, qt_app, count: int = 30) -> None:
    messages = [
        {"role": "assistant", "parts": [{"type": "text", "text": f"第{index}条历史消息。" * 30}]}
        for index in range(count)
    ]
    panel.load_messages(messages)
    for _ in range(6):
        qt_app.processEvents()


def test_history_loads_scrolled_to_latest(qt_app) -> None:
    """打开对话应当看到最新消息（布局算完后再滚，实测需要延迟几次）。"""
    panel = AgentPanel()
    panel.resize(420, 320)
    panel.show()
    qt_app.processEvents()
    _fill_history(panel, qt_app)
    bar = panel.scroll.verticalScrollBar()
    assert bar.maximum() > 0
    assert bar.value() >= bar.maximum() - 2, "打开对话应停在最新消息"
    panel.close()
    panel.deleteLater()


def test_streaming_does_not_steal_scroll_when_reading_history(qt_app) -> None:
    """作者翻到上面读历史时，新的流式内容不应把视图拽回底部。"""
    panel = AgentPanel()
    panel.resize(420, 320)
    panel.show()
    qt_app.processEvents()
    _fill_history(panel, qt_app)

    bar = panel.scroll.verticalScrollBar()
    assert bar.maximum() > 0, "消息区应当可滚动（否则这条用例没有意义）"

    bar.setValue(0)  # 模拟作者往上翻
    qt_app.processEvents()
    before = bar.value()

    panel.handle_event({"type": "text.delta", "text": "新的一段流式输出。"})
    qt_app.processEvents()

    assert bar.value() == before, "正在阅读历史时不该被拽回底部"
    assert panel.jump_button.isVisible() is True, "应提示可以跳到最新"
    panel.close()
    panel.deleteLater()


def test_streaming_follows_when_at_bottom(qt_app) -> None:
    panel = AgentPanel()
    panel.resize(420, 320)
    panel.show()
    qt_app.processEvents()
    _fill_history(panel, qt_app)

    bar = panel.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    qt_app.processEvents()

    panel.handle_event({"type": "text.delta", "text": "底部新增内容。"})
    for _ in range(4):
        qt_app.processEvents()
    assert bar.value() >= bar.maximum() - 2, "本来在底部时应继续跟随"
    assert panel.jump_button.isVisible() is False
    panel.close()
    panel.deleteLater()
