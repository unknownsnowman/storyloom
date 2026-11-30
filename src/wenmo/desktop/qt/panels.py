"""工作区面板：目录 / 正文编辑器 / Agent 对话 / 资料阅读器 / 资产审核 / 任务状态。

每个面板只做"显示 + 把用户动作变成信号"，真正的调用在主窗口（`main_window.py`）。
这样面板本身可以在没有后端的情况下用假数据渲染（W0 的"用假数据验证调宽、拖出"）。
"""

from __future__ import annotations

import html as html_lib
from typing import Any, ClassVar

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTextEdit,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from wenmo.desktop import presentation
from wenmo.desktop.qt.style import (
    PALETTE,
    WRITING_MIN_PT,
    writing_font,
    writing_line_height,
)
from wenmo.desktop.qt.widgets import DiffView, ToolCard, assistant_bubble, user_bubble


def _panel_root() -> tuple[QWidget, QVBoxLayout]:
    root = QWidget()
    root.setObjectName("panelSurface")
    layout = QVBoxLayout(root)
    layout.setContentsMargins(8, 8, 8, 8)
    layout.setSpacing(6)
    return root, layout


def _soften_width(label: QLabel) -> QLabel:
    """信息类标签不参与最小宽度计算：长文案靠换行，不该把整个窗口撑宽。

    实测：一句 30 字的提示会把 AgentPanel 的最小宽度从 ~360 顶到 742，
    导致窗口无法缩窄、窄窗口策略（< 1080 折叠目录）根本触发不到。
    """
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("hintText")
    label.setWordWrap(True)
    return label


# ---------------------------------------------------------------- 目录


