"""Book analysis operations available to HTTP and Agent callers."""

from __future__ import annotations

import uuid
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from wenmo.jobs.views import JobOut

AnalysisAngle = Literal["storyline", "character", "relation", "setting", "event", "foreshadow", "scene"]


class AnalysisRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["overview", "continuous", "detailed"]
    angles: list[AnalysisAngle] | None = Field(default=None, max_length=7)
    start_chapter: int | None = Field(default=None, ge=1, strict=True)
    end_chapter: int | None = Field(default=None, ge=1, strict=True)
    character_arcs: bool = Field(default=False, strict=True)


class Evidence(BaseModel):
    chapter_id: uuid.UUID
    chapter_title: str
    revision: int
    start: int
    end: int
    excerpt: str


class TraceSpan(BaseModel):
    title: str
    summary: str
    before: str
    after: str
    start_chapter: int
    end_chapter: int
    evidence: list[Evidence]


class Finding(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    kind: str
    title: str
    summary: str
    aliases: list[str]
    evidence: list[Evidence]
    spans: list[TraceSpan]
    analysis_mode: str
    scope_start: int
    scope_end: int
    corrected: bool
    hidden: bool
    version: int


class BookAnalysisOut(BaseModel):
    can_resume: bool
    job: JobOut | None
    items: list[Finding]


class AnalysisTask(BaseModel):
    job_id: uuid.UUID
    mode: str
    scope: tuple[int, int]
    status: str
    stage: str
    done: int = 0
    total: int = 0
    last_error: str = ""
    retryable: bool = False
    main_storyline_id: str | None = None


class PublishedAnalysis(BaseModel):
    """Current published workspace results for the selected completed task's chapter range."""

    task: AnalysisTask
    items: list[Finding]
    next_offset: int | None = None


class AnalysisOperations(Protocol):
    def submit(
        self, project_id: uuid.UUID, options: AnalysisRequest, *, request_id: uuid.UUID | None = None
    ) -> JobOut: ...

    def status(self, project_id: uuid.UUID, job_id: uuid.UUID | None = None) -> AnalysisTask: ...

    def results(
        self, project_id: uuid.UUID, job_id: uuid.UUID, *, offset: int = 0, limit: int = 5
    ) -> PublishedAnalysis: ...


class AnalysisBackend(AnalysisOperations, Protocol):
    def overview(self, project_id: uuid.UUID) -> BookAnalysisOut: ...

    def retry(self, project_id: uuid.UUID, job_id: uuid.UUID) -> JobOut: ...
