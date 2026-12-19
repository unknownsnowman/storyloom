"""会话 / 消息 / 运行 / 工具调用留痕。

设计要点：

- **浏览章节与写入目标分离**：`agent_sessions.chapter_id` 是"正在看哪一章"，
  `agent_sessions.write_target_chapter_id` 是"要写哪一章"；
  发起运行时把写入目标**冻结**进 `agent_runs.target_chapter_id`，
  所以作者在运行期间切章不会改变本次任务的落点（W2 验收）
- `agent_runs.authorization` 是**本次允许做什么**的可审计快照（jsonb），
  写进去之后即使以后意图规则变了，也能回看"当时为什么拒绝/允许"
- `agent_runs.request_key` 是**幂等键**（会话内唯一）：同 key 同内容返回原 run，
  内容变了返回 409；`target_base_revision` 是冻结时的章节修订号
- `tool_calls` 保留每一次调用（含被拒绝的），`call_id` 用模型给的 id，`unique(run_id, call_id)` 防重放
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from wenmo.core.enums import RunStatus
from wenmo.storage.base import Base


class AgentSession(Base):
    __tablename__ = "agent_sessions"
    __table_args__ = (Index("ix_agent_sessions_project_id", "project_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # 作品删除时把会话一起带走；章删除只把"当前章"置空，历史消息保留
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True
    )
    chapter_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True
    )
    # 固定的写入目标（作者可以从当前章节更新它）；运行期间冻结进 run，不随浏览变化
    write_target_chapter_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True
    )
    # 这个会话是从哪个交接快照开始的（只传递上下文，不传递写入授权）
    handoff_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("handoffs.id", ondelete="SET NULL"), nullable=True
    )
    # 作者显式选定的故事线（M3）：有值时只按这条线注入进度；
    # 为空时按"目标章关联的进行中线"自动加载（已结案线只能靠显式选择参与）
    storyline_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("storylines.id", ondelete="SET NULL"), nullable=True
    )
    model_override: Mapped[dict[str, str] | None] = mapped_column(JSONB, nullable=True)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    runs: Mapped[list[AgentRun]] = relationship(back_populates="session", cascade="all, delete-orphan")
    messages: Mapped[list[AgentMessage]] = relationship(back_populates="session", cascade="all, delete-orphan")


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        Index("ix_agent_runs_session_id", "session_id"),
        UniqueConstraint("session_id", "request_key", name="uq_agent_runs_session_request_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text(f"'{RunStatus.pending.value}'"))
    # 意图枚举值（write_content / edit_content / edit_structure / plan_only / discuss）
    intent: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 本次授权快照：{"version","intent","tier","grants","allowed_tools","denied_tools",...}
    authorization: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # 幂等键（会话内唯一）+ 请求内容指纹：同键同指纹返回原 run，指纹不同返回 409
    request_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 冻结的写入目标与生成候选时依据的修订
    target_chapter_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chapters.id", ondelete="SET NULL"), nullable=True
    )
    target_base_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # M3：这次运行冻结的故事线（列表）与剧情截点（目标章的 global_index）
    # —— 冻结的是"用哪几条线"，快照版本在组装上下文时现读并记进 context_sources
    storyline_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    plot_cutoff_chapter_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 本次临时选择的模型（缺省走统一解析入口的默认模型）
    model_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    credential_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("user_credentials.id", ondelete="SET NULL"), nullable=True
    )
    # 运行结束时写一句给人看的原因（中断核对、未授权、达到轮次上限……）
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 进入模型的来源清单：ID / 版本 / 顺序 / 是否被省略（W2 可审计）
    context_sources: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    session: Mapped[AgentSession] = relationship(back_populates="runs")
    tool_calls: Mapped[list[ToolCall]] = relationship(back_populates="run", cascade="all, delete-orphan")


class AgentMessage(Base):
    __tablename__ = "agent_messages"
    __table_args__ = (Index("ix_agent_messages_session_id", "session_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    session_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    # user / assistant / tool / system
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    # B5：消息体是 parts 数组，便于既有文本又有工具卡片
    parts: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    session: Mapped[AgentSession] = relationship(back_populates="messages")


class ToolCall(Base):
    __tablename__ = "tool_calls"
    __table_args__ = (
        UniqueConstraint("run_id", "call_id", name="uq_tool_calls_run_call"),
        Index("ix_tool_calls_run_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="CASCADE"), nullable=False
    )
    # 模型返回的 tool_call id（同一次 run 内唯一，防重放）
    call_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    args: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # 见 wenmo/core/enums.py ToolCallStatus
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'pending'"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by_user: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    run: Mapped[AgentRun] = relationship(back_populates="tool_calls")


__all__ = ["AgentMessage", "AgentRun", "AgentSession", "ToolCall"]