class CatalogPanel(QWidget):
    """作品切换 + 卷章树（新建 / 排序 / 跨卷拖动 / 键盘移动）。"""

    project_changed = Signal(str)
    chapter_selected = Signal(str)
    new_project_requested = Signal()
    new_volume_requested = Signal()
    new_chapter_requested = Signal()
    move_chapter_requested = Signal(str, str, int)  # chapter_id, volume_id, index
    rename_chapter_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._volume_ids: list[str] = []
        root, layout = _panel_root()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        self.project_combo = QComboBox()
        self.project_combo.currentIndexChanged.connect(self._on_project_index)
        layout.addWidget(self.project_combo)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setDragDropMode(QTreeWidget.DragDropMode.InternalMove)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.tree.model().rowsMoved.connect(self._on_rows_moved)
        layout.addWidget(self.tree, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(4)
        self.new_project_button = QPushButton("新建作品")
        self.new_volume_button = QPushButton("新建卷")
        self.new_chapter_button = QPushButton("新建章")
        self.new_project_button.clicked.connect(self.new_project_requested.emit)
        self.new_volume_button.clicked.connect(self.new_volume_requested.emit)
        self.new_chapter_button.clicked.connect(self.new_chapter_requested.emit)
        buttons.addWidget(self.new_project_button)
        buttons.addWidget(self.new_volume_button)
        buttons.addWidget(self.new_chapter_button)
        layout.addLayout(buttons)

        self.empty_hint = _hint("还没有作品。点「新建作品」开始。")
        layout.addWidget(self.empty_hint)

        # 键盘移动入口（拖动之外的等价操作）
        move_up = QAction("上移一章", self)
        move_up.setShortcut("Alt+Up")
        move_up.triggered.connect(lambda: self._keyboard_move(-1))
        move_down = QAction("下移一章", self)
        move_down.setShortcut("Alt+Down")
        move_down.triggered.connect(lambda: self._keyboard_move(1))
        self.addActions([move_up, move_down])

        self._projects: list[dict[str, Any]] = []

    # ------------------------------------------------------------ 数据

    def set_projects(self, projects: list[dict[str, Any]], *, current_id: str | None = None) -> None:
        self._projects = list(projects)
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        for project in projects:
            self.project_combo.addItem(str(project.get("title") or "（无标题）"), project.get("id"))
        if current_id is not None:
            index = self.project_combo.findData(current_id)
            if index >= 0:
                self.project_combo.setCurrentIndex(index)
        self.project_combo.blockSignals(False)
        self.empty_hint.setVisible(not projects)
        self.new_volume_button.setEnabled(bool(projects))
        self.new_chapter_button.setEnabled(bool(projects))

    def set_tree(self, tree: dict[str, Any] | None) -> None:
        self.tree.clear()
        self._volume_ids = []
        if not tree:
            return
        for volume in tree.get("volumes") or []:
            volume_item = QTreeWidgetItem([str(volume.get("title") or "（无标题卷）")])
            volume_item.setData(0, Qt.ItemDataRole.UserRole, ("volume", volume.get("id")))
            self.tree.addTopLevelItem(volume_item)
            self._volume_ids.append(str(volume.get("id")))
            for chapter in volume.get("chapters") or []:
                marker = "· 定稿" if chapter.get("status") == "final" else ""
                text = f"{chapter.get('global_index')}. {chapter.get('title')}  {chapter.get('word_count')}字 {marker}"
                chapter_item = QTreeWidgetItem([text])
                chapter_item.setData(0, Qt.ItemDataRole.UserRole, ("chapter", chapter.get("id")))
                volume_item.addChild(chapter_item)
            volume_item.setExpanded(True)

    def current_chapter_id(self) -> str | None:
        item = self.tree.currentItem()
        if item is None:
            return None
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(payload, tuple) and payload[0] == "chapter":
            return str(payload[1])
        return None

    def select_chapter(self, chapter_id: str) -> None:
        for index in range(self.tree.topLevelItemCount()):
            volume_item = self.tree.topLevelItem(index)
            for child_index in range(volume_item.childCount()):
                child = volume_item.child(child_index)
                payload = child.data(0, Qt.ItemDataRole.UserRole)
                if isinstance(payload, tuple) and payload[1] == chapter_id:
                    self.tree.setCurrentItem(child)
                    return

    # ------------------------------------------------------------ 交互

    def _on_project_index(self, index: int) -> None:
        project_id = self.project_combo.itemData(index)
        if project_id:
            self.project_changed.emit(str(project_id))

    def _on_item_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(payload, tuple) and payload[0] == "chapter":
            self.chapter_selected.emit(str(payload[1]))

    def _on_item_double_clicked(self, item: QTreeWidgetItem, column: int) -> None:
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(payload, tuple) and payload[0] == "chapter":
            from PySide6.QtWidgets import QInputDialog

            title, ok = QInputDialog.getText(self, "重命名章节", "新标题：", text=item.text(0))
            if ok and title.strip():
                self.rename_chapter_requested.emit(str(payload[1]), title.strip())

    def _on_rows_moved(self, *args: object) -> None:
        """拖动结束后把"章 → 目标卷 + 位置"翻译成一次移动请求。"""
        item = self.tree.currentItem()
        if item is None:
            return
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        if not (isinstance(payload, tuple) and payload[0] == "chapter"):
            return
        parent = item.parent()
        if parent is None:
            return
        volume_payload = parent.data(0, Qt.ItemDataRole.UserRole)
        if not (isinstance(volume_payload, tuple) and volume_payload[0] == "volume"):
            return
        self.move_chapter_requested.emit(str(payload[1]), str(volume_payload[1]), parent.indexOfChild(item) + 1)

    def _keyboard_move(self, delta: int) -> None:
        item = self.tree.currentItem()
        if item is None:
            return
        payload = item.data(0, Qt.ItemDataRole.UserRole)
        parent = item.parent()
        if not (isinstance(payload, tuple) and payload[0] == "chapter" and parent is not None):
            return
        volume_payload = parent.data(0, Qt.ItemDataRole.UserRole)
        if not (isinstance(volume_payload, tuple) and volume_payload[0] == "volume"):
            return
        index = parent.indexOfChild(item)
        target = max(1, index + 1 + delta)
        self.move_chapter_requested.emit(str(payload[1]), str(volume_payload[1]), target)


# ---------------------------------------------------------------- 正文编辑器


class EditorPanel(QWidget):
    """正文编辑器：标题 / 修订 / 保存状态在上，正文居中，字数与动作在下。"""

    save_requested = Signal(str, int)  # content, expected_revision
    finalize_requested = Signal()
    reopen_requested = Signal()
    revisions_requested = Signal()
    candidates_requested = Signal()
    rewrite_requested = Signal(str, int, int, str)  # chapter_id, utf16 start, end, selected text
    dirty_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._chapter: dict[str, Any] | None = None
        self._dirty = False
        root, layout = _panel_root()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        header = QHBoxLayout()
        self.title_label = QLabel("未打开章节")
        self.title_label.setWordWrap(True)
        self.revision_label = QLabel("")
        self.revision_label.setObjectName("metaText")
        self.save_state_label = QLabel("")
        self.save_state_label.setObjectName("metaText")
        header.addWidget(self.title_label, 1)
        header.addWidget(self.revision_label)
        header.addWidget(self.save_state_label)
        layout.addLayout(header)

        self.body = QPlainTextEdit()
        self.body.setObjectName("chapterBody")
        self.body.setFont(writing_font())
        self.body.textChanged.connect(self._on_text_changed)
        layout.addWidget(self.body, 1)
        self._apply_line_height()

        self.rewrite_button = QPushButton("让 Agent 改写选中的这段")
        self.rewrite_button.setObjectName("primaryAction")
        self.rewrite_button.setVisible(False)
        self.rewrite_button.clicked.connect(self._emit_rewrite)
        layout.addWidget(self.rewrite_button)

        footer = QHBoxLayout()
        self.word_label = QLabel("0 字")
        self.word_label.setObjectName("metaText")
        self.save_button = QPushButton("保存")
        self.save_button.clicked.connect(self._emit_save)
        self.finalize_button = QPushButton("定稿")
        self.finalize_button.clicked.connect(self.finalize_requested.emit)
        self.history_button = QPushButton("修订历史")
        self.history_button.clicked.connect(self.revisions_requested.emit)
        self.candidates_button = QPushButton("改稿候选")
        self.candidates_button.clicked.connect(self.candidates_requested.emit)
        footer.addWidget(self.word_label)
        footer.addStretch(1)
        footer.addWidget(self.candidates_button)
        footer.addWidget(self.history_button)
        footer.addWidget(self.finalize_button)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)

        self.status_label = QLabel("")
        self.status_label.setObjectName("errorText")
        self.status_label.setWordWrap(True)
        self.status_label.setVisible(False)
        layout.addWidget(self.status_label)

        self.body.selectionChanged.connect(self._on_selection_changed)

    # ------------------------------------------------------------ 数据

    def load_chapter(self, chapter: dict[str, Any]) -> None:
        self._chapter = chapter
        self.body.blockSignals(True)
        self.body.setPlainText(str(chapter.get("content") or ""))
        self.body.blockSignals(False)
        # 换章后不再"脏"：否则切到新章还会被当成有未保存修改（定稿按钮会被误禁用）
        self._dirty = False
        self._sync_finalize_state()
        self.title_label.setText(str(chapter.get("title") or "未命名"))
        revision = int(chapter.get("current_revision") or 0)
        status = str(chapter.get("status") or "draft")
        self.revision_label.setText(f"r{revision} · {'已定稿' if status == 'final' else '草稿'}")
        self.finalize_button.setText("撤销定稿" if status == "final" else "定稿")
        self._set_save_state(presentation.SAVE_IDLE)
        self._update_word_count()
        self._sync_finalize_state()
        self.status_label.setVisible(False)

    def chapter_id(self) -> str | None:
        return str(self._chapter.get("id")) if self._chapter else None

    def is_dirty(self) -> bool:
        """有没有未保存的修改（定稿前必须确认为 False，见 main_window._toggle_finalize）。"""
        return self._dirty

    def current_revision(self) -> int:
        return int((self._chapter or {}).get("current_revision") or 0)

    def set_save_state(self, state: str) -> None:
        self._set_save_state(state)

    def show_error(self, text: str) -> None:
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))

    def apply_saved(self, chapter: dict[str, Any]) -> None:
        self._dirty = False
        self._chapter = chapter
        revision = int(chapter.get("current_revision") or 0)
        status = str(chapter.get("status") or "draft")
        self.revision_label.setText(f"r{revision} · {'已定稿' if status == 'final' else '草稿'}")
        self._set_save_state(presentation.SAVE_SAVED)
        self._update_word_count()
        self._sync_finalize_state()
        self.status_label.setVisible(False)

    # ------------------------------------------------------------ 内部

    def _apply_line_height(self) -> None:
        option = self.body.document().defaultTextOption()
        option.setWrapMode(option.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.body.document().setDefaultTextOption(option)
        self.body.setTabStopDistance(32.0)
        _ = writing_line_height(WRITING_MIN_PT)

    def _set_save_state(self, state: str) -> None:
        self.save_state_label.setText(presentation.save_label(state))
        color = {
            presentation.SAVE_FAILED: PALETTE.error,
            presentation.SAVE_DIRTY: PALETTE.warning,
            presentation.SAVE_SAVED: PALETTE.primary,
        }.get(state, PALETTE.muted)
        self.save_state_label.setStyleSheet(f"color: {color};")

    def _on_text_changed(self) -> None:
        if not self._dirty:
            self._dirty = True
            self.dirty_changed.emit(True)
        self._set_save_state(presentation.SAVE_DIRTY)
        self._sync_finalize_state()
        self._update_word_count()

    def _sync_finalize_state(self) -> None:
        """未保存时禁用「定稿」：定稿冻的是**已保存**的那一版，不是屏幕上的草稿。"""
        blocked = self._dirty
        self.finalize_button.setEnabled(not blocked)
        self.finalize_button.setToolTip("先保存再定稿：定稿冻结的是已保存的修订" if blocked else "把当前修订标记为定稿")

    def _update_word_count(self) -> None:
        text = self.body.toPlainText()
        count = sum(1 for char in text if not char.isspace())
        self.word_label.setText(f"{count} 字")

    def _on_selection_changed(self) -> None:
        selected = self.body.textCursor().selectedText()
        self.rewrite_button.setVisible(bool(selected))

    def _emit_rewrite(self) -> None:
        cursor = self.body.textCursor()
        if not cursor.hasSelection() or self._chapter is None:
            return
        text = self.body.toPlainText()
        start_utf16 = len(text[: cursor.selectionStart()].encode("utf-16-le")) // 2
        end_utf16 = start_utf16 + len(cursor.selectedText().encode("utf-16-le")) // 2
        self.rewrite_requested.emit(str(self._chapter["id"]), start_utf16, end_utf16, cursor.selectedText())

    def _emit_save(self) -> None:
        if self._chapter is None:
            return
        self._set_save_state(presentation.SAVE_SAVING)
        self._dirty = False
        self.dirty_changed.emit(False)
        self.save_requested.emit(self.body.toPlainText(), self.current_revision())


# ---------------------------------------------------------------- Agent 对话


class AgentPanel(QWidget):
    """对话面板：消息 + 工具卡 + 输入区（模型选择 / 引用 / 发送-停止）。"""

    send_requested = Signal(str, object)  # text, references(list)
    stop_requested = Signal()
    confirm_requested = Signal(str)
    candidate_requested = Signal(str)
    new_session_requested = Signal()
    resume_requested = Signal()  # 从此处继续：把当前会话做成交接快照
    target_update_requested = Signal()
    model_changed = Signal(str, str)  # credential_id, model_name
    storyline_select_requested = Signal()
    storyline_clear_requested = Signal()
    archive_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root, layout = _panel_root()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        header = QHBoxLayout()
        self.session_label = QLabel("对话")
        self.target_label = QLabel(presentation.target_label(None))
        self.target_label.setObjectName("metaText")
        self.retarget_button = QPushButton("从当前章节更新")
        self.retarget_button.clicked.connect(self.target_update_requested.emit)
        self.new_session_button = QPushButton("新建对话")
        self.new_session_button.clicked.connect(self.new_session_requested.emit)
        self.resume_button = QPushButton("从此处继续")
        self.resume_button.setToolTip("把这次会话整理成一份交接摘要，新对话带着它开始")
        self.resume_button.clicked.connect(self.resume_requested.emit)
        header.addWidget(self.session_label)
        header.addWidget(self.target_label, 1)
        header.addWidget(self.retarget_button)
        header.addWidget(self.resume_button)
        header.addWidget(self.new_session_button)
        layout.addLayout(header)

        self.handoff_label = QLabel("")
        self.handoff_label.setObjectName("metaText")
        self.handoff_label.setVisible(False)
        layout.addWidget(_soften_width(self.handoff_label))

        self.auth_label = QLabel("")
        self.auth_label.setObjectName("metaText")
        layout.addWidget(_soften_width(self.auth_label))

        # 当前使用的故事线（M3）：任务目标旁边要能看见"这次带着哪条线写"
        storyline_row = QHBoxLayout()
        self.storyline_label = QLabel("故事线：未选择")
        self.storyline_label.setObjectName("metaText")
        self.storyline_select_button = QPushButton("选线")
        self.storyline_select_button.setToolTip("显式指定这个会话使用哪条故事线")
        self.storyline_select_button.clicked.connect(self.storyline_select_requested.emit)
        self.storyline_clear_button = QPushButton("移除")
        self.storyline_clear_button.setVisible(False)
        self.storyline_clear_button.clicked.connect(self.storyline_clear_requested.emit)
        self.archive_button = QPushButton("归档到故事线")
        self.archive_button.setToolTip("选中要归档的消息，把这次讨论沉淀进故事线")
        self.archive_button.clicked.connect(self.archive_requested.emit)
        storyline_row.addWidget(self.storyline_label, 1)
        storyline_row.addWidget(self.storyline_select_button)
        storyline_row.addWidget(self.storyline_clear_button)
        storyline_row.addWidget(self.archive_button)
        layout.addLayout(storyline_row)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("messageArea")
        self.scroll.setWidgetResizable(True)
        self.message_host = QWidget()
        self.message_layout = QVBoxLayout(self.message_host)
        self.message_layout.setContentsMargins(8, 8, 8, 8)
        self.message_layout.setSpacing(8)
        self.message_layout.addStretch(1)
        self.scroll.setWidget(self.message_host)
        layout.addWidget(self.scroll, 1)

        self.jump_button = QPushButton("跳到最新")
        self.jump_button.setVisible(False)
        self.jump_button.clicked.connect(self._scroll_to_bottom)
        layout.addWidget(self.jump_button)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scrolled)

        self.status_label = QLabel("")
        self.status_label.setObjectName("metaText")
        layout.addWidget(_soften_width(self.status_label))

        self.reference_label = _hint("")
        self.reference_label.setVisible(False)
        layout.addWidget(self.reference_label)

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText("写点什么……选中正文可以点「让 Agent 改写」，Ctrl+Enter 发送")
        self.input.setFixedHeight(84)
        layout.addWidget(self.input)

        footer = QHBoxLayout()
        self.model_combo = QComboBox()
        self.model_combo.currentIndexChanged.connect(self._on_model_combo)
        self.send_button = QPushButton("发送")
        self.send_button.setObjectName("primaryAction")
        self.send_button.clicked.connect(self._emit_send)
        self.stop_button = QPushButton("停止")
        self.stop_button.setObjectName("dangerAction")
        self.stop_button.setVisible(False)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        footer.addWidget(self.model_combo, 1)
        footer.addWidget(self.stop_button)
        footer.addWidget(self.send_button)
        layout.addLayout(footer)

        self.setMinimumWidth(260)
        self._tool_cards: dict[str, ToolCard] = {}
        self._stream_label: QLabel | None = None
        self._references: list[dict[str, Any]] = []
        self._running = False

    # ------------------------------------------------------------ 数据

    def set_models(self, options: list[dict[str, Any]]) -> None:
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for option in options:
            label = f"{option.get('credential_label')} · {option.get('model_name')}"
            self.model_combo.addItem(label, (option.get("credential_id"), option.get("model_name")))
            if option.get("is_default"):
                self.model_combo.setCurrentIndex(self.model_combo.count() - 1)
        if not options:
            self.model_combo.addItem("未配置模型", (None, None))
        self.model_combo.blockSignals(False)

    def current_model(self) -> tuple[str | None, str | None]:
        data = self.model_combo.currentData()
        if isinstance(data, tuple):
            return data[0], data[1]
        return None, None

    def set_handoff_label(self, text: str | None) -> None:
        self.handoff_label.setText(f"交接：{text}" if text else "")
        self.handoff_label.setVisible(bool(text))

    def set_storyline_label(self, text: str | None) -> None:
        """显示当前故事线（None = 按目标章自动加载）。"""
        self.storyline_label.setText(f"故事线：{text}" if text else "故事线：按目标章自动加载")
        self.storyline_clear_button.setVisible(bool(text))

    def set_target(self, chapter_title: str | None) -> None:
        self.target_label.setText(presentation.target_badge(chapter_title))
        self.target_label.setToolTip(presentation.target_label(chapter_title))
        # 未设目标时给个视觉提示：作者容易以为"正在看的章"就是写入目标
        self.target_label.setObjectName("warningText" if not chapter_title else "metaText")
        style = self.target_label.style()
        style.unpolish(self.target_label)
        style.polish(self.target_label)

    def add_reference(self, reference: dict[str, Any]) -> None:
        self._references = [item for item in self._references if item.get("chapter_id") != reference.get("chapter_id")]
        self._references.append(reference)
        label = reference.get("label") or reference.get("chapter_id")
        self.reference_label.setText(f"已引用：{label}（发送时一并带上）")
        self.reference_label.setVisible(True)

    def clear_reference(self) -> None:
        self._references = []
        self.reference_label.setVisible(False)

    def set_running(self, running: bool) -> None:
        self._running = running
        self.send_button.setVisible(not running)
        self.stop_button.setVisible(running)
        self.stop_button.setText("正在停止…" if False else "停止")
        self.input.setEnabled(True)  # 运行期间仍可编辑草稿
        if running:
            self.status_label.setText("正在生成…")

    def set_stopping(self) -> None:
        self.status_label.setText("正在停止…")
        self.stop_button.setEnabled(False)

    def clear_messages(self) -> None:
        while self.message_layout.count() > 1:
            item = self.message_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._tool_cards.clear()
        self._stream_label = None

    def load_messages(self, messages: list[dict[str, Any]]) -> None:
        self.clear_messages()
        for message in messages:
            text = ""
            for part in message.get("parts") or []:
                if isinstance(part, dict) and part.get("type") == "text":
                    text = str(part.get("text") or "")
            if not text:
                continue
            widget = user_bubble(text) if message.get("role") == "user" else assistant_bubble(text)
            self.message_layout.insertWidget(self.message_layout.count() - 1, widget)
        self._scroll_to_bottom()

    # ------------------------------------------------------------ 事件

    def handle_event(self, payload: dict[str, Any]) -> None:
        kind = str(payload.get("type") or "")
        if kind == "message.start":
            self.auth_label.setText(f"授权：{payload.get('tier')!s} / 意图 {payload.get('intent')!s}")
            self._stream_label = None
        elif kind == "tool.call":
            card = ToolCard(
                call_id=str(payload.get("call_id")),
                tool=str(payload.get("tool")),
                title=str(payload.get("title") or payload.get("tool")),
                args=dict(payload.get("args") or {}),
            )
            card.apply_call(payload)
            card.confirm_requested.connect(self.confirm_requested.emit)
            card.candidate_requested.connect(self.candidate_requested.emit)
            self._tool_cards[str(payload.get("call_id"))] = card
            self.message_layout.insertWidget(self.message_layout.count() - 1, card)
            self._maybe_scroll_to_bottom()
        elif kind == "tool.result":
            card = self._tool_cards.get(str(payload.get("call_id")))
            if card is not None:
                card.apply_result(payload)
        elif kind in {"text.delta", "text.final"}:
            text = str(payload.get("text") or "")
            if self._stream_label is None:
                self._stream_label = QLabel("")
                self._stream_label.setWordWrap(True)
                self._stream_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self.message_layout.insertWidget(self.message_layout.count() - 1, self._stream_label)
            self._stream_label.setText(text if kind == "text.final" else (self._stream_label.text() + text))
            if kind == "text.final":
                self._stream_label = None
            self._maybe_scroll_to_bottom()
        elif kind == "run.finished":
            self.set_running(False)
            self.stop_button.setEnabled(True)
            self.status_label.setText(
                presentation.run_status_text(str(payload.get("status") or ""), payload.get("note"))
            )
            self._maybe_scroll_to_bottom()

    def show_error(self, message: str) -> None:
        self.status_label.setText(message)
        self.status_label.setObjectName("errorText")

    # ------------------------------------------------------------ 内部

    def _emit_send(self) -> None:
        text = self.input.toPlainText().strip()
        if not text or self._running:
            return
        references = list(self._references)
        self.input.clear()
        self.clear_reference()
        self._append_user_text(text)
        self.send_requested.emit(text, references)

    def _append_user_text(self, text: str) -> None:
        self.message_layout.insertWidget(self.message_layout.count() - 1, user_bubble(text))
        self._scroll_to_bottom()  # 自己刚发的话：一定跟到底部

    def _on_model_combo(self, index: int) -> None:
        credential_id, model_name = self.current_model()
        if credential_id and model_name:
            self.model_changed.emit(str(credential_id), str(model_name))

    def _on_scrolled(self, value: int) -> None:
        bar = self.scroll.verticalScrollBar()
        self.jump_button.setVisible(value < bar.maximum() - 24)

    def _maybe_scroll_to_bottom(self) -> None:
        """只在作者本来就在底部附近时才自动跟随；否则保留阅读位置并提示"跳到最新"。"""
        bar = self.scroll.verticalScrollBar()
        near_bottom = bar.maximum() - bar.value() <= 48
        if near_bottom:
            self._scroll_to_bottom()
        else:
            self.jump_button.setVisible(True)

    def _scroll_to_bottom(self, attempts: int = 3) -> None:
        """滚到最新。

        必须**延迟再滚**：刚插入控件时布局还没算完，`maximum()` 仍是旧值（实测为 0），
        只滚一次的结果就是"打开对话看到最旧的消息"；一次延迟也不一定够，
        所以往后再链式补几次（每次仅一次事件循环，开销可忽略）。
        """
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.jump_button.setVisible(False)
        if attempts > 0:
            QTimer.singleShot(0, lambda: self._scroll_to_bottom(attempts - 1))


