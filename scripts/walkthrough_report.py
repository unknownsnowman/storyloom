"""桌面真机走查的**可自动化部分**：长章节编辑、差异渲染、键盘确认、未保存提示。

用法：

    .venv\\Scripts\\python.exe scripts\\walkthrough_report.py

产物：`docs/WALKTHROUGH-REPORT.md`（自动项结论 + 必须人工勾选的清单）

为什么单独做：真机走查的价值在"人在真屏幕上看"，但其中一半的结论可以用
offscreen Qt 量出来（打开 3 万字要多久、差异渲染多少行、快捷键是否真的绑定）。
把能量化的先量化，人工只需看真正需要眼睛的部分。
"""

from __future__ import annotations

import os
import sys
import time
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if sys.platform.startswith("win"):
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
os.environ.setdefault("JOBS_AUTOSTART", "0")
import importlib.util

# 装了本地模型就按 local 探测（走 find_spec，不导入 torch）；否则退回测试替身
os.environ.setdefault("EMBEDDING_BACKEND", "local" if importlib.util.find_spec("sentence_transformers") else "fake")
os.environ.setdefault("APP_ENV", "test")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from PySide6.QtCore import QSettings, Qt  # noqa: E402
from PySide6.QtGui import QTextDocument  # noqa: E402

from wenmo.agent.events import EventType, validate_event_order  # noqa: E402
from wenmo.desktop import presentation  # noqa: E402
from wenmo.desktop.client import ApiClient  # noqa: E402
from wenmo.desktop.qt.app import create_application  # noqa: E402
from wenmo.desktop.qt.main_window import MainWindow  # noqa: E402
from wenmo.desktop.qt.panels import CandidateDialog, RevisionDialog  # noqa: E402
from wenmo.writing import diff  # noqa: E402

LONG_CHAPTER = "雨夜里，沈砚推门进来，斗笠上的水顺着门槛淌。他把断剑放在桌上，没说话。\n\n" * 700


def measure(label: str, fn):
    started = time.perf_counter()
    value = fn()
    elapsed = (time.perf_counter() - started) * 1000
    print(f"  ✓ {label} — {elapsed:.0f} ms", flush=True)
    return elapsed, value


