"""写作域路由：作品 / 卷 / 章 / 修订 / 改稿候选 / 定稿。

分层约定：路由只做"解析参数 → 调服务 → 组装响应"，
业务规则与事务边界都在 `wenmo/writing/`（服务层自己提交）。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, status

from wenmo.api.deps import SessionDep
from wenmo.api.schemas import (
    CandidateApply,
    CandidateApplyOut,
    CandidateCreate,
    CandidateMerge,
    CandidateOut,
    ChapterCreate,
    ChapterMove,
    ChapterOut,
    ChapterPatch,
    ContentWrite,
    DiffOut,
    FinalizeOut,
    ProjectCreate,
    ProjectOut,
    ProjectPatch,
    ProjectTreeOut,
    RestoreRequest,
    RevisionOut,
    VolumeCreate,
    VolumeOut,
    VolumePatch,
    VolumeTreeNode,
)
from wenmo.api.schemas.writing import PlanningCreate, PlanningDetail, PlanningSave, PlanningSummary
from wenmo.core.errors import ApiError
from wenmo.storage.models.writing import ChapterRevision, Project, Volume
from wenmo.writing import candidates as candidate_service
from wenmo.writing import chapters as chapter_service
from wenmo.writing import diff as diff_service
from wenmo.writing import finalize as finalize_service
from wenmo.writing import planning, structure

router = APIRouter(tags=["writing"])


def _uuid(raw: str, *, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ApiError(422, "INVALID_ID", f"{kind} id 不是合法 UUID", context={"id": raw}) from exc


def project_out(project: Project) -> ProjectOut:
    return ProjectOut(
        id=str(project.id),
        title=project.title,
        description=project.description,
        local_only=project.local_only,
        created_at=project.created_at.isoformat(),
        updated_at=project.updated_at.isoformat(),
    )


def volume_out(volume: Volume, *, chapter_count: int = 0) -> VolumeOut:
    return VolumeOut(
        id=str(volume.id),
        project_id=str(volume.project_id),
        title=volume.title,
        order_index=volume.order_index,
        chapter_count=chapter_count,
    )


def chapter_out(node: structure.ChapterNode, *, include_content: bool = False) -> ChapterOut:
    chapter = node.chapter
    return ChapterOut(
        id=str(chapter.id),
        project_id=str(chapter.project_id),
        volume_id=str(chapter.volume_id),
        title=chapter.title,
        order_index=chapter.order_index,
        global_index=chapter.global_index,
        status=chapter.status,
        current_revision=chapter.current_revision,
        finalized_revision=chapter.finalized_revision,
        word_count=node.word_count,
        content=node.content if include_content else None,
        content_hash=node.content_hash if include_content else None,
        formats=node.current.formats if include_content and node.current is not None else None,
    )


def revision_out(revision: ChapterRevision, *, previous: str | None = None) -> RevisionOut:
    return RevisionOut(
        revision=revision.revision,
        created_by=revision.created_by,
        word_count=revision.word_count,
        content_hash=revision.content_hash,
        created_at=revision.created_at.isoformat(),
        content=revision.content,
        formats=revision.formats,
        diff=diff_service.diff_payload(previous or "", revision.content) if previous is not None else None,
    )


# ---------------------------------------------------------------- 作品


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(session: SessionDep) -> list[ProjectOut]:
    return [project_out(project) for project in structure.list_projects(session)]


@router.post("/projects", response_model=ProjectOut, status_code=status.HTTP_201_CREATED)
def create_project(payload: ProjectCreate, session: SessionDep) -> ProjectOut:
    project = structure.create_project(session, title=payload.title, description=payload.description)
    return project_out(project)


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: str, session: SessionDep) -> ProjectOut:
    return project_out(structure.get_project(session, _uuid(project_id, kind="作品")))


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def patch_project(project_id: str, payload: ProjectPatch, session: SessionDep) -> ProjectOut:
    project = structure.get_project(session, _uuid(project_id, kind="作品"))
    if payload.title is not None or payload.description is not None:
        project = structure.rename_project(
            session, project_id=project.id, title=payload.title, description=payload.description
        )
    if payload.local_only is not None:
        project.local_only = payload.local_only
        session.commit()
        session.refresh(project)
    return project_out(project)


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: str, session: SessionDep) -> None:
    structure.delete_project(session, _uuid(project_id, kind="作品"))


@router.get("/projects/{project_id}/tree", response_model=ProjectTreeOut)
def get_tree(project_id: str, session: SessionDep) -> ProjectTreeOut:
    tree = structure.project_tree(session, _uuid(project_id, kind="作品"))
    volumes: list[VolumeTreeNode] = []
    for volume in tree.volumes:
        nodes = tree.chapters_by_volume.get(volume.id, [])
        volumes.append(
            VolumeTreeNode(
                id=str(volume.id),
                title=volume.title,
                order_index=volume.order_index,
                chapters=[
                    {
                        "id": str(node.chapter.id),
                        "title": node.chapter.title,
                        "order_index": node.chapter.order_index,
                        "global_index": node.chapter.global_index,
                        "status": node.chapter.status,
                        "current_revision": node.chapter.current_revision,
                        "word_count": node.word_count,
                    }
                    for node in nodes
                ],
            )
        )
    return ProjectTreeOut(
        project=project_out(tree.project),
        volumes=volumes,
        chapter_count=tree.chapter_count,
        total_word_count=tree.total_word_count,
    )


# ---------------------------------------------------------------- 卷


@router.post("/projects/{project_id}/volumes", response_model=VolumeOut, status_code=status.HTTP_201_CREATED)
def create_volume(project_id: str, payload: VolumeCreate, session: SessionDep) -> VolumeOut:
    volume = structure.create_volume(session, project_id=_uuid(project_id, kind="作品"), title=payload.title)
    return volume_out(volume)


@router.patch("/volumes/{volume_id}", response_model=VolumeOut)
def patch_volume(volume_id: str, payload: VolumePatch, session: SessionDep) -> VolumeOut:
    volume = structure.rename_volume(session, volume_id=_uuid(volume_id, kind="卷"), title=payload.title)
    return volume_out(volume)


# ---------------------------------------------------------------- 章


@router.post("/projects/{project_id}/chapters", response_model=ChapterOut, status_code=status.HTTP_201_CREATED)
def create_chapter(project_id: str, payload: ChapterCreate, session: SessionDep) -> ChapterOut:
    node = structure.create_chapter(
        session,
        project_id=_uuid(project_id, kind="作品"),
        title=payload.title,
        volume_id=_uuid(payload.volume_id, kind="卷") if payload.volume_id else None,
    )
    return chapter_out(node, include_content=True)


@router.get("/chapters/{chapter_id}", response_model=ChapterOut)
def get_chapter(chapter_id: str, session: SessionDep) -> ChapterOut:
    node = structure.get_chapter_node(session, _uuid(chapter_id, kind="章节"))
    return chapter_out(node, include_content=True)


@router.patch("/chapters/{chapter_id}", response_model=ChapterOut)
def patch_chapter(chapter_id: str, payload: ChapterPatch, session: SessionDep) -> ChapterOut:
    chapter = structure.rename_chapter(session, chapter_id=_uuid(chapter_id, kind="章节"), title=payload.title)
    return chapter_out(structure.get_chapter_node(session, chapter.id), include_content=True)


@router.post("/chapters/{chapter_id}/move", response_model=ChapterOut)
def move_chapter(chapter_id: str, payload: ChapterMove, session: SessionDep) -> ChapterOut:
    node = structure.move_chapter(
        session,
        chapter_id=_uuid(chapter_id, kind="章节"),
        target_volume_id=_uuid(payload.volume_id, kind="卷"),
        target_index=payload.index,
    )
    return chapter_out(node, include_content=True)


@router.put("/chapters/{chapter_id}/content", response_model=ChapterOut)
def write_content(chapter_id: str, payload: ContentWrite, session: SessionDep) -> ChapterOut:
    outcome = chapter_service.write_content(
        session,
        chapter_id=_uuid(chapter_id, kind="章节"),
        content=payload.content,
        formats=[item.model_dump(exclude_none=True) for item in payload.formats] if payload.formats is not None else None,
        expected_revision=payload.expected_revision,
        created_by="user",
    )
    return chapter_out(structure.ChapterNode(chapter=outcome.chapter, current=outcome.revision), include_content=True)


@router.get("/chapters/{chapter_id}/revisions", response_model=list[RevisionOut])
def list_revisions(chapter_id: str, session: SessionDep) -> list[RevisionOut]:
    rows = chapter_service.list_revisions(session, chapter_id=_uuid(chapter_id, kind="章节"))
    return [revision_out(row) for row in rows]


@router.get("/chapters/{chapter_id}/revisions/{revision}", response_model=RevisionOut)
def get_revision(
    chapter_id: str, revision: int, session: SessionDep, diff_with: int | None = Query(default=None)
) -> RevisionOut:
    chapter_uuid = _uuid(chapter_id, kind="章节")
    row = chapter_service.get_revision(session, chapter_id=chapter_uuid, revision=revision)
    previous = None
    if diff_with is not None:
        previous = chapter_service.revision_content(session, chapter_id=chapter_uuid, revision=diff_with)
    return revision_out(row, previous=previous)


@router.get("/chapters/{chapter_id}/diff", response_model=DiffOut)
def chapter_diff(
    chapter_id: str,
    session: SessionDep,
    from_revision: int = Query(ge=0),
    to_revision: int = Query(ge=0),
) -> DiffOut:
    chapter_uuid = _uuid(chapter_id, kind="章节")
    old = chapter_service.revision_content(session, chapter_id=chapter_uuid, revision=from_revision)
    new = chapter_service.revision_content(session, chapter_id=chapter_uuid, revision=to_revision)
    payload = diff_service.diff_payload(old, new)
    return DiffOut(
        from_revision=from_revision,
        to_revision=to_revision,
        stats=payload["stats"],
        hunks=payload["hunks"],
    )


@router.post("/chapters/{chapter_id}/restore", response_model=ChapterOut)
def restore_revision(chapter_id: str, payload: RestoreRequest, session: SessionDep) -> ChapterOut:
    outcome = chapter_service.restore_revision(
        session,
        chapter_id=_uuid(chapter_id, kind="章节"),
        revision=payload.revision,
        expected_revision=payload.expected_revision,
    )
    return chapter_out(structure.ChapterNode(chapter=outcome.chapter, current=outcome.revision), include_content=True)


@router.post("/chapters/{chapter_id}/finalize", response_model=FinalizeOut)
def finalize_chapter(chapter_id: str, session: SessionDep) -> FinalizeOut:
    chapter, job, created = finalize_service.finalize(session, chapter_id=_uuid(chapter_id, kind="章节"))
    node = structure.get_chapter_node(session, chapter.id)
    return FinalizeOut(
        chapter=chapter_out(node, include_content=True),
        job_id=str(job.id) if job is not None else None,
        job_created=created,
    )


@router.post("/chapters/{chapter_id}/reopen", response_model=ChapterOut)
def reopen_chapter(chapter_id: str, session: SessionDep) -> ChapterOut:
    chapter = chapter_service.reopen_chapter(session, chapter_id=_uuid(chapter_id, kind="章节"))
    return chapter_out(structure.get_chapter_node(session, chapter.id), include_content=True)


# ---------------------------------------------------------------- 改稿候选


@router.post("/chapters/{chapter_id}/candidates", response_model=CandidateOut, status_code=status.HTTP_201_CREATED)
def create_candidate(chapter_id: str, payload: CandidateCreate, session: SessionDep) -> CandidateOut:
    candidate = candidate_service.propose(
        session,
        chapter_id=_uuid(chapter_id, kind="章节"),
        base_revision=payload.base_revision,
        content=payload.content,
        replacement=payload.replacement,
        selection_start=payload.selection_start,
        selection_end=payload.selection_end,
        title=payload.title,
        note=payload.note,
        origin="user",
    )
    return CandidateOut(**candidate_service.view(session, candidate))


@router.get("/chapters/{chapter_id}/candidates", response_model=list[CandidateOut])
def list_chapter_candidates(chapter_id: str, session: SessionDep) -> list[CandidateOut]:
    rows = candidate_service.list_candidates(session, chapter_id=_uuid(chapter_id, kind="章节"))
    return [CandidateOut(**candidate_service.view(session, row)) for row in rows]


@router.get("/candidates/{candidate_id}", response_model=CandidateOut)
def get_candidate(candidate_id: str, session: SessionDep) -> CandidateOut:
    candidate = candidate_service.get_candidate(session, _uuid(candidate_id, kind="候选"))
    return CandidateOut(**candidate_service.view(session, candidate))


@router.post("/candidates/{candidate_id}/apply", response_model=CandidateApplyOut)
def apply_candidate(candidate_id: str, payload: CandidateApply, session: SessionDep) -> CandidateApplyOut:
    outcome = candidate_service.apply(
        session,
        candidate_id=_uuid(candidate_id, kind="候选"),
        expected_chapter_revision=payload.expected_chapter_revision,
        created_by="user",
    )
    return CandidateApplyOut(
        candidate_id=str(outcome.candidate.id),
        chapter_id=str(outcome.chapter.id),
        revision=outcome.revision,
        already_applied=outcome.already_applied,
        status=outcome.candidate.status,
    )


@router.post("/candidates/{candidate_id}/reject", response_model=CandidateOut)
def reject_candidate(candidate_id: str, session: SessionDep) -> CandidateOut:
    candidate = candidate_service.reject(session, candidate_id=_uuid(candidate_id, kind="候选"))
    return CandidateOut(**candidate_service.view(session, candidate))


@router.post("/candidates/{candidate_id}/merge", response_model=CandidateOut)
def merge_candidate(candidate_id: str, payload: CandidateMerge, session: SessionDep) -> CandidateOut:
    candidate = candidate_service.merge(session, candidate_id=_uuid(candidate_id, kind="候选"), content=payload.content)
    return CandidateOut(**candidate_service.view(session, candidate))


__all__ = ["chapter_out", "project_out", "revision_out", "router", "volume_out"]


# ---------------------------------------------------------------- 大纲与设计集

@router.get("/projects/{project_id}/planning-documents", response_model=list[PlanningSummary])
def list_planning_documents(project_id: uuid.UUID, session: SessionDep) -> list[PlanningSummary]:
    return [PlanningSummary.model_validate(item) for item in planning.list_documents(session, project_id)]


@router.post("/projects/{project_id}/planning-documents", response_model=PlanningDetail, status_code=201)
def create_planning_document(project_id: uuid.UUID, payload: PlanningCreate, session: SessionDep) -> PlanningDetail:
    return PlanningDetail.model_validate(planning.create_document(session, project_id, payload.kind, payload.title))


@router.get("/projects/{project_id}/planning-documents/{document_id}", response_model=PlanningDetail)
def get_planning_document(
    project_id: uuid.UUID, document_id: uuid.UUID, session: SessionDep, version: int | None = None
) -> PlanningDetail:
    document = planning.get_document(session, project_id, document_id)
    detail = PlanningDetail.model_validate(document)
    if version is None or version == document.version:
        return detail
    from wenmo.core.errors import not_found
    from wenmo.storage.models.writing import PlanningHistory

    historical = session.get(PlanningHistory, (document.id, version))
    if historical is None:
        raise not_found("历史版本", document.id)
    return PlanningDetail(id=document.id, project_id=project_id, kind=document.kind, title=historical.title,
                          version=version, content=historical.content, formats=historical.formats)


@router.put("/projects/{project_id}/planning-documents/{document_id}", response_model=PlanningDetail)
def save_planning_document(
    project_id: uuid.UUID, document_id: uuid.UUID, payload: PlanningSave, session: SessionDep,
) -> PlanningDetail:
    formats = [item.model_dump(exclude_none=True) for item in payload.formats] if payload.formats else None
    return PlanningDetail.model_validate(planning.save_document(
        session, project_id, document_id, title=payload.title, content=payload.content,
        formats=formats, expected_version=payload.expected_version,
    ))
