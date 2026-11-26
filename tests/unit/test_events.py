"""SSE 事件契约单测（V-30 / V-31），不需要数据库。"""

from __future__ import annotations

import json

import pytest

from wenmo.agent.events import (
    EventType,
    MessageStartEvent,
    RunFinishedEvent,
    TextDeltaEvent,
    TextFinalEvent,
    ToolCallEvent,
    ToolResultEvent,
    validate_event_order,
)


def _start() -> MessageStartEvent:
    return MessageStartEvent(
        run_id="run-1",
        session_id="session-1",
        intent="discuss",
        tier="review",
        confirmed=True,
        allowed_tools=["novel_get_context", "chapter_read"],
    )


def _call(call_id: str = "call_0") -> ToolCallEvent:
    return ToolCallEvent(
        run_id="run-1",
        call_id=call_id,
        tool="chapter_read",
        title="读取章节正文",
        args={"chapter_id": "c-1"},
        needs_confirmation=False,
        display={"kind": "detail", "label": "读取章节"},
    )


def _result(call_id: str = "call_0", *, ok: bool = True) -> ToolResultEvent:
    return ToolResultEvent(
        run_id="run-1",
        call_id=call_id,
        tool="chapter_read",
        ok=ok,
        summary="读取成功",
        display={"kind": "detail", "label": "读取章节"},
        failure_code=None if ok else "NOT_AUTHORIZED_FOR_TASK",
    )


def _final() -> TextFinalEvent:
    return TextFinalEvent(run_id="run-1", text="好了")


def _finished() -> RunFinishedEvent:
    return RunFinishedEvent(run_id="run-1", status="finished", steps=1)


def _types(*events: object) -> list[EventType]:
    return [event.type for event in events]  # type: ignore[attr-defined]


def test_to_sse_is_data_line_with_readable_chinese() -> None:
    line = TextDeltaEvent(run_id="run-1", text="雨落在青石板上。").to_sse()
    assert line.startswith("data: ")
    assert line.endswith("\n\n")
    payload = json.loads(line[len("data: ") :].strip())
    assert payload == {"type": "text.delta", "run_id": "run-1", "seq": 0, "text": "雨落在青石板上。"}
    assert "\\u96e8" not in line, "中文不应被转义成 \\uXXXX"


@pytest.mark.parametrize(
    "events",
    [
        (_start(), _final(), _finished()),
        (_start(), _call(), _result(), _final(), _finished()),
        (_start(), _call("a"), _result("a"), _call("b"), _result("b"), _final(), _finished()),
        (_start(), _call(), _result(), TextDeltaEvent(run_id="run-1", text="嗯"), _final(), _finished()),
    ],
)
def test_valid_sequences_pass(events: tuple[object, ...]) -> None:
    assert validate_event_order(_types(*events)) == []


@pytest.mark.parametrize(
    ("events", "fragment"),
    [
        ((), "没有任何事件"),
        ((_final(), _finished()), "message.start"),
        ((_start(), _call(), _final(), _finished()), "tool.result"),
        ((_start(), _final(), _call(), _result(), _finished()), "text.final 之后"),
        ((_start(), _call(), _result(), _final()), "run.finished"),
        ((_start(), _result(), _final(), _finished()), "意外事件"),
    ],
)
def test_invalid_sequences_are_reported(events: tuple[object, ...], fragment: str) -> None:
    problems = "\n".join(validate_event_order(_types(*events)))
    assert fragment in problems, problems


def test_tool_result_carries_required_fields() -> None:
    """V-31：每个 tool.result 都带 ok / summary / display；失败的带 failure_code。"""
    failed = json.loads(_result(ok=False).to_sse()[len("data: ") :].strip())
    assert failed["ok"] is False
    assert failed["summary"]
    assert failed["display"]
    assert failed["failure_code"] == "NOT_AUTHORIZED_FOR_TASK"

    succeeded = json.loads(_result().to_sse()[len("data: ") :].strip())
    assert succeeded["failure_code"] is None