def main() -> int:
    results: list[tuple[str, str, str]] = []
    app = create_application(["walkthrough"])
    settings_path = ROOT / "scratch" / "walkthrough.ini"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.unlink(missing_ok=True)

    window = MainWindow(
        ApiClient("http://127.0.0.1:1"), QSettings(str(settings_path), QSettings.Format.IniFormat), auto_bootstrap=False
    )
    window.resize(1440, 900)
    window.show()
    app.processEvents()

    print("== 可自动化的走查项 ==", flush=True)

    # 1) 长章节打开耗时（3 万字级别）
    chapter_chars = len(LONG_CHAPTER)
    elapsed, _ = measure(
        f"打开 {chapter_chars} 字章节",
        lambda: window.editor_panel.load_chapter(
            {"id": "c-long", "title": "长章节", "current_revision": 1, "status": "draft", "content": LONG_CHAPTER}
        ),
    )
    results.append(("长章节打开（3 万字）", f"{elapsed:.0f} ms", "不足 1.5s 视为可接受" if elapsed < 1500 else "偏慢"))

    # 2) 未保存提示
    window.editor_panel.body.setPlainText(LONG_CHAPTER + "\n\n作者刚加的一句。")
    app.processEvents()
    dirty_label = window.editor_panel.save_state_label.text()
    results.append(("编辑后有未保存提示", dirty_label, "应显示「有未保存的修改」"))

    # 3) 修订差异渲染（同长度两版对比）
    elapsed, payload = measure(
        "同长度两版差异渲染", lambda: diff.diff_payload(LONG_CHAPTER, LONG_CHAPTER + "\n\n新结尾。")
    )
    results.append(
        (
            "差异渲染（1400 段）",
            f"{elapsed:.0f} ms / {payload['stats']['added']} 增 {payload['stats']['removed']} 删",
            "少于 300ms 视为可接受",
        )
    )

    # 4) 修订历史对话框
    revisions = [
        {
            "revision": 2,
            "created_by": "agent",
            "word_count": 1024,
            "content_hash": "x",
            "created_at": "2026-01-02T00:00:00",
            "content": LONG_CHAPTER + "新结尾。",
        },
        {
            "revision": 1,
            "created_by": "user",
            "word_count": 1000,
            "content_hash": "y",
            "created_at": "2026-01-01T00:00:00",
            "content": LONG_CHAPTER,
        },
    ]
    elapsed, dialog = measure(
        "打开修订历史（含差异）",
        lambda: _revision_dialog(window, revisions),
    )
    results.append(("修订历史差异", f"{elapsed:.0f} ms", "对话框可打开且默认渲染最新一版"))
    dialog.deleteLater()

    # 5) 改稿候选对话框（含三方差异）
    candidate = {
        "id": "cand-1",
        "chapter_id": "c-1",
        "chapter_title": "第一章 雨夜",
        "title": "收束",
        "status": "proposed",
        "stale": False,
        "base_revision": 2,
        "current_revision": 2,
        "word_count_before": 1000,
        "word_count_after": 1040,
        "diff": payload,
        "three_way": {"can_fast_forward": True},
        "candidate_content": LONG_CHAPTER + "新结尾。",
        "can_apply": True,
    }
    elapsed, cand_dialog = measure("打开改稿候选预览", lambda: CandidateDialog(candidate, window))
    results.append(("改稿候选预览", f"{elapsed:.0f} ms", "含目标章节与差异"))
    cand_dialog.deleteLater()

    # 6) 键盘绑定
    shortcuts: list[str] = []
    for action in window.actions():
        key = action.shortcut().toString()
        if key:
            shortcuts.append(f"{action.text()}={key}")
    bindings = "；".join(shortcuts[:8])
    results.append(("键盘快捷键已绑定", bindings, "发送/保存/布局/字号都应存在"))

    # 7) 事件顺序契约（界面据 seq 重连）
    types = [
        EventType.message_start,
        EventType.tool_call,
        EventType.tool_result,
        EventType.text_final,
        EventType.run_finished,
    ]
    problems = validate_event_order(types)
    results.append(("事件顺序契约", "合规" if not problems else str(problems), "SSE 重连依赖 seq 与顺序"))

    # 8) 布局：窄窗口折叠 / 恢复默认
    window.resize(900, 900)
    app.processEvents()
    collapsed = not window._docks["dock.catalog"].isVisible()
    window.reset_layout()
    app.processEvents()
    restored = window._docks["dock.catalog"].isVisible()
    results.append(("窄窗口折叠与恢复默认", f"折叠={collapsed} 恢复={restored}", "两处都应成立"))

    # 9) 目标显示（工作包 1 的统一口径）
    window.agent_panel.set_target("第三章")
    target_ok = "第三章" in window.agent_panel.target_label.text()
    window.agent_panel.set_target(None)
    target_unset_ok = "未设置" in window.agent_panel.target_label.text()
    results.append(("写入目标显示", f"设置={target_ok} 未设={target_unset_ok}", "有目标显示章名，无目标显示未设置"))

    # 10) 向量模型状态探测：不能因为"打开资料库"就加载 15s 的权重
    from wenmo.references import embedding

    elapsed_status, status = measure("向量模型状态探测（快速）", lambda: embedding.status())
    results.append(
        (
            "资料库打开时的模型状态探测",
            f"{elapsed_status:.0f} ms（{status.signature}，可用={status.available}）",
            "低于 200ms 视为不阻塞界面（真加载只在首次向量化时发生）",
        )
    )

    # 11) 未保存草稿时定稿按钮应禁用（定稿冻的是已保存的那一版）
    window.editor_panel.load_chapter(
        {"id": "c-guard", "title": "未保存检查", "current_revision": 1, "status": "draft", "content": "原文。"}
    )
    fresh_enabled = window.editor_panel.finalize_button.isEnabled()
    window.editor_panel.body.setPlainText("原文。作者刚改的一句。")
    app.processEvents()
    dirty_blocked = not window.editor_panel.finalize_button.isEnabled()
    results.append(
        (
            "未保存草稿时定稿被拦",
            f"干净时可点={fresh_enabled}；改动后禁用={dirty_blocked}",
            "两项都应为 True（否则会把旧版正文当成定稿内容）",
        )
    )

    # 12) 对话：加载停在最新 + 上翻时不被流式抢回
    from wenmo.desktop.qt.panels import AgentPanel

    probe = AgentPanel()
    probe.resize(420, 320)
    probe.show()
    app.processEvents()
    probe.load_messages(
        [{"role": "assistant", "parts": [{"type": "text", "text": f"第{index}条历史。" * 30}]} for index in range(30)]
    )
    for _ in range(6):
        app.processEvents()
    bar = probe.scroll.verticalScrollBar()
    lands_at_bottom = bar.value() >= bar.maximum() - 2
    bar.setValue(0)
    app.processEvents()
    before = bar.value()
    probe.handle_event({"type": "text.delta", "text": "流式新增。"})
    app.processEvents()
    scroll_kept = bar.value() == before
    probe.close()
    probe.deleteLater()
    results.append(
        (
            "对话滚动行为",
            f"载入停在最新={'是' if lands_at_bottom else '否'}；上翻不被抢={'是' if scroll_kept else '否'}",
            "两项都应为「是」",
        )
    )

    window.close()

    # 13) 文本测量（用于人工比对字号/行宽）
    document = QTextDocument()
    document.setPlainText("雨" * 40)
    width = document.idealWidth()
    results.append(
        (
            "40 字行宽（当前正文字号）",
            f"{width:.0f} px",
            "设计目标是 36–42 个汉字/行（此处按默认字体测量，仅作量级参考）",
        )
    )

    _write_report(results)
    print("\n走查报告已生成", flush=True)
    _ = Qt
    _ = presentation
    return 0


