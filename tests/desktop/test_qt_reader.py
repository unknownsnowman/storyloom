"""资料库界面（W4）的 Qt 冒烟：列表 / 命中 / 阅读浮窗高亮。

关注的是"呈现有没有接上数据"：
文档状态文案、命中卡的行文（文件名 + 区间）、浮窗的高亮与翻页按钮可用性。
"""

from __future__ import annotations

import os

import pytest

pytestmark = [pytest.mark.qt]

if os.environ.get("RUN_QT_TESTS") != "1":  # pragma: no cover
    pytest.skip("需要 RUN_QT_TESTS=1", allow_module_level=True)

from wenmo.desktop.qt.app import create_application  # noqa: E402
from wenmo.desktop.qt.panels import ReaderPanel, ReaderWindow  # noqa: E402


@pytest.fixture(scope="session")
def qt_app():
    app = create_application(["wenmo-test"])
    yield app


def test_reader_panel_lists_documents_and_hits(qt_app) -> None:
    panel = ReaderPanel()
    panel.set_library(
        {
            "library_id": "lib-1",
            "documents": 2,
            "bytes": 2048,
            "chunks": 12,
            "quota": {"max_documents": 300, "max_chunks": 200000, "max_bytes": 5 * 1024**3, "soft_delete_days": 30},
            "chunks_ratio": 0.0,
            "bytes_ratio": 0.0,
        }
    )
    assert "2 篇" in panel.quota_label.text()

    panel.set_documents(
        [
            {"id": "d1", "filename": "雨夜设定.md", "status": "ready", "stage_note": "", "chunk_count": 4},
            {"id": "d2", "filename": "资料.pdf", "status": "failed", "stage_note": "失败", "chunk_count": 0},
        ]
    )
    assert panel.documents.count() == 2
    assert "雨夜设定.md" in panel.documents.item(0).text()

    panel.set_hits(
        {
            "mode": "vector_lexical",
            "degraded_reason": None,
            "hits": [
                {
                    "document_id": "d1",
                    "filename": "雨夜设定.md",
                    "chunk_id": "c1",
                    "index": 0,
                    "start": 10,
                    "end": 60,
                    "text": "断剑的来历与北境那场败仗有关",
                    "score": 0.03,
                }
            ],
        }
    )
    assert panel.hits.count() == 1
    assert "10–60" in panel.hits.item(0).text()
    assert panel.current_hit() is None  # 未选中
    panel.hits.setCurrentRow(0)
    assert panel.current_hit()["chunk_id"] == "c1"
    panel.deleteLater()


def test_reader_panel_empty_states(qt_app) -> None:
    panel = ReaderPanel()
    panel.set_documents([])
    assert "还没有资料" in panel.documents.item(0).text()
    panel.set_hits({"mode": "lexical_only", "degraded_reason": "没有配置 EMBEDDING_BASE_URL", "hits": []})
    assert "没有命中" in panel.hits.item(0).text()
    assert "lexical_only" in panel.status_label.text()
    panel.deleteLater()


def test_reader_window_highlights_range(qt_app) -> None:
    window = ReaderWindow()
    window.show_window(
        {
            "document_id": "d1",
            "total_length": 400,
            "window_start": 0,
            "window_end": 200,
            "text": "雨夜里，沈砚推门进来。断剑放在桌上。",
            "highlight": [4, 12],
            "prev_start": None,
            "next_start": 200,
            "chunk_bounds": [4, 12],
        },
        filename="雨夜设定.md",
    )
    assert "雨夜设定.md" in window.title_label.text()
    assert not window.prev_button.isEnabled()  # 第一段
    assert window.next_button.isEnabled()  # 还有下一段
    html = window.body.toHtml()
    assert "background" in html  # 高亮底色
    window.deleteLater()


def test_reader_window_emits_next_offset(qt_app) -> None:
    window = ReaderWindow()
    offsets: list[int] = []
    window.window_requested.connect(offsets.append)
    window.show_window(
        {
            "document_id": "d1",
            "total_length": 1000,
            "window_start": 200,
            "window_end": 400,
            "text": "中间一段文字。",
            "highlight": None,
            "prev_start": 0,
            "next_start": 400,
            "chunk_bounds": None,
        },
        filename="资料.md",
    )
    window.next_button.click()
    assert offsets == [400]
    window.deleteLater()


def test_library_panel_shows_embedding_status(qt_app) -> None:
    panel = ReaderPanel()
    panel.set_embedding_status(
        {
            "backend": "local",
            "model": "bge-small-zh-v1.5",
            "signature": "local:bge-small-zh-v1.5",
            "dim": 512,
            "local_only": True,
            "available": True,
            "hint": "",
        }
    )
    assert "local/bge-small-zh-v1.5" in panel.model_label.text()
    assert "就绪" in panel.model_label.text()
    assert "仅本地" in panel.model_label.text()
    panel.deleteLater()


def test_library_panel_warns_when_model_unavailable(qt_app) -> None:
    panel = ReaderPanel()
    panel.set_embedding_status(
        {
            "backend": "local",
            "model": "bge-small-zh-v1.5",
            "signature": "local:bge-small-zh-v1.5",
            "dim": 512,
            "local_only": True,
            "available": False,
            "hint": "本地向量化需要 sentence-transformers + bge-small-zh-v1.5",
        }
    )
    assert "不可用" in panel.model_label.text()
    assert "sentence-transformers" in panel.status_label.text()
    panel.deleteLater()


def test_reindex_button_needs_selected_document(qt_app) -> None:
    panel = ReaderPanel()
    seen: list[str] = []
    panel.reindex_requested.connect(seen.append)
    panel.set_documents([{"id": "doc-1", "filename": "a.md", "status": "ready", "stage_note": "", "chunk_count": 2}])
    assert panel.reindex_button.isEnabled() is False
    panel.documents.setCurrentRow(0)
    assert panel.reindex_button.isEnabled() is True
    panel.reindex_button.click()
    assert seen == ["doc-1"]
    panel.deleteLater()
