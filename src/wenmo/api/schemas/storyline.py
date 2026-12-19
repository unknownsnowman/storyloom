"""故事线域请求/响应模型（M1 建线与章关联；M2 归档批次；M4 结案）。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- 请求


class StorylineCreate(StrictModel):
    title: str
    description: str = ""


class StorylinePatch(StrictModel):
    title: str | None = None
    description: str | None = None


class StorylineChapterLinkIn(StrictModel):
    chapter_id: str
    scene_order: int = 0
    note: str = ""


# ---------------------------------------------------------------- 响应


class StorylineChapterOut(BaseModel):
    chapter_id: str
    title: str
    global_index: int
    order_index: int = 0
    volume_id: str = ""
    current_revision: int = 0
    finalized_revision: int | None = None
    status: str = "draft"
    scene_order: int = 0
    note: str = ""


class StorylineSummaryOut(BaseModel):
    id: str
    project_id: str
    title: str
    description: str = ""
    status: str
    status_label: str
    current_snapshot_version: int = 0
    closed_snapshot_version: int | None = None
    chapter_count: int = 0
    chapter_indexes: list[int] = []
    pending_archive_count: int = 0
    updated_at: str | None = None


class SnapshotOut(BaseModel):
    id: str
    storyline_id: str
    version: int
    base_version: int | None = None
    summary: str = ""
    note: str = ""
    created_by: str = "agent"
    prompt_version: str = ""
    model_name: str = ""
    source_batch_id: str | None = None
    created_at: str
    counts: dict[str, int] = {}
    entries: list[dict[str, Any]] = []
    character_graph: dict[str, Any] | None = None


class SnapshotSummaryOut(BaseModel):
    version: int
    base_version: int | None = None
    summary: str = ""
    created_by: str = "agent"
    created_at: str
    counts: dict[str, int] = {}
    entry_count: int = 0


class StorylineDetailOut(StorylineSummaryOut):
    chapters: list[StorylineChapterOut] = []
    current_snapshot: SnapshotOut | None = None
    snapshot_count: int = 0
    batches: list[dict[str, Any]] = []


# ---------------------------------------------------------------- 归档（M2）


class ChapterRevisionRef(StrictModel):
    chapter_id: str
    revision: int | None = None


class ArchiveCreate(StrictModel):
    message_ids: list[str] = []
    chapter_revisions: list[ChapterRevisionRef] = []
    request_key: str | None = None


class ArchiveDecision(StrictModel):
    key: str
    action: str = "accept"
    entry: dict[str, Any] | None = None


class ArchiveApplyIn(StrictModel):
    decisions: list[ArchiveDecision] = []
    note: str = ""
    summary: str | None = None


class ArchiveBatchSummaryOut(BaseModel):
    id: str
    storyline_id: str
    status: str
    status_label: str = ""
    base_snapshot_version: int = 0
    applied_snapshot_version: int | None = None
    prompt_version: str = ""
    model_name: str = ""
    error: str = ""
    attempts: int = 0
    created_at: str
    applied_at: str | None = None


class ArchiveBatchOut(ArchiveBatchSummaryOut):
    project_id: str = ""
    summary: str = ""
    entries: list[dict[str, Any]] = []
    problems: list[str] = []
    diff: dict[str, Any] = {}
    ops_applied: int = 0
    review: dict[str, Any] | None = None
    sources: list[dict[str, Any]] = []


class ArchiveCreatedOut(BaseModel):
    batch_id: str
    storyline_id: str
    status: str
    created: bool
    job_id: str | None = None


class ArchiveAppliedOut(BaseModel):
    batch_id: str
    applied_snapshot_version: int
    already_applied: bool = False
    accepted: int = 0
    rejected: int = 0
    edited: int = 0


# ---------------------------------------------------------------- 结案（M4）


class StorylineCloseIn(StrictModel):
    note: str = ""
    promote: bool = False
    entry_keys: list[str] = []


class StorylineReopenIn(StrictModel):
    note: str = ""


class StorylineCloseOut(BaseModel):
    storyline_id: str
    status: str
    frozen_version: int
    already_closed: bool = False
    promoted: dict[str, Any] | None = None
    snapshot_version: int | None = None


class StorylineClosePreviewOut(BaseModel):
    storyline_id: str
    title: str
    status: str
    version: int = 0
    counts: dict[str, int] = {}
    entries: list[dict[str, Any]] = []
    promotable: list[dict[str, Any]] = []
    drifted: list[dict[str, Any]] = []


class PlotCheckOut(BaseModel):
    storyline_id: str
    snapshot_version: int = 0
    drifted: list[dict[str, Any]] = []
    chapter_missing: list[dict[str, Any]] = []
    ok: bool = True
