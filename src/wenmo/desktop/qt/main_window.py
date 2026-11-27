"""主窗口：停靠工作区 + 布局持久化 + 面板信号到服务端调用的接线。

规格 §3.1 的默认工作区：

```
┌─ 文墨 ─ 作品切换 ─ 当前章节 ────── 布局 ─ 模型设置 ┐
│ 作品目录   │ Agent 对话              │ 正文编辑器     │
└─ 资料库 ─ 资产审核 ───── 任务状态 ─────────────────┘
```

要点：

- 面板用 `QDockWidget` + **稳定 objectName**（`dock.catalog` 等），
  这样保存/恢复布局不依赖标题文字
- 隐藏的面板可以从「布局」重新打开；「恢复默认布局」恢复位置但**不动面板数据**
- 浮窗几何在恢复时会被夹回当前屏幕内（多显示器拔插后不会跑到屏幕外）
- 窄窗口自动折叠目录（用户手动开过就尊重用户的选择）
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from PySide6.QtCore import QByteArray, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QDockWidget,
    QLabel,
    QMainWindow,
    QMessageBox,
    QToolBar,
    QWidget,
)

from wenmo.desktop import presentation
from wenmo.desktop.client import ApiClient, ApiError, new_request_key
from wenmo.desktop.qt.panels import (
    AgentPanel,
    ArchiveDialog,
    ArchiveReviewDialog,
    CandidateDialog,
    CatalogPanel,
    EditorPanel,
    HandoffDialog,
    JobsPanel,
    ReaderPanel,
    ReaderWindow,
    ReviewPanel,
    RevisionDialog,
    StorylinePanel,
)
from wenmo.desktop.qt.settings_dialog import SettingsDialog
from wenmo.desktop.qt.workers import CallWorker, StreamWorker

logger = logging.getLogger(__name__)

DOCK_CATALOG = "dock.catalog"
DOCK_AGENT = "dock.agent"
DOCK_EDITOR = "dock.editor"
DOCK_READER = "dock.reader"
DOCK_REVIEW = "dock.review"
DOCK_JOBS = "dock.jobs"
DOCK_STORYLINE = "dock.storyline"

DOCK_TITLES = {
    DOCK_CATALOG: "作品目录",
    DOCK_AGENT: "Agent 对话",
    DOCK_EDITOR: "正文编辑器",
    DOCK_READER: "资料库",
    DOCK_REVIEW: "资产审核",
    DOCK_JOBS: "任务状态",
    DOCK_STORYLINE: "作品记忆",
}

# 规格 §3.1：目录 180px，对话约剩余宽度的 36%，其余给正文
CATALOG_WIDTH = 180
AGENT_RATIO = 0.36

DEFAULT_BOTTOM_VISIBLE = False


class MainWindow(QMainWindow):
    """工作区主窗口。所有服务端调用都走 `ApiClient`（HTTP），不直连服务层。"""

    chapter_opened = Signal(object)

    def __init__(
        self,
        client: ApiClient | None = None,
        settings: QSettings | None = None,
        *,
        auto_bootstrap: bool = True,
    ) -> None:
        super().__init__()
        self.setObjectName("workspaceRoot")
        self.setWindowTitle("文墨")
        self.resize(1440, 900)

        self._client = client or ApiClient()
        self._settings = settings or QSettings("WenMo", "WenMoV1")
        self._docks: dict[str, QDockWidget] = {}
        self._catalog_auto_collapsed = False
        self._stream_worker: StreamWorker | None = None
        self._active_run_id: str | None = None
        self._last_seq = 0
        self._project: dict[str, Any] | None = None
        self._chapter: dict[str, Any] | None = None
        self._session: dict[str, Any] | None = None
        self._selected_model: tuple[str | None, str | None] = (None, None)
        self._pending_candidates: dict[str, Any] = {}
        self._run_target_label: str | None = None

        self._build_panels()
        self._build_toolbar()
        self._build_menus()
        self._build_statusbar()
        self._install_shortcuts()
        self._apply_default_layout()
        self._restore_layout()
        if auto_bootstrap:
            QTimer.singleShot(0, self._bootstrap)

    # ------------------------------------------------------------ 构建

    def _build_panels(self) -> None:
        self.catalog_panel = CatalogPanel()
        self.agent_panel = AgentPanel()
        self.editor_panel = EditorPanel()
        self.reader_panel = ReaderPanel()
        self.review_panel = ReviewPanel()
        self.jobs_panel = JobsPanel()
        self.storyline_panel = StorylinePanel()

        self._docks[DOCK_CATALOG] = self._make_dock(DOCK_CATALOG, self.catalog_panel)
        self._docks[DOCK_AGENT] = self._make_dock(DOCK_AGENT, self.agent_panel)
        self._docks[DOCK_EDITOR] = self._make_dock(DOCK_EDITOR, self.editor_panel)
        self._docks[DOCK_READER] = self._make_dock(DOCK_READER, self.reader_panel)
        self._docks[DOCK_REVIEW] = self._make_dock(DOCK_REVIEW, self.review_panel)
        self._docks[DOCK_JOBS] = self._make_dock(DOCK_JOBS, self.jobs_panel)
        self._docks[DOCK_STORYLINE] = self._make_dock(DOCK_STORYLINE, self.storyline_panel)

        self._wire_catalog()
        self._wire_editor()
        self._wire_agent()
        self._wire_jobs()
        self._wire_review()
        self._wire_reader()
        self._wire_storyline()

    def _make_dock(self, name: str, widget: QWidget) -> QDockWidget:
        dock = QDockWidget(DOCK_TITLES[name], self)
        dock.setObjectName(name)
        dock.setWidget(widget)
        dock.setAllowedAreas(
            Qt.DockWidgetArea.LeftDockWidgetArea
            | Qt.DockWidgetArea.RightDockWidgetArea
            | Qt.DockWidgetArea.BottomDockWidgetArea
            | Qt.DockWidgetArea.TopDockWidgetArea
        )
        dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)
        return dock

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("工作区")
        toolbar.setObjectName("mainToolbar")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)

        title = QLabel("文墨")
        title.setContentsMargins(4, 0, 12, 0)
        toolbar.addWidget(title)

        self.chapter_title_label = QLabel("未打开章节")
        self.chapter_title_label.setObjectName("metaText")
        toolbar.addWidget(self.chapter_title_label)
        toolbar.addSeparator()

        self.layout_button = QAction("布局", self)
        toolbar.addAction(self.layout_button)

        self.settings_action = QAction("模型设置", self)
        self.settings_action.triggered.connect(self._open_settings)
        toolbar.addAction(self.settings_action)

        self.health_label = QLabel("服务：未连接")
        self.health_label.setObjectName("metaText")
        toolbar.addSeparator()
        toolbar.addWidget(self.health_label)

    def _build_menus(self) -> None:
        menubar = self.menuBar()

        layout_menu = menubar.addMenu("布局")
        self.layout_menu = layout_menu
        for index, (name, title) in enumerate(DOCK_TITLES.items(), start=1):
            action = QAction(f"{title}\tAlt+{index}", self)
            action.setCheckable(True)
            action.setChecked(True)
            action.setShortcut(f"Alt+{index}")
            action.triggered.connect(lambda checked, dock_name=name: self._toggle_dock(dock_name, checked))
            layout_menu.addAction(action)
            self._docks[name].visibilityChanged.connect(lambda visible, act=action: act.setChecked(bool(visible)))
            dock = self._docks[name]
            move_menu = layout_menu.addMenu(f"移动「{title}」")
            for area_name, area in (
                ("左侧", Qt.DockWidgetArea.LeftDockWidgetArea),
                ("右侧", Qt.DockWidgetArea.RightDockWidgetArea),
                ("底部", Qt.DockWidgetArea.BottomDockWidgetArea),
                ("浮动", None),
            ):
                move_action = QAction(area_name, self)
                move_action.triggered.connect(lambda checked, d=dock, a=area: self._move_dock(d, a))
                move_menu.addAction(move_action)

        layout_menu.addSeparator()
        reset_action = QAction("恢复默认布局", self)
        reset_action.setShortcut("Ctrl+Shift+L")
        reset_action.triggered.connect(self.reset_layout)
        layout_menu.addAction(reset_action)
        save_action = QAction("保存当前布局", self)
        save_action.setShortcut("Ctrl+S")
        save_action.triggered.connect(self.save_layout)
        layout_menu.addAction(save_action)

        project_menu = menubar.addMenu("作品")
        new_action = QAction("新建作品", self)
        new_action.triggered.connect(self.catalog_panel.new_project_requested.emit)
        project_menu.addAction(new_action)
        session_action = QAction("新建对话", self)
        session_action.triggered.connect(self.agent_panel.new_session_requested.emit)
        project_menu.addAction(session_action)
        jobs_action = QAction("查看任务状态", self)
        jobs_action.triggered.connect(lambda: self._show_dock(DOCK_JOBS))
        project_menu.addAction(jobs_action)

    def _build_statusbar(self) -> None:
        self.status_save = QLabel("未保存")
        self.status_revision = QLabel("r0")
        self.status_words = QLabel("0 字")
        self.status_run = QLabel("空闲")
        for widget in (self.status_save, self.status_revision, self.status_words, self.status_run):
            widget.setObjectName("metaText")
            self.statusBar().addPermanentWidget(widget)
        self.statusBar().showMessage("就绪")

    def _install_shortcuts(self) -> None:
        self.agent_panel.input.setToolTip("Ctrl+Enter 发送")
        send_action = QAction("发送", self)
        send_action.setShortcut("Ctrl+Return")
        send_action.triggered.connect(self.agent_panel.send_button.click)
        self.addAction(send_action)
        save_chapter = QAction("保存正文", self)
        save_chapter.setShortcut("Ctrl+Shift+S")
        save_chapter.triggered.connect(self.editor_panel.save_button.click)
        self.addAction(save_chapter)
        for key in ("Ctrl++", "Ctrl+="):
            zoom_in = QAction("放大正文字号", self)
            zoom_in.setShortcut(key)
            zoom_in.triggered.connect(lambda: self._zoom_writing(1))
            self.addAction(zoom_in)
        zoom_out = QAction("缩小正文字号", self)
        zoom_out.setShortcut("Ctrl+-")
        zoom_out.triggered.connect(lambda: self._zoom_writing(-1))
        self.addAction(zoom_out)

    # ------------------------------------------------------------ 布局

    def _apply_default_layout(self) -> None:
        catalog = self._docks[DOCK_CATALOG]
        agent = self._docks[DOCK_AGENT]
        editor = self._docks[DOCK_EDITOR]

        catalog.setFloating(False)
        agent.setFloating(False)
        editor.setFloating(False)

        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, catalog)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, agent)
        self.splitDockWidget(catalog, agent, Qt.Orientation.Horizontal)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, editor)
        self.splitDockWidget(agent, editor, Qt.Orientation.Horizontal)

        bottom = Qt.DockWidgetArea.BottomDockWidgetArea
        for name in (DOCK_READER, DOCK_REVIEW, DOCK_JOBS, DOCK_STORYLINE):
            dock = self._docks[name]
            dock.setFloating(False)
            self.addDockWidget(bottom, dock)
        self.tabifyDockWidget(self._docks[DOCK_READER], self._docks[DOCK_REVIEW])
        self.tabifyDockWidget(self._docks[DOCK_REVIEW], self._docks[DOCK_JOBS])
        self.tabifyDockWidget(self._docks[DOCK_JOBS], self._docks[DOCK_STORYLINE])
        self._docks[DOCK_READER].raise_()

        for name in (DOCK_READER, DOCK_REVIEW, DOCK_JOBS, DOCK_STORYLINE):
            self._docks[name].setVisible(DEFAULT_BOTTOM_VISIBLE)
        for name in (DOCK_CATALOG, DOCK_AGENT, DOCK_EDITOR):
            self._docks[name].setVisible(True)

        self.resizeDocks(
            [catalog, agent, editor],
            [
                CATALOG_WIDTH,
                int(self.width() * AGENT_RATIO),
                self.width() - CATALOG_WIDTH - int(self.width() * AGENT_RATIO),
            ],
            Qt.Orientation.Horizontal,
        )

    def _toggle_dock(self, name: str, visible: bool) -> None:
        dock = self._docks.get(name)
        if dock is None:
            return
        dock.setVisible(visible)
        if visible:
            dock.raise_()

    def _show_dock(self, name: str) -> None:
        dock = self._docks.get(name)
        if dock is None:
            return
        dock.setVisible(True)
        dock.raise_()

    def _move_dock(self, dock: QDockWidget, area: Qt.DockWidgetArea | None) -> None:
        if area is None:
            dock.setFloating(True)
            self._clamp_floating(dock)
            return
        dock.setFloating(False)
        self.addDockWidget(area, dock)
        dock.setVisible(True)

    def save_layout(self) -> None:
        self._settings.setValue("layout/state", self.saveState())
        self._settings.setValue("layout/geometry", self.saveGeometry())
        self._settings.setValue(
            "layout/visible",
            json.dumps([name for name, dock in self._docks.items() if dock.isVisible()]),
        )
        self._settings.sync()
        self.statusBar().showMessage("布局已保存", 3000)

    def _restore_layout(self) -> None:
        state = self._settings.value("layout/state")
        if isinstance(state, QByteArray) and not state.isEmpty():
            self.restoreState(state)
        geometry = self._settings.value("layout/geometry")
        if isinstance(geometry, QByteArray) and not geometry.isEmpty():
            self.restoreGeometry(geometry)
        visible = self._settings.value("layout/visible")
        if isinstance(visible, str):
            try:
                names = set(json.loads(visible))
            except ValueError:
                names = set()
            for name, dock in self._docks.items():
                if name in names:
                    dock.setVisible(True)
        for dock in self._docks.values():
            if dock.isFloating():
                self._clamp_floating(dock)

    def reset_layout(self) -> None:
        """恢复默认布局：只动位置与可见性，**不动面板数据**。"""
        self._apply_default_layout()
        self.save_layout()
        self.statusBar().showMessage("已恢复默认布局（作品与稿件数据未变）", 4000)

    def _clamp_floating(self, dock: QDockWidget) -> None:
        """把浮窗拉回当前屏幕内（多显示器拔掉之后位置可能落在屏幕外）。"""
        screens = QGuiApplication.screens()
        if not screens:
            return
        rect = dock.frameGeometry()
        for screen in screens:
            available = screen.availableGeometry()
            if available.intersects(rect):
                return
        primary = QGuiApplication.primaryScreen()
        if primary is None:
            return
        available = primary.availableGeometry()
        dock.move(available.x() + 40, available.y() + 40)
        dock.resize(min(dock.width(), available.width() - 80), min(dock.height(), available.height() - 80))

    def resizeEvent(self, event: Any) -> None:
        super().resizeEvent(event)
        self._apply_layout_mode()

    def showEvent(self, event: Any) -> None:
        super().showEvent(event)
        # 窗口一显示就按当前宽度定一次（构造期的 resize 不会触发 resizeEvent）
        self._apply_layout_mode()

    def _apply_layout_mode(self) -> None:
        """窄窗口折叠目录；变宽后还回去。用户手动打开过就不再自动折叠。"""
        mode = presentation.layout_mode(self.width())
        catalog = self._docks[DOCK_CATALOG]
        if mode == "narrow":
            if catalog.isVisible() and not self._catalog_auto_collapsed:
                catalog.setVisible(False)
                self._catalog_auto_collapsed = True
                self.statusBar().showMessage("窗口较窄：目录已折叠（Alt+1 可打开）", 4000)
        elif self._catalog_auto_collapsed:
            catalog.setVisible(True)
            self._catalog_auto_collapsed = False

    def closeEvent(self, event: Any) -> None:
        self.save_layout()
        self._client.close()
        super().closeEvent(event)

    # ------------------------------------------------------------ 启动

    def _bootstrap(self) -> None:
        self._call(
            self._client.healthz,
            on_ok=lambda body: self.health_label.setText(f"服务：已连接（v{body.get('version')}）"),
            on_error=lambda error: self.health_label.setText("服务：未连接（先运行 python -m wenmo.api）"),
        )
        self._reload_projects()
        self._reload_models()
        self._reload_jobs()

    def _reload_projects(self, current_id: str | None = None) -> None:
        self._call(
            self._client.list_projects,
            on_ok=lambda projects: self.catalog_panel.set_projects(projects, current_id=current_id),
        )

    def _reload_models(self) -> None:
        self._call(self._client.models, on_ok=self.agent_panel.set_models)

    def _reload_jobs(self) -> None:
        project_id = str(self._project.get("id")) if self._project else None
        self._call(lambda: self._client.jobs(project_id), on_ok=self.jobs_panel.set_jobs)

    # ------------------------------------------------------------ 接线：目录

    def _wire_catalog(self) -> None:
        self.catalog_panel.project_changed.connect(self._open_project)
        self.catalog_panel.chapter_selected.connect(self._open_chapter)
        self.catalog_panel.new_project_requested.connect(self._new_project)
        self.catalog_panel.new_volume_requested.connect(self._new_volume)
        self.catalog_panel.new_chapter_requested.connect(self._new_chapter)
        self.catalog_panel.move_chapter_requested.connect(self._move_chapter)
        self.catalog_panel.rename_chapter_requested.connect(self._rename_chapter)

    def _new_project(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        title, ok = QInputDialog.getText(self, "新建作品", "作品名：")
        if not ok or not title.strip():
            return
        self._call(
            lambda: self._client.create_project(title.strip()),
            on_ok=lambda project: (self._reload_projects(project["id"]), self._open_project(project["id"])),
        )

    def _new_volume(self) -> None:
        if not self._project:
            return
        from PySide6.QtWidgets import QInputDialog

        title, ok = QInputDialog.getText(self, "新建卷", "卷名：")
        if not ok or not title.strip():
            return
        self._call(
            lambda: self._client.create_volume(str(self._project["id"]), title.strip()),
            on_ok=lambda _: self._refresh_tree(),
        )

    def _new_chapter(self) -> None:
        if not self._project:
            return
        from PySide6.QtWidgets import QInputDialog

        title, ok = QInputDialog.getText(self, "新建章", "章名：")
        if not ok or not title.strip():
            return
        self._call(
            lambda: self._client.create_chapter(str(self._project["id"]), title.strip()),
            on_ok=lambda chapter: (self._refresh_tree(), self._open_chapter(chapter["id"])),
        )

    def _rename_chapter(self, chapter_id: str, title: str) -> None:
        self._call(lambda: self._client.rename_chapter(chapter_id, title), on_ok=lambda _: self._refresh_tree())

    def _move_chapter(self, chapter_id: str, volume_id: str, index: int) -> None:
        self._call(
            lambda: self._client.move_chapter(chapter_id, volume_id, index),
            on_ok=lambda _: self._refresh_tree(),
            on_error=lambda error: (
                self._refresh_tree(),
                QMessageBox.warning(self, "移动失败", error.message),
            ),
        )

    def _open_project(self, project_id: str) -> None:
        self._call(
            lambda: self._client.project(project_id),
            on_ok=self._set_project,
        )

    def _set_project(self, project: dict[str, Any]) -> None:
        self._project = project
        self._refresh_tree()
        self._reload_sessions()
        self._reload_review_queue()
        self._reload_library()
        self._reload_storylines()

    def _refresh_tree(self) -> None:
        if not self._project:
            return
        project_id = str(self._project["id"])
        self._call(lambda: self._client.tree(project_id), on_ok=self.catalog_panel.set_tree)
        self._reload_jobs()

    # ------------------------------------------------------------ 接线：编辑器

    def _wire_editor(self) -> None:
        self.editor_panel.save_requested.connect(self._save_content)
        self.editor_panel.finalize_requested.connect(self._toggle_finalize)
        self.editor_panel.revisions_requested.connect(self._open_revisions)
        self.editor_panel.candidates_requested.connect(self._open_candidates)
        self.editor_panel.rewrite_requested.connect(self._rewrite_selection)
        self.editor_panel.dirty_changed.connect(
            lambda dirty: self.status_save.setText("有未保存的修改" if dirty else "未保存")
        )

    def _open_chapter(self, chapter_id: str) -> None:
        self._call(lambda: self._client.chapter(chapter_id), on_ok=self._set_chapter)

    def _set_chapter(self, chapter: dict[str, Any]) -> None:
        self._chapter = chapter
        self.editor_panel.load_chapter(chapter)
        self.catalog_panel.select_chapter(str(chapter["id"]))
        self.chapter_title_label.setText(str(chapter.get("title") or ""))
        self.status_revision.setText(f"r{chapter.get('current_revision')}")
        self.status_save.setText("已保存")
        self.chapter_opened.emit(chapter)
        # 会话的"正在看哪一章"跟着走，但写入目标只有在明确指定时才改
        if self._session:
            self._call(
                lambda: self._client.patch_session(str(self._session["id"]), chapter_id=str(chapter["id"])),
                on_ok=self._set_session,
            )

    def _save_content(self, content: str, expected_revision: int) -> None:
        chapter_id = self.editor_panel.chapter_id()
        if not chapter_id:
            return
        self.editor_panel.set_save_state(presentation.SAVE_SAVING)

        def _ok(chapter: dict[str, Any]) -> None:
            self._set_chapter(chapter)
            self.status_save.setText("已保存")
            self._refresh_tree()
            self._reload_sessions()

        def _error(error: ApiError) -> None:
            self.editor_panel.set_save_state(presentation.SAVE_FAILED)
            self.editor_panel.show_error(presentation.failure_text(error.code))
            self.status_save.setText(presentation.failure_text(error.code))
            # 版本冲突：把用户草稿留在编辑器里，同时提示重新载入
            if error.code == "STALE_REVISION":
                self._call(lambda: self._client.chapter(chapter_id), on_ok=self._reload_after_conflict)

        self._call(
            lambda: self._client.save_content(chapter_id, content, expected_revision),
            on_ok=_ok,
            on_error=_error,
        )

    def _reload_after_conflict(self, chapter: dict[str, Any]) -> None:
        self._chapter = chapter
        self.status_revision.setText(f"r{chapter.get('current_revision')}")
        self.statusBar().showMessage("章节已被别处修改，已重新载入最新正文；你未保存的草稿还在编辑器里？", 6000)

    def _toggle_finalize(self) -> None:
        chapter = self._chapter
        if not chapter:
            return
        if self.editor_panel.is_dirty():
            # 定稿冻结的是"已保存的修订"；屏幕上的草稿还没落库，先保存
            QMessageBox.information(
                self,
                "先保存再定稿",
                "编辑器里还有未保存的修改。定稿冻结的是已保存的那一版正文，因此请先保存。",
            )
            self.editor_panel.setFocus()
            return
        chapter_id = str(chapter["id"])
        if chapter.get("status") == "final":
            self._call(lambda: self._client.reopen(chapter_id), on_ok=self._set_chapter)
            return
        self._call(
            lambda: self._client.finalize(chapter_id),
            on_ok=lambda body: (self._set_chapter(body["chapter"]), self._refresh_tree(), self._reload_jobs()),
            on_error=lambda error: QMessageBox.warning(self, "定稿失败", presentation.failure_text(error.code)),
        )

    def _open_revisions(self) -> None:
        chapter = self._chapter
        if not chapter:
            return
        chapter_id = str(chapter["id"])

        def _show(revisions: list[dict[str, Any]]) -> None:
            dialog = RevisionDialog(chapter, revisions, self)
            dialog.restore_requested.connect(lambda revision: self._restore(chapter_id, revision, dialog))
            dialog.exec()

        self._call(lambda: self._client.revisions(chapter_id), on_ok=_show)

    def _restore(self, chapter_id: str, revision: int, dialog: RevisionDialog) -> None:
        expected = self.editor_panel.current_revision()

        def _ok(chapter: dict[str, Any]) -> None:
            dialog.close()
            self._set_chapter(chapter)
            self._refresh_tree()

        self._call(
            lambda: self._client.restore(chapter_id, revision, expected),
            on_ok=_ok,
            on_error=lambda error: QMessageBox.warning(self, "恢复失败", presentation.failure_text(error.code)),
        )

    def _open_candidates(self) -> None:
        chapter = self._chapter
        if not chapter:
            return
        chapter_id = str(chapter["id"])

        def _show(candidates: list[dict[str, Any]]) -> None:
            if not candidates:
                QMessageBox.information(self, "改稿候选", "这一章还没有候选。让 Agent 提议一次改写即可生成。")
                return
            self._pending_candidates = {str(item["id"]): item for item in candidates}
            label = candidates[0].get("chapter_title")
            if label:
                self._run_target_label = str(label)
            latest = candidates[0]
            self._show_candidate_dialog(latest)

        self._call(lambda: self._client.candidates(chapter_id), on_ok=_show)

    def _show_candidate_dialog(self, candidate: dict[str, Any]) -> None:
        dialog = CandidateDialog(candidate, self)
        dialog.apply_requested.connect(lambda candidate_id: self._apply_candidate(candidate_id, dialog))
        dialog.reject_requested.connect(lambda candidate_id: self._reject_candidate(candidate_id, dialog))
        dialog.merge_requested.connect(
            lambda candidate_id, content: self._merge_candidate(candidate_id, content, dialog)
        )
        dialog.regenerate_requested.connect(lambda chapter_id: self._regenerate_candidate(chapter_id, dialog))
        dialog.exec()

    def _apply_candidate(self, candidate_id: str, dialog: CandidateDialog) -> None:
        def _ok(outcome: dict[str, Any]) -> None:
            dialog.close()
            self.statusBar().showMessage(f"已应用改稿：{outcome.get('chapter_id')} → r{outcome.get('revision')}", 5000)
            if self._chapter:
                self._open_chapter(str(self._chapter["id"]))
            self._refresh_tree()

        self._call(
            lambda: self._client.apply_candidate(candidate_id),
            on_ok=_ok,
            on_error=lambda error: self._candidate_error(error, candidate_id),
        )

    def _candidate_error(self, error: ApiError, candidate_id: str) -> None:
        message = presentation.failure_text(error.code)
        if error.code == "CANDIDATE_STALE":
            message += "\n\n可以「手动合入」：把候选内容按当前正文改好再应用。"
        QMessageBox.warning(self, "应用失败", message)
        self._call(lambda: self._client.candidate(candidate_id), on_ok=self._show_candidate_dialog)

    def _reject_candidate(self, candidate_id: str, dialog: CandidateDialog) -> None:
        def _ok(_: object) -> None:
            dialog.close()
            self.statusBar().showMessage("已拒绝这条候选（正文未变）", 4000)

        self._call(lambda: self._client.reject_candidate(candidate_id), on_ok=_ok)

    def _merge_candidate(self, candidate_id: str, content: str, dialog: CandidateDialog) -> None:
        if not content.strip():
            QMessageBox.information(self, "手动合入", "合入内容不能为空。")
            return

        def _ok(candidate: dict[str, Any]) -> None:
            dialog.close()
            self._show_candidate_dialog(candidate)

        self._call(lambda: self._client.merge_candidate(candidate_id, content), on_ok=_ok)

    def _regenerate_candidate(self, chapter_id: str, dialog: CandidateDialog) -> None:
        dialog.close()
        self._show_dock(DOCK_AGENT)
        self.agent_panel.input.setPlainText("这一章的候选过期了，请基于当前正文重新生成一版。")
        if self._chapter:
            self.agent_panel.add_reference(
                {
                    "chapter_id": str(self._chapter["id"]),
                    "revision": self._chapter.get("current_revision"),
                    "label": str(self._chapter.get("title") or ""),
                }
            )

    def _rewrite_selection(self, chapter_id: str, start: int, end: int, selected: str) -> None:
        self._show_dock(DOCK_AGENT)
        self.agent_panel.add_reference(
            {
                "chapter_id": chapter_id,
                "revision": self.editor_panel.current_revision(),
                "selection_start": start,
                "selection_end": end,
                "label": f"{self._chapter.get('title') or ''!s} 选区 {start}–{end}",
            }
        )
        preview = selected if len(selected) <= 60 else selected[:60] + "…"
        self.agent_panel.input.setPlainText(f"帮我改写这段选中的文字，保持原意但更紧凑：\n{preview}")
        self.agent_panel.input.setFocus()

    def _zoom_writing(self, delta: int) -> None:
        from wenmo.desktop.qt.style import WRITING_MAX_PT, WRITING_MIN_PT, writing_font

        current = self.editor_panel.body.font().pointSize()
        size = max(WRITING_MIN_PT, min(WRITING_MAX_PT, current + delta))
        self.editor_panel.body.setFont(writing_font(size))
        self._settings.setValue("writing/font_pt", size)

    # ------------------------------------------------------------ 接线：对话

    def _wire_agent(self) -> None:
        self.agent_panel.send_requested.connect(self._send_message)
        self.agent_panel.stop_requested.connect(self._stop_run)
        self.agent_panel.confirm_requested.connect(self._confirm_tool)
        self.agent_panel.candidate_requested.connect(self._open_candidate_by_id)
        self.agent_panel.new_session_requested.connect(self._new_session)
        self.agent_panel.target_update_requested.connect(self._update_target)
        self.agent_panel.model_changed.connect(
            lambda credential_id, model_name: setattr(self, "_selected_model", (credential_id, model_name))
        )
        self.agent_panel.resume_requested.connect(self._resume_from_here)

    def _reload_sessions(self) -> None:
        if not self._project:
            return
        project_id = str(self._project["id"])

        def _ok(sessions: list[dict[str, Any]]) -> None:
            if sessions:
                self._set_session(sessions[0])
            else:
                self._new_session()

        self._call(lambda: self._client.sessions(project_id), on_ok=_ok)

    def _new_session(self) -> None:
        if not self._project:
            return
        project_id = str(self._project["id"])
        chapter_id = str(self._chapter["id"]) if self._chapter else None

        def _ok(session: dict[str, Any]) -> None:
            self._set_session(session)
            self.agent_panel.clear_messages()
            self.agent_panel.set_target(None)

        self._call(lambda: self._client.create_session(project_id, chapter_id, "新对话"), on_ok=_ok)

    def _set_session(self, session: dict[str, Any]) -> None:
        previous = str(self._session["id"]) if self._session else None
        self._session = session
        if str(session["id"]) != previous:
            self._call(
                lambda: self._client.messages(str(session["id"])),
                on_ok=self.agent_panel.load_messages,
            )
        self._show_handoff_label(session)
        self._show_session_storyline(session)

        target_id = session.get("write_target_chapter_id")
        if target_id:
            self._call(
                lambda: self._client.chapter(str(target_id)),
                on_ok=lambda chapter: self.agent_panel.set_target(chapter.get("title")),
            )
        else:
            # 没有目标就如实显示"未设置"：不能让"正在浏览的章"冒充写入目标
            self.agent_panel.set_target(None)

    def _show_session_storyline(self, session: dict[str, Any]) -> None:
        """Agent 面板显示"这次带着哪条线写"：显式选中的线名，或如实写"按目标章自动加载"。"""
        storyline_id = session.get("storyline_id")
        if not storyline_id:
            self.agent_panel.set_storyline_label(None)
            return
        if not self._project:
            return
        project_id = str(self._project["id"])

        def _labels(storylines: list[dict[str, Any]]) -> None:
            row = next((item for item in storylines if str(item.get("id")) == str(storyline_id)), None)
            if row is None:
                # 线被删了：不要显示过期的标题
                self.agent_panel.set_storyline_label(None)
                return
            self.agent_panel.set_storyline_label(
                f"{row.get('title')}（{presentation.storyline_status_text(row.get('status'))}）"
            )

        self._call(lambda: self._client.storylines(project_id), on_ok=_labels)

    def _resume_from_here(self) -> None:
        """把当前会话整理成交接快照，然后开一个新会话带着它继续。"""
        if not self._session or not self._project:
            QMessageBox.information(self, "还没有会话", "先打开一个作品，会话会自动建好。")
            return
        session_id = str(self._session["id"])

        def _preview(preview: dict[str, Any]) -> None:
            dialog = HandoffDialog(
                str(preview.get("summary") or ""),
                project_title=str(self._project.get("title") or ""),
                parent=self,
            )
            if dialog.exec() != HandoffDialog.DialogCode.Accepted:
                return
            title, summary = dialog.payload()
            if not summary:
                dialog.reject_with("交接摘要不能为空")
                return
            self._create_handoff_and_session(title=title, summary=summary, from_session_id=session_id)

        self._call(lambda: self._client.handoff_preview(session_id), on_ok=_preview)

    def _create_handoff_and_session(self, *, title: str, summary: str, from_session_id: str) -> None:
        if not self._project:
            return
        project_id = str(self._project["id"])
        chapter_id = str(self._chapter["id"]) if self._chapter else None

        def _handoff_created(handoff: dict[str, Any]) -> None:
            def _session_created(session: dict[str, Any]) -> None:
                self._set_session(session)
                self.agent_panel.clear_messages()
                self.agent_panel.set_handoff_label(str(handoff.get("title") or summary[:24]))
                self.statusBar().showMessage("已新建对话（带交接摘要；写入授权需要重新说明）", 6000)

            self._call(
                lambda: self._client.create_session(project_id, chapter_id, title or "交接对话", str(handoff["id"])),
                on_ok=_session_created,
                on_error=lambda error: QMessageBox.warning(self, "新建对话失败", presentation.failure_text(error.code)),
            )

        self._call(
            lambda: self._client.create_handoff(
                project_id=project_id,
                from_session_id=from_session_id,
                summary=summary,
                title=title,
            ),
            on_ok=_handoff_created,
            on_error=lambda error: QMessageBox.warning(self, "交接失败", presentation.failure_text(error.code)),
        )

    def _show_handoff_label(self, session: dict[str, Any]) -> None:
        """会话是从交接来的：在对话顶部显示"交接：标题"，让作者记得上下文从哪来。"""
        handoff_id = session.get("handoff_id")
        if not handoff_id or not self._project:
            self.agent_panel.set_handoff_label(None)
            return
        project_id = str(self._project["id"])

        def _ok(handoffs: list[dict[str, Any]]) -> None:
            for item in handoffs:
                if str(item.get("id")) == str(handoff_id):
                    text = str(item.get("title") or (item.get("summary") or "")[:24])
                    self.agent_panel.set_handoff_label(text or "已交接")
                    return
            self.agent_panel.set_handoff_label("已移除的交接")

        self._call(lambda: self._client.handoffs(project_id), on_ok=_ok)

    def _update_target(self) -> None:
        if not self._session or not self._chapter:
            return
        session_id = str(self._session["id"])
        chapter_id = str(self._chapter["id"])

        def _ok(session: dict[str, Any]) -> None:
            self._set_session(session)
            self.agent_panel.set_target(self._chapter.get("title") if self._chapter else None)
            self.statusBar().showMessage("写入目标已更新为当前章节", 3000)

        self._call(
            lambda: self._client.patch_session(session_id, write_target_chapter_id=chapter_id),
            on_ok=_ok,
        )

    def _send_message(self, text: str, references: Any) -> None:
        if not self._session:
            QMessageBox.information(self, "还没准备会话", "先打开一个作品，会话会自动建好。")
            return
        credential_id, model_name = self._selected_model
        # 目标只取会话绑定值：作者此刻在浏览哪一章不影响这次要写哪一章
        plan = presentation.build_run_request(
            session=self._session,
            text=text,
            references=list(references or []),
            request_key=new_request_key(),
            model_name=model_name,
            credential_id=credential_id,
        )
        needs_target = bool(plan.pop("needs_target", False))
        if needs_target:
            self.agent_panel.set_target(None)  # 顶部提示"未设置"
            self.statusBar().showMessage("注意：还没有设置写入目标，写正文的请求会先被拦下", 6000)

        def _ok(body: dict[str, Any]) -> None:
            self._active_run_id = str(body["run_id"])
            self._last_seq = 0
            self.agent_panel.set_running(True)
            self.status_run.setText("正在生成")
            self._start_stream(self._active_run_id)

        self._call(
            lambda: self._client.create_run(**plan),
            on_ok=_ok,
            on_error=self._on_send_error,
        )

    def _on_send_error(self, error: Any) -> None:
        """发送失败的处理：缺写入目标时把目录面板拉出来，别让作者猜。"""
        if getattr(error, "code", "") == "WRITE_TARGET_REQUIRED":
            self.agent_panel.show_error(presentation.failure_text("WRITE_TARGET_REQUIRED"))
            self._show_dock(DOCK_CATALOG)
            self.statusBar().showMessage("先在目录里选定要写的章节，再点「从当前章节更新」", 8000)
            return
        self.agent_panel.show_error(presentation.failure_text(getattr(error, "code", None)))

    def _chapter_label(self, chapter_id: Any) -> str:
        """把 chapter_id 换成章名（缓存里没有就返回短 id，绝不显示裸 UUID 全文）。"""
        if not chapter_id:
            return "未指定章节"
        if self._chapter and str(self._chapter.get("id")) == str(chapter_id):
            return str(self._chapter.get("title") or chapter_id)
        for candidate in self._pending_candidates.values():
            if str(candidate.get("chapter_id")) == str(chapter_id):
                return str(candidate.get("chapter_title") or chapter_id)
        return f"章节 {str(chapter_id)[:8]}"

    def _start_stream(self, run_id: str) -> None:
        self._stop_stream()
        worker = StreamWorker(self._client, run_id, self._last_seq)
        worker.event.connect(self._on_run_event)
        worker.failed.connect(lambda info: self.agent_panel.show_error(f"事件流断开：{info.get('message')}"))
        worker.finished_ok.connect(lambda: None)
        self._stream_worker = worker
        worker.start()

    def _stop_stream(self) -> None:
        if self._stream_worker is not None:
            self._stream_worker.request_stop()
            self._stream_worker.wait(1500)
            self._stream_worker = None

    def _on_run_event(self, payload: dict[str, Any]) -> None:
        self._last_seq = max(self._last_seq, int(payload.get("seq") or 0))
        self.agent_panel.handle_event(payload)
        if payload.get("type") == "tool.result":
            display = payload.get("display") or {}
            if display.get("candidate_id"):
                self._pending_candidates[str(display["candidate_id"])] = {"id": display["candidate_id"]}
        if payload.get("type") == "run.finished":
            target = self._run_target_label or "未指定目标"
            self.status_run.setText(f"{target} · {presentation.run_status_text(str(payload.get('status') or ''))}")
            self._stop_stream()
            if self._chapter:
                self._open_chapter(str(self._chapter["id"]))
            self._refresh_tree()

    def _stop_run(self) -> None:
        if not self._active_run_id:
            return
        run_id = self._active_run_id
        self.agent_panel.set_stopping()
        self._call(
            lambda: self._client.stop_run(run_id), on_ok=lambda _: self.agent_panel.status_label.setText("正在停止…")
        )

    def _confirm_tool(self, call_id: str) -> None:
        if not self._active_run_id:
            return
        run_id = self._active_run_id
        self._call(
            lambda: self._client.confirm_tool(run_id, call_id),
            on_ok=lambda _: self.agent_panel.status_label.setText("已确认，正在执行…"),
            on_error=lambda error: self.agent_panel.show_error(presentation.failure_text(error.code)),
        )

    def _open_candidate_by_id(self, candidate_id: str) -> None:
        if not candidate_id:
            return
        self._call(lambda: self._client.candidate(candidate_id), on_ok=self._show_candidate_dialog)

    # ------------------------------------------------------------ 接线：任务

    def _wire_review(self) -> None:
        self.review_panel.refresh_requested.connect(self._reload_review_queue)
        self.review_panel.asset_selected.connect(self._open_asset)
        self.review_panel.confirm_requested.connect(self._confirm_asset)
        self.review_panel.reject_requested.connect(self._reject_asset)
        self.review_panel.resolve_requested.connect(self._resolve_asset)
        self.review_panel.evidence_open_requested.connect(self._open_evidence)

    def _reload_review_queue(self) -> None:
        if not self._project:
            self.review_panel.show_error("先打开一个作品")
            return
        project_id = str(self._project["id"])
        self._call(lambda: self._client.review_queue(project_id), on_ok=self.review_panel.set_queue)

    def _open_asset(self, asset_id: str) -> None:
        def _ok(detail: dict[str, Any]) -> None:
            self.review_panel.set_asset(
                detail, conflict=detail.get("status") == "needs_review" and "不一致" in str(detail.get("note") or "")
            )

        self._call(lambda: self._client.asset(asset_id), on_ok=_ok)

    def _confirm_asset(self, asset_id: str, version: int) -> None:
        if not asset_id:
            return

        def _ok(_: dict[str, Any]) -> None:
            self._reload_review_queue()
            self.statusBar().showMessage("已确认该资产，后续写作会带上它", 4000)

        self._call(
            lambda: self._client.confirm_asset(asset_id, version or None),
            on_ok=_ok,
            on_error=lambda error: self.review_panel.show_error(presentation.failure_text(error.code)),
        )

    def _reject_asset(self, asset_id: str) -> None:
        if not asset_id:
            return

        def _ok(_: dict[str, Any]) -> None:
            self._reload_review_queue()
            self.statusBar().showMessage("已拒绝（不会参与写作，也不会再自动回候选）", 4000)

        self._call(lambda: self._client.reject_asset(asset_id), on_ok=_ok)

    def _resolve_asset(self, asset_id: str, keep_version: int) -> None:
        if not asset_id:
            return

        def _ok(_: dict[str, Any]) -> None:
            self._reload_review_queue()
            self._open_asset(asset_id)

        self._call(
            lambda: self._client.resolve_asset_conflict(asset_id, keep_version),
            on_ok=_ok,
            on_error=lambda error: self.review_panel.show_error(presentation.failure_text(error.code)),
        )

    def _open_evidence(self, chapter_id: str, start: int, end: int) -> None:
        """双击证据 → 回到原文章节，并在状态栏标出区间位置。"""
        self._open_chapter(chapter_id)
        self.statusBar().showMessage(f"证据区间：UTF-16 {start}–{end}（在正文里搜索这段原文）", 6000)

    def _wire_reader(self) -> None:
        self.reader_panel.refresh_requested.connect(self._reload_library)
        self.reader_panel.search_requested.connect(self._search_references)
        self.reader_panel.upload_requested.connect(self._upload_document)
        self.reader_panel.document_open_requested.connect(self._open_reference_window)
        self.reader_panel.reindex_requested.connect(self._reindex_document)
        self._reader_window: ReaderWindow | None = None
        self._current_read: dict[str, Any] | None = None
        self._reader_window_filename = ""

    def _reload_library(self) -> None:
        if not self._project:
            return
        project_id = str(self._project["id"])
        self._call(lambda: self._client.library(project_id), on_ok=self.reader_panel.set_library)
        self._call(lambda: self._client.documents(project_id), on_ok=self.reader_panel.set_documents)
        self._call(self._client.embedding_status, on_ok=self.reader_panel.set_embedding_status)

    def _upload_document(self, path: str) -> None:
        if not self._project:
            QMessageBox.information(self, "还没有作品", "先打开一个作品再上传资料。")
            return
        project_id = str(self._project["id"])
        from pathlib import Path as _Path

        file_path = _Path(path)
        try:
            data = file_path.read_bytes()
        except OSError as exc:
            QMessageBox.warning(self, "读取文件失败", str(exc))
            return

        def _ok(result: dict[str, Any]) -> None:
            document = result.get("document") or {}
            note = "已在资料库里（没有重复解析）" if document.get("deduped") else "已登记，等待解析与向量化"
            self.statusBar().showMessage(f"{document.get('filename')}：{note}", 6000)
            self._reload_library()
            self._reload_jobs()

        self._call(
            lambda: self._client.upload_document(project_id, file_path.name, data),
            on_ok=_ok,
            on_error=lambda error: QMessageBox.warning(self, "上传失败", presentation.failure_text(error.code)),
        )

    def _reindex_document(self, document_id: str) -> None:
        """换过向量模型 / 索引损坏：重建这一篇的索引。"""
        if not self._project:
            return
        project_id = str(self._project["id"])

        def _ok(result: dict[str, Any]) -> None:
            self.statusBar().showMessage(
                f"已登记重建：{result.get('document', {}).get('filename') or document_id}（任务队列里可看进度）", 6000
            )
            self._reload_library()
            self._reload_jobs()

        self._call(
            lambda: self._client.reindex_document(project_id, document_id),
            on_ok=_ok,
            on_error=lambda error: QMessageBox.warning(self, "重建失败", presentation.failure_text(error.code)),
        )

    def _search_references(self, query: str) -> None:
        if not self._project:
            return
        project_id = str(self._project["id"])

        def _ok(result: dict[str, Any]) -> None:
            self.reader_panel.set_hits(result)
            if result.get("mode") == "model_mismatch":
                self.statusBar().showMessage("资料索引与当前向量模型不一致：请对文档「重建索引」后再检索", 8000)

        self._call(
            lambda: self._client.search_references(project_id, query),
            on_ok=_ok,
            on_error=lambda error: self.reader_panel.show_error(presentation.failure_text(error.code)),
        )

    def _open_reference_window(self, document_id: str, start: int, end: int) -> None:
        if not self._project:
            return
        project_id = str(self._project["id"])

        def _ok(window: dict[str, Any]) -> None:
            self._current_read = window
            if self._reader_window is None:
                self._reader_window = ReaderWindow(self)
                self._reader_window.window_requested.connect(
                    lambda offset: self._open_reference_window(document_id, offset, offset)
                )
                self._reader_window.citation_requested.connect(self._cite_current_read)
            hit = self.reader_panel.current_hit() or {}
            self._reader_window_filename = str(hit.get("filename") or "")
            self._reader_window.show_window(window, filename=self._reader_window_filename or "资料")
            self._reader_window.show()
            self._reader_window.raise_()

        self._call(
            lambda: self._client.read_reference(project_id, document_id, start=start, end=end or None), on_ok=_ok
        )

    def _cite_current_read(self) -> None:
        """把当前窗口的命中区间登记成引用，并把摘录插到正文光标处。"""
        window = self._current_read
        chapter = self._chapter
        if not window or not chapter:
            QMessageBox.information(self, "无法引用", "先打开一章正文，再引用资料。")
            return
        highlight = window.get("highlight") or [window.get("window_start"), window.get("window_end")]
        if not isinstance(highlight, list) or len(highlight) != 2:
            return
        start, end = int(highlight[0]), int(highlight[1])
        offset = start - int(window.get("window_start") or 0)
        excerpt = str(window.get("text") or "")[offset : offset + (end - start)]
        project_id = str(self._project["id"]) if self._project else ""
        hit = self.reader_panel.current_hit() or {}
        document_id = str(hit.get("document_id") or window.get("document_id"))
        chunk_id = str(hit.get("chunk_id")) if hit.get("chunk_id") else None

        def _ok(citation: dict[str, Any]) -> None:
            cursor = self.editor_panel.body.textCursor()
            block = f"\n【引文】{excerpt}（来源：{citation.get('filename') or self._reader_window_filename}）\n"
            cursor.insertText(block)
            self.editor_panel.body.setTextCursor(cursor)
            self.statusBar().showMessage(f"已插入引用（引用 id {citation.get('id')}），可随时回跳核对", 6000)

        self._call(
            lambda: self._client.create_citation(
                chapter_id=str(chapter["id"]),
                document_id=document_id,
                chunk_id=chunk_id,
                start=start,
                end=end,
                note="来自资料检索",
            ),
            on_ok=_ok,
            on_error=lambda error: QMessageBox.warning(self, "引用失败", presentation.failure_text(error.code)),
        )
        _ = project_id

    def _wire_jobs(self) -> None:
        self.jobs_panel.refresh_requested.connect(self._reload_jobs)
        self.jobs_panel.retry_requested.connect(self._retry_job)

    def _retry_job(self, job_id: str) -> None:
        self._call(lambda: self._client.retry_job(job_id), on_ok=lambda _: self._reload_jobs())

    # ------------------------------------------------------------ 设置

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self._client, self)
        dialog.exec()
        self._reload_models()

    # ------------------------------------------------------------ 通用调用

    # ------------------------------------------------------------ 接线：故事线（M1–M4）

    def _wire_storyline(self) -> None:
        self.storyline_panel.refresh_requested.connect(self._reload_storylines)
        self.storyline_panel.create_requested.connect(self._new_storyline)
        self.storyline_panel.storyline_selected.connect(self._load_storyline)
        self.storyline_panel.archive_requested.connect(lambda: self._open_archive_dialog())
        self.storyline_panel.review_requested.connect(self._open_archive_review)
        self.storyline_panel.close_preview_requested.connect(self._preview_close_storyline)
        self.storyline_panel.close_requested.connect(self._close_storyline)
        self.storyline_panel.reopen_requested.connect(self._reopen_storyline)
        self.storyline_panel.snapshot_view_requested.connect(self._view_snapshot)
        self.agent_panel.storyline_select_requested.connect(self._choose_storyline_for_session)
        self.agent_panel.storyline_clear_requested.connect(self._clear_storyline_for_session)
        self.agent_panel.archive_requested.connect(lambda: self._open_archive_dialog())

    def _reload_storylines(self) -> None:
        if not self._project:
            return
        project_id = str(self._project["id"])
        self._call(lambda: self._client.storylines(project_id), on_ok=self.storyline_panel.set_storylines)

    def _load_storyline(self, storyline_id: str) -> None:
        def _ok(detail: dict[str, Any]) -> None:
            self.storyline_panel.set_detail(detail)
            self._call(
                lambda: self._client.storyline_snapshots(storyline_id),
                on_ok=self.storyline_panel.set_snapshots,
            )

        self._call(
            lambda: self._client.storyline_detail(storyline_id),
            on_ok=_ok,
            on_error=lambda error: self.storyline_panel.show_error(presentation.failure_text(error.code)),
        )

    def _new_storyline(self) -> None:
        if not self._project:
            return
        from PySide6.QtWidgets import QInputDialog

        project_id = str(self._project["id"])
        title, ok = QInputDialog.getText(self, "新建故事线", "标题（同一作品内唯一）")
        if not ok or not str(title).strip():
            return
        self._call(
            lambda: self._client.create_storyline(project_id, str(title).strip()),
            on_ok=lambda _row: (self._reload_storylines(), self.statusBar().showMessage("故事线已创建", 4000)),
        )

    def _choose_storyline_for_session(self) -> None:
        if not self._project or not self._session:
            return
        from PySide6.QtWidgets import QInputDialog

        project_id = str(self._project["id"])
        session_id = str(self._session["id"])

        def _pick(storylines: list[dict[str, Any]]) -> None:
            if not storylines:
                QMessageBox.information(self, "还没有故事线", "先在「作品记忆」面板建一条故事线。")
                return
            labels = [
                f"{row.get('title')}（{presentation.storyline_status_text(row.get('status'))}）" for row in storylines
            ]
            label, ok = QInputDialog.getItem(self, "选择故事线", "这个会话使用哪条线：", labels, 0, False)
            if not ok:
                return
            index = labels.index(label)
            storyline_id = str(storylines[index]["id"])

            def _attached(session: dict[str, Any]) -> None:
                self._set_session(session)
                self.statusBar().showMessage("已指定故事线：显式选中的线优先于目标章自动加载", 5000)

            self._call(lambda: self._client.attach_storyline(session_id, storyline_id), on_ok=_attached)

        self._call(lambda: self._client.storylines(project_id), on_ok=_pick)

    def _clear_storyline_for_session(self) -> None:
        if not self._session:
            return
        session_id = str(self._session["id"])

        def _attached(session: dict[str, Any]) -> None:
            self._set_session(session)
            self.statusBar().showMessage("已移除显式故事线：回到按目标章自动加载", 5000)

        self._call(lambda: self._client.attach_storyline(session_id, None), on_ok=_attached)

    def _chapters_flat(self, callback: Any) -> None:
        """取这个作品的全部章节（拍平），给归档对话框选"附带章节修订"。"""
        if not self._project:
            return
        project_id = str(self._project["id"])

        def _flatten(tree: dict[str, Any]) -> None:
            chapters = [chapter for volume in tree.get("volumes") or [] for chapter in volume.get("chapters") or []]
            callback(chapters)

        self._call(lambda: self._client.tree(project_id), on_ok=_flatten)

    def _open_archive_dialog(self, storyline_id: str | None = None) -> None:
        if not self._project:
            return
        if not self._session:
            QMessageBox.information(self, "还没有会话", "先在对话面板发一句话，再归档这次讨论。")
            return
        project_id = str(self._project["id"])
        session_id = str(self._session["id"])
        default_storyline = storyline_id or self.storyline_panel.current_storyline_id()
        if default_storyline is None and self._session.get("storyline_id"):
            default_storyline = str(self._session["storyline_id"])

        def _open(payload: tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]) -> None:
            messages, storylines, chapters = payload
            if not messages:
                QMessageBox.information(self, "没有可归档的消息", "这个会话还没有消息。")
                return
            dialog = ArchiveDialog(
                session_title=str(self._session.get("title") or "当前会话"),
                messages=messages,
                storylines=storylines,
                chapters=chapters,
                default_storyline_id=default_storyline,
                parent=self,
            )
            dialog.archive_requested.connect(lambda data: self._submit_archive(dialog, data))
            dialog.exec()

        def _collect(raw_messages: list[dict[str, Any]]) -> None:
            # API 给的是 parts 数组，归档对话框只要"有没有文字"；这里拍平成 text
            messages = [
                {
                    "id": str(item.get("id")),
                    "role": str(item.get("role") or ""),
                    "text": "\n".join(
                        str(part.get("text") or "")
                        for part in (item.get("parts") or [])
                        if isinstance(part, dict) and part.get("type") == "text"
                    ),
                }
                for item in raw_messages
                if str(item.get("role") or "") in {"user", "assistant"}
            ]

            def _with_storylines(storylines: list[dict[str, Any]]) -> None:
                self._chapters_flat(lambda chapters: _open((messages, storylines, chapters)))

            self._call(lambda: self._client.storylines(project_id), on_ok=_with_storylines)

        self._call(lambda: self._client.messages(session_id), on_ok=_collect)

    def _submit_archive(self, dialog: ArchiveDialog, payload: dict[str, Any]) -> None:
        if not self._project:
            return
        project_id = str(self._project["id"])
        storyline_id = payload.get("storyline_id")
        new_title = str(payload.get("new_title") or "").strip()

        def _create_batch(target_id: str) -> None:
            def _ok(body: dict[str, Any]) -> None:
                dialog.accept()
                self._reload_storylines()
                self._show_dock(DOCK_STORYLINE)
                self._reload_jobs()
                state = "已在排队" if body.get("created") else "复用了已有批次"
                self.statusBar().showMessage(f"归档任务{state}：生成候选后到「作品记忆」审核", 7000)

            self._call(
                lambda: self._client.create_archive(
                    target_id,
                    message_ids=list(payload.get("message_ids") or []),
                    chapter_revisions=list(payload.get("chapter_revisions") or []),
                    request_key=uuid.uuid4().hex,
                ),
                on_ok=_ok,
                on_error=lambda error: dialog.show_error(presentation.failure_text(error.code)),
            )

        if storyline_id:
            _create_batch(str(storyline_id))
            return
        if not new_title:
            dialog.show_error("新故事线需要标题")
            return

        self._call(
            lambda: self._client.create_storyline(project_id, new_title),
            on_ok=lambda row: _create_batch(str(row["id"])),
            on_error=lambda error: dialog.show_error(presentation.failure_text(error.code)),
        )

    def _open_archive_review(self, batch_id: str) -> None:
        def _show(batch: dict[str, Any]) -> None:
            dialog = ArchiveReviewDialog(batch, self)
            dialog.apply_requested.connect(lambda data: self._apply_archive(dialog, batch_id, data))
            dialog.retry_requested.connect(lambda: self._retry_archive(dialog, batch_id))
            dialog.exec()

        self._call(
            lambda: self._client.archive_batch(batch_id),
            on_ok=_show,
            on_error=lambda error: self.statusBar().showMessage(presentation.failure_text(error.code), 6000),
        )

    def _apply_archive(self, dialog: ArchiveReviewDialog, batch_id: str, payload: dict[str, Any]) -> None:
        def _ok(body: dict[str, Any]) -> None:
            dialog.accept()
            version = body.get("applied_snapshot_version")
            self.statusBar().showMessage(f"已归档为快照 v{version}（拒绝了 {body.get('rejected', 0)} 条）", 6000)
            storyline_id = self.storyline_panel.current_storyline_id()
            if storyline_id:
                self._load_storyline(storyline_id)
            self._reload_storylines()

        self._call(
            lambda: self._client.apply_archive(
                batch_id,
                decisions=list(payload.get("decisions") or []),
                note=str(payload.get("note") or ""),
            ),
            on_ok=_ok,
            on_error=lambda error: dialog.show_error(presentation.failure_text(error.code)),
        )

    def _retry_archive(self, dialog: ArchiveReviewDialog, batch_id: str) -> None:
        def _ok(_body: dict[str, Any]) -> None:
            dialog.accept()
            self._reload_jobs()
            self.statusBar().showMessage("已重新登记归档任务（基于最新快照）", 5000)

        self._call(
            lambda: self._client.retry_archive(batch_id),
            on_ok=_ok,
            on_error=lambda error: dialog.show_error(presentation.failure_text(error.code)),
        )

    def _preview_close_storyline(self) -> None:
        storyline_id = self.storyline_panel.current_storyline_id()
        if not storyline_id:
            return

        def _show(preview: dict[str, Any]) -> None:
            lines = [
                f"{preview.get('title')}　冻结在 v{int(preview.get('version') or 0)}",
                "",
                "冻结内容：",
            ]
            counts = preview.get("counts") or {}
            lines.extend(f"  · {presentation.section_label(key)} {value}" for key, value in counts.items() if value)
            promotable = preview.get("promotable") or []
            if promotable:
                lines.append("")
                lines.append("可提成全书资产候选：")
                for item in promotable:
                    mark = "有证据" if item.get("has_evidence") else "缺证据（进待补证据队列）"
                    lines.append(f"  · {item.get('title')}（{mark}）")
            drifted = preview.get("drifted") or []
            if drifted:
                lines.append("")
                lines.append("⚠ 这些条目的剧情坐标已经对不上现在的章序，建议先复核：")
                lines.extend(
                    f"  · {item.get('title')}：记的第 {item.get('recorded_chapter_index')} 章，现在是第 {item.get('current_chapter_index')} 章"
                    for item in drifted
                )
            QMessageBox.information(self, "结案预览", "\n".join(lines))

        self._call(lambda: self._client.storyline_close_preview(storyline_id), on_ok=_show)

    def _close_storyline(self) -> None:
        storyline_id = self.storyline_panel.current_storyline_id()
        if not storyline_id:
            return
        answer = QMessageBox.question(
            self,
            "结案",
            "结案会冻结当前快照并停止自动更新与默认召回（作者仍可查阅或显式引用）。\n"
            "是否同时把可长期留着的条目提成全书资产候选？（仍需在资产审核里独立确认）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return
        promote = answer == QMessageBox.StandardButton.Yes

        def _ok(body: dict[str, Any]) -> None:
            promoted = body.get("promoted") or {}
            extra = f"，提了 {promoted.get('created', 0)} 条资产候选" if promote else ""
            self.statusBar().showMessage(f"已结案：冻结在 v{body.get('frozen_version')}{extra}", 6000)
            self._load_storyline(storyline_id)
            self._reload_storylines()
            if promote:
                self._reload_review_queue()

        self._call(
            lambda: self._client.close_storyline(storyline_id, promote=promote),
            on_ok=_ok,
            on_error=lambda error: QMessageBox.warning(self, "结案失败", presentation.failure_text(error.code)),
        )

    def _reopen_storyline(self) -> None:
        storyline_id = self.storyline_panel.current_storyline_id()
        if not storyline_id:
            return

        def _ok(body: dict[str, Any]) -> None:
            self.statusBar().showMessage(f"已重新开启：从冻结版派生 v{body.get('snapshot_version')}", 6000)
            self._load_storyline(storyline_id)
            self._reload_storylines()

        self._call(
            lambda: self._client.reopen_storyline(storyline_id),
            on_ok=_ok,
            on_error=lambda error: QMessageBox.warning(self, "重新开启失败", presentation.failure_text(error.code)),
        )

    def _view_snapshot(self, version: int) -> None:
        storyline_id = self.storyline_panel.current_storyline_id()
        if not storyline_id:
            return

        def _show(snapshot: dict[str, Any]) -> None:
            lines = [f"快照 v{snapshot.get('version')}（{snapshot.get('created_by')}）"]
            if snapshot.get("base_version"):
                lines.append(f"派生自 v{snapshot.get('base_version')}")
            if snapshot.get("note"):
                lines.append(f"备注：{snapshot.get('note')}")
            lines.append("")
            for entry in snapshot.get("entries") or []:
                lines.append(
                    f"· [{presentation.section_label(entry.get('section'))}] {entry.get('title')}"
                    f"（{presentation.plot_label(entry.get('plot'))}）"
                )
                if entry.get("detail"):
                    lines.append(f"    {entry.get('detail')}")
            QMessageBox.information(self, f"快照 v{snapshot.get('version')}", "\n".join(lines[:120]))

        self._call(lambda: self._client.storyline_snapshot(storyline_id, version), on_ok=_show)

    def _call(self, fn: Any, *, on_ok: Any = None, on_error: Any = None) -> None:
        """在后台线程跑一个调用，回到 UI 线程处理结果。"""
        worker = CallWorker(fn, self)

        def _ok(value: Any) -> None:
            if on_ok is not None:
                on_ok(value)

        def _failed(info: dict[str, Any]) -> None:
            error = ApiError(
                code=str(info.get("code")),
                message=str(info.get("message")),
                status_code=0,
                context=dict(info.get("context") or {}),
            )
            if on_error is not None:
                on_error(error)
            else:
                self.statusBar().showMessage(presentation.failure_text(error.code), 6000)

        worker.ok.connect(_ok)
        worker.failed.connect(_failed)
        worker.start()
        self._workers = getattr(self, "_workers", [])
        self._workers.append(worker)


__all__ = [
    "DOCK_AGENT",
    "DOCK_CATALOG",
    "DOCK_EDITOR",
    "DOCK_JOBS",
    "DOCK_READER",
    "DOCK_REVIEW",
    "DOCK_STORYLINE",
    "DOCK_TITLES",
    "MainWindow",
]
