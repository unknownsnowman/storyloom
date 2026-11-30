"""写作域请求/响应模型（作品 / 卷 / 章 / 修订 / 候选）。"""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class StrictModel(BaseModel):
    """请求体一律拒绝多余字段：拼错字段名要报错，而不是被静默忽略。"""

    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- 作品


class ProjectCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""


class ProjectPatch(StrictModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    local_only: bool | None = None


class ProjectOut(BaseModel):
    id: str
    title: str
    description: str
    local_only: bool
    created_at: str
    updated_at: str


# ---------------------------------------------------------------- 卷 / 章


class VolumeCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)


class VolumePatch(StrictModel):
    title: str = Field(min_length=1, max_length=200)


class VolumeOut(BaseModel):
    id: str
    project_id: str
    title: str
    order_index: int
    chapter_count: int = 0


class ChapterCreate(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    volume_id: str | None = None


class ChapterPatch(StrictModel):
    title: str = Field(min_length=1, max_length=200)


class ChapterMove(StrictModel):
    volume_id: str
    index: int = Field(ge=1, description="目标卷内的位置，1 起")


class InlineFormat(StrictModel):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    size: int | None = Field(default=None, ge=8, le=72)
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    bold: bool | None = None
    italic: bool | None = None
    align: Literal["left", "center", "right"] | None = None
    indent: bool | None = None


class ChapterOut(BaseModel):
    id: str
    project_id: str
    volume_id: str
    title: str
    order_index: int
    global_index: int
    status: str
    current_revision: int
    finalized_revision: int | None = None
    word_count: int = 0
    content: str | None = None
    content_hash: str | None = None
    formats: list[InlineFormat] | None = None


class ChapterTreeNode(BaseModel):
    id: str
    title: str
    order_index: int
    global_index: int
    status: str
    current_revision: int
    word_count: int


class VolumeTreeNode(BaseModel):
    id: str
    title: str
    order_index: int
    chapters: list[ChapterTreeNode]


class ProjectTreeOut(BaseModel):
    project: ProjectOut
    volumes: list[VolumeTreeNode]
    chapter_count: int
    total_word_count: int


# ---------------------------------------------------------------- 正文与修订


class ContentWrite(StrictModel):
    content: str
    formats: list[InlineFormat] | None = Field(default=None, max_length=50000)
    expected_revision: int = Field(ge=0)


class RevisionOut(BaseModel):
    revision: int
    created_by: str
    word_count: int
    content_hash: str
    created_at: str
    content: str | None = None
    formats: list[InlineFormat] | None = None
    diff: dict[str, Any] | None = None


class RestoreRequest(StrictModel):
    revision: int = Field(ge=1)
    expected_revision: int = Field(ge=0)


class DiffOut(BaseModel):
    from_revision: int
    to_revision: int
    stats: dict[str, int]
    hunks: list[dict[str, Any]]


# ---------------------------------------------------------------- 改稿候选


class CandidateCreate(StrictModel):
    """手工登记候选（编辑器里"让 Agent 改写"也走 run；这里供脚本与测试）。"""

    base_revision: int = Field(ge=0)
    content: str | None = None
    replacement: str | None = None
    selection_start: int | None = Field(default=None, ge=0)
    selection_end: int | None = Field(default=None, ge=0)
    title: str = ""
    note: str = ""


class CandidateMerge(StrictModel):
    content: str = Field(min_length=1)


class CandidateApply(StrictModel):
    expected_chapter_revision: int | None = Field(default=None, ge=0)


class CandidateOut(BaseModel):
    id: str
    chapter_id: str
    chapter_title: str = ""
    run_id: str | None
    kind: str
    status: str
    base_revision: int
    current_revision: int
    selection_start: int | None = None
    selection_end: int | None = None
    title: str
    note: str
    origin: str
    applied_revision: int | None = None
    created_at: str
    word_count_before: int
    word_count_after: int
    word_count_current: int
    stale: bool
    can_apply: bool
    base_content: str
    current_content: str
    candidate_content: str
    diff: dict[str, Any]
    three_way: dict[str, Any]


class CandidateApplyOut(BaseModel):
    candidate_id: str
    chapter_id: str
    revision: int
    already_applied: bool
    status: str


class ApplyResultOut(BaseModel):
    """确认改稿的提交结果：新修订 + 章行状态（重复确认返回同一份）。"""

    candidate_id: str
    chapter_id: str
    revision: int
    already_applied: bool
    status: Literal["applied"]
    content_hash: str | None = None
    word_count: int | None = None


class FinalizeOut(BaseModel):
    chapter: ChapterOut
    job_id: str | None = None
    job_created: bool = False


# ---------------------------------------------------------------- 大纲与设计集


PlanningKind = Literal["outline", "design"]
PlanningTitle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class PlanningCreate(StrictModel):
    kind: PlanningKind
    title: PlanningTitle


class PlanningSave(StrictModel):
    title: PlanningTitle
    content: str
    formats: list[InlineFormat] | None = Field(default=None, max_length=50000)
    expected_version: int = Field(ge=0)


class PlanningSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    project_id: UUID
    kind: PlanningKind
    title: str
    version: int


class PlanningDetail(PlanningSummary):
    content: str
    formats: list[InlineFormat] | None
