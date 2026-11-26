"""SSE 事件契约（B5 / V-30 / V-31）。

事件是**判别联合**：`type` 决定其余字段，前端按 `type` 分支渲染。
顺序契约（V-30）：

```
message.start → (tool.call → tool.result)* → text.final → run.finished
```

`text.delta` 是可选的事件（真流式时会出现多次），校验顺序时把它剔除再看。
`tool.result` 必须带 `ok / summary / display`，失败时带 `failure_code`（V-31）。

线格式：每行 `data: <json>\n\n`，`ensure_ascii=False`（中文直接可读）。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel


class EventType(StrEnum):
    message_start = "message.start"
    tool_call = "tool.call"
    tool_result = "tool.result"
    text_delta = "text.delta"
    text_final = "text.final"
    run_finished = "run.finished"


class AgentEvent(BaseModel):
    """所有事件的公共基类：`type` + 运行内单调递增的 `seq` + 线格式。

    `seq` 由 `wenmo/agent/run_log.py` 在落库时盖上；客户端只需记住最后的序号，
    重连时 `GET /runs/{id}/stream?after=N` 续读即可（不依赖内存里的流）。
    """

    type: EventType
    seq: int = 0

    def to_sse(self) -> str:
        payload = self.model_dump(mode="json")
        return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


class MessageStartEvent(AgentEvent):
    type: Literal[EventType.message_start] = EventType.message_start
    run_id: str
    session_id: str
    intent: str
    tier: str
    confirmed: bool
    allowed_tools: list[str]


class ToolCallEvent(AgentEvent):
    """工具开始调用。`needs_confirmation=True` 时前端必须弹确认（V-19）。"""

    type: Literal[EventType.tool_call] = EventType.tool_call
    run_id: str
    call_id: str
    tool: str
    title: str
    args: dict[str, Any]
    needs_confirmation: bool
    display: dict[str, Any]


class ToolResultEvent(AgentEvent):
    type: Literal[EventType.tool_result] = EventType.tool_result
    run_id: str
    call_id: str
    tool: str
    ok: bool
    summary: str
    display: dict[str, Any]
    failure_code: str | None = None
    duration_ms: int = 0


class TextDeltaEvent(AgentEvent):
    type: Literal[EventType.text_delta] = EventType.text_delta
    run_id: str
    text: str


class TextFinalEvent(AgentEvent):
    type: Literal[EventType.text_final] = EventType.text_final
    run_id: str
    text: str


class RunFinishedEvent(AgentEvent):
    """`status` 用 `wenmo.core.enums.RunStatus` 的值；`note` 给界面解释"为什么结束"。"""

    type: Literal[EventType.run_finished] = EventType.run_finished
    run_id: str
    status: str
    steps: int
    note: str | None = None


def validate_event_order(types: Sequence[EventType]) -> list[str]:
    """检查 V-30 的事件顺序，返回问题清单（空 = 合规）。

    规则（剔除可选的 `text.delta` 后）：

    1. 第一个是 `message.start`，最后一个是 `run.finished`
    2. `text.final` 必须紧跟 `run.finished` 之前
    3. 中间只允许成对出现 `tool.call → tool.result`
    """
    problems: list[str] = []
    filtered = [event for event in types if event is not EventType.text_delta]
    if not filtered:
        return ["没有任何事件"]
    if filtered[0] is not EventType.message_start:
        problems.append(f"首个事件必须是 message.start，实际 {filtered[0].value}")
    if filtered[-1] is not EventType.run_finished:
        problems.append(f"末个事件必须是 run.finished，实际 {filtered[-1].value}")
    if len(filtered) >= 2 and filtered[-2] is not EventType.text_final:
        problems.append(f"run.finished 之前必须是 text.final，实际 {filtered[-2].value}")

    index = 1
    while index < len(filtered) - 2:
        current = filtered[index]
        if current is EventType.tool_call:
            if index + 1 >= len(filtered) or filtered[index + 1] is not EventType.tool_result:
                problems.append(f"第 {index} 个事件是 tool.call，后面必须紧跟 tool.result")
                break
            index += 2
        elif current is EventType.text_final:
            problems.append("text.final 之后不应再出现工具事件")
            break
        else:
            problems.append(f"中间出现了意外事件：{current.value}")
            break
    return problems


__all__ = [
    "AgentEvent",
    "EventType",
    "MessageStartEvent",
    "RunFinishedEvent",
    "TextDeltaEvent",
    "TextFinalEvent",
    "ToolCallEvent",
    "ToolResultEvent",
    "validate_event_order",
]
