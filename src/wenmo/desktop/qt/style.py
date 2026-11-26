"""主题：颜色集中在这里，QSS 只写 Qt 真正支持的属性。

两个踩过的坑（写进注释，别再犯）：

1. QSS 里出现 `line-height`、`:not(...)`、`font-size: 14px` 会让**整张**样式表
   解析失败 → 界面掉回默认样式。字体一律用 `QFont` 在代码里设（pt），
   行距用 QTextEdit 的文档块格式设置。
2. 颜色不要散落在各 panel 里，否则"换主题"要改十几处。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QColor, QFont, QPalette


@dataclass(frozen=True)
class Palette:
    """规格 §3.4 的初始色值：纸张暖白 + 低饱和灰褐 + 深青主操作。"""

    app_bg: str = "#F1EEE8"
    surface: str = "#FFFCF5"
    text: str = "#24221F"
    divider: str = "#D9D3C9"
    primary: str = "#245C53"
    primary_text: str = "#FFFCF5"
    muted: str = "#7A736A"
    diff_added_bg: str = "#E7F0E6"
    diff_removed_bg: str = "#F6E4E1"
    warning: str = "#9A5B12"
    error: str = "#A03A2B"


PALETTE = Palette()

# 字号（pt）：界面正文 10pt ≈ 13–14px；写作区 14pt 起调，可调
UI_FONT_PT = 10
WRITING_FONT_PT = 14
WRITING_MIN_PT = 11
WRITING_MAX_PT = 22

APP_QSS = f"""
QMainWindow, QWidget#workspaceRoot {{
    background: {PALETTE.app_bg};
    color: {PALETTE.text};
}}
QDockWidget::title {{
    background: {PALETTE.divider};
    padding: 6px 8px;
    border: none;
}}
QWidget#panelSurface {{
    background: {PALETTE.surface};
}}
QPlainTextEdit#chapterBody, QTextEdit#chapterBody {{
    background: {PALETTE.surface};
    color: {PALETTE.text};
    border: 1px solid {PALETTE.divider};
    padding: 12px;
    selection-background-color: {PALETTE.primary};
    selection-color: {PALETTE.primary_text};
}}
QTreeWidget, QListWidget, QScrollArea#messageArea {{
    background: {PALETTE.surface};
    border: 1px solid {PALETTE.divider};
}}
QTreeWidget::item:selected, QListWidget::item:selected {{
    background: {PALETTE.primary};
    color: {PALETTE.primary_text};
}}
QPushButton {{
    background: {PALETTE.surface};
    border: 1px solid {PALETTE.divider};
    padding: 6px 12px;
    border-radius: 4px;
    color: {PALETTE.text};
}}
QPushButton:hover {{
    border-color: {PALETTE.primary};
}}
QPushButton#primaryAction {{
    background: {PALETTE.primary};
    color: {PALETTE.primary_text};
    border: 1px solid {PALETTE.primary};
}}
QPushButton#primaryAction:disabled {{
    color: {PALETTE.muted};
    border-color: {PALETTE.divider};
    background: {PALETTE.app_bg};
}}
QPushButton#dangerAction {{
    color: {PALETTE.error};
}}
QLabel#hintText, QLabel#metaText {{
    color: {PALETTE.muted};
}}
QLabel#errorText {{
    color: {PALETTE.error};
}}
QLabel#warningText {{
    color: {PALETTE.warning};
}}
QFrame#toolCard, QFrame#candidateCard, QFrame#messageBubble {{
    background: {PALETTE.surface};
    border: 1px solid {PALETTE.divider};
    border-radius: 6px;
}}
QTextBrowser#diffView {{
    background: {PALETTE.surface};
    border: 1px solid {PALETTE.divider};
}}
QComboBox, QLineEdit {{
    background: {PALETTE.surface};
    border: 1px solid {PALETTE.divider};
    padding: 4px 6px;
    color: {PALETTE.text};
}}
QStatusBar {{
    background: {PALETTE.divider};
    color: {PALETTE.text};
}}
QToolBar {{
    background: {PALETTE.app_bg};
    border-bottom: 1px solid {PALETTE.divider};
    spacing: 6px;
    padding: 4px 8px;
}}
"""

# 静态检查用：QSS 里这些东西会让整张表解析失败，静态用例会守住
UNSUPPORTED_QSS_PROPERTIES = ("line-height", "text-transform", "box-shadow", "letter-spacing", "font-size")


# 中文界面优先用中文字体：Linux/macOS/Windows 各自常见的中文无衬线字体
CJK_FONT_CANDIDATES = (
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
    "Source Han Sans SC",
    "WenQuanYi Zen Hei",
    "SimHei",
    "SimSun",
)

_FONT_FAMILY: str | None = None
_FONT_PROBED = False


def ui_font_family() -> str:
    """挑一个装了的中文字体；一个都没有就返回空串（用 Qt 默认）。

    为什么要挑：Qt 默认字体在没有 CJK 覆盖时会把中文渲染成方块（豆腐块），
    在 offscreen 渲染与部分 Windows 精简系统上都会遇到。
    """
    global _FONT_FAMILY, _FONT_PROBED
    if not _FONT_PROBED:
        _FONT_PROBED = True
        try:
            from PySide6.QtGui import QFontDatabase

            families = set(QFontDatabase.families())
            _FONT_FAMILY = next((name for name in CJK_FONT_CANDIDATES if name in families), None)
        except Exception:  # pragma: no cover - 没有 QApplication 时
            _FONT_FAMILY = None
    return _FONT_FAMILY or ""


def ui_font(bold: bool = False) -> QFont:
    font = QFont(ui_font_family())
    font.setPointSize(UI_FONT_PT)
    font.setBold(bold)
    return font


def writing_font(point_size: int = WRITING_FONT_PT) -> QFont:
    """写作区字体：中文无衬线；行距在 `text_options` 里给（不写进 QSS）。"""
    font = QFont(ui_font_family())
    font.setPointSize(point_size)
    return font


def writing_line_height(point_size: int) -> float:
    """约 1.7 倍行距（相对值，给 QTextBlockFormat.setLineHeight 用）。"""
    return 170.0


def apply_palette(app: object) -> None:
    """给 QApplication 设调色板与全局字体。"""
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(PALETTE.app_bg))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(PALETTE.text))
    palette.setColor(QPalette.ColorRole.Base, QColor(PALETTE.surface))
    palette.setColor(QPalette.ColorRole.Text, QColor(PALETTE.text))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(PALETTE.primary))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(PALETTE.primary_text))
    setter = getattr(app, "setPalette", None)
    if callable(setter):
        setter(palette)
    font_setter = getattr(app, "setFont", None)
    if callable(font_setter):
        font_setter(ui_font())


__all__ = [
    "APP_QSS",
    "CJK_FONT_CANDIDATES",
    "PALETTE",
    "UI_FONT_PT",
    "UNSUPPORTED_QSS_PROPERTIES",
    "WRITING_FONT_PT",
    "WRITING_MAX_PT",
    "WRITING_MIN_PT",
    "Palette",
    "apply_palette",
    "ui_font",
    "ui_font_family",
    "writing_font",
    "writing_line_height",
]
