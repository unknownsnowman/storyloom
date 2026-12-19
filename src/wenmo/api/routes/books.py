"""Preview, import, analyze and correct a whole novel."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, status
from pydantic import BaseModel, Field, StringConstraints

from wenmo.api.deps import SessionDep
from wenmo.api.routes.writing import project_out
from wenmo.api.schemas import JobOut, ProjectOut
from wenmo.core.errors import ApiError
from wenmo.core.text import count_words
from wenmo.writing import book_analysis, book_import
from wenmo.writing.analysis_contract import AnalysisRequest, AnalysisTask, BookAnalysisOut, Finding, PublishedAnalysis
from wenmo.writing.analysis_service import analysis_service_for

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
            raise ApiError(413, "UPLOAD_TOO_LARGE", book_import.BOOK_UPLOAD_LIMIT_MESSAGE)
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
    return analysis_service_for(session).overview(project_id)


@router.post("/projects/{project_id}/book-analysis", response_model=JobOut, status_code=status.HTTP_202_ACCEPTED)
def start_book_analysis(project_id: uuid.UUID, session: SessionDep, payload: AnalysisRequest | None = None) -> JobOut:
    return analysis_service_for(session).submit(project_id, payload or AnalysisRequest(mode="detailed"))


@router.get("/projects/{project_id}/book-analysis/tasks/{job_id}", response_model=AnalysisTask)
def book_analysis_status(project_id: uuid.UUID, job_id: uuid.UUID, session: SessionDep) -> AnalysisTask:
    return analysis_service_for(session).status(project_id, job_id)


@router.get("/projects/{project_id}/book-analysis/tasks/{job_id}/results", response_model=PublishedAnalysis)
def book_analysis_results(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    session: SessionDep,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=10)] = 5,
) -> PublishedAnalysis:
    return analysis_service_for(session).results(project_id, job_id, offset=offset, limit=limit)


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


class FindingDeleteItem(BaseModel):
    id: uuid.UUID
    expected_version: int = Field(ge=1, strict=True)


class FindingDeleteBatch(BaseModel):
    items: list[FindingDeleteItem] = Field(min_length=1)


@router.post("/projects/{project_id}/book-findings/batch-delete", status_code=status.HTTP_204_NO_CONTENT)
def delete_book_findings(project_id: uuid.UUID, payload: FindingDeleteBatch, session: SessionDep) -> None:
    versions = {item.id: item.expected_version for item in payload.items}
    if len(versions) != len(payload.items):
        raise ApiError(422, "INVALID_REQUEST", "批量删除中包含重复的分析条目")
    book_analysis.delete_findings(session, project_id, versions)


@router.delete("/projects/{project_id}/book-findings/{finding_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_book_finding(
    project_id: uuid.UUID,
    finding_id: uuid.UUID,
    expected_version: Annotated[int, Query(ge=1)],
    session: SessionDep,
) -> None:
    book_analysis.delete_finding(session, project_id, finding_id, expected_version)
