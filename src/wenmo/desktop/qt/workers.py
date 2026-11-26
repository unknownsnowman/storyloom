"""后台线程：SSE 订阅与普通请求隔离，跨线程只传普通对象。

约定（Qt 线程亲和性）：

- 线程里只做网络与纯计算，**不碰 widget**
- 结果通过 `Signal(object)` 回到 UI 线程（传 dict 是安全的）
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QThread, Signal

from wenmo.desktop.client import ApiClient

logger = logging.getLogger(__name__)


class StreamWorker(QThread):
    """订阅一次运行的事件流：`after` 之后的事件逐条发出去。"""

    event = Signal(object)
    failed = Signal(object)
    finished_ok = Signal()

    def __init__(self, client: ApiClient, run_id: str, after: int = 0, parent: object | None = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self._client = client
        self._run_id = run_id
        self._after = after
        self._stop = False

    def request_stop(self) -> None:
        """只是让本线程停止读流；运行的停止要另外调 `POST /stop`。"""
        self._stop = True

    def run(self) -> None:  # pragma: no cover - 线程体
        try:
            for payload in self._client.stream_events(self._run_id, self._after):
                if self._stop:
                    break
                self.event.emit(payload)
        except Exception as exc:  # 网络断了不该崩界面
            logger.info("事件流中断：%s", type(exc).__name__)
            self.failed.emit({"code": "STREAM_INTERRUPTED", "message": str(exc)})
        finally:
            self.finished_ok.emit()


class CallWorker(QThread):
    """跑一个阻塞调用（保存正文、应用候选、连接测试……）。"""

    ok = Signal(object)
    failed = Signal(object)

    def __init__(self, fn: Callable[[], Any], parent: object | None = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self._fn = fn

    def run(self) -> None:  # pragma: no cover - 线程体
        try:
            self.ok.emit(self._fn())
        except Exception as exc:
            code = getattr(exc, "code", "REQUEST_FAILED")
            message = getattr(exc, "message", str(exc))
            context = getattr(exc, "context", {})
            self.failed.emit({"code": code, "message": message, "context": context})


__all__ = ["CallWorker", "StreamWorker"]
