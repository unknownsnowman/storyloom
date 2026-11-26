"""运行事件日志：写入、读取、tail（W0 契约 / W2 重连）。

分工：

- **运行循环（后台线程）** 只管产出事件，`RunEventWriter` 给每个事件盖上
  单调递增的 `seq` 并落库
- **SSE 端点** 只 tail 日志：先重放 `after` 之后的历史，再按 `poll` 间隔等新事件，
  运行进入终态且日志读干净就结束

这样客户端断开**不会**杀掉运行（`POST /runs/{id}/stop` 才是唯一的停止手段），
重连也永远以持久化状态为准，不需要内存里的流。
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wenmo.agent.events import AgentEvent
from wenmo.core.enums import TERMINAL_RUN_STATUSES
from wenmo.storage.models.agent import AgentRun
from wenmo.storage.models.runtime import RunEvent
from wenmo.storage.session import SessionLocal


def last_seq(session: Session, run_id: uuid.UUID) -> int:
    value = session.execute(
        select(func.coalesce(func.max(RunEvent.seq), 0)).where(RunEvent.run_id == run_id)
    ).scalar_one()
    return int(value)


class RunEventWriter:
    """给一次 run 的事件编号并落库（同一实例只在运行线程里用）。"""

    def __init__(self, session: Session, run_id: uuid.UUID) -> None:
        self._session = session
        self._run_id = run_id
        self._seq = last_seq(session, run_id)

    def record(self, event: AgentEvent) -> AgentEvent:
        self._seq += 1
        stamped = event.model_copy(update={"seq": self._seq})
        self._session.add(
            RunEvent(
                run_id=self._run_id,
                seq=self._seq,
                type=event.type.value,
                payload=stamped.model_dump(mode="json"),
            )
        )
        self._session.commit()
        return stamped


def read_events(session: Session, run_id: uuid.UUID, *, after: int = 0, limit: int = 500) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(RunEvent).where(RunEvent.run_id == run_id, RunEvent.seq > after).order_by(RunEvent.seq).limit(limit)
    ).all()
    return [row.payload for row in rows]


def run_status(run_id: uuid.UUID) -> str | None:
    """用独立会话读运行状态（tail 与停止判定都靠它）。"""
    with SessionLocal() as probe:
        return probe.scalars(select(AgentRun.status).where(AgentRun.id == run_id)).first()


def tail_events(
    run_id: uuid.UUID,
    *,
    after: int = 0,
    poll: float = 0.15,
    idle_timeout: float | None = 600.0,
) -> Iterator[dict[str, Any]]:
    """按序号续读事件，直到运行进入终态且没有新事件为止。

    `idle_timeout` 只是防呆：SSE 连接不会因为运行慢而被无限挂着，
    但正常情况应当由终态事件结束循环。
    """
    cursor = after
    idle_since: float | None = None
    while True:
        with SessionLocal() as probe:
            batch = read_events(probe, run_id, after=cursor)
            status = probe.scalars(select(AgentRun.status).where(AgentRun.id == run_id)).first()
        if batch:
            idle_since = None
            for payload in batch:
                cursor = int(payload.get("seq", cursor))
                yield payload
            continue
        if status in TERMINAL_RUN_STATUSES:
            return
        now = time.monotonic()
        if idle_since is None:
            idle_since = now
        elif idle_timeout is not None and now - idle_since > idle_timeout:
            return
        time.sleep(poll)


__all__ = ["RunEventWriter", "last_seq", "read_events", "run_status", "tail_events"]
