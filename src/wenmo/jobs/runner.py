"""运行线程：把 `run_loop` 放到后台线程里跑，事件写进 `run_events`。

为什么不是"在 SSE 请求里跑循环"（很多同类实现这么做）：

- 客户端断线不该杀任务；重连要能续读
- 一次运行可能等作者确认（最长 120 秒），不该占着一个 HTTP 连接等
- 服务重启后统一把未结束的 run 标成 `interrupted`，语义干净

线程是 daemon 线程 + 进程内登记表：单机部署足够；换外部队列时替换本模块即可。
`start_run` 幂等（同一 run 只起一个线程），并暴露 `wait` 供测试同步。
"""

from __future__ import annotations

import logging
import threading
import time
import uuid

from wenmo.agent import run_log
from wenmo.agent.loop import LoopConfig, run_loop
from wenmo.storage.session import SessionLocal

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_threads: dict[str, threading.Thread] = {}


def start_run(run_id: uuid.UUID, *, config: LoopConfig | None = None) -> bool:
    """起一个后台线程跑这次 run。已在跑则返回 False（不重复起）。"""
    key = str(run_id)
    with _lock:
        existing = _threads.get(key)
        if existing is not None and existing.is_alive():
            return False
        thread = threading.Thread(target=_run, args=(run_id, config), name=f"wenmo-run-{key[:8]}", daemon=True)
        _threads[key] = thread
        thread.start()
        return True


def _run(run_id: uuid.UUID, config: LoopConfig | None) -> None:
    try:
        with SessionLocal() as session:
            writer = run_log.RunEventWriter(session, run_id)
            for event in run_loop(session, run_id=run_id, config=config):
                writer.record(event)
    except Exception:  # pragma: no cover - 兜底：不让线程静默炸掉
        logger.exception("运行线程异常退出：run=%s", run_id)
        _mark_failed(run_id)
    finally:
        with _lock:
            _threads.pop(str(run_id), None)


def _mark_failed(run_id: uuid.UUID) -> None:
    from datetime import UTC, datetime

    from sqlalchemy import select

    from wenmo.core.enums import RunStatus
    from wenmo.storage.models.agent import AgentRun

    with SessionLocal() as session:
        run = session.scalars(select(AgentRun).where(AgentRun.id == run_id)).first()
        if run is None:
            return
        run.status = RunStatus.failed.value
        run.note = "运行线程异常退出（INTERNAL_ERROR），已提交的修订保留"
        run.ended_at = datetime.now(UTC)
        session.commit()


def active_runs() -> list[str]:
    with _lock:
        return [key for key, thread in _threads.items() if thread.is_alive()]


def wait_for(run_id: uuid.UUID, *, timeout: float = 60.0) -> bool:
    """等这次 run 的线程结束（测试与验收脚本用）。"""
    with _lock:
        thread = _threads.get(str(run_id))
    if thread is None:
        return True
    thread.join(timeout=timeout)
    return not thread.is_alive()


def wait_until_terminal(run_id: uuid.UUID, *, timeout: float = 60.0, poll: float = 0.05) -> str | None:
    """轮询运行状态直到终态（不依赖线程句柄，服务重启后也能用）。"""
    from sqlalchemy import select

    from wenmo.core.enums import TERMINAL_RUN_STATUSES
    from wenmo.storage.models.agent import AgentRun

    deadline = time.monotonic() + timeout
    while True:
        with SessionLocal() as probe:
            status = probe.scalars(select(AgentRun.status).where(AgentRun.id == run_id)).first()
        if status in TERMINAL_RUN_STATUSES:
            return status
        if time.monotonic() >= deadline:
            return status
        time.sleep(poll)


__all__ = ["active_runs", "start_run", "wait_for", "wait_until_terminal"]
