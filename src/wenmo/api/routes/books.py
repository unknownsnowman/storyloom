"""Preview, import, analyze and correct a whole novel."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from wenmo.api.deps import SessionDep
from wenmo.api.routes.jobs import job_out
from wenmo.api.routes.writing import project_out
from wenmo.api.schemas import JobOut, ProjectOut
from wenmo.core.errors import ApiError
from wenmo.core.text import count_words
from wenmo.writing import book_analysis, book_import, structure

router = APIRouter(tags=["books"])
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class PreviewChapter(BaseModel):
    title: str
    volume: str
    words: int
    excerpt: str


class Preview(BaseModel):
    id: uuid.UUID
    title: str
    chapters: list[PreviewChapter]


class ImportChapter(BaseModel):
    title: Title
    volume: Title
    merge_with_previous: bool = False


class ImportRequest(BaseModel):
    title: Title
    chapters: list[ImportChapter] = Field(min_length=1, max_length=book_import.MAX_CHAPTERS)
    local_only: bool = False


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


AnalysisAngle = Literal["storyline", "character", "relation", "setting", "event", "foreshadow", "scene"]


class AnalysisRequest(BaseModel):
    mode: Literal["overview", "continuous", "detailed"]
    angles: list[AnalysisAngle] | None = Field(default=None, max_length=7)
    start_chapter: int | None = Field(default=None, ge=1)
    end_chapter: int | None = Field(default=None, ge=1)


class Correction(BaseModel):
    title: Title
    summary: str = Field(max_length=16000)
    aliases: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]] = Field(
        max_length=20
    )
    hidden: bool = False
    expected_version: int = Field(ge=1)
    span_summaries: list[Annotated[str, StringConstraints(max_length=2048)]] | None = None


@router.post("/book-imports", response_model=Preview, status_code=status.HTTP_201_CREATED)
async def preview_book(
    request: Request,
    session: SessionDep,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
) -> Preview:
    data = bytearray()
    async for piece in request.stream():
        if len(data) + len(piece) > book_import.MAX_BOOK_BYTES:
            raise ApiError(413, "UPLOAD_TOO_LARGE", "小说文件上限为 24 MB")
        data.extend(piece)
    staged = book_import.stage_import(session, filename, bytes(data))
    return Preview(
        id=staged.id,
        title=staged.title,
        chapters=[
            PreviewChapter(
                title=item["title"],
                volume=item["volume"],
                words=count_words(item["content"]),
                excerpt=item["content"][:140],
            )
            for item in staged.chapters
        ],
    )


@router.post("/book-imports/{import_id}/commit", response_model=ProjectOut)
def import_book(import_id: uuid.UUID, payload: ImportRequest, session: SessionDep) -> ProjectOut:
    return project_out(
        book_import.commit_import(
            session,
            import_id,
            title=payload.title,
            local_only=payload.local_only,
            changes=[item.model_dump() for item in payload.chapters],
        )
    )


@router.get("/projects/{project_id}/book-analysis", response_model=BookAnalysisOut)
def get_book_analysis(project_id: uuid.UUID, session: SessionDep) -> BookAnalysisOut:
    structure.get_project(session, project_id)
    job = book_analysis.latest_job(session, project_id)
    return BookAnalysisOut(
        job=job_out(job) if job else None,
        can_resume=bool(job and book_analysis.is_interrupted(job)),
        items=[Finding.model_validate(row) for row in book_analysis.list_findings(session, project_id)],
    )


@router.post("/projects/{project_id}/book-analysis", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def start_book_analysis(project_id: uuid.UUID, session: SessionDep, payload: AnalysisRequest | None = None) -> JobOut:
    options = payload or AnalysisRequest(mode="detailed")
    return job_out(
        book_analysis.queue_analysis(
            session,
            project_id,
            mode=options.mode,
            start_chapter=options.start_chapter,
            end_chapter=options.end_chapter,
            angles=set(options.angles) if options.angles is not None else None,
        )
    )


@router.post("/projects/{project_id}/book-findings/{finding_id}/reuse")
def reuse_book_finding(project_id: uuid.UUID, finding_id: uuid.UUID, session: SessionDep) -> dict[str, str]:
    asset = book_analysis.reuse_finding(session, project_id, finding_id)
    return {"asset_id": str(asset.id), "name": asset.name}


@router.put("/projects/{project_id}/book-findings/{finding_id}", response_model=Finding)
def correct_book_finding(
    project_id: uuid.UUID,
    finding_id: uuid.UUID,
    payload: Correction,
    session: SessionDep,
) -> Finding:
    return Finding.model_validate(
        book_analysis.correct_finding(session, project_id, finding_id, **payload.model_dump())
    )


@router.delete("/projects/{project_id}/book-findings/{finding_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_book_finding(
    project_id: uuid.UUID,
    finding_id: uuid.UUID,
    expected_version: Annotated[int, Query(ge=1)],
    session: SessionDep,
) -> None:
    book_analysis.delete_finding(session, project_id, finding_id, expected_version)
