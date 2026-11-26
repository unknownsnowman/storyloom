"""可复用的界面小部件：工具卡片、消息气泡、差异视图。

差异视图直接用 HTML 渲染（`QTextBrowser`）：行级 diff 的红/绿块在富文本里
最省事，而且键盘可选中复制。颜色来自 `style.PALETTE`，不散落。
"""

from __future__ import annotations

import html
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from wenmo.desktop import presentation
from wenmo.desktop.qt.style import PALETTE


def _bubble(text: str, role: str) -> QFrame:
    frame = QFrame()
    frame.setObjectName("messageBubble")
    frame.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(10, 8, 10, 8)
    header = QLabel("作者" if role == "user" else "文墨")
    header.setObjectName("metaText")
    body = QLabel(text)
    body.setWordWrap(True)
    body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    layout.addWidget(header)
    layout.addWidget(body)
    return frame


def user_bubble(text: str) -> QFrame:
    return _bubble(text, "user")


def assistant_bubble(text: str) -> QFrame:
    return _bubble(text, "assistant")


class DiffView(QTextBrowser):
    """行级差异：新增绿底、删除红底、未变淡色。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("diffView")
        self.setOpenExternalLinks(False)

    def show_payload(self, payload: dict[str, Any] | None) -> None:
        self.setHtml(render_diff_html(payload))


def render_diff_html(payload: dict[str, Any] | None) -> str:
    if not payload:
        return f'<p style="color:{PALETTE.muted}">没有差异</p>'
    hunks = payload.get("hunks") or []
    stats = payload.get("stats") or {}
    rows: list[str] = [
        '<p style="color:{}">+{} / -{} 行</p>'.format(PALETTE.muted, stats.get("added", 0), stats.get("removed", 0))
    ]
    for hunk in hunks:
        op = hunk.get("op")
        if op == "equal":
            for line in hunk.get("lines") or []:
                rows.append(
                    '<div style="color:{}; font-family:Consolas,monospace">{}</div>'.format(
                        PALETTE.muted, html.escape(line) or "&nbsp;"
                    )
                )
        elif op == "insert":
            for line in hunk.get("new") or []:
                rows.append(
                    '<div style="background:{}; color:{}; font-family:Consolas,monospace">+ {}</div>'.format(
                        PALETTE.diff_added_bg, PALETTE.text, html.escape(line) or "&nbsp;"
                    )
                )
        elif op == "delete":
            for line in hunk.get("old") or []:
                rows.append(
                    '<div style="background:{}; color:{}; font-family:Consolas,monospace">- {}</div>'.format(
                        PALETTE.diff_removed_bg, PALETTE.text, html.escape(line) or "&nbsp;"
                    )
                )
        else:  # replace
            for line in hunk.get("old") or []:
                rows.append(
                    '<div style="background:{}; color:{}; font-family:Consolas,monospace">- {}</div>'.format(
                        PALETTE.diff_removed_bg, PALETTE.text, html.escape(line) or "&nbsp;"
                    )
                )
            for line in hunk.get("new") or []:
                rows.append(
                    '<div style="background:{}; color:{}; font-family:Consolas,monospace">+ {}</div>'.format(
                        PALETTE.diff_added_bg, PALETTE.text, html.escape(line) or "&nbsp;"
                    )
                )
    return "".join(rows) if rows else f'<p style="color:{PALETTE.muted}">没有差异</p>'


class ToolCard(QFrame):
    """工具卡片：四态、可折叠、需要确认时出现「确认执行」。"""

    confirm_requested = Signal(str)  # call_id
    candidate_requested = Signal(str)  # candidate_id（点卡片进编辑器对比）

    def __init__(
        self, *, call_id: str, tool: str, title: str, args: dict[str, Any], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setObjectName("toolCard")
        self.call_id = call_id
        self.tool = tool
        self.expanded = True
        self.has_result = False
        self.ok: bool | None = None
        self.needs_confirmation = False
        self.candidate_id: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        header = QHBoxLayout()
        self.state_label = QLabel(presentation.state_label(presentation.STATE_RUNNING))
        self.state_label.setObjectName("metaText")
        self.title_label = QLabel(title)
        self.title_label.setWordWrap(True)
        self.toggle_button = QPushButton("收起")
        self.toggle_button.setFixedWidth(56)
        self.toggle_button.clicked.connect(self.toggle)
        header.addWidget(self.state_label)
        header.addWidget(self.title_label, 1)
        header.addWidget(self.toggle_button)
        layout.addLayout(header)

        self.summary_label = QLabel(presentation.format_args(args))
        self.summary_label.setObjectName("metaText")
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.summary_label)

        self.actions = QHBoxLayout()
        self.confirm_button = QPushButton("确认执行")
        self.confirm_button.setObjectName("primaryAction")
        self.confirm_button.setVisible(False)
        self.confirm_button.clicked.connect(lambda: self.confirm_requested.emit(self.call_id))
        self.detail_button = QPushButton("查看候选")
        self.detail_button.setVisible(False)
        self.detail_button.clicked.connect(lambda: self.candidate_requested.emit(self.candidate_id or ""))
        self.actions.addWidget(self.confirm_button)
        self.actions.addWidget(self.detail_button)
        self.actions.addStretch(1)
        layout.addLayout(self.actions)

        self.set_state(state=presentation.STATE_RUNNING, needs_confirmation=False)

    # ------------------------------------------------------------ 状态

    def set_state(self, *, state: str, needs_confirmation: bool) -> None:
        self.needs_confirmation = needs_confirmation
        self.state_label.setText(presentation.state_label(state))
        self.confirm_button.setVisible(needs_confirmation and not self.has_result)
        color = {
            presentation.STATE_DONE: PALETTE.primary,
            presentation.STATE_FAILED: PALETTE.error,
            presentation.STATE_PREPARING: PALETTE.warning,
        }.get(state, PALETTE.muted)
        self.state_label.setStyleSheet(f"color: {color};")

    def apply_call(self, payload: dict[str, Any]) -> None:
        self.needs_confirmation = bool(payload.get("needs_confirmation"))
        self.title_label.setText(str(payload.get("title") or self.tool))
        self.set_state(
            state=presentation.tool_state(needs_confirmation=self.needs_confirmation, has_result=False, ok=None),
            needs_confirmation=self.needs_confirmation,
        )

    def apply_result(self, payload: dict[str, Any]) -> None:
        self.has_result = True
        self.ok = bool(payload.get("ok"))
        self.confirm_button.setVisible(False)
        summary = str(payload.get("summary") or "")
        failure = payload.get("failure_code")
        if failure:
            summary = f"{summary}\n{presentation.failure_text(str(failure))}"
        self.summary_label.setText(summary)
        display = payload.get("display") or {}
        if display.get("candidate_id"):
            self.candidate_id = str(display["candidate_id"])
            self.detail_button.setVisible(True)
        self.set_state(
            state=presentation.tool_state(needs_confirmation=False, has_result=True, ok=self.ok),
            needs_confirmation=False,
        )

    def toggle(self) -> None:
        self.expanded = not self.expanded
        self.summary_label.setVisible(self.expanded)
        self.toggle_button.setText("收起" if self.expanded else "展开")


__all__ = [
    "DiffView",
    "ToolCard",
    "assistant_bubble",
    "render_diff_html",
    "user_bubble",
]
