"""工具循环（W1 候选流程 / W2 可靠运行）。

一次 run 的流程：

```
组上下文（预算内近期轮次 + 显式引用，记下来源清单）
  → 只把 allowed_tool_specs 交给模型
  → 模型返回 tool_calls
    → 逐个：授权闸门 → 发 tool.call 事件 → always_confirm 才等确认 → 执行 handler
             → 写 tool_calls 留痕 + 发 tool.result 事件
  → 模型再答（看到工具结果）→ 直到没有 tool_calls 或到轮次上限
```

两个容易踩的点：

1. **`tool.call` 必须在等待确认之前就发出去**。界面靠它渲染"等待确认"按钮；
   如果先等确认再发事件，就变成"界面等事件、循环等确认"的死锁。
   所以工具处理写成生成器：先 yield 事件，再往下走。
2. **状态一律从数据库重读**（停止、确认）。identity map 会返回旧对象，
   导致永远看不到别的请求写入的状态。

可中断：每一轮、每个工具前都检查一次 run 状态；`POST /runs/{id}/stop` 把状态置
`stopped` 后，循环不再执行后续工具，**已经提交的正文修订保留**。

事件顺序：`message.start → (tool.call → tool.result)* → text.delta* → text.final → run.finished`。
本模块不自己编号事件：`wenmo/agent/run_log.py` 负责盖 `seq` 并落库。
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.agent import runs as run_service
from wenmo.agent.authorization import RunAuthorization, allowed_tool_specs, ensure_tool_allowed
from wenmo.agent.context import ContextPlan, ContextSource, ExplicitReference, build_context
from wenmo.agent.events import (
    AgentEvent,
    MessageStartEvent,
    RunFinishedEvent,
    TextDeltaEvent,
    TextFinalEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from wenmo.agent.tools.builtin import ToolArgumentError
from wenmo.agent.tools.registry import ToolRegistry, assemble_registry
from wenmo.agent.tools.spec import ToolContext, ToolResult, ToolSpec
from wenmo.core.enums import LOCAL_USER_ID, RunStatus, ToolCallStatus
from wenmo.core.errors import ApiError
from wenmo.memory import handoff as handoff_service
from wenmo.memory import recall as recall_service
from wenmo.models.client import ChatReply, ToolCallRequest, chat_completion
from wenmo.models.credentials import ResolvedModel, resolve_model
from wenmo.models.policy import enforce_local_only
from wenmo.models.usage import usage_scope
from wenmo.storage.models.agent import AgentMessage, AgentRun, AgentSession, ToolCall
from wenmo.storage.models.writing import Chapter
from wenmo.storage.session import SessionLocal
from wenmo.storyline import context as storyline_context

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = (
    "你是中文长篇小说写作助手，服务一位正在写长篇的作者。"
    "需要看目录或读正文时调用工具；要改正文时先用 chapter_propose 生成候选，"
    "由作者在编辑器里确认，**不要**声称自己已经写入正文。"
    "如果某个操作没有获得授权，如实说明，不要自行改写用户的意图。"
)

DEFAULT_FINAL_TEXT = "（这次没有产生回复文本）"


class ConfirmationOutcome(StrEnum):
    confirmed = "confirmed"
    stopped = "stopped"
    timeout = "timeout"


Confirmer = Callable[[uuid.UUID, str], ConfirmationOutcome]
ChatFn = Callable[..., ChatReply]


@dataclass(frozen=True)
class LoopConfig:
    max_tool_rounds: int = 4
    confirm_timeout_seconds: float = 120.0
    confirm_poll_seconds: float = 0.1
    context_budget_tokens: int = 6000


@dataclass
class _ToolState:
    """工具处理过程中的可变状态（生成器没法直接返回值，用这个带出来）。"""

    stop_reason: str | None = None
    result_payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class _StatusDecision:
    status: RunStatus
    note: str | None = None


def run_loop(
    session: Session,
    *,
    run_id: uuid.UUID,
    registry: ToolRegistry | None = None,
    chat: ChatFn | None = None,
    confirmer: Confirmer | None = None,
    config: LoopConfig | None = None,
) -> Iterator[AgentEvent]:
    """跑一次 run，按顺序产出事件。调用方负责消费（SSE 端点逐条落库并 yield）。"""
    settings = config or LoopConfig()
    tool_registry = registry or assemble_registry()
    chat_fn: ChatFn = chat or chat_completion
    confirm_fn: Confirmer = confirmer or default_confirmer(settings)

    run = run_service.get_run(session, run_id)
    agent_session = session.scalars(select(AgentSession).where(AgentSession.id == run.session_id)).first()
    if agent_session is None:
        raise ApiError(409, "SESSION_MISSING", "这次运行的会话已不存在")
    authorization = run_service.authorization_of(run)
    tools = allowed_tool_specs(authorization, tool_registry.all())

    user_text = _user_text(session, run)
    memory_block, memory_sources = _memory_context(session, agent_session, run=run, user_text=user_text)
    progress = _progress_context(session, agent_session, run=run)
    handoff_summary = handoff_service.summary_of(session, agent_session.handoff_id)
    plan: ContextPlan = build_context(
        session,
        run_id=run.id,
        session_id=run.session_id,
        user_text=user_text,
        system_prompt=SYSTEM_PROMPT,
        references=_explicit_references(session, run),
        budget_tokens=settings.context_budget_tokens,
        exclude_run_id=run.id,
        memory_block=memory_block,
        memory_sources=memory_sources,
        storyline_block=progress.block,
        storyline_sources=[
            ContextSource(
                kind=item.kind,
                order=0,
                ref_id=item.ref_id,
                label=item.label,
                revision=item.revision,
                chars=item.chars,
                tokens=item.tokens,
                included=item.included,
                omitted_reason=item.omitted_reason,
            )
            for item in progress.sources
        ],
        metadata={"storyline": progress.metadata},
        handoff_summary=handoff_summary,
        handoff_id=agent_session.handoff_id,
    )

    # 只有仍是 `pending` 才转 `running`：停止请求可能抢先到达（见 try_mark_running）
    claimed = run_service.try_mark_running(session, run_id=run.id, context_sources=plan.to_dict())
    session.refresh(run)

    yield MessageStartEvent(
        run_id=str(run.id),
        session_id=str(run.session_id),
        intent=run.intent or "",
        tier=authorization.tier.value,
        confirmed=authorization.confirmed,
        allowed_tools=[tool.name for tool in tools],
    )

    final_text = ""
    rounds = 0
    stop_reason: str | None = None
    failure_note: str | None = None
    messages = list(plan.messages)

    try:
        if not claimed:
            # 停止（或重启核对）早于循环启动：不能再调用模型，按"已停止"收尾
            stop_reason = "stopped"
        else:
            model = _resolve_run_model(session, run)
            _enforce_local_only(session, agent_session, model)
            for round_index in range(settings.max_tool_rounds):
                rounds = round_index + 1
                if _is_stopped(run.id):
                    stop_reason = "stopped"
                    break

                with usage_scope(agent_session.project_id, "conversation", run.id, session_id=run.session_id):
                    reply = chat_fn(model=model, messages=messages, tools=tools)
                if reply.content:
                    final_text = reply.content
                    yield TextDeltaEvent(run_id=str(run.id), text=reply.content)

                messages.append(_assistant_message(reply))
                if not reply.tool_calls:
                    break

                for call in reply.tool_calls:
                    if _is_stopped(run.id):
                        stop_reason = "stopped"
                        break
                    state = _ToolState()
                    with usage_scope(agent_session.project_id, "conversation", run.id, session_id=run.session_id):
                        yield from _handle_tool_call(
                            session,
                            run=run,
                            agent_session=agent_session,
                            authorization=authorization,
                            registry=tool_registry,
                            call=call,
                            config=settings,
                            confirmer=confirm_fn,
                            state=state,
                        )
                    messages.append(_tool_message(call, state.result_payload))
                    if state.stop_reason is not None:
                        stop_reason = state.stop_reason
                        break
                if stop_reason is not None:
                    break
            else:
                stop_reason = "max_rounds"
    except ApiError as exc:
        logger.warning("run %s 失败：%s（%s）", run.id, exc.code, exc.message)
        stop_reason = "failed"
        failure_note = f"{exc.code}: {exc.message}"
        final_text = final_text or f"运行失败：{exc.message}"
    except Exception:
        logger.exception("run %s 出现未预期异常", run.id)
        stop_reason = "failed"
        failure_note = "INTERNAL_ERROR"
        final_text = final_text or "运行失败：内部错误"

    decision = _decide_status(stop_reason, run.id)
    note = decision.note or failure_note
    if stop_reason == "denied" and not final_text:
        final_text = "这次没有写入任何内容——「写正文」需要你在原话里明确授权。"
    final_text = final_text or DEFAULT_FINAL_TEXT

    _persist_assistant_message(session, run, final_text)
    run.status = decision.status.value
    run.note = note
    if decision.status in {RunStatus.finished, RunStatus.stopped, RunStatus.failed, RunStatus.interrupted}:
        run.ended_at = datetime.now(UTC)
    session.commit()

    yield TextFinalEvent(run_id=str(run.id), text=final_text)
    yield RunFinishedEvent(run_id=str(run.id), status=decision.status.value, steps=rounds, note=note)


# ---------------------------------------------------------------- 单个工具调用


def _handle_tool_call(
    session: Session,
    *,
    run: AgentRun,
    agent_session: AgentSession,
    authorization: RunAuthorization,
    registry: ToolRegistry,
    call: ToolCallRequest,
    config: LoopConfig,
    confirmer: Confirmer,
    state: _ToolState,
) -> Iterator[AgentEvent]:
    """处理一次工具调用：**先发 tool.call，再等价确认/执行**，最后发 tool.result。"""
    started = time.perf_counter()
    row = ToolCall(
        run_id=run.id,
        call_id=call.call_id,
        tool_name=call.name,
        args=call.arguments,
        status=ToolCallStatus.pending.value,
    )
    session.add(row)
    session.commit()
    session.refresh(row)

    spec = registry.get(call.name)
    if spec is None:
        yield ToolCallEvent(
            run_id=str(run.id),
            call_id=call.call_id,
            tool=call.name,
            title=call.name,
            args=call.arguments,
            needs_confirmation=False,
            display={"kind": "detail", "label": "未知工具", "target": call.name},
        )
        result = ToolResult(
            ok=False,
            summary=f"未知工具：{call.name}",
            display={"kind": "detail", "label": "未知工具", "target": call.name, "ok": False},
            failure_code="UNKNOWN_TOOL",
        )
        _finish_tool_call(session, row, result, started, ToolCallStatus.failed)
        yield _result_event(run, call, result, started)
        state.result_payload = _payload(result)
        return

    assert spec.display is not None  # 启动期已校验
    needs_confirmation = spec.always_confirm
    # 1) 先发 tool.call：界面据此渲染"等待确认"按钮
    yield ToolCallEvent(
        run_id=str(run.id),
        call_id=call.call_id,
        tool=call.name,
        title=spec.title,
        args=call.arguments,
        needs_confirmation=needs_confirmation,
        display=_call_display(spec),
    )

    # 2) 授权闸门：即使工具出现在 tools 列表里，未授权也拒
    try:
        ensure_tool_allowed(authorization, spec)
    except ApiError as exc:
        result = ToolResult(
            ok=False,
            summary=exc.message,
            display=_failure_display(spec),
            failure_code=exc.code,
            data={"tool": spec.name, "intent": authorization.intent.value},
        )
        _finish_tool_call(session, row, result, started, ToolCallStatus.denied)
        yield _result_event(run, call, result, started)
        state.result_payload = _payload(result)
        state.stop_reason = "denied"
        return

    # 3) alwaysConfirm（高风险确认独立生效）：未确认前绝不执行
    if needs_confirmation:
        outcome = confirmer(run.id, call.call_id)
        if outcome is ConfirmationOutcome.stopped:
            result = ToolResult(
                ok=False,
                summary="已停止，未执行该工具",
                display=_failure_display(spec),
                failure_code="STOPPED",
            )
            _finish_tool_call(session, row, result, started, ToolCallStatus.stopped)
            yield _result_event(run, call, result, started)
            state.result_payload = _payload(result)
            state.stop_reason = "stopped"
            return
        if outcome is ConfirmationOutcome.timeout:
            result = ToolResult(
                ok=False,
                summary=f"等待确认超时（{config.confirm_timeout_seconds:.0f} 秒），未执行",
                display=_failure_display(spec),
                failure_code="CONFIRMATION_TIMEOUT",
            )
            _finish_tool_call(session, row, result, started, ToolCallStatus.failed)
            yield _result_event(run, call, result, started)
            state.result_payload = _payload(result)
            state.stop_reason = "confirmation_timeout"
            return

    # 4) 执行
    handler = spec.handler
    if handler is None:  # 理论上不可达（注册期已校验）
        raise ApiError(500, "TOOL_HANDLER_MISSING", f"工具 {spec.name} 没有实现")

    row.status = ToolCallStatus.running.value
    session.commit()
    session.refresh(row)

    ctx = ToolContext(
        session=session,
        user_id=LOCAL_USER_ID,
        project_id=agent_session.project_id,
        chapter_id=agent_session.chapter_id,
        run_id=run.id,
        target_chapter_id=run.target_chapter_id,
        target_base_revision=run.target_base_revision,
    )
    try:
        result = handler(ctx, call.arguments)
    except ApiError as exc:
        result = ToolResult(
            ok=False,
            summary=exc.message,
            display=_failure_display(spec),
            failure_code=exc.code,
            data=exc.context,
        )
    except ToolArgumentError as exc:
        result = ToolResult(
            ok=False,
            summary=str(exc),
            display=_failure_display(spec),
            failure_code="INVALID_ARGUMENTS",
        )
    except Exception:
        logger.exception("工具 %s 执行异常", spec.name)
        result = ToolResult(
            ok=False,
            summary=f"工具执行异常（{spec.name}）",
            display=_failure_display(spec),
            failure_code="TOOL_ERROR",
        )

    _finish_tool_call(
        session,
        row,
        result,
        started,
        ToolCallStatus.ok if result.ok else ToolCallStatus.failed,
    )
    yield _result_event(run, call, result, started)
    state.result_payload = _payload(result)


def _finish_tool_call(
    session: Session,
    row: ToolCall,
    result: ToolResult,
    started: float,
    status: ToolCallStatus,
) -> None:
    row.status = status.value
    row.result = {
        "ok": result.ok,
        "summary": result.summary,
        "display": result.display,
        "failure_code": result.failure_code,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }
    row.ended_at = datetime.now(UTC)
    session.commit()


def _result_event(
    run: AgentRun,
    call: ToolCallRequest,
    result: ToolResult,
    started: float,
) -> ToolResultEvent:
    return ToolResultEvent(
        run_id=str(run.id),
        call_id=call.call_id,
        tool=call.name,
        ok=result.ok,
        summary=result.summary,
        display=result.display,
        failure_code=result.failure_code,
        duration_ms=int((time.perf_counter() - started) * 1000),
    )


def _payload(result: ToolResult) -> dict[str, Any]:
    """回喂给模型的内容：带 `data`（模型需要正文/目录原文）。"""
    return {
        "ok": result.ok,
        "summary": result.summary,
        "display": result.display,
        "failure_code": result.failure_code,
        "data": result.data,
    }


def _call_display(spec: ToolSpec) -> dict[str, Any]:
    display = spec.display
    assert display is not None
    return {
        "kind": display.kind.value,
        "label": display.label,
        "target": display.target,
        "show_fields": list(display.show_fields),
        "running": True,
    }


def _failure_display(spec: ToolSpec) -> dict[str, Any]:
    display = spec.display
    assert display is not None
    return {"kind": display.kind.value, "label": display.label, "target": display.target, "ok": False}


# ---------------------------------------------------------------- 模型与策略


def _resolve_run_model(session: Session, run: AgentRun) -> ResolvedModel:
    return resolve_model(session, model_name=run.model_name, credential_id=run.credential_id)


def _enforce_local_only(session: Session, agent_session: AgentSession, model: ResolvedModel) -> None:
    """作品「仅本地模型」：外部端点一律在**发出之前**拦下（W2）。

    判定规则集中在 `models/policy.py`，与故事线归档共用同一份，避免三处各写一遍。
    """
    enforce_local_only(session, project_id=agent_session.project_id, model=model, tool="chat_completion")


# ---------------------------------------------------------------- 状态与消息


_STATUS_TABLE: dict[str | None, _StatusDecision] = {
    "stopped": _StatusDecision(RunStatus.stopped, "已按请求停止；已提交的正文修订保留"),
    "denied": _StatusDecision(RunStatus.finished, "本次未写入：该操作未获得授权"),
    "max_rounds": _StatusDecision(RunStatus.finished, "达到工具轮次上限，本轮到此为止"),
    "confirmation_timeout": _StatusDecision(RunStatus.failed, "等待用户确认超时，未执行该工具"),
    "failed": _StatusDecision(RunStatus.failed),
}


def _decide_status(stop_reason: str | None, run_id: uuid.UUID) -> _StatusDecision:
    # 用户可能在最后一刻点了停止：以数据库为准
    if _is_stopped(run_id):
        return _STATUS_TABLE["stopped"]
    if stop_reason is None:
        return _StatusDecision(RunStatus.finished)
    return _STATUS_TABLE.get(stop_reason, _StatusDecision(RunStatus.finished))


def _user_text(session: Session, run: AgentRun) -> str:
    message = session.scalars(
        select(AgentMessage)
        .where(AgentMessage.run_id == run.id, AgentMessage.role == "user")
        .order_by(AgentMessage.created_at)
    ).first()
    if message is None:
        return ""
    for part in message.parts:
        if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
            return str(part["text"])
    return ""


def _progress_context(
    session: Session, agent_session: AgentSession, *, run: AgentRun
) -> storyline_context.ProgressContext:
    """按**冻结的**故事线 id 与剧情截点组装进度块（M3）。

    用冻结值而不是现算：运行开始后作者改会话绑定、或把章从线上摘掉，
    都不该让这一次运行悄悄换掉上下文。
    """
    frozen = list(run.storyline_ids or [])
    return storyline_context.build_progress_context(
        session,
        project_id=agent_session.project_id,
        target_chapter_id=run.target_chapter_id,
        storyline_ids=frozen,
        cutoff=run.plot_cutoff_chapter_index,
    )


def _memory_context(
    session: Session,
    agent_session: AgentSession,
    *,
    run: AgentRun,
    user_text: str,
) -> tuple[str, list[ContextSource]]:
    """召回参与写作的资产（只含已确认 + 有有效证据），拼成背景块与来源清单。"""
    if agent_session.project_id is None:
        return "", []
    match_text = user_text
    chapter_id = run.target_chapter_id or agent_session.chapter_id
    if chapter_id is not None:
        title = session.scalars(select(Chapter.title).where(Chapter.id == chapter_id)).first()
        if title:
            match_text = f"{match_text} {title}"
    recalled = recall_service.recall(
        session,
        project_id=agent_session.project_id,
        text=match_text,
        chapter_id=chapter_id,
    )
    if not recalled:
        return "", []
    block = recall_service.render_context_block(recalled)
    sources = [
        ContextSource(
            kind="asset",
            order=0,
            ref_id=str(item.asset.id),
            label=f"{item.asset.kind}/{item.asset.name}",
            revision=None,
            chars=len(item.version.summary) if item.version is not None else 0,
            tokens=0,
            included=True,
            omitted_reason=None,
        )
        for item in recalled
    ]
    return block, sources


def _explicit_references(session: Session, run: AgentRun) -> list[ExplicitReference]:
    """从本次 run 的用户消息里取显式引用（作者在输入框里点名的章节/选区）。"""
    message = session.scalars(
        select(AgentMessage)
        .where(AgentMessage.run_id == run.id, AgentMessage.role == "user")
        .order_by(AgentMessage.created_at)
    ).first()
    if message is None:
        return []
    refs: list[ExplicitReference] = []
    for part in message.parts or []:
        if not isinstance(part, dict) or part.get("type") != "reference":
            continue
        raw_id = part.get("chapter_id") or part.get("id")
        if not raw_id:
            continue
        try:
            chapter_id = uuid.UUID(str(raw_id))
        except ValueError:
            continue
        refs.append(
            ExplicitReference(
                chapter_id=chapter_id,
                revision=int(part["revision"]) if part.get("revision") is not None else None,
                selection_start=int(part["selection_start"]) if part.get("selection_start") is not None else None,
                selection_end=int(part["selection_end"]) if part.get("selection_end") is not None else None,
                label=str(part.get("label") or ""),
            )
        )
    return refs


def _assistant_message(reply: ChatReply) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": reply.content or ""}
    if reply.tool_calls:
        message["tool_calls"] = [
            {
                "id": call.call_id,
                "type": "function",
                "function": {
                    "name": call.name,
                    "arguments": json.dumps(call.arguments, ensure_ascii=False),
                },
            }
            for call in reply.tool_calls
        ]
    return message


def _tool_message(call: ToolCallRequest, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": "tool",
        "tool_call_id": call.call_id,
        "content": json.dumps(payload, ensure_ascii=False),
    }


def _persist_assistant_message(session: Session, run: AgentRun, text: str) -> None:
    session.add(
        AgentMessage(
            session_id=run.session_id,
            run_id=run.id,
            role="assistant",
            parts=[{"type": "text", "text": text}],
        )
    )


# ---------------------------------------------------------------- 停止 / 确认（跨请求）


def _is_stopped(run_id: uuid.UUID) -> bool:
    """用独立会话读状态：避免 identity map 缓存挡住 `POST /stop` 的写入。"""
    with SessionLocal() as probe:
        status = probe.scalars(select(AgentRun.status).where(AgentRun.id == run_id)).first()
    return status == RunStatus.stopped.value


def default_confirmer(config: LoopConfig) -> Confirmer:
    def _confirm(run_id: uuid.UUID, call_id: str) -> ConfirmationOutcome:
        return wait_for_confirmation(
            run_id,
            call_id,
            timeout=config.confirm_timeout_seconds,
            poll=config.confirm_poll_seconds,
        )

    return _confirm


def wait_for_confirmation(
    run_id: uuid.UUID,
    call_id: str,
    *,
    timeout: float,
    poll: float = 0.1,
) -> ConfirmationOutcome:
    """轮询 `tool_calls.confirmed_by_user`，同时盯 run 是否被停止。

    停止优先于确认：作者点停止之后不该再执行任何工具。
    """
    deadline = time.monotonic() + timeout
    while True:
        with SessionLocal() as probe:
            row = probe.scalars(select(ToolCall).where(ToolCall.run_id == run_id, ToolCall.call_id == call_id)).first()
            confirmed = bool(row.confirmed_by_user) if row is not None else False
            status = probe.scalars(select(AgentRun.status).where(AgentRun.id == run_id)).first()
        if status == RunStatus.stopped.value:
            return ConfirmationOutcome.stopped
        if confirmed:
            return ConfirmationOutcome.confirmed
        if time.monotonic() >= deadline:
            return ConfirmationOutcome.timeout
        time.sleep(poll)


__all__ = [
    "DEFAULT_FINAL_TEXT",
    "SYSTEM_PROMPT",
    "ChatFn",
    "ConfirmationOutcome",
    "Confirmer",
    "LoopConfig",
    "default_confirmer",
    "run_loop",
    "wait_for_confirmation",
]