def _revision_dialog(window: MainWindow, revisions: list[dict]) -> RevisionDialog:
    dialog = RevisionDialog({"id": "c-1", "title": "第一章 雨夜", "current_revision": 2}, revisions, window)
    dialog.show()
    return dialog


def _write_report(results: list[tuple[str, str, str]]) -> None:
    lines = [
        "# 桌面走查记录",
        "",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}（`scripts/walkthrough_report.py`，offscreen 渲染）",
        "> 自动项是「能量化的先量化」；需要真屏幕/多屏/真机键盘的部分列在最后，等你勾。",
        "",
        "## 一、自动项结论",
        "",
        "| 项 | 实测 | 判定口径 |",
        "|---|---|---|",
    ]
    for name, value, rule in results:
        lines.append(f"| {name} | {value} | {rule} |")
    lines += [
        "",
        "## 二、必须人工勾选的项（真机）",
        "",
        "| # | 项 | 怎么验 | 结果 |",
        "|---|---|---|---|",
        "| 1 | 1440×900 三栏布局 | 打开桌面端，对照 `docs/screenshots/01-wide-1440.png` | ☐ |",
        "| 2 | 面板停靠/浮动/叠放 | 拖标题栏到另一侧、拖出成浮窗、标签叠放 | ☐ |",
        "| 3 | 窄窗口折叠目录 | 把窗口拉窄到 1080 以下，目录应自动折叠，`Alt+1` 可打开 | ☐ |",
        "| 4 | 重启恢复布局 | 调完布局关掉程序再开，位置与可见性一致 | ☐ |",
        "| 5 | 多显示器 | 阅读浮窗拖到第二屏，关掉程序再开；拔掉第二屏后浮窗不跑到屏幕外 | ☐ |",
        "| 6 | 高 DPI（125%/150%） | 字号与差异标记不发糊、不裁切 | ☐ |",
        "| 7 | 纯键盘 | `Alt+1..6` 切面板、`Ctrl+Return` 发送、`Ctrl+Shift+S` 保存、`Ctrl++/-` 调字号、Tab 走到「确认执行」 | ☐ |",
        "| 8 | 长文本输入与流式渲染 | 3 万字章节滚动/保存不卡；流式输出时手动上滚不被抢回底部 | ☐ |",
        "| 9 | 错误反馈 | 停掉服务后点保存，界面应给出可读原因而不是转圈 | ☐ |",
        "| 10 | 未保存稿与定稿 | 改完不保存直接点定稿，应提示先保存；保存后才允许定稿 | ☐ |",
        "",
        "## 三、已知需要留意的地方",
        "",
        "- offscreen 渲染的字体与真机可能略有差异（截图仅供布局比对，不是像素基线）",
        "- 中文界面优先使用系统中文字体（`Microsoft YaHei UI` / `PingFang SC` / `Noto Sans CJK SC` 之一），",
        "  若装了精简版 Windows 缺这些字体，界面会回退到 Qt 默认字体，可能出现方块字",
        "- 窄窗口阈值固定 1080px（`presentation.layout_mode`），如果你的常用分辨率更窄，可调这个阈值",
        "",
    ]
    path = ROOT / "docs" / "WALKTHROUGH-REPORT.md"
    path.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
