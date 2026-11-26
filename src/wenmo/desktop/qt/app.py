"""Qt 应用装配：QApplication + 主题 + 主窗口。只在这一层碰 GUI 工具包。"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from wenmo.desktop.client import DEFAULT_BASE_URL, ApiClient
from wenmo.desktop.qt.main_window import MainWindow
from wenmo.desktop.qt.style import APP_QSS, apply_palette


def create_application(argv: list[str] | None = None) -> QApplication:
    """建 QApplication 并挂主题（测试里可复用：已存在就直接返回）。"""
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication(argv or sys.argv)
    apply_palette(app)
    app.setStyleSheet(APP_QSS)
    return app


def run_app(argv: list[str] | None = None, *, base_url: str = DEFAULT_BASE_URL) -> int:
    app = create_application(argv)
    window = MainWindow(ApiClient(base_url))
    window.show()
    return int(app.exec())


__all__ = ["create_application", "run_app"]
