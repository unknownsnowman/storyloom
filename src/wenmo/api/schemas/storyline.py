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
