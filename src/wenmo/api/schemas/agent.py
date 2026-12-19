"""Agent 域请求/响应模型（会话 / 运行 / 事件 / 确认）。

SSE 事件不在这里——它们是 `wenmo/agent/events.py` 的判别联合，直接序列化成 `data: {...}`。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SessionCreate(StrictModel):
    project_id: str
    chapter_id: str | None = None
    title: str | None = None
    handoff_id: str | None = None  # 从某份交接快照开始（只带上下文，不带写入授权）
    storyline_id: str | None = None  # 显式选定故事线（M3）


class ModelChoice(StrictModel):
    credential_id: str = Field(min_length=1)
    model_name: str = Field(min_length=1)


class SessionPatch(StrictModel):
    model_override: ModelChoice | None = None
    chapter_id: str | None = None
    write_target_chapter_id: str | None = None
    title: str | None = None


class SessionOut(BaseModel):
    model_override: ModelChoice | None = None
    id: str
    project_id: str | None
    chapter_id: str | None
    write_target_chapter_id: str | None
    handoff_id: str | None = None
    storyline_id: str | None = None
    title: str | None
    created_at: str
    updated_at: str


class StorylineAttachIn(StrictModel):
    """显式选中（或移除：传 null）会话使用的故事线。"""

    storyline_id: str | None = None


class ReferenceIn(StrictModel):
    """显式引用：一章，或一章里的选区（UTF-16 区间）。"""

    chapter_id: str
    revision: int | None = Field(default=None, ge=0)
    selection_start: int | None = Field(default=None, ge=0)
    selection_end: int | None = Field(default=None, ge=0)
    label: str = ""


class EditorSelection(StrictModel):
    reference_id: str = Field(min_length=1, max_length=64)
    document_id: str
    document_type: str
    revision: int = Field(ge=0)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    label: str = Field(max_length=300)
    snapshot: str = Field(min_length=1)
    rewrite: bool = False


class RunCreate(StrictModel):
    selections: list[EditorSelection] = Field(default_factory=list, max_length=12)
    session_id: str
    message: str = Field(min_length=1)
    request_key: str = Field(min_length=1, max_length=64, description="会话内唯一的请求标识（幂等键）")
    target_chapter_id: str | None = None
    references: list[ReferenceIn] = []
    model_name: str | None = None
    credential_id: str | None = None


class RunCreatedOut(BaseModel):
    run_id: str
    session_id: str
    status: str
    created: bool


class RunOut(BaseModel):
    id: str
    session_id: str
    status: str
    intent: str | None = None
    note: str | None = None
    authorization: dict[str, Any] | None = None
    target_chapter_id: str | None = None
    target_chapter_title: str | None = None
    target_base_revision: int | None = None
    storyline_ids: list[str] = []
    plot_cutoff_chapter_index: int | None = None
    model_name: str | None = None
    context_sources: dict[str, Any] | None = None
    last_seq: int = 0
    started_at: str
    ended_at: str | None = None
    tool_calls: list[dict[str, Any]] = []
    candidates: list[str] = []


class RunResultOut(BaseModel):
    """运行写入结果（提交留痕）：改了哪几版正文、产生了哪些候选。"""

    run_id: str
    status: str
    note: str | None = None
    revisions: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    pending_tool_confirmation: list[dict[str, Any]] = []


class MessageOut(BaseModel):
    id: str
    run_id: str | None
    role: str
    parts: list[dict[str, Any]]
    created_at: str


class EventsOut(BaseModel):
    run_id: str
    status: str
    events: list[dict[str, Any]]
    last_seq: int


class ConfirmIn(StrictModel):
    call_id: str


class StopOut(BaseModel):
    run_id: str
    status: str
