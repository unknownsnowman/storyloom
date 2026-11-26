"""资产审核三栏与交接对话框的 Qt 冒烟（offscreen，需 `RUN_QT_TESTS=1`）。

这两块最容易"看起来正常但数据没接上"：
审核队列要真的按分组建树、中栏要显示版本字段、右栏要显示证据与失效原因；
交接对话框必须把作者的编辑结果原样带出来（不能悄悄用草稿覆盖）。
"""

from __future__ import annotations

import os

import pytest

pytestmark = [pytest.mark.qt]

if os.environ.get("RUN_QT_TESTS") != "1":  # pragma: no cover
    pytest.skip("需要 RUN_QT_TESTS=1", allow_module_level=True)

from wenmo.desktop.qt.app import create_application  # noqa: E402
from wenmo.desktop.qt.panels import HandoffDialog, ReviewPanel  # noqa: E402


@pytest.fixture(scope="session")
def qt_app():
    app = create_application(["wenmo-test"])
    yield app


def sample_queue() -> dict[str, list[dict]]:
    def item(name: str, kind: str = "entity", version: int = 1, note: str = "") -> dict:
        return {
            "id": f"asset-{name}",
            "kind": kind,
            "kind_label": "实体",
            "name": name,
            "aliases": [],
            "status": "candidate",
            "note": note,
            "current_version": version,
            "valid_evidence_count": 1,
            "participates": False,
        }

    return {
        "conflict": [item("沈砚", note="新抽取与已确认说法不一致：年龄")],
        "missing_evidence": [item("断剑")],
        "candidate": [item("顾青"), item("雨夜来访", kind="event")],
        "needs_review": [],
        "confirmed": [],
    }


def test_review_panel_groups_and_selection(qt_app) -> None:
    panel = ReviewPanel()
    seen: list[str] = []
    panel.asset_selected.connect(seen.append)
    panel.set_queue(sample_queue())

    assert panel.queue.topLevelItemCount() == 4  # 只建非空分组的标题？按实现建全部 4 个分组
    labels = [panel.queue.topLevelItem(i).text(0) for i in range(panel.queue.topLevelItemCount())]
    assert any(label.startswith("冲突待裁决") for label in labels)
    assert any("待补证据" in label for label in labels)

    conflict_group = next(
        panel.queue.topLevelItem(i)
        for i in range(panel.queue.topLevelItemCount())
        if panel.queue.topLevelItem(i).text(0).startswith("冲突待裁决")
    )
    assert conflict_group.childCount() == 1
    panel.queue.setCurrentItem(conflict_group.child(0))
    assert seen == ["asset-沈砚"]
    assert panel.resolve_button.isEnabled() is False  # 还没 set_asset，按不可用处理
    panel.deleteLater()


def test_review_panel_shows_versions_and_evidence(qt_app) -> None:
    panel = ReviewPanel()
    detail = {
        "id": "asset-1",
        "kind": "entity",
        "kind_label": "实体",
        "name": "沈砚",
        "aliases": ["沈三"],
        "status": "needs_review",
        "note": "新抽取与已确认说法不一致：年龄",
        "current_version": 2,
        "participates": False,
        "versions": [
            {
                "version": 2,
                "fields": {"年龄": "约四十"},
                "summary": "剑客",
                "created_by": "agent",
                "created_at": "",
                "is_current": True,
            },
            {
                "version": 1,
                "fields": {"年龄": "约三十"},
                "summary": "剑客",
                "created_by": "agent",
                "created_at": "",
                "is_current": False,
            },
        ],
        "evidence": [
            {
                "id": "ev-1",
                "chapter_id": "chapter-1",
                "revision": 1,
                "start": 4,
                "end": 10,
                "valid": True,
                "invalid_reason": "",
                "anchor": "沈砚推门进来",
                "excerpt": "沈砚推门进来",
            },
            {
                "id": "ev-2",
                "chapter_id": "chapter-2",
                "revision": 3,
                "start": 0,
                "end": 4,
                "valid": False,
                "invalid_reason": "重新定稿后找不到这段锚点",
                "anchor": "断剑",
                "excerpt": "",
            },
        ],
        "valid_evidence_count": 1,
    }
    panel.set_asset(detail, conflict=True)

    text = panel.fields.toPlainText()
    assert "沈砚" in text
    assert "第 2 版（当前）" in text
    assert "约四十" in text
    assert "约三十" in text
    assert panel.evidence.count() == 2
    assert "有效]" in panel.evidence.item(0).text()
    assert "失效" in panel.evidence.item(1).text()
    assert panel.resolve_button.isEnabled() is True
    panel.deleteLater()


def test_evidence_activation_carries_offsets(qt_app) -> None:
    panel = ReviewPanel()
    seen: list[tuple[str, int, int]] = []
    panel.evidence_open_requested.connect(lambda cid, start, end: seen.append((cid, start, end)))
    panel.set_asset(
        {
            "id": "asset-1",
            "kind": "entity",
            "kind_label": "实体",
            "name": "沈砚",
            "aliases": [],
            "status": "confirmed",
            "note": "",
            "current_version": 1,
            "participates": True,
            "versions": [],
            "evidence": [
                {
                    "id": "ev-1",
                    "chapter_id": "chapter-1",
                    "revision": 1,
                    "start": 4,
                    "end": 10,
                    "valid": True,
                    "invalid_reason": "",
                    "anchor": "沈砚推门进来",
                    "excerpt": "沈砚推门进来",
                }
            ],
            "valid_evidence_count": 1,
        },
        conflict=False,
    )
    panel._on_evidence_activated(panel.evidence.item(0))
    assert seen == [("chapter-1", 4, 10)]
    panel.deleteLater()


def test_handoff_dialog_returns_edited_summary(qt_app) -> None:
    dialog = HandoffDialog("草稿摘要", project_title="测试作品")
    dialog.title_edit.setText("雨夜这一章")
    dialog.summary_edit.setPlainText("我改过的摘要")
    title, summary = dialog.payload()
    assert title == "雨夜这一章"
    assert summary == "我改过的摘要"
    dialog.deleteLater()