# ---------------------------------------------------------------- 修订历史 / 候选对比


class RevisionDialog(QDialog):
    """修订历史：列表 + 差异 + 恢复旧稿。"""

    restore_requested = Signal(int)  # revision

    def __init__(self, chapter: dict[str, Any], revisions: list[dict[str, Any]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"修订历史 · {chapter.get('title')}")
        self.resize(760, 560)
        self._chapter = chapter
        self._revisions = revisions

        layout = QVBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.list_widget = QListWidget()
        for row in revisions:
            item = QListWidgetItem(f"r{row.get('revision')} · {row.get('created_by')} · {row.get('word_count')} 字")
            item.setData(Qt.ItemDataRole.UserRole, row.get("revision"))
            self.list_widget.addItem(item)
        self.list_widget.currentItemChanged.connect(self._on_select)
        splitter.addWidget(self.list_widget)

        self.diff_view = DiffView()
        splitter.addWidget(self.diff_view)
        splitter.setSizes([220, 540])
        layout.addWidget(splitter, 1)

        self.hint = _hint("恢复旧稿会生成一条**新**修订；历史版本不会被改写。")
        layout.addWidget(self.hint)

        buttons = QDialogButtonBox()
        self.restore_button = QPushButton("恢复这一版")
        self.restore_button.setEnabled(False)
        self.restore_button.clicked.connect(self._emit_restore)
        buttons.addButton(self.restore_button, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if self.list_widget.count():
            self.list_widget.setCurrentRow(0)

    def _on_select(self, current: QListWidgetItem | None, previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        revision = int(current.data(Qt.ItemDataRole.UserRole))
        self.restore_button.setEnabled(revision != int(self._chapter.get("current_revision") or 0))
        previous_revision = revision - 1
        old = ""
        for row in self._revisions:
            if int(row.get("revision") or 0) == previous_revision:
                old = str(row.get("content") or "")
                break
        new = ""
        for row in self._revisions:
            if int(row.get("revision") or 0) == revision:
                new = str(row.get("content") or "")
                break
        from wenmo.writing.diff import diff_payload

        self.diff_view.show_payload(diff_payload(old, new))

    def _emit_restore(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            return
        self.restore_requested.emit(int(item.data(Qt.ItemDataRole.UserRole)))


class CandidateDialog(QDialog):
    """改稿预览：三方对比 + 应用 / 拒绝 / 手动合入 / 重新生成。"""

    apply_requested = Signal(str)
    reject_requested = Signal(str)
    merge_requested = Signal(str, str)
    regenerate_requested = Signal(str)

    def __init__(self, candidate: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._candidate = candidate
        self.setWindowTitle(f"改稿预览 · {candidate.get('title') or ''}")
        self.resize(900, 620)

        layout = QVBoxLayout(self)
        header = QLabel(
            f"目标章节：{candidate.get('chapter_title') or candidate.get('chapter_id')} · "
            f"基础修订 r{candidate.get('base_revision')} · 当前 r{candidate.get('current_revision')} · "
            f"{presentation.candidate_status_text(candidate)}"
        )
        header.setWordWrap(True)
        layout.addWidget(header)

        meta = QLabel(
            presentation.word_delta_text(
                int(candidate.get("word_count_before") or 0), int(candidate.get("word_count_after") or 0)
            )
            + " · "
            + presentation.diff_summary(candidate.get("diff"))
        )
        meta.setObjectName("metaText")
        layout.addWidget(meta)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.diff_view = DiffView()
        self.diff_view.show_payload(candidate.get("diff"))
        splitter.addWidget(self.diff_view)

        if candidate.get("stale"):
            three_way_view = DiffView()
            three_way_view.show_payload((candidate.get("three_way") or {}).get("base_vs_current"))
            three_way_view.setToolTip("生成之后，别人对正文做的修改")
            splitter.addWidget(three_way_view)
            splitter.setSizes([520, 360])
        layout.addWidget(splitter, 1)

        if candidate.get("stale"):
            warning = QLabel("这条候选已过期：正文在生成之后被改过。可以手动合入，或让 Agent 重新生成。")
            warning.setObjectName("warningText")
            warning.setWordWrap(True)
            layout.addWidget(warning)
            self.merge_editor = QPlainTextEdit(str(candidate.get("candidate_content") or ""))
            self.merge_editor.setFixedHeight(90)
            layout.addWidget(self.merge_editor)

        buttons = QHBoxLayout()
        actions = presentation.candidate_actions(candidate)
        self.apply_button = QPushButton("应用这条候选")
        self.apply_button.setObjectName("primaryAction")
        self.apply_button.setEnabled(bool(actions["apply"]))
        self.apply_button.clicked.connect(lambda: self.apply_requested.emit(str(candidate.get("id"))))

        self.merge_button = QPushButton("手动合入")
        self.merge_button.setVisible(bool(actions["manual_merge"]))
        self.merge_button.clicked.connect(
            lambda: self.merge_requested.emit(
                str(candidate.get("id")),
                getattr(self, "merge_editor", None).toPlainText() if hasattr(self, "merge_editor") else "",
            )
        )

        self.reject_button = QPushButton("拒绝这条")
        self.reject_button.setEnabled(bool(actions["reject"]))
        self.reject_button.clicked.connect(lambda: self.reject_requested.emit(str(candidate.get("id"))))

        self.regenerate_button = QPushButton("让 Agent 重新生成")
        self.regenerate_button.setVisible(bool(actions["regenerate"]))
        self.regenerate_button.clicked.connect(lambda: self.regenerate_requested.emit(str(candidate.get("chapter_id"))))

        buttons.addWidget(self.apply_button)
        buttons.addWidget(self.merge_button)
        buttons.addStretch(1)
        buttons.addWidget(self.regenerate_button)
        buttons.addWidget(self.reject_button)
        buttons.addWidget(QPushButton("返回", clicked=self.reject_dialog))
        layout.addLayout(buttons)

    def reject_dialog(self) -> None:
        self.close()


# ---------------------------------------------------------------- 资料库 / 资产审核 / 任务


class HandoffDialog(QDialog):
    """「从此处继续」：让作者先看到并改一遍要交接的内容，再决定新建对话。

    摘要来自上一段对话的自动草稿，但**默认值可编辑**——交接的内容必须由作者确认，
    否则就是把模型的自述当成了工作记录。
    """

    def __init__(self, draft: str, *, project_title: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("从此处继续")
        self.resize(680, 520)
        layout = QVBoxLayout(self)
        hint = QLabel(
            f"把「{project_title}」这次对话交接给新对话。摘要只携带上下文，"
            "**不携带写入授权**——新对话里要改正文，仍需在那句话里明确说出来。"
        )
        hint.setWordWrap(True)
        hint.setObjectName("hintText")
        layout.addWidget(hint)

        form = QHBoxLayout()
        form.addWidget(QLabel("标题"))
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("例如：雨夜这一章的取舍")
        form.addWidget(self.title_edit, 1)
        layout.addLayout(form)

        self.summary_edit = QPlainTextEdit(draft)
        self.summary_edit.setPlaceholderText("交接摘要")
        layout.addWidget(self.summary_edit, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("metaText")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        buttons = QDialogButtonBox()
        self.create_button = QPushButton("创建交接并新建对话")
        self.create_button.setObjectName("primaryAction")
        self.create_button.clicked.connect(self.accept)
        buttons.addButton(self.create_button, QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        self._buttons = buttons
        layout.addWidget(buttons)

    def payload(self) -> tuple[str, str]:
        return self.title_edit.text().strip(), self.summary_edit.toPlainText().strip()

    def reject_with(self, message: str) -> None:
        self.status_label.setText(message)


class ReaderWindow(QDialog):
    """资料阅读浮窗：窗口化原文 + 命中高亮 + 上下窗口翻页。

    为什么单独开窗而不是挤在面板里：作者查资料时正文要留着，
    阅读器压住正文是最常见的抱怨；浮窗可以拖到另一块屏幕（W5 真机走查项）。
    """

    window_requested = Signal(int)  # 目标窗口起点
    citation_requested = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("资料阅览")
        self.resize(760, 620)
        layout = QVBoxLayout(self)

        self.title_label = QLabel("")
        self.title_label.setObjectName("metaText")
        self.title_label.setWordWrap(True)
        layout.addWidget(self.title_label)

        self.body = QTextEdit()
        self.body.setReadOnly(True)
        layout.addWidget(self.body, 1)

        row = QHBoxLayout()
        self.prev_button = QPushButton("上一段")
        self.prev_button.clicked.connect(lambda: self.window_requested.emit(self._prev_start or 0))
        self.next_button = QPushButton("下一段")
        self.next_button.clicked.connect(lambda: self.window_requested.emit(self._next_start or 0))
        self.cite_button = QPushButton("引用到当前章节")
        self.cite_button.setObjectName("primaryAction")
        self.cite_button.clicked.connect(self.citation_requested.emit)
        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.close)
        row.addWidget(self.prev_button)
        row.addWidget(self.next_button)
        row.addStretch(1)
        row.addWidget(self.cite_button)
        row.addWidget(close_button)
        layout.addLayout(row)

        self.status_label = QLabel("")
        self.status_label.setObjectName("metaText")
        layout.addWidget(self.status_label)
        self._prev_start: int | None = None
        self._next_start: int | None = None

    def show_window(self, window: dict[str, Any], *, filename: str) -> None:
        self._prev_start = window.get("prev_start")
        self._next_start = window.get("next_start")
        self.prev_button.setEnabled(self._prev_start is not None)
        self.next_button.setEnabled(self._next_start is not None)
        self.title_label.setText(
            f"{filename} · 位置 {window.get('window_start')}–{window.get('window_end')}"
            f" / 共 {window.get('total_length')} 字"
        )
        text = str(window.get("text") or "")
        highlight = window.get("highlight")
        html = html_lib.escape(text).replace("\n", "<br/>")
        if isinstance(highlight, list) and len(highlight) == 2:
            start_off = int(highlight[0]) - int(window.get("window_start") or 0)
            end_off = int(highlight[1]) - int(window.get("window_start") or 0)
            if 0 <= start_off < end_off <= len(text):
                before = html_lib.escape(text[:start_off]).replace("\n", "<br/>")
                marked = html_lib.escape(text[start_off:end_off]).replace("\n", "<br/>")
                after = html_lib.escape(text[end_off:]).replace("\n", "<br/>")
                html = f"{before}<span style='background:{PALETTE.diff_added_bg};'>{marked}</span>{after}"
        self.body.setHtml(f"<div style='line-height:150%'>{html}</div>")
        self.status_label.setText(
            "引用会记录来源文档、分块与 UTF-16 区间，之后可以回跳核对" if highlight else "拖动窗口可以放到另一块屏幕"
        )

    def closeEvent(self, event: Any) -> None:
        self.closed.emit()
        super().closeEvent(event)


class ReaderPanel(QWidget):
    """资料库（W4）：上传 / 列表 / 检索 / 命中卡 → 阅读浮窗 → 插入引用。"""

    upload_requested = Signal(str)  # 本地文件路径
    search_requested = Signal(str)
    document_open_requested = Signal(str, int, int)  # document_id, start, end
    document_delete_requested = Signal(str)
    citation_requested = Signal(str, str, int, int)  # document_id, chunk_id, start, end
    refresh_requested = Signal()
    reindex_requested = Signal(str)  # document_id：重建索引（换过模型/索引损坏时）

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root, layout = _panel_root()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        header = QHBoxLayout()
        self.quota_label = QLabel("资料库未加载")
        self.quota_label.setObjectName("metaText")
        self.upload_button = QPushButton("上传资料")
        self.upload_button.clicked.connect(self._pick_file)
        refresh_button = QPushButton("刷新")
        refresh_button.clicked.connect(self.refresh_requested.emit)
        header.addWidget(self.quota_label, 1)
        header.addWidget(self.upload_button)
        header.addWidget(refresh_button)
        layout.addLayout(header)

        self.model_label = QLabel(presentation.embedding_status_text(None))
        self.model_label.setObjectName("metaText")
        layout.addWidget(_soften_width(self.model_label))

        search_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("在资料里检索，例如：断剑 北境")
        self.search_edit.returnPressed.connect(self._emit_search)
        search_button = QPushButton("检索")
        search_button.clicked.connect(self._emit_search)
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(search_button)
        layout.addLayout(search_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        documents_host = QWidget()
        documents_layout = QVBoxLayout(documents_host)
        documents_layout.setContentsMargins(0, 0, 0, 0)
        self.documents = QListWidget()
        self.documents.itemDoubleClicked.connect(self._open_document)
        self.documents.itemSelectionChanged.connect(self._update_reindex_button)
        documents_layout.addWidget(self.documents, 1)
        doc_actions = QHBoxLayout()
        self.reindex_button = QPushButton("重建索引")
        self.reindex_button.setEnabled(False)
        self.reindex_button.setToolTip("换过向量模型、或索引损坏时用：重新解析分块并向量化")
        self.reindex_button.clicked.connect(self._emit_reindex)
        doc_actions.addStretch(1)
        doc_actions.addWidget(self.reindex_button)
        documents_layout.addLayout(doc_actions)
        splitter.addWidget(documents_host)

        self.hits = QListWidget()
        self.hits.itemDoubleClicked.connect(self._open_hit)
        splitter.addWidget(self.hits)
        splitter.setSizes([340, 420])
        layout.addWidget(splitter, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("metaText")
        layout.addWidget(_soften_width(self.status_label))

        self._hits_payload: list[dict[str, Any]] = []
        self._documents_payload: list[dict[str, Any]] = []

    # ------------------------------------------------------------ 数据

    def set_library(self, stats: dict[str, Any]) -> None:
        quota = stats.get("quota") or {}
        self.quota_label.setText(
            f"{stats.get('documents', 0)} 篇 · {stats.get('chunks', 0)} 块 · "
            f"上限 {quota.get('max_documents', '?')} 篇 / {int(quota.get('max_bytes', 0)) // (1024**3)} GB"
        )

    def set_embedding_status(self, status: dict[str, Any]) -> None:
        self.model_label.setText(presentation.embedding_status_text(status))
        hint = presentation.embedding_hint(status)
        self.model_label.setToolTip(hint or "资料原文与查询都只在本机处理")
        if hint:
            self.model_label.setObjectName("warningText")
        else:
            self.model_label.setObjectName("metaText")
        style = self.model_label.style()
        style.unpolish(self.model_label)
        style.polish(self.model_label)
        if hint:
            self.status_label.setText(hint)

    def set_documents(self, documents: list[dict[str, Any]]) -> None:
        self._documents_payload = list(documents)
        self.documents.clear()
        if not documents:
            self.documents.addItem("（还没有资料，点「上传资料」）")
            return
        for document in documents:
            status = str(document.get("status") or "")
            note = str(document.get("stage_note") or "")
            label = f"{document.get('filename')} · {status}{('（' + note + '）') if note and status != 'ready' else ''}"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, document)
            self.documents.addItem(item)

    def set_hits(self, result: dict[str, Any]) -> None:
        self._hits_payload = list(result.get("hits") or [])
        self.hits.clear()
        mode = str(result.get("mode") or "")
        if not self._hits_payload:
            self.hits.addItem("（没有命中：换些关键词，或等索引就绪）")
            self.status_label.setText(
                f"检索模式：{mode}" + (f"（{result.get('degraded_reason')}）" if result.get("degraded_reason") else "")
            )
            return
        for hit in self._hits_payload:
            text = str(hit.get("text") or "").replace("\n", " ")
            preview = text[:60] + ("…" if len(text) > 60 else "")
            item = QListWidgetItem(f"{hit.get('filename')} · {hit.get('start')}–{hit.get('end')}\n{preview}")
            item.setData(Qt.ItemDataRole.UserRole, hit)
            self.hits.addItem(item)
        degraded = result.get("degraded_reason")
        self.status_label.setText(
            f"命中 {len(self._hits_payload)} 条（模式 {mode}）" + (f"；语义检索降级：{degraded}" if degraded else "")
        )

    def show_error(self, message: str) -> None:
        self.status_label.setText(message)

    # ------------------------------------------------------------ 交互

    def _pick_file(self) -> None:
        from PySide6.QtWidgets import QFileDialog

        path, _ = QFileDialog.getOpenFileName(self, "选择资料文件", "", "资料文件 (*.txt *.md *.markdown *.docx *.pdf)")
        if path:
            self.upload_requested.emit(path)

    def _emit_search(self) -> None:
        text = self.search_edit.text().strip()
        if text:
            self.search_requested.emit(text)

    def _open_hit(self, item: QListWidgetItem) -> None:
        hit = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(hit, dict):
            self.document_open_requested.emit(
                str(hit.get("document_id")), int(hit.get("start") or 0), int(hit.get("end") or 0)
            )

    def _open_document(self, item: QListWidgetItem) -> None:
        document = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(document, dict):
            self.document_open_requested.emit(str(document.get("id")), 0, 0)

    def _update_reindex_button(self) -> None:
        document = self.current_document()
        self.reindex_button.setEnabled(document is not None)

    def current_document(self) -> dict[str, Any] | None:
        item = self.documents.currentItem()
        if item is None:
            return None
        payload = item.data(Qt.ItemDataRole.UserRole)
        return payload if isinstance(payload, dict) else None

    def _emit_reindex(self) -> None:
        document = self.current_document()
        if document is not None:
            self.reindex_requested.emit(str(document.get("id")))

    def current_hit(self) -> dict[str, Any] | None:
        item = self.hits.currentItem()
        if item is None:
            return None
        payload = item.data(Qt.ItemDataRole.UserRole)
        return payload if isinstance(payload, dict) else None


class ReviewPanel(QWidget):
    """资产审核（W3）：左队列 / 中字段 / 右证据。

    分组口径（`assets.review_queue`）：
    `conflict`（与已确认说法冲突）/ `missing_evidence`（抽取到但没有可定位证据）/
    `candidate`（待审核）/ `needs_review`（证据失效待复核）。
    批量确认只对"证据有效且无冲突"的条目可用。
    """

    asset_selected = Signal(str)
    confirm_requested = Signal(str, int)  # asset_id, version
    reject_requested = Signal(str)
    resolve_requested = Signal(str, int)  # asset_id, keep_version
    evidence_open_requested = Signal(str, int, int)  # chapter_id, start, end
    refresh_requested = Signal()

    GROUP_LABELS: ClassVar[dict[str, str]] = {
        "conflict": "冲突待裁决",
        "missing_evidence": "待补证据",
        "candidate": "待审核",
        "needs_review": "待复核",
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root, layout = _panel_root()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        header = QHBoxLayout()
        self.summary_label = QLabel("尚未加载作品")
        self.summary_label.setObjectName("metaText")
        refresh_button = QPushButton("刷新")
        refresh_button.clicked.connect(self.refresh_requested.emit)
        header.addWidget(self.summary_label, 1)
        header.addWidget(refresh_button)
        layout.addLayout(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.queue = QTreeWidget()
        self.queue.setHeaderHidden(True)
        self.queue.currentItemChanged.connect(self._on_queue_selected)
        splitter.addWidget(self.queue)

        middle = QWidget()
        middle_layout = QVBoxLayout(middle)
        middle_layout.setContentsMargins(0, 0, 0, 0)
        self.fields = QTextEdit()
        self.fields.setReadOnly(True)
        self.fields.setPlaceholderText("选择左边的条目")
        middle_layout.addWidget(self.fields, 1)
        actions = QHBoxLayout()
        self.confirm_button = QPushButton("确认这一版")
        self.confirm_button.setObjectName("primaryAction")
        self.confirm_button.clicked.connect(self._on_confirm)
        self.reject_button = QPushButton("拒绝并删除")
        self.reject_button.setObjectName("dangerAction")
        self.reject_button.clicked.connect(lambda: self.reject_requested.emit(self._current_asset_id or ""))
        self.resolve_button = QPushButton("裁决保留这一版")
        self.resolve_button.clicked.connect(self._on_resolve)
        for button in (self.confirm_button, self.reject_button, self.resolve_button):
            button.setEnabled(False)
            actions.addWidget(button)
        actions.addStretch(1)
        middle_layout.addLayout(actions)
        splitter.addWidget(middle)

        self.evidence = QListWidget()
        self.evidence.itemDoubleClicked.connect(self._on_evidence_activated)
        splitter.addWidget(self.evidence)
        splitter.setSizes([240, 360, 320])
        layout.addWidget(splitter, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("metaText")
        layout.addWidget(_soften_width(self.status_label))

        self._current_asset_id: str | None = None
        self._current_version: int = 0
        self._current_conflict = False
        self._evidence_payload: list[dict[str, Any]] = []

    # ------------------------------------------------------------ 数据

    def set_queue(self, groups: dict[str, list[dict[str, Any]]]) -> None:
        self.queue.clear()
        total = 0
        for key, label in self.GROUP_LABELS.items():
            items = groups.get(key) or []
            group_item = QTreeWidgetItem([f"{label}（{len(items)}）"])
            group_item.setData(0, Qt.ItemDataRole.UserRole, None)
            self.queue.addTopLevelItem(group_item)
            group_item.setExpanded(True)
            for item in items:
                text = f"{item.get('kind_label')}·{item.get('name')}（r{item.get('current_version')}）"
                child = QTreeWidgetItem([text])
                child.setData(0, Qt.ItemDataRole.UserRole, (item.get("id"), key))
                group_item.addChild(child)
            total += len(items)
        self.summary_label.setText(f"待处理 {total} 条" if total else "没有待审条目")
        self.status_label.setText("双击右侧证据可以回到原文章节。")

    def set_asset(self, detail: dict[str, Any], *, conflict: bool) -> None:
        self._current_asset_id = str(detail.get("id") or "")
        self._current_version = int(detail.get("current_version") or 0)
        self._current_conflict = conflict
        versions = detail.get("versions") or []
        lines = [
            f"{detail.get('kind_label')}·{detail.get('name')}  [{detail.get('status')}]",
            f"别名：{'、'.join(detail.get('aliases') or []) or '无'}",
            f"参与写作：{'是' if detail.get('participates') else '否'}",
        ]
        if detail.get("note"):
            lines.append(f"说明：{detail['note']}")
        for version in versions:
            mark = "（当前）" if version.get("is_current") else ""
            lines.append("")
            lines.append(f"— 第 {version.get('version')} 版{mark}（{version.get('created_by')}）")
            if version.get("summary"):
                lines.append(f"   {version['summary']}")
            for key, value in (version.get("fields") or {}).items():
                lines.append(f"   {key}：{value}")
        self.fields.setPlainText("\n".join(lines))

        self.evidence.clear()
        self._evidence_payload = list(detail.get("evidence") or [])
        for row in self._evidence_payload:
            state = "有效" if row.get("valid") else f"失效（{row.get('invalid_reason') or '未知'}）"
            self.evidence.addItem(
                f"[{state}] r{row.get('revision')} {row.get('start')}–{row.get('end')}\n{row.get('excerpt') or row.get('anchor')}"
            )

        self.confirm_button.setEnabled(True)
        self.reject_button.setEnabled(True)
        self.resolve_button.setEnabled(conflict)

    def clear_asset(self, asset_id: str) -> None:
        if self._current_asset_id != asset_id:
            return
        self._current_asset_id = None
        self._current_version = 0
        self._current_conflict = False
        self._evidence_payload = []
        self.fields.clear()
        self.evidence.clear()
        self.confirm_button.setEnabled(False)
        self.reject_button.setEnabled(False)
        self.resolve_button.setEnabled(False)

    def show_error(self, text: str) -> None:
        self.status_label.setText(text)

    # ------------------------------------------------------------ 交互

    def _on_queue_selected(self, current: QTreeWidgetItem | None, previous: QTreeWidgetItem | None) -> None:
        if current is None:
            return
        payload = current.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(payload, tuple):
            return
        asset_id, group = payload
        self.asset_selected.emit(str(asset_id))
        self._current_group = group

    def _on_confirm(self) -> None:
        if self._current_asset_id:
            self.confirm_requested.emit(self._current_asset_id, self._current_version)

    def _on_resolve(self) -> None:
        if self._current_asset_id:
            self.resolve_requested.emit(self._current_asset_id, self._current_version)

    def _on_evidence_activated(self, item: QListWidgetItem) -> None:
        index = self.evidence.row(item)
        if 0 <= index < len(self._evidence_payload):
            row = self._evidence_payload[index]
            self.evidence_open_requested.emit(
                str(row.get("chapter_id")), int(row.get("start") or 0), int(row.get("end") or 0)
            )


class JobsPanel(QWidget):
    """任务状态：阶段、失败原因、可重试性。"""

    retry_requested = Signal(str)
    refresh_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root, layout = _panel_root()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)
        self.list_widget = QListWidget()
        layout.addWidget(self.list_widget, 1)
        row = QHBoxLayout()
        self.retry_button = QPushButton("重试选中任务")
        self.retry_button.clicked.connect(self._emit_retry)
        refresh_button = QPushButton("刷新")
        refresh_button.clicked.connect(self.refresh_requested.emit)
        row.addWidget(self.retry_button)
        row.addWidget(refresh_button)
        row.addStretch(1)
        layout.addLayout(row)
        self._jobs: list[dict[str, Any]] = []

    def set_jobs(self, jobs: list[dict[str, Any]]) -> None:
        self._jobs = jobs
        self.list_widget.clear()
        if not jobs:
            self.list_widget.addItem("（没有后台任务）")
            return
        for job in jobs:
            text = f"{job.get('kind')} · {job.get('status')} · {job.get('stage') or '-'}（{job.get('attempts')}/{job.get('max_attempts')}）"
            if job.get("last_error"):
                text += f" — {job.get('last_error')}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, job.get("id"))
            self.list_widget.addItem(item)

    def _emit_retry(self) -> None:
        item = self.list_widget.currentItem()
        if item is None:
            return
        job_id = item.data(Qt.ItemDataRole.UserRole)
        if job_id:
            self.retry_requested.emit(str(job_id))


# ---------------------------------------------------------------- 故事线（M1–M4）


class ArchiveDialog(QDialog):
    """会话归档：选消息 →（可选）选章节修订 → 选目标故事线 → 确认提交。

    两步式（方案 §6「确认页展示选中的来源、目标故事线和章节范围」）：
    先选，再确认；确认页把"要归档什么、到哪条线、涉及哪几章"写清楚才允许提交。
    """

    archive_requested = Signal(object)

    def __init__(
        self,
        *,
        session_title: str,
        messages: list[dict[str, Any]],
        storylines: list[dict[str, Any]],
        chapters: list[dict[str, Any]],
        default_storyline_id: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("归档到故事线")
        self.resize(820, 560)
        self._messages = messages
        self._chapters = chapters

        layout = QVBoxLayout(self)
        layout.addWidget(_soften_width(QLabel(f"会话：{session_title}　勾选要归档的消息")))

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.message_list = QListWidget()
        for message in messages:
            preview = (message.get("text") or "").strip().replace("\n", " ")
            if len(preview) > 60:
                preview = preview[:60] + "…"
            role = "作者" if message.get("role") == "user" else "助手"
            item = QListWidgetItem(f"[{role}] {preview or '（无文字）'}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, message.get("id"))
            self.message_list.addItem(item)
        splitter.addWidget(self.message_list)

        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.addWidget(QLabel("目标故事线"))
        self.storyline_combo = QComboBox()
        for storyline in storylines:
            label = f"{storyline.get('title')}（{presentation.storyline_status_text(storyline.get('status'))}）"
            self.storyline_combo.addItem(label, storyline.get("id"))
        self.storyline_combo.addItem("＋ 新建故事线…", "__new__")
        if default_storyline_id:
            index = self.storyline_combo.findData(default_storyline_id)
            if index >= 0:
                self.storyline_combo.setCurrentIndex(index)
        self.storyline_combo.currentIndexChanged.connect(self._on_storyline_changed)
        side_layout.addWidget(self.storyline_combo)

        self.new_title = QLineEdit()
        self.new_title.setPlaceholderText("新故事线标题（如：断剑线）")
        self.new_title.setVisible(self.storyline_combo.currentData() == "__new__")
        side_layout.addWidget(self.new_title)

        side_layout.addWidget(QLabel("附带章节修订（可选，作为证据）"))
        self.chapter_list = QListWidget()
        for chapter in chapters:
            label = f"第 {chapter.get('global_index')} 章 {chapter.get('title')}"
            if chapter.get("status") == "final":
                label += "（已定稿）"
            item = QListWidgetItem(label)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, chapter.get("id"))
            item.setData(
                Qt.ItemDataRole.UserRole + 1, chapter.get("finalized_revision") or chapter.get("current_revision") or 0
            )
            self.chapter_list.addItem(item)
        side_layout.addWidget(self.chapter_list, 1)
        splitter.addWidget(side)
        splitter.setSizes([480, 320])
        layout.addWidget(splitter, 1)

        self.summary = QTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setPlaceholderText("点「检查并确认」先看一眼要归档什么")
        layout.addWidget(self.summary, 1)

        buttons = QHBoxLayout()
        self.preview_button = QPushButton("检查并确认")
        self.preview_button.clicked.connect(self._build_preview)
        self.submit_button = QPushButton("提交归档")
        self.submit_button.setObjectName("primaryAction")
        self.submit_button.setEnabled(False)
        self.submit_button.clicked.connect(self._submit)
        close_button = QPushButton("取消")
        close_button.clicked.connect(self.reject)
        buttons.addWidget(self.preview_button)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        buttons.addWidget(self.submit_button)
        layout.addLayout(buttons)

        self.status_label = QLabel("")
        self.status_label.setObjectName("metaText")
        layout.addWidget(_soften_width(self.status_label))

    def _on_storyline_changed(self, _index: int) -> None:
        self.new_title.setVisible(self.storyline_combo.currentData() == "__new__")
        self.submit_button.setEnabled(False)

    def _selected_messages(self) -> list[str]:
        return [
            str(item.data(Qt.ItemDataRole.UserRole))
            for index in range(self.message_list.count())
            if (item := self.message_list.item(index)).checkState() == Qt.CheckState.Checked
        ]

    def _selected_chapters(self) -> list[dict[str, Any]]:
        picked: list[dict[str, Any]] = []
        for index in range(self.chapter_list.count()):
            item = self.chapter_list.item(index)
            if item.checkState() != Qt.CheckState.Checked:
                continue
            picked.append(
                {
                    "chapter_id": str(item.data(Qt.ItemDataRole.UserRole)),
                    "revision": int(item.data(Qt.ItemDataRole.UserRole + 1) or 0) or None,
                }
            )
        return picked

    def _build_preview(self) -> None:
        message_ids = self._selected_messages()
        chapters = self._selected_chapters()
        storyline_id = self.storyline_combo.currentData()
        new_title = self.new_title.text().strip()
        lines: list[str] = []
        ok = True
        if not message_ids and not chapters:
            lines.append("还没有选任何来源：至少勾一条消息或一章修订。")
            ok = False
        if storyline_id == "__new__":
            if not new_title:
                lines.append("选了「新建故事线」，但标题是空的。")
                ok = False
            target = f"新建「{new_title}」"
        else:
            target = str(self.storyline_combo.currentText())
        indexes = []
        for chapter in chapters:
            index = next(
                (item.get("global_index") for item in self._chapters if item.get("id") == chapter["chapter_id"]), None
            )
            if index is not None:
                indexes.append(int(index))
        lines.insert(0, f"目标故事线：{target}")
        lines.insert(1, f"来源：{len(message_ids)} 条消息" + (f" + {len(chapters)} 章修订" if chapters else ""))
        if indexes:
            lines.append(f"章节范围：第 {min(indexes)}–{max(indexes)} 章")
        lines.append("提交后后台会生成进度候选，**审核通过才会写进故事线**。")
        self.summary.setPlainText("\n".join(lines))
        self.submit_button.setEnabled(ok)
        self._pending_storyline_id = None if storyline_id == "__new__" else str(storyline_id)
        self._pending_new_title = new_title

    def _submit(self) -> None:
        payload = {
            "storyline_id": getattr(self, "_pending_storyline_id", None),
            "new_title": getattr(self, "_pending_new_title", ""),
            "message_ids": self._selected_messages(),
            "chapter_revisions": self._selected_chapters(),
        }
        self.submit_button.setEnabled(False)
        self.archive_requested.emit(payload)

    def show_error(self, text: str) -> None:
        self.status_label.setText(text)
        self.submit_button.setEnabled(True)


class ArchiveReviewDialog(QDialog):
    """快照审核（差异比对）：左变更 / 中条目（可改可拒）/ 右来源。"""

    apply_requested = Signal(object)  # {"decisions": [...], "note": str}
    retry_requested = Signal()

    def __init__(self, batch: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("故事线归档 · 候选审核")
        self.resize(980, 620)
        self._batch = batch
        self._entries = list(batch.get("entries") or [])
        self._edited: dict[str, dict[str, Any]] = {}

        layout = QVBoxLayout(self)
        header = QLabel(
            f"{presentation.archive_status_text(batch.get('status'))} · 基础 v{int(batch.get('base_snapshot_version') or 0)}"
            f" · {presentation.archive_diff_text(batch.get('diff'))}"
        )
        header.setObjectName("metaText")
        layout.addWidget(_soften_width(header))

        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.change_list = QTreeWidget()
        self.change_list.setHeaderHidden(True)
        self._fill_changes()
        splitter.addWidget(self.change_list)

        middle = QWidget()
        middle_layout = QVBoxLayout(middle)
        middle_layout.setContentsMargins(0, 0, 0, 0)
        self.entry_list = QListWidget()
        self.entry_list.currentRowChanged.connect(self._on_entry_selected)
        for entry in self._entries:
            item = QListWidgetItem(
                f"{presentation.section_label(entry.get('section'))}｜{entry.get('title')}"
                f"（{presentation.plot_label(entry.get('plot'))}）"
            )
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, entry.get("key"))
            self.entry_list.addItem(item)
        middle_layout.addWidget(self.entry_list, 1)
        self.detail = QPlainTextEdit()
        self.detail.setPlaceholderText("勾选=接受；取消勾选=拒绝；改这里=按你写的版本入库")
        middle_layout.addWidget(self.detail, 1)
        middle_layout.addWidget(_soften_width(QLabel("取消勾选的条目不会进新快照。")))
        splitter.addWidget(middle)

        self.sources = QListWidget()
        for source in batch.get("sources") or []:
            label = f"[{source.get('kind')}] {source.get('ref')}（{source.get('chars')} 字）"
            item = QListWidgetItem(label)
            item.setToolTip((source.get("excerpt") or "")[:400])
            self.sources.addItem(item)
        splitter.addWidget(self.sources)
        splitter.setSizes([260, 420, 300])
        layout.addWidget(splitter, 1)

        self.problems = QListWidget()
        problems = batch.get("problems") or []
        if problems:
            for problem in problems:
                self.problems.addItem(f"⚠ {problem}")
        else:
            self.problems.addItem("没有发现缺坐标、重复或冲突。")
        self.problems.setMaximumHeight(90)
        layout.addWidget(self.problems)

        buttons = QHBoxLayout()
        self.retry_button = QPushButton("重新生成候选")
        self.retry_button.clicked.connect(self.retry_requested.emit)
        self.apply_button = QPushButton("确认并追加快照")
        self.apply_button.setObjectName("primaryAction")
        self.apply_button.clicked.connect(self._submit)
        close_button = QPushButton("关闭")
        close_button.clicked.connect(self.reject)
        self.can_apply = presentation.can_apply_archive(batch)
        self.apply_button.setEnabled(self.can_apply)
        buttons.addWidget(self.retry_button)
        buttons.addStretch(1)
        buttons.addWidget(close_button)
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)

        self.status_label = QLabel(presentation.archive_blocked_hint(batch))
        self.status_label.setObjectName("metaText")
        layout.addWidget(_soften_width(self.status_label))

    def _fill_changes(self) -> None:
        diff = self._batch.get("diff") or {}
        groups = (
            ("新增", diff.get("added") or []),
            ("修正", diff.get("updated") or []),
            ("废弃", diff.get("discarded") or []),
        )
        for label, items in groups:
            group = QTreeWidgetItem([f"{label}（{len(items)}）"])
            group.setData(0, Qt.ItemDataRole.UserRole, None)
            self.change_list.addTopLevelItem(group)
            group.setExpanded(True)
            for item in items:
                child = QTreeWidgetItem([f"{presentation.section_label(item.get('section'))}｜{item.get('title')}"])
                child.setToolTip(0, str(item.get("detail") or ""))
                group.addChild(child)

    def _on_entry_selected(self, row: int) -> None:
        if row < 0 or row >= len(self._entries):
            return
        entry = self._entries[row]
        self.detail.setPlainText(
            f"{entry.get('title')}\n\n{entry.get('detail')}\n\n坐标：{presentation.plot_label(entry.get('plot'))}"
        )
        self._current_row = row
        self.detail.textChanged.connect(self._remember_edit)

    def _remember_edit(self) -> None:
        row = getattr(self, "_current_row", -1)
        if 0 <= row < len(self._entries):
            key = str(self._entries[row].get("key"))
            self._edited[key] = {"title": None, "text": self.detail.toPlainText()}

    def _submit(self) -> None:
        decisions: list[dict[str, Any]] = []
        for index in range(self.entry_list.count()):
            item = self.entry_list.item(index)
            key = str(item.data(Qt.ItemDataRole.UserRole))
            entry = next((row for row in self._entries if str(row.get("key")) == key), {})
            if item.checkState() != Qt.CheckState.Checked:
                decisions.append({"key": key, "action": "reject"})
                continue
            edited = self._edited.get(key)
            if edited and edited.get("text"):
                lines = [line for line in str(edited["text"]).splitlines() if line.strip()]
                if lines:
                    title = lines[0].strip()
                    detail = "\n".join(lines[1:]).strip()
                    if title != str(entry.get("title") or "") or detail != str(entry.get("detail") or ""):
                        decisions.append({"key": key, "action": "edit", "entry": {"title": title, "detail": detail}})
                        continue
            decisions.append({"key": key, "action": "accept"})
        self.apply_button.setEnabled(False)
        self.apply_requested.emit({"decisions": decisions, "note": ""})

    def show_error(self, text: str) -> None:
        self.status_label.setText(text)
        self.apply_button.setEnabled(self.can_apply)


class StorylinePanel(QWidget):
    """作品记忆 · 故事线：左列表 / 中详情 / 右归档批次 + 结案操作。"""

    storyline_selected = Signal(str)
    refresh_requested = Signal()
    create_requested = Signal()
    archive_requested = Signal()
    review_requested = Signal(str)  # batch_id
    close_preview_requested = Signal()
    close_requested = Signal()
    reopen_requested = Signal()
    snapshot_view_requested = Signal(int)  # version

    GROUP_LABELS: ClassVar[dict[str, str]] = {"active": "进行中", "closed": "已结案"}

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root, layout = _panel_root()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        header = QHBoxLayout()
        self.summary_label = QLabel("尚未加载作品")
        self.summary_label.setObjectName("metaText")
        create_button = QPushButton("新建故事线")
        create_button.clicked.connect(self.create_requested.emit)
        refresh_button = QPushButton("刷新")
        refresh_button.clicked.connect(self.refresh_requested.emit)
        header.addWidget(self.summary_label, 1)
        header.addWidget(create_button)
        header.addWidget(refresh_button)
        layout.addLayout(header)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.currentItemChanged.connect(self._on_selected)
        splitter.addWidget(self.tree)

        middle = QWidget()
        middle_layout = QVBoxLayout(middle)
        middle_layout.setContentsMargins(0, 0, 0, 0)
        self.detail = QTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlaceholderText("选择左边的故事线")
        middle_layout.addWidget(self.detail, 1)
        actions = QHBoxLayout()
        self.archive_button = QPushButton("归档到此线")
        self.archive_button.setObjectName("primaryAction")
        self.archive_button.clicked.connect(self.archive_requested.emit)
        self.preview_button = QPushButton("结案预览")
        self.preview_button.clicked.connect(self.close_preview_requested.emit)
        self.close_button = QPushButton("结案")
        self.close_button.clicked.connect(self.close_requested.emit)
        self.reopen_button = QPushButton("重新开启")
        self.reopen_button.clicked.connect(self.reopen_requested.emit)
        for button in (self.archive_button, self.preview_button, self.close_button, self.reopen_button):
            button.setEnabled(False)
            actions.addWidget(button)
        actions.addStretch(1)
        middle_layout.addLayout(actions)
        splitter.addWidget(middle)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(QLabel("归档批次"))
        self.batch_list = QListWidget()
        self.batch_list.itemDoubleClicked.connect(self._on_batch_activated)
        right_layout.addWidget(self.batch_list, 1)
        self.review_button = QPushButton("审核选中批次")
        self.review_button.setEnabled(False)
        self.review_button.clicked.connect(self._review_current)
        right_layout.addWidget(self.review_button)
        right_layout.addWidget(QLabel("快照历史"))
        self.snapshot_list = QListWidget()
        self.snapshot_list.itemDoubleClicked.connect(self._on_snapshot_activated)
        right_layout.addWidget(self.snapshot_list, 1)
        splitter.addWidget(right)
        splitter.setSizes([240, 400, 260])
        layout.addWidget(splitter, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("metaText")
        layout.addWidget(_soften_width(self.status_label))

        self._storylines: list[dict[str, Any]] = []
        self._current_id: str | None = None
        self._batches: list[dict[str, Any]] = []

    # ------------------------------------------------------------ 数据

    def set_storylines(self, storylines: list[dict[str, Any]]) -> None:
        self._storylines = storylines
        self.tree.clear()
        counts = {key: 0 for key in self.GROUP_LABELS}
        for status, label in self.GROUP_LABELS.items():
            items = [row for row in storylines if str(row.get("status") or "active") == status]
            group = QTreeWidgetItem([f"{label}（{len(items)}）"])
            group.setData(0, Qt.ItemDataRole.UserRole, None)
            group.setExpanded(True)
            self.tree.addTopLevelItem(group)
            for row in items:
                child = QTreeWidgetItem([f"{row.get('title')} · {presentation.storyline_headline(row)}"])
                child.setToolTip(0, presentation.storyline_headline(row))
                child.setData(0, Qt.ItemDataRole.UserRole, str(row.get("id")))
                group.addChild(child)
            counts[status] = len(items)
        self.summary_label.setText(
            f"进行中 {counts.get('active', 0)} 条 · 已结案 {counts.get('closed', 0)} 条"
            if storylines
            else "还没有故事线：选一条线开始归档会话消息"
        )

    def set_detail(self, detail: dict[str, Any]) -> None:
        self._current_id = str(detail.get("id") or "")
        snapshot = detail.get("current_snapshot") or {}
        entries = snapshot.get("entries") or []
        lines = [
            f"{detail.get('title')}　[{presentation.storyline_status_text(detail.get('status'))}]",
            str(detail.get("description") or "（没有说明）"),
            "",
            f"关联章节：{'、'.join(f'第 {index} 章' for index in detail.get('chapter_indexes') or []) or '未关联'}",
            f"当前快照：v{int(detail.get('current_snapshot_version') or 0)}（共 {int(detail.get('snapshot_count') or 0)} 版）",
        ]
        frozen = detail.get("closed_snapshot_version")
        if detail.get("status") == "closed":
            lines.append(f"结案时冻结在 v{int(frozen or 0)}，不再自动更新与默认召回")
        for section in ("open", "next_step", "decided"):
            rows = [entry for entry in entries if entry.get("section") == section]
            if not rows:
                continue
            lines.append("")
            lines.append(f"— {presentation.section_label(section)}")
            for entry in rows[:8]:
                lines.append(f"   · {entry.get('title')}（{presentation.plot_label(entry.get('plot'))}）")
        counts = snapshot.get("counts") or {}
        if counts:
            lines.append("")
            lines.append(
                "条目："
                + "、".join(f"{presentation.section_label(key)} {value}" for key, value in counts.items() if value)
            )
        self.detail.setPlainText("\n".join(lines))

        self.batch_list.clear()
        self._batches = list(detail.get("batches") or [])
        for batch in self._batches:
            label = (
                f"{presentation.archive_status_text(batch.get('status'))}"
                f" · 基础 v{int(batch.get('base_snapshot_version') or 0)}"
                f" · {batch.get('created_at', '')[:16].replace('T', ' ')}"
            )
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, str(batch.get("id")))
            if batch.get("error"):
                item.setToolTip(str(batch.get("error")))
            self.batch_list.addItem(item)

        is_active = detail.get("status") == "active"
        self.archive_button.setEnabled(is_active)
        self.preview_button.setEnabled(bool(snapshot) or int(detail.get("current_snapshot_version") or 0) > 0)
        self.close_button.setEnabled(is_active)
        self.reopen_button.setEnabled(not is_active)
        self.review_button.setEnabled(bool(self._batches))
        self.status_label.setText(
            "双击批次可打开审核；双击快照可查看历史版本。" if self._batches else "还没有归档批次：在对话里选消息归档。"
        )

    def set_snapshots(self, snapshots: list[dict[str, Any]]) -> None:
        self.snapshot_list.clear()
        for snapshot in snapshots:
            counts = snapshot.get("counts") or {}
            item = QListWidgetItem(
                f"v{int(snapshot.get('version') or 0)} · {int(snapshot.get('entry_count') or 0)} 条"
                f" · {snapshot.get('created_by')} · {str(snapshot.get('created_at') or '')[:10]}"
            )
            item.setToolTip(
                "、".join(f"{presentation.section_label(key)} {value}" for key, value in counts.items() if value)
            )
            item.setData(Qt.ItemDataRole.UserRole, int(snapshot.get("version") or 0))
            self.snapshot_list.addItem(item)

    def show_error(self, text: str) -> None:
        self.status_label.setText(text)

    # ------------------------------------------------------------ 交互

    def current_storyline_id(self) -> str | None:
        return self._current_id

    def current_batch_id(self) -> str | None:
        item = self.batch_list.currentItem()
        if item is None:
            return None
        return str(item.data(Qt.ItemDataRole.UserRole) or "")

    def _on_selected(self, current: QTreeWidgetItem | None, previous: QTreeWidgetItem | None) -> None:
        if current is None:
            return
        payload = current.data(0, Qt.ItemDataRole.UserRole)
        if not payload:
            return
        self._current_id = str(payload)
        self.storyline_selected.emit(str(payload))

    def _on_batch_activated(self, item: QListWidgetItem) -> None:
        batch_id = item.data(Qt.ItemDataRole.UserRole)
        if batch_id:
            self.review_requested.emit(str(batch_id))

    def _review_current(self) -> None:
        batch_id = self.current_batch_id()
        if batch_id:
            self.review_requested.emit(batch_id)

    def _on_snapshot_activated(self, item: QListWidgetItem) -> None:
        version = int(item.data(Qt.ItemDataRole.UserRole) or 0)
        if version:
            self.snapshot_view_requested.emit(version)


__all__ = [
    "AgentPanel",
    "ArchiveDialog",
    "ArchiveReviewDialog",
    "CandidateDialog",
    "CatalogPanel",
    "EditorPanel",
    "HandoffDialog",
    "JobsPanel",
    "ReaderPanel",
    "ReaderWindow",
    "ReviewPanel",
    "RevisionDialog",
    "StorylinePanel",
]
