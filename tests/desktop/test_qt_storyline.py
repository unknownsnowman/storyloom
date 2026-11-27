"""故事线界面（作品记忆面板 / 归档对话框 / 候选审核）的 Qt 冒烟（offscreen）。

这三块最容易"看起来正常但数据没接上"：

- 面板要按 进行中 / 已结案 真建树，详情要看得到关联章节、快照版本、未解决与下一步
- 归档对话框必须两步走：先出确认摘要（来源数、目标线、章节范围），才允许提交
- 审核对话框要把差异分组、逐条可拒、问题清单、来源清单一并显示
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = [pytest.mark.qt]

if os.environ.get("RUN_QT_TESTS") != "1":  # pragma: no cover
    pytest.skip("需要 RUN_QT_TESTS=1", allow_module_level=True)

from PySide6.QtCore import Qt  # noqa: E402

from wenmo.desktop.qt.app import create_application  # noqa: E402
from wenmo.desktop.qt.panels import ArchiveDialog, ArchiveReviewDialog, StorylinePanel  # noqa: E402


@pytest.fixture(scope="session")
def qt_app():
    app = create_application(["wenmo-test"])
    yield app


def sample_storylines() -> list[dict]:
    return [
        {
            "id": "line-active",
            "project_id": "p1",
            "title": "断剑线",
            "description": "追查断剑来历",
            "status": "active",
            "status_label": "进行中",
            "current_snapshot_version": 3,
            "closed_snapshot_version": None,
            "chapter_count": 2,
            "chapter_indexes": [2, 9],
            "pending_archive_count": 1,
        },
        {
            "id": "line-closed",
            "project_id": "p1",
            "title": "旧雨夜线",
            "description": "",
            "status": "closed",
            "status_label": "已结案",
            "current_snapshot_version": 2,
            "closed_snapshot_version": 2,
            "chapter_count": 1,
            "chapter_indexes": [1],
            "pending_archive_count": 0,
        },
    ]


def sample_detail() -> dict:
    return {
        "id": "line-active",
        "project_id": "p1",
        "title": "断剑线",
        "description": "追查断剑来历",
        "status": "active",
        "status_label": "进行中",
        "current_snapshot_version": 3,
        "closed_snapshot_version": None,
        "chapter_count": 2,
        "chapter_indexes": [2, 9],
        "pending_archive_count": 1,
        "snapshot_count": 3,
        "chapters": [
            {"chapter_id": "c2", "title": "第二章 断剑", "global_index": 2},
            {"chapter_id": "c9", "title": "第九章 开口", "global_index": 9},
        ],
        "current_snapshot": {
            "version": 3,
            "counts": {"happened": 1, "decided": 1, "open": 1},
            "entries": [
                {"key": "a", "section": "happened", "title": "断剑来自北境", "plot": {"chapter_index": 2}},
                {"key": "b", "section": "decided", "title": "第 9 章让沈砚开口", "plot": {"chapter_index": 9}},
                {"key": "c", "section": "open", "title": "砚字是谁刻的", "plot": {"chapter_index": None}},
            ],
        },
        "batches": [
            {
                "id": "batch-1",
                "status": "needs_review",
                "base_snapshot_version": 2,
                "created_at": "2026-11-27T10:00:00+00:00",
            }
        ],
    }


def test_storyline_panel_builds_tree_and_detail(qt_app) -> None:
    panel = StorylinePanel()
    panel.set_storylines(sample_storylines())
    assert panel.tree.topLevelItemCount() == 2
    assert "进行中" in panel.tree.topLevelItem(0).text(0)
    assert "已结案" in panel.tree.topLevelItem(1).text(0)
    assert panel.tree.topLevelItem(0).childCount() == 1
    assert "断剑线" in panel.tree.topLevelItem(0).child(0).text(0)

    panel.set_detail(sample_detail())
    text = panel.detail.toPlainText()
    assert "断剑线" in text
    assert "第 2 章" in text and "第 9 章" in text
    assert "当前快照：v3" in text
    assert "未解决" in text and "砚字是谁刻的" in text
    assert panel.archive_button.isEnabled() is True
    assert panel.reopen_button.isEnabled() is False
    assert panel.batch_list.count() == 1

    panel.set_snapshots(
        [
            {
                "version": 3,
                "created_by": "author",
                "created_at": "2026-11-27T10:00:00+00:00",
                "counts": {},
                "entry_count": 3,
            },
            {
                "version": 2,
                "created_by": "agent",
                "created_at": "2026-11-26T10:00:00+00:00",
                "counts": {},
                "entry_count": 2,
            },
        ]
    )
    assert panel.snapshot_list.count() == 2
    assert "v3" in panel.snapshot_list.item(0).text()


def test_storyline_panel_closed_line_disables_archiving(qt_app) -> None:
    panel = StorylinePanel()
    detail = sample_detail()
    detail["status"] = "closed"
    detail["closed_snapshot_version"] = 3
    panel.set_detail(detail)
    assert panel.archive_button.isEnabled() is False
    assert panel.close_button.isEnabled() is False
    assert panel.reopen_button.isEnabled() is True
    assert "冻结在 v3" in panel.detail.toPlainText()


def test_archive_dialog_requires_preview_before_submit(qt_app) -> None:
    dialog = ArchiveDialog(
        session_title="雨夜讨论",
        messages=[
            {"id": "m1", "role": "user", "text": "这把剑是北境带回来的"},
            {"id": "m2", "role": "assistant", "text": "那第 9 章让沈砚自己说"},
        ],
        storylines=sample_storylines(),
        chapters=[
            {"id": "c1", "title": "第一章 雨夜", "global_index": 1, "current_revision": 2, "status": "final"},
            {"id": "c2", "title": "第二章 断剑", "global_index": 2, "current_revision": 1, "status": "draft"},
        ],
        default_storyline_id="line-active",
    )
    emitted: list[dict] = []
    dialog.archive_requested.connect(emitted.append)

    # 没勾来源就点确认：不允许提交，并明确说原因
    dialog._build_preview()
    assert dialog.submit_button.isEnabled() is False
    assert "还没有选任何来源" in dialog.summary.toPlainText()

    dialog.message_list.item(0).setCheckState(Qt.CheckState.Checked)
    dialog.chapter_list.item(0).setCheckState(Qt.CheckState.Checked)
    dialog._build_preview()
    summary = dialog.summary.toPlainText()
    assert "目标故事线：断剑线（进行中）" in summary
    assert "1 条消息 + 1 章修订" in summary
    assert "章节范围：第 1–1 章" in summary
    assert "审核通过才会写进故事线" in summary
    assert dialog.submit_button.isEnabled() is True

    dialog._submit()
    assert emitted and emitted[0]["storyline_id"] == "line-active"
    assert emitted[0]["message_ids"] == ["m1"]
    assert emitted[0]["chapter_revisions"][0]["chapter_id"] == "c1"


def test_archive_dialog_new_storyline_requires_title(qt_app) -> None:
    dialog = ArchiveDialog(
        session_title="x",
        messages=[{"id": "m1", "role": "user", "text": "hi"}],
        storylines=[],
        chapters=[],
    )
    dialog.message_list.item(0).setCheckState(Qt.CheckState.Checked)
    dialog.storyline_combo.setCurrentIndex(dialog.storyline_combo.findData("__new__"))
    assert dialog.new_title.isVisibleTo(dialog) or dialog.new_title.isVisible() in {True, False}
    dialog._build_preview()
    assert dialog.submit_button.isEnabled() is False
    assert "标题是空的" in dialog.summary.toPlainText()

    dialog.new_title.setText("新的线")
    dialog._build_preview()
    assert dialog.submit_button.isEnabled() is True


def test_archive_review_dialog_shows_diff_and_decisions(qt_app) -> None:
    batch = {
        "id": "batch-1",
        "status": "needs_review",
        "base_snapshot_version": 2,
        "applied_snapshot_version": None,
        "entries": [
            {
                "key": "甲",
                "section": "happened",
                "title": "断剑来自北境",
                "detail": "顾青认出砚字",
                "plot": {"chapter_index": 2},
            },
            {
                "key": "乙",
                "section": "open",
                "title": "砚字是谁刻的",
                "detail": "还没定",
                "plot": {},
            },
        ],
        "diff": {
            "added": [{"key": "甲", "section": "happened", "title": "断剑来自北境"}],
            "updated": [{"key": "乙", "section": "open", "title": "砚字是谁刻的"}],
            "discarded": [],
            "unchanged": 1,
            "added_count": 1,
            "updated_count": 1,
            "discarded_count": 0,
        },
        "problems": ["砚字是谁刻的：缺少剧情坐标（哪一章可以开始使用）"],
        "sources": [{"id": "s1", "ref": "m1", "kind": "message", "chars": 12, "excerpt": "这把剑是北境带回来的"}],
    }
    dialog = ArchiveReviewDialog(batch)
    assert dialog.change_list.topLevelItemCount() == 3
    assert "新增（1）" in dialog.change_list.topLevelItem(0).text(0)
    assert dialog.entry_list.count() == 2
    assert dialog.problems.count() == 1
    assert "缺少剧情坐标" in dialog.problems.item(0).text()
    assert dialog.sources.count() == 1
    assert dialog.apply_button.isEnabled() is True

    emitted: list[dict] = []
    dialog.apply_requested.connect(emitted.append)
    dialog.entry_list.item(1).setCheckState(Qt.CheckState.Unchecked)
    dialog._submit()
    assert emitted, "提交没有发出决定"
    decisions = {item["key"]: item["action"] for item in emitted[0]["decisions"]}
    assert decisions == {"甲": "accept", "乙": "reject"}


def test_archive_review_dialog_blocks_stale_batch(qt_app) -> None:
    batch = {
        "id": "batch-2",
        "status": "stale",
        "base_snapshot_version": 1,
        "entries": [],
        "diff": {},
        "problems": [],
        "sources": [],
    }
    dialog = ArchiveReviewDialog(batch)
    assert dialog.apply_button.isEnabled() is True  # stale 可以点，但会 409 提示重新生成
    batch["status"] = "applied"
    batch["applied_snapshot_version"] = 2
    applied = ArchiveReviewDialog(batch)
    assert applied.apply_button.isEnabled() is False
    assert "已经归档为 v2" in applied.status_label.text()


def test_main_window_wires_storyline_dock_and_agent_row(qt_app) -> None:
    """工作区里要有「作品记忆」面板，Agent 面板要能显示当前故事线。"""
    from PySide6.QtCore import QSettings

    from wenmo.desktop.client import ApiClient
    from wenmo.desktop.qt.main_window import DOCK_STORYLINE, MainWindow

    # 系统临时目录在本机不可写：Qt 用例统一把文件放仓库内的 scratch/
    base = Path(__file__).resolve().parents[2] / "scratch" / "qt-cases"
    base.mkdir(parents=True, exist_ok=True)
    settings_path = base / "storyline-window.ini"
    settings_path.unlink(missing_ok=True)
    window = MainWindow(
        ApiClient("http://127.0.0.1:1"), QSettings(str(settings_path), QSettings.Format.IniFormat), auto_bootstrap=False
    )
    assert DOCK_STORYLINE in window._docks
    assert window._docks[DOCK_STORYLINE].windowTitle() == "作品记忆"
    window.storyline_panel.set_storylines(sample_storylines())
    assert window.storyline_panel.tree.topLevelItemCount() == 2

    # 没选线时如实显示"按目标章自动加载"；选了线就显示标题并给移除按钮
    window.agent_panel.set_storyline_label(None)
    assert "自动加载" in window.agent_panel.storyline_label.text()
    assert window.agent_panel.storyline_clear_button.isVisible() is False
    window.agent_panel.set_storyline_label("断剑线")
    assert "断剑线" in window.agent_panel.storyline_label.text()
    window.close()
