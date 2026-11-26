"""桌面应用入口：`python -m wenmo.desktop`。

缺 PySide6 时给出可执行的安装提示并退出（而不是抛一堆 traceback）。
"""

from __future__ import annotations

import sys

MISSING_QT_HINT = (
    "缺少桌面 GUI 依赖 PySide6。请任选一条安装：\n"
    "  uv sync --extra desktop      （推荐，只装这一项）\n"
    "  uv add pyside6               （把 Qt 加进主依赖）\n"
    "装完再运行：python -m wenmo.desktop"
)


def main(argv: list[str] | None = None) -> int:
    try:
        from wenmo.desktop.qt.app import run_app
    except ModuleNotFoundError as exc:  # pragma: no cover - 环境相关
        if (exc.name or "").split(".")[0] != "PySide6":
            raise
        print(MISSING_QT_HINT, file=sys.stderr)
        return 2
    args = list(argv if argv is not None else sys.argv)
    return run_app(args)


__all__ = ["MISSING_QT_HINT", "main"]
