"""记忆域请求/响应模型（资产审核 / 交接快照）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AssetSummaryOut(BaseModel):
    id: str
    kind: str
    kind_label: str
    name: str
    aliases: list[str] = []
    status: str
    note: str = ""
    current_version: int
    valid_evidence_count: int = 0
    participates: bool = False
    updated_at: str | None = None


class AssetVersionOut(BaseModel):
    version: int
    fields: dict[str, Any] = {}
    summary: str = ""
    created_by: str
    created_at: str
    is_current: bool


class AssetEvidenceOut(BaseModel):
    id: str
    chapter_id: str
    revision: int
    start: int
    end: int
    valid: bool
    invalid_reason: str = ""
    anchor: str = ""
    excerpt: str = ""


class AssetDetailOut(BaseModel):
    id: str
    project_id: str
    kind: str
    kind_label: str
    name: str
    aliases: list[str] = []
    status: str
    note: str = ""
    current_version: int
    participates: bool
    created_at: str
    updated_at: str
    versions: list[AssetVersionOut] = []
    evidence: list[AssetEvidenceOut] = []
    valid_evidence_count: int = 0


class ReviewQueueOut(BaseModel):
    """左栏队列：冲突 / 待补证据 / 待审核 / 待复核 / 已确认。"""

    conflict: list[AssetSummaryOut] = []
    missing_evidence: list[AssetSummaryOut] = []
    candidate: list[AssetSummaryOut] = []
    needs_review: list[AssetSummaryOut] = []
    confirmed: list[AssetSummaryOut] = []


class AssetConfirmIn(StrictModel):
    version: int | None = Field(default=None, ge=0)


class AssetEditIn(StrictModel):
    expected_version: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=120)
    summary: str = Field(max_length=24000)
    fields: dict[str, Any] = Field(max_length=100)


class AssetRejectIn(StrictModel):
    reason: str = ""


class AssetDeletedOut(BaseModel):
    id: str
    status: Literal["deleted"] = "deleted"


class AssetResolveIn(StrictModel):
    keep_version: int = Field(ge=1)


class HandoffCreate(StrictModel):
    project_id: str
    from_session_id: str | None = None
    summary: str | None = None
    title: str = ""


class HandoffPreviewIn(StrictModel):
    session_id: str


class HandoffPreviewOut(BaseModel):
    summary: str
    turns: int


class HandoffOut(BaseModel):
    id: str
    project_id: str
    from_session_id: str | None = None
    upto_run_id: str | None = None
    title: str = ""
    summary: str
    created_at: str
    removed_at: str | None = None


class HandoffAttachIn(StrictModel):
    handoff_id: str
