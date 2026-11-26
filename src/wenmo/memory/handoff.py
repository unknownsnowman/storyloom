"""交接快照（W3-2）：「从此处继续」把一次会话"到哪儿了"写成可审阅的一段话。

三条设计要点（对应验收）：

1. **可移除**：作者能删掉自己确认过的摘要（`removed_at`），删掉后新会话不再带上
2. **记录来源**：`from_session_id` + `upto_run_id`，回看"这段摘要从哪来的"
3. **不传递写入授权**：交接只给上下文，不给"允许改正文"。
   新会话的意图与授权仍然由它自己的那句话重新解析——这是安全边界，不是效率取舍。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import ApiError, not_found
from wenmo.storage.models.agent import AgentMessage, AgentRun, AgentSession
from wenmo.storage.models.memory import Handoff

SUMMARY_MAX_CHARS = 2000
AUTO_TURN_LIMIT = 6


@dataclass(frozen=True)
class AutoSummary:
    """自动拼出来的摘要草稿：作者可以改，但不会静默替换。"""

    text: str
    turns: int


def auto_summary(session: Session, *, session_id: uuid.UUID, limit: int = AUTO_TURN_LIMIT) -> AutoSummary:
    """从最近几轮对话与最近的运行结果拼一份草稿。"""
    messages = list(
        session.scalars(
            select(AgentMessage)
            .where(AgentMessage.session_id == session_id)
            .order_by(AgentMessage.created_at.desc())
            .limit(limit * 2)
        ).all()
    )
    messages.reverse()
    lines: list[str] = []
    turns = 0
    for message in messages:
        text = _text_of(message)
        if not text:
            continue
        prefix = "作者" if message.role == "user" else "文墨"
        if message.role == "assistant":
            turns += 1
        lines.append(f"{prefix}：{text[:200]}")
    last_run = session.scalars(
        select(AgentRun).where(AgentRun.session_id == session_id).order_by(AgentRun.started_at.desc())
    ).first()
    if last_run is not None and last_run.note:
        lines.append(f"（上一次运行：{last_run.note}）")
    text = "\n".join(lines)[:SUMMARY_MAX_CHARS]
    return AutoSummary(text=text, turns=turns)


def create(
    session: Session,
    *,
    project_id: uuid.UUID,
    from_session_id: uuid.UUID | None = None,
    summary: str | None = None,
    title: str = "",
) -> Handoff:
    """登记交接快照。`summary` 为空时用自动草稿。"""
    if from_session_id is not None:
        exists = session.scalars(select(AgentSession.id).where(AgentSession.id == from_session_id)).first()
        if exists is None:
            raise not_found("会话", from_session_id)
    text = (summary or "").strip()
    if not text:
        if from_session_id is None:
            raise ApiError(422, "HANDOFF_SUMMARY_EMPTY", "交接摘要不能为空（先聊几句，或自己写一段）")
        text = auto_summary(session, session_id=from_session_id).text
    if not text:
        raise ApiError(422, "HANDOFF_SUMMARY_EMPTY", "这个会话还没有内容可以交接")
    if len(text) > SUMMARY_MAX_CHARS:
        raise ApiError(
            422,
            "HANDOFF_SUMMARY_TOO_LONG",
            f"交接摘要太长（{len(text)} 字），上限 {SUMMARY_MAX_CHARS} 字",
            context={"length": len(text), "limit": SUMMARY_MAX_CHARS},
        )

    last_run = (
        session.scalars(
            select(AgentRun).where(AgentRun.session_id == from_session_id).order_by(AgentRun.started_at.desc())
        ).first()
        if from_session_id is not None
        else None
    )
    handoff = Handoff(
        project_id=project_id,
        from_session_id=from_session_id,
        upto_run_id=last_run.id if last_run is not None else None,
        title=title.strip()[:120],
        summary=text,
    )
    session.add(handoff)
    session.commit()
    session.refresh(handoff)
    return handoff


def get(session: Session, handoff_id: uuid.UUID) -> Handoff:
    handoff = session.scalars(select(Handoff).where(Handoff.id == handoff_id)).first()
    if handoff is None:
        raise not_found("交接快照", handoff_id)
    return handoff


def list_handoffs(session: Session, *, project_id: uuid.UUID, include_removed: bool = False) -> list[Handoff]:
    query = select(Handoff).where(Handoff.project_id == project_id)
    if not include_removed:
        query = query.where(Handoff.removed_at.is_(None))
    return list(session.scalars(query.order_by(Handoff.created_at.desc())).all())


def remove(session: Session, *, handoff_id: uuid.UUID) -> Handoff:
    """作者移除交接：不物理删（便于回看），但从此不再被任何会话带进上下文。"""
    handoff = get(session, handoff_id)
    handoff.removed_at = datetime.now(UTC)
    session.commit()
    session.refresh(handoff)
    return handoff


def attach_to_session(session: Session, *, session_id: uuid.UUID, handoff_id: uuid.UUID) -> AgentSession:
    """把一个交接快照挂到新会话上（只影响上下文，不影响授权）。"""
    handoff = get(session, handoff_id)
    if handoff.removed_at is not None:
        raise ApiError(409, "HANDOFF_REMOVED", "这份交接已被移除，不能再使用", context={"handoff_id": str(handoff_id)})
    agent_session = session.scalars(select(AgentSession).where(AgentSession.id == session_id)).first()
    if agent_session is None:
        raise not_found("会话", session_id)
    if agent_session.project_id is not None and agent_session.project_id != handoff.project_id:
        raise ApiError(409, "HANDOFF_PROJECT_MISMATCH", "交接快照属于另一个作品")
    agent_session.handoff_id = handoff.id
    session.commit()
    session.refresh(agent_session)
    return agent_session


def summary_of(session: Session, handoff_id: uuid.UUID | None) -> str:
    """取摘要正文；已被移除的返回空串（静默不带入，不报错）。"""
    if handoff_id is None:
        return ""
    handoff = session.scalars(select(Handoff).where(Handoff.id == handoff_id)).first()
    if handoff is None or handoff.removed_at is not None:
        return ""
    return handoff.summary


def _text_of(message: AgentMessage) -> str:
    for part in message.parts or []:
        if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
            return str(part["text"])
    return ""


__all__ = [
    "AUTO_TURN_LIMIT",
    "SUMMARY_MAX_CHARS",
    "AutoSummary",
    "attach_to_session",
    "auto_summary",
    "create",
    "get",
    "list_handoffs",
    "remove",
    "summary_of",
]
