"""Agent 路由：会话、运行、事件、SSE 重连、停止、确认。

两条关键约定：

- `POST /agent/runs` 只**登记**并起后台线程（`wenmo/jobs/runner.py`），
  立刻返回 run_id；过程通过 SSE 一条条读 `run_events`
- SSE 有两个入口：`/stream` 是实时流（可带 `?after=N` 重连续读），
  `/events?after=N` 是一次性取历史（断线后先对账再决定要不要连）
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from wenmo.agent import run_log
from wenmo.agent import runs as run_service
from wenmo.api.deps import SessionDep
from wenmo.api.schemas import (
    ConfirmIn,
    EventsOut,
    MessageOut,
    RunCreate,
    RunCreatedOut,
    RunOut,
    RunResultOut,
    SessionCreate,
    SessionOut,
    SessionPatch,
    StopOut,
    StorylineAttachIn,
)
from wenmo.core.errors import ApiError, not_found
from wenmo.jobs import runner as run_runner
from wenmo.storage.models.agent import AgentMessage, AgentRun, ToolCall
from wenmo.storage.models.candidates import ChapterCandidate
from wenmo.storage.models.writing import Chapter, ChapterRevision

router = APIRouter(prefix="/agent", tags=["agent"])

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    # 关掉反向代理的缓冲，否则事件会被攒着一起发
    "X-Accel-Buffering": "no",
}


def _uuid(raw: str, *, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ApiError(422, "INVALID_ID", f"{kind} id 不是合法 UUID", context={"id": raw}) from exc


def session_out(agent_session: Any) -> SessionOut:
    return SessionOut(
        id=str(agent_session.id),
        project_id=str(agent_session.project_id) if agent_session.project_id else None,
        chapter_id=str(agent_session.chapter_id) if agent_session.chapter_id else None,
        write_target_chapter_id=(
            str(agent_session.write_target_chapter_id) if agent_session.write_target_chapter_id else None
        ),
        handoff_id=str(agent_session.handoff_id) if agent_session.handoff_id else None,
        storyline_id=str(agent_session.storyline_id) if agent_session.storyline_id else None,
        title=agent_session.title,
        model_override=agent_session.model_override,
        created_at=agent_session.created_at.isoformat(),
        updated_at=agent_session.updated_at.isoformat(),
    )


# ---------------------------------------------------------------- 会话


@router.post("/sessions", response_model=SessionOut, status_code=201)
def create_session(payload: SessionCreate, session: SessionDep) -> SessionOut:
    agent_session = run_service.create_session(
        session,
        project_id=_uuid(payload.project_id, kind="作品"),
        chapter_id=_uuid(payload.chapter_id, kind="章节") if payload.chapter_id else None,
        title=payload.title,
        handoff_id=_uuid(payload.handoff_id, kind="交接") if payload.handoff_id else None,
        storyline_id=_uuid(payload.storyline_id, kind="故事线") if payload.storyline_id else None,
    )
    return session_out(agent_session)


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(session: SessionDep, project_id: str = Query(...)) -> list[SessionOut]:
    rows = run_service.list_sessions(session, project_id=_uuid(project_id, kind="作品"))
    return [session_out(row) for row in rows]


@router.get("/sessions/{session_id}", response_model=SessionOut)
def get_session(session_id: str, session: SessionDep) -> SessionOut:
    return session_out(run_service.get_session(session, _uuid(session_id, kind="会话")))


@router.patch("/sessions/{session_id}", response_model=SessionOut)
def patch_session(session_id: str, payload: SessionPatch, session: SessionDep) -> SessionOut:
    agent_session = run_service.update_session_target(
        session,
        session_id=_uuid(session_id, kind="会话"),
        chapter_id=_uuid(payload.chapter_id, kind="章节") if payload.chapter_id else None,
        write_target_chapter_id=(
            _uuid(payload.write_target_chapter_id, kind="章节") if payload.write_target_chapter_id else None
        ),
        title=payload.title,
        model_override=payload.model_override.model_dump() if payload.model_override else None,
        change_model="model_override" in payload.model_fields_set,
    )
    return session_out(agent_session)


@router.post("/sessions/{session_id}/storyline", response_model=SessionOut)
def attach_storyline(session_id: str, payload: StorylineAttachIn, session: SessionDep) -> SessionOut:
    """显式选中或移除这个会话使用的故事线（M3）。"""
    agent_session = run_service.set_session_storyline(
        session,
        session_id=_uuid(session_id, kind="会话"),
        storyline_id=_uuid(payload.storyline_id, kind="故事线") if payload.storyline_id else None,
    )
    return session_out(agent_session)


@router.get("/sessions/{session_id}/messages", response_model=list[MessageOut])
def list_messages(
    session_id: str, session: SessionDep, limit: int = Query(default=200, ge=1, le=1000)
) -> list[MessageOut]:
    session_uuid = _uuid(session_id, kind="会话")
    run_service.get_session(session, session_uuid)
    rows = session.scalars(
        select(AgentMessage)
        .where(AgentMessage.session_id == session_uuid)
        .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
        .limit(limit)
    ).all()
    proposals: dict = {}
    run_ids = [row.run_id for row in rows if row.run_id and row.role == "assistant"]
    if run_ids:
        calls = session.scalars(select(ToolCall).where(
            ToolCall.run_id.in_(run_ids), ToolCall.tool_name == "document_propose", ToolCall.status == "ok",
        ).order_by(ToolCall.started_at))
        for call in calls:
            proposals.setdefault(call.run_id, []).append({
                "type": "selection_proposal", "reference_id": call.args["reference_id"],
                "replacement": call.args["replacement"],
            })
    return [
        MessageOut(
            id=str(row.id),
            run_id=str(row.run_id) if row.run_id else None,
            role=row.role,
            parts=list(row.parts) + (proposals.get(row.run_id, []) if row.role == "assistant" else []),
            created_at=row.created_at.isoformat(),
        )
        for row in reversed(rows)
    ]


# ---------------------------------------------------------------- 运行


@router.post("/runs", response_model=RunCreatedOut)
def create_run(payload: RunCreate, session: SessionDep) -> RunCreatedOut:
    result = run_service.start_run(
        session,
        session_id=_uuid(payload.session_id, kind="会话"),
        user_text=payload.message,
        request_key=payload.request_key,
        references=[reference.model_dump() for reference in payload.references]
        + [selection.model_dump() for selection in payload.selections],
        target_chapter_id=_uuid(payload.target_chapter_id, kind="章节") if payload.target_chapter_id else None,
        model_name=payload.model_name,
        credential_id=_uuid(payload.credential_id, kind="凭据") if payload.credential_id else None,
    )
    if result.created:
        run_runner.start_run(result.run.id)
    return RunCreatedOut(
        run_id=str(result.run.id),
        session_id=str(result.run.session_id),
        status=result.run.status,
        created=result.created,
    )


@router.get("/runs/{run_id}", response_model=RunOut)
def get_run(run_id: str, session: SessionDep) -> RunOut:
    run_uuid = _uuid(run_id, kind="运行")
    run: AgentRun = run_service.get_run(session, run_uuid)
    tool_calls = session.scalars(
        select(ToolCall).where(ToolCall.run_id == run_uuid).order_by(ToolCall.started_at)
    ).all()
    candidates = session.scalars(select(ChapterCandidate).where(ChapterCandidate.run_id == run_uuid)).all()
    target_title = (
        session.scalars(select(Chapter.title).where(Chapter.id == run.target_chapter_id)).first()
        if run.target_chapter_id is not None
        else None
    )
    return RunOut(
        id=str(run.id),
        session_id=str(run.session_id),
        status=run.status,
        intent=run.intent,
        note=run.note,
        authorization=run.authorization,
        target_chapter_id=str(run.target_chapter_id) if run.target_chapter_id else None,
        target_chapter_title=target_title,
        target_base_revision=run.target_base_revision,
        storyline_ids=list(run.storyline_ids or []),
        plot_cutoff_chapter_index=run.plot_cutoff_chapter_index,
        model_name=run.model_name,
        context_sources=run.context_sources,
        last_seq=run_log.last_seq(session, run_uuid),
        started_at=run.started_at.isoformat(),
        ended_at=run.ended_at.isoformat() if run.ended_at else None,
        tool_calls=[
            {
                "call_id": row.call_id,
                "tool": row.tool_name,
                **(
                    {
                        "args": {
                            name: row.args[name]
                            for name in ("mode", "start_chapter", "end_chapter", "angles", "character_arcs")
                            if name in row.args
                        }
                    }
                    if row.tool_name == "book_analysis_submit"
                    else {"args": row.args} if row.tool_name == "document_propose" else {}
                ),
                "status": row.status,
                "confirmed_by_user": row.confirmed_by_user,
                "result": row.result,
                "started_at": row.started_at.isoformat(),
                "ended_at": row.ended_at.isoformat() if row.ended_at else None,
            }
            for row in tool_calls
        ],
        candidates=[str(row.id) for row in candidates],
    )


@router.get("/runs/{run_id}/events", response_model=EventsOut)
def get_events(run_id: str, session: SessionDep, after: int = Query(default=0, ge=0)) -> EventsOut:
    run_uuid = _uuid(run_id, kind="运行")
    run = run_service.get_run(session, run_uuid)
    return EventsOut(
        run_id=str(run_uuid),
        status=run.status,
        events=run_log.read_events(session, run_uuid, after=after),
        last_seq=run_log.last_seq(session, run_uuid),
    )


@router.get("/runs/{run_id}/stream")
def stream_run(run_id: str, session: SessionDep, after: int = Query(default=0, ge=0)) -> StreamingResponse:
    run_uuid = _uuid(run_id, kind="运行")
    run_service.get_run(session, run_uuid)

    def event_stream() -> Iterator[bytes]:
        for payload in run_log.tail_events(run_uuid, after=after):
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()

    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/runs/{run_id}/stop", response_model=StopOut)
def stop_run(run_id: str, session: SessionDep) -> StopOut:
    run = run_service.request_stop(session, _uuid(run_id, kind="运行"))
    return StopOut(run_id=str(run.id), status=run.status)


@router.post("/runs/{run_id}/confirm", response_model=StopOut)
def confirm_tool(run_id: str, payload: ConfirmIn, session: SessionDep) -> StopOut:
    run_uuid = _uuid(run_id, kind="运行")
    run_service.get_run(session, run_uuid)
    found = run_service.confirm_tool(session, run_id=run_uuid, call_id=payload.call_id)
    if not found:
        raise not_found("工具调用", payload.call_id)
    return StopOut(run_id=str(run_uuid), status="confirmed")


@router.get("/runs/{run_id}/result", response_model=RunResultOut)
def run_result(run_id: str, session: SessionDep) -> RunResultOut:
    """提交结果：这次运行改了哪几版正文、留下了哪些候选、还有哪些工具在等确认。"""
    run_uuid = _uuid(run_id, kind="运行")
    run = run_service.get_run(session, run_uuid)
    candidates = session.scalars(select(ChapterCandidate).where(ChapterCandidate.run_id == run_uuid)).all()
    revisions: list[dict[str, Any]] = []
    for candidate in candidates:
        if candidate.applied_revision is None:
            continue
        revision = session.scalars(
            select(ChapterRevision).where(
                ChapterRevision.chapter_id == candidate.chapter_id,
                ChapterRevision.revision == candidate.applied_revision,
            )
        ).first()
        revisions.append(
            {
                "chapter_id": str(candidate.chapter_id),
                "revision": candidate.applied_revision,
                "candidate_id": str(candidate.id),
                "word_count": revision.word_count if revision is not None else None,
                "content_hash": revision.content_hash if revision is not None else None,
            }
        )
    pending = session.scalars(
        select(ToolCall).where(
            ToolCall.run_id == run_uuid,
            ToolCall.status.in_(["pending", "running"]),
        )
    ).all()
    return RunResultOut(
        run_id=str(run_uuid),
        status=run.status,
        note=run.note,
        revisions=revisions,
        candidates=[
            {
                "candidate_id": str(row.id),
                "chapter_id": str(row.chapter_id),
                "status": row.status,
                "base_revision": row.base_revision,
                "applied_revision": row.applied_revision,
            }
            for row in candidates
        ],
        pending_tool_confirmation=[
            {"call_id": row.call_id, "tool": row.tool_name, "status": row.status} for row in pending
        ],
    )


__all__ = ["router", "session_out"]
