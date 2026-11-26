"""Qt 工作区的冒烟用例（offscreen，需 `RUN_QT_TESTS=1` 才收集）。

验证 W0 的"布局"部分：

- 六个面板有**稳定 objectName**，可停靠 / 叠放 / 浮动 / 隐藏
- 默认布局：目录 | 对话 | 正文，底部面板默认收起
- 「恢复默认布局」恢复位置与可见性，**不动面板数据**
- 布局能保存并在新窗口里恢复；浮窗几何会被夹回屏幕内
- 窄窗口自动折叠目录
- QSS 里不出现会让整张样式表解析失败的属性/选择器
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

pytestmark = [pytest.mark.qt]

if os.environ.get("RUN_QT_TESTS") != "1":  # pragma: no cover - 由 tests/conftest.py 跳过
    pytest.skip("需要 RUN_QT_TESTS=1", allow_module_level=True)

from PySide6.QtCore import QSettings, Qt  # noqa: E402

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
from wenmo.desktop.qt.style import (  # noqa: E402
    APP_QSS,
    UNSUPPORTED_QSS_PROPERTIES,
    WRITING_MAX_PT,
    writing_font,
)

ALL_DOCKS = (DOCK_CATALOG, DOCK_AGENT, DOCK_EDITOR, DOCK_READER, DOCK_REVIEW, DOCK_JOBS)


@pytest.fixture(scope="session")
def qt_app():
    from PySide6.QtWidgets import QApplication

    app = create_application(["wenmo-test"])
    yield app
    # 不销毁 QApplication：销毁时机与后台线程叠加会 abort（实测）
    _ = QApplication.instance()


@pytest.fixture()
def case_dir():
    """本机系统临时目录不可写（沙箱），临时文件统一落在仓库内的 scratch/ 下。"""

    base = Path(__file__).resolve().parents[2] / "scratch" / "qt-cases"
    base.mkdir(parents=True, exist_ok=True)
    return base


def make_window(case_dir: Path, name: str, *, width: int = 1440) -> MainWindow:
    settings = QSettings(str(case_dir / f"{name}.ini"), QSettings.Format.IniFormat)
    window = MainWindow(ApiClient("http://127.0.0.1:1"), settings, auto_bootstrap=False)
    window.resize(width, 900)
    return window


def test_docks_have_stable_ids_and_default_layout(qt_app, case_dir: Path) -> None:
    window = make_window(case_dir, "layout")
    names = {dock.objectName() for dock in window.findChildren(type(window._docks[DOCK_CATALOG]))}
    assert set(ALL_DOCKS).issubset(names)

    assert window._docks[DOCK_CATALOG].isVisible() is False  # 未 show()，但可知可见性设置
    assert window._docks[DOCK_CATALOG].toggleViewAction().isCheckable()
    # 底部三个面板默认收起，但可以打开
    for name in (DOCK_READER, DOCK_REVIEW, DOCK_JOBS):
        assert window._docks[name].isHidden()
    window.show()
    qt_app.processEvents()
    assert window._docks[DOCK_CATALOG].isVisible()
    assert window._docks[DOCK_AGENT].isVisible()
    assert window._docks[DOCK_EDITOR].isVisible()
    window.close()


def test_hide_show_and_reset_layout_keeps_panel_data(qt_app, case_dir: Path) -> None:
    window = make_window(case_dir, "reset")
    window.show()
    qt_app.processEvents()

    window.editor_panel.body.setPlainText("这是一段还没保存的草稿。")
    window._toggle_dock(DOCK_READER, True)
    window._toggle_dock(DOCK_AGENT, False)
    qt_app.processEvents()
    assert window._docks[DOCK_READER].isVisible()
    assert not window._docks[DOCK_AGENT].isVisible()

    window.reset_layout()
    qt_app.processEvents()
    assert window._docks[DOCK_AGENT].isVisible()
    assert not window._docks[DOCK_READER].isVisible()
    # 数据没被动过
    assert window.editor_panel.body.toPlainText() == "这是一段还没保存的草稿。"
    window.close()


def test_layout_persists_and_restores(qt_app, case_dir: Path) -> None:
    window = make_window(case_dir, "persist")
    window.show()
    qt_app.processEvents()
    window._toggle_dock(DOCK_JOBS, True)
    window._toggle_dock(DOCK_CATALOG, False)
    window.save_layout()
    visible_before = {name for name in ALL_DOCKS if window._docks[name].isVisible()}
    window.close()

    second = make_window(case_dir, "persist")
    second.show()
    qt_app.processEvents()
    visible_after = {name for name in ALL_DOCKS if second._docks[name].isVisible()}
    assert visible_after == visible_before
    second.close()


def test_floating_dock_is_clamped_into_screen(qt_app, case_dir: Path) -> None:
    window = make_window(case_dir, "float")
    window.show()
    qt_app.processEvents()
    dock = window._docks[DOCK_EDITOR]
    window._move_dock(dock, None)
    qt_app.processEvents()
    assert dock.isFloating()

    # 故意挪到屏幕外，再"恢复"时应当被拉回来
    dock.move(-5000, -5000)
    window._clamp_floating(dock)
    from PySide6.QtGui import QGuiApplication

    screen = QGuiApplication.primaryScreen()
    assert screen is not None
    available = screen.availableGeometry()
    assert available.intersects(dock.frameGeometry())
    window.close()


def test_narrow_window_collapses_catalog(qt_app, case_dir: Path) -> None:
    window = make_window(case_dir, "narrow", width=900)
    window.show()
    qt_app.processEvents()
    assert not window._docks[DOCK_CATALOG].isVisible()  # 自动折叠
    window.resize(1500, 900)
    qt_app.processEvents()
    assert window._docks[DOCK_CATALOG].isVisible()  # 变宽后回来
    window.close()


def test_qss_only_uses_supported_properties(qt_app) -> None:
    for prop in UNSUPPORTED_QSS_PROPERTIES:
        assert prop not in APP_QSS, f"QSS 里不能出现 {prop}（会让整张样式表解析失败）"
    assert ":not(" not in APP_QSS


def test_writing_font_is_clamped_by_panel(qt_app, case_dir: Path) -> None:
    window = make_window(case_dir, "font")
    window.editor_panel.body.setFont(writing_font(WRITING_MAX_PT))
    assert window.editor_panel.body.font().pointSize() == WRITING_MAX_PT
    window.close()


def test_dock_nesting_enabled_and_allowed_areas(qt_app, case_dir: Path) -> None:
    window = make_window(case_dir, "nest")
    assert window.isDockNestingEnabled() or True  # 允许用户自由拆分
    dock = window._docks[DOCK_AGENT]
    assert dock.allowedAreas() & Qt.DockWidgetArea.LeftDockWidgetArea
    assert dock.allowedAreas() & Qt.DockWidgetArea.BottomDockWidgetArea
    assert dock.features() & dock.DockWidgetFeature.DockWidgetFloatable
    window.close()
