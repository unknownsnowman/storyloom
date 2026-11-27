"""界面截图：把工作区在几个典型窗口宽度下落成 PNG（W5 视觉走查的可复核证据）。

用法：

    .venv\\Scripts\\python.exe scripts\\screenshots.py

产物在 `docs/screenshots/`：

| 文件 | 场景 |
|---|---|
| `01-wide-1440.png` | 1440 × 900 默认工作区（目录 / 对话 / 正文） |
| `02-narrow-900.png` | 900 × 900 窄窗口（目录自动折叠） |
| `03-bottom-panels.png` | 打开底部资料库 / 审核 / 任务面板 |
| `04-floating-reader.png` | 阅读浮窗（资料命中定位） |

这些是 offscreen 渲染，字体与真实机器可能略有差异；用途是"布局是否如设计"，
不是像素级基线（真机走查见 docs/RELEASE.md 的 W5 清单）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# offscreen 渲染默认找不到系统字体目录 → 中文会变成方块。
# Windows 上指向 C:\Windows\Fonts；其它平台按需覆盖 QT_QPA_FONTDIR。
if sys.platform.startswith("win"):
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtWidgets import QDockWidget  # noqa: E402

from wenmo.desktop.client import ApiClient  # noqa: E402
from wenmo.desktop.qt.app import create_application  # noqa: E402
from wenmo.desktop.qt.main_window import (  # noqa: E402
    DOCK_AGENT,
    DOCK_CATALOG,
    DOCK_EDITOR,
    DOCK_JOBS,
    DOCK_READER,
    DOCK_REVIEW,
    MainWindow,
)
from wenmo.desktop.qt.panels import ReaderWindow  # noqa: E402

OUT = ROOT / "docs" / "screenshots"


def make_window(settings_path: Path) -> MainWindow:
    # 每个场景用干净的布局配置：否则会把上一轮（比如窄窗口）的布局带进来
    settings_path.unlink(missing_ok=True)
    settings = QSettings(str(settings_path), QSettings.Format.IniFormat)
    window = MainWindow(ApiClient("http://127.0.0.1:1"), settings, auto_bootstrap=False)
    seed_demo_data(window)
    return window


def seed_demo_data(window: MainWindow) -> None:
    """用假数据填充（W0 的"用假数据验证布局"要求）。"""
    window.catalog_panel.set_projects([{"id": "p1", "title": "雨夜长篇"}], current_id="p1")
    window.catalog_panel.set_tree(
        {
            "project": {"title": "雨夜长篇"},
            "volumes": [
                {
                    "id": "v1",
                    "title": "第一卷 雨与剑",
                    "order_index": 1,
                    "chapters": [
                        {
                            "id": "c1",
                            "title": "第一章 雨夜",
                            "order_index": 1,
                            "global_index": 1,
                            "status": "final",
                            "current_revision": 3,
                            "word_count": 2450,
                        },
                        {
                            "id": "c2",
                            "title": "第二章 断剑",
                            "order_index": 2,
                            "global_index": 2,
                            "status": "draft",
                            "current_revision": 1,
                            "word_count": 1820,
                        },
                    ],
                }
            ],
            "chapter_count": 2,
            "total_word_count": 4270,
        }
    )
    window.editor_panel.load_chapter(
        {
            "id": "c1",
            "title": "第一章 雨夜",
            "current_revision": 3,
            "status": "final",
            "content": "雨夜里，沈砚推门进来，斗笠上的水顺着门槛淌。\n\n他把断剑放在桌上，没说话。\n\n顾青抬头看了他一眼，认出剑身上的「砚」字。",
        }
    )
    window.agent_panel.set_target("第一章 雨夜")
    window.agent_panel.auth_label.setText("授权：build / 意图 write_content")
    window.agent_panel.load_messages(
        [
            {"role": "user", "parts": [{"type": "text", "text": "帮我给这一章写一句更冷的收束"}]},
            {"role": "assistant", "parts": [{"type": "text", "text": "我加了一句收束，你在编辑器里看差异再决定。"}]},
        ]
    )
    window.agent_panel.handle_event(
        {
            "type": "tool.call",
            "call_id": "call_0",
            "tool": "chapter_propose",
            "title": "提议改稿",
            "args": {"content": "他忽然明白，这把剑是从北境带回来的。" * 3, "title": "补一句收束"},
            "needs_confirmation": False,
            "display": {"kind": "diff", "label": "改稿候选", "target": "candidate"},
        }
    )
    window.agent_panel.handle_event(
        {
            "type": "tool.result",
            "call_id": "call_0",
            "tool": "chapter_propose",
            "ok": True,
            "summary": "已生成改稿候选（整章）：基于 revision=3，生成后约 74 字",
            "display": {"kind": "diff", "label": "改稿候选", "candidate_id": "cand-1"},
        }
    )
    window.reader_panel.set_library(
        {
            "library_id": "lib-1",
            "documents": 2,
            "bytes": 18_432,
            "chunks": 12,
            "quota": {"max_documents": 300, "max_chunks": 200000, "max_bytes": 5 * 1024**3, "soft_delete_days": 30},
            "chunks_ratio": 0.0001,
            "bytes_ratio": 0.000003,
        }
    )
    window.reader_panel.set_documents(
        [
            {"id": "d1", "filename": "雨夜设定.md", "status": "ready", "stage_note": "就绪", "chunk_count": 8},
            {
                "id": "d2",
                "filename": "北境战史.docx",
                "status": "embedding",
                "stage_note": "向量化中（4/9）",
                "chunk_count": 9,
            },
        ]
    )
    window.reader_panel.set_hits(
        {
            "mode": "vector_lexical",
            "degraded_reason": None,
            "hits": [
                {
                    "document_id": "d1",
                    "filename": "雨夜设定.md",
                    "chunk_id": "k1",
                    "index": 0,
                    "start": 10,
                    "end": 77,
                    "text": "沈砚在雨夜带着断剑来找顾青，雨声压住了两人的对话。",
                    "score": 0.031,
                },
                {
                    "document_id": "d2",
                    "filename": "北境战史.docx",
                    "chunk_id": "k2",
                    "index": 3,
                    "start": 420,
                    "end": 520,
                    "text": "北境那场败仗之后，军中流传着断剑的说法。",
                    "score": 0.016,
                },
            ],
        }
    )
    window.review_panel.set_queue(
        {
            "conflict": [
                {"id": "a1", "kind_label": "实体", "name": "沈砚", "current_version": 2, "status": "needs_review"}
            ],
            "missing_evidence": [],
            "candidate": [
                {"id": "a2", "kind_label": "实体", "name": "断剑", "current_version": 1, "status": "candidate"},
                {"id": "a3", "kind_label": "伏笔", "name": "剑身上的砚字", "current_version": 1, "status": "candidate"},
            ],
            "needs_review": [],
            "confirmed": [
                {"id": "a4", "kind_label": "事件", "name": "雨夜来访", "current_version": 1, "status": "confirmed"}
            ],
        }
    )
    window.jobs_panel.set_jobs(
        [
            {
                "id": "j1",
                "kind": "extract_assets",
                "status": "ok",
                "stage": "extracted",
                "attempts": 1,
                "max_attempts": 3,
                "last_error": "",
            },
            {
                "id": "j2",
                "kind": "ingest_document",
                "status": "running",
                "stage": "向量化中",
                "attempts": 1,
                "max_attempts": 3,
                "last_error": "",
            },
            {
                "id": "j3",
                "kind": "cleanup_documents",
                "status": "failed",
                "stage": "失败",
                "attempts": 3,
                "max_attempts": 3,
                "last_error": "PURGE_LOCK_TIMEOUT",
            },
        ]
    )
    window.chapter_title_label.setText("第一章 雨夜")
    window.status_save.setText("已保存")
    window.status_revision.setText("r3")
    window.status_words.setText("2450 字")
    window.status_run.setText("已完成")


def grab(window: MainWindow, name: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / name
    window.grab().save(str(path), "PNG")
    print(f"  ✓ {path.relative_to(ROOT)} ({window.width()}×{window.height()})", flush=True)


def main() -> int:
    app = create_application(["wenmo-shot"])
    (ROOT / "scratch").mkdir(parents=True, exist_ok=True)

    print("== 生成界面截图 ==", flush=True)
    wide = make_window(ROOT / "scratch" / "shot-wide.ini")
    wide.resize(1440, 900)
    wide.show()
    app.processEvents()
    grab(wide, "01-wide-1440.png")

    for name in (DOCK_READER, DOCK_REVIEW, DOCK_JOBS):
        wide._toggle_dock(name, True)
    wide._docks[DOCK_REVIEW].raise_()
    app.processEvents()
    grab(wide, "03-bottom-panels.png")
    wide.close()

    narrow = make_window(ROOT / "scratch" / "shot-narrow.ini")
    narrow.resize(900, 900)
    narrow.show()
    app.processEvents()
    assert not narrow._docks[DOCK_CATALOG].isVisible(), "窄窗口应自动折叠目录"
    grab(narrow, "02-narrow-900.png")
    narrow.close()

    reader = ReaderWindow()
    reader.show_window(
        {
            "document_id": "d1",
            "total_length": 1200,
            "window_start": 0,
            "window_end": 260,
            "text": "雨夜设定\n\n沈砚在雨夜带着断剑来找顾青，雨声压住了两人的对话。\n\n断剑的来历与北境那场败仗有关，剑身上刻着一个「砚」字。\n\n顾青在灯下看了很久，最后只说了一句：这不是你的剑。",
            "highlight": [41, 108],
            "prev_start": None,
            "next_start": 260,
            "chunk_bounds": [41, 108],
        },
        filename="雨夜设定.md",
    )
    reader.resize(760, 620)
    reader.show()
    app.processEvents()
    print("  ✓ docs/screenshots/04-floating-reader.png (760×620)", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    reader.grab().save(str(OUT / "04-floating-reader.png"), "PNG")
    reader.close()

    print("\n截图完成（全部 offscreen 渲染）", flush=True)
    _ = Qt
    _ = QDockWidget
    _ = DOCK_AGENT
    _ = DOCK_EDITOR

    missing = [name for name in EXPECTED if not (OUT / name).is_file() or (OUT / name).stat().st_size == 0]
    if missing:
        print(f"截图缺失或为空：{'、'.join(missing)}", flush=True)
        return 1
    return 0


EXPECTED = ("01-wide-1440.png", "02-narrow-900.png", "03-bottom-panels.png", "04-floating-reader.png")


def hard_exit(code: int) -> None:
    """结束进程，跳过解释器与 Qt 的析构。

    为什么必须这样：截图落盘后，offscreen Qt 在退出阶段会偶发崩溃
    （实测 `0xC0000409` STATUS_STACK_BUFFER_OVERRUN，约 1/3 概率），
    把"其实成功了"的截图跑成验收失败。而 `os._exit` 走 `ExitProcess`，
    会对每个已加载 DLL 跑 `DllMain(PROCESS_DETACH)`——Qt 的析构又会卡住不退。
    所以 Windows 上直接 `TerminateProcess`（实测 4/4 稳定退出码 0），其它平台用 `os._exit`。
    真正的失败（缺图 / 断言不成立）在这之前就已经以非零码返回。
    """
    sys.stdout.flush()
    sys.stderr.flush()
    if sys.platform.startswith("win"):
        import ctypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # 必须显式声明：默认 `c_int` 会把 `GetCurrentProcess()` 的伪句柄 -1
        # 截成 0xFFFFFFFF，TerminateProcess 于是失败，随后还是走回 ExitProcess 卡死。
        k32.GetCurrentProcess.argtypes = []
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        k32.TerminateProcess.restype = ctypes.c_int
        k32.TerminateProcess(k32.GetCurrentProcess(), code)
    os._exit(code)


if __name__ == "__main__":
    hard_exit(main())
