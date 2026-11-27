"""故事线路由：建线 / 列线 / 细节 / 章关联 / 快照。

界面上的「作品记忆」面板（全书记忆 / 故事线两个标签）与「故事线详情」都打这里。
作品隔离是这里的第一道关：列线必须带 `project_id`，按 id 取线时再校验归属。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wenmo.api.deps import SessionDep
from wenmo.api.schemas.storyline import (
    ArchiveAppliedOut,
    ArchiveApplyIn,
    ArchiveBatchOut,
    ArchiveBatchSummaryOut,
    ArchiveCreate,
    ArchiveCreatedOut,
    PlotCheckOut,
    SnapshotOut,
    SnapshotSummaryOut,
    StorylineChapterLinkIn,
    StorylineChapterOut,
    StorylineCloseIn,
    StorylineCloseOut,
    StorylineClosePreviewOut,
    StorylineCreate,
    StorylineDetailOut,
    StorylinePatch,
    StorylineReopenIn,
    StorylineSummaryOut,
)
from wenmo.core.errors import ApiError
from wenmo.storage.models.storyline import (
    ARCHIVE_STATUS_LABELS,
    STATUS_LABELS,
    ArchiveBatch,
    ArchiveStatus,
    Storyline,
    StorylineSnapshot,
)
from wenmo.storyline import archive as archive_service
from wenmo.storyline import promotion as promotion_service
from wenmo.storyline import storylines as storyline_service

router = APIRouter(tags=["storyline"])

PENDING_ARCHIVE_STATUSES = (ArchiveStatus.pending, ArchiveStatus.running, ArchiveStatus.needs_review)


def _uuid(raw: str, *, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ApiError(422, "INVALID_ID", f"{kind} id 不是合法 UUID", context={"id": raw}) from exc


def _summary(session: Session, storyline: Storyline) -> StorylineSummaryOut:
    links = storyline_service.chapters_of(session, storyline_id=storyline.id)
    pending = session.scalars(
        select(func.count())
        .select_from(ArchiveBatch)
        .where(ArchiveBatch.storyline_id == storyline.id, ArchiveBatch.status.in_(PENDING_ARCHIVE_STATUSES))
    ).first()
    return StorylineSummaryOut(
        id=str(storyline.id),
        project_id=str(storyline.project_id),
        title=storyline.title,
        description=storyline.description,
        status=storyline.status,
        status_label=STATUS_LABELS.get(storyline.status, storyline.status),
        current_snapshot_version=storyline.current_snapshot_version,
        closed_snapshot_version=storyline.closed_snapshot_version,
        chapter_count=len(links),
        chapter_indexes=[item.chapter.global_index for item in links],
        pending_archive_count=int(pending or 0),
        updated_at=storyline.updated_at.isoformat(),
    )


def _snapshot_out(snapshot: StorylineSnapshot) -> SnapshotOut:
    entries = list(snapshot.entries or [])
    return SnapshotOut(
        id=str(snapshot.id),
        storyline_id=str(snapshot.storyline_id),
        version=snapshot.version,
        base_version=snapshot.base_version,
        summary=snapshot.summary,
        note=snapshot.note,
        created_by=snapshot.created_by,
        prompt_version=snapshot.prompt_version,
        model_name=snapshot.model_name,
        source_batch_id=str(snapshot.source_batch_id) if snapshot.source_batch_id else None,
        created_at=snapshot.created_at.isoformat(),
        counts=storyline_service.section_counts(entries),
        entries=entries,
    )


def _snapshot_summary(snapshot: StorylineSnapshot) -> SnapshotSummaryOut:
    entries = list(snapshot.entries or [])
    return SnapshotSummaryOut(
        version=snapshot.version,
        base_version=snapshot.base_version,
        summary=snapshot.summary,
        created_by=snapshot.created_by,
        created_at=snapshot.created_at.isoformat(),
        counts=storyline_service.section_counts(entries),
        entry_count=len(entries),
    )


# ---------------------------------------------------------------- 故事线


@router.get("/projects/{project_id}/storylines", response_model=list[StorylineSummaryOut])
def list_storylines(
    project_id: str, session: SessionDep, status_filter: str | None = Query(default=None, alias="status")
) -> list[StorylineSummaryOut]:
    rows = storyline_service.list_storylines(session, project_id=_uuid(project_id, kind="作品"), status=status_filter)
    return [_summary(session, row) for row in rows]


@router.post(
    "/projects/{project_id}/storylines", response_model=StorylineDetailOut, status_code=status.HTTP_201_CREATED
)
def create_storyline(project_id: str, payload: StorylineCreate, session: SessionDep) -> StorylineDetailOut:
    row = storyline_service.create_storyline(
        session,
        project_id=_uuid(project_id, kind="作品"),
        title=payload.title,
        description=payload.description,
    )
    return detail(str(row.id), session)


@router.get("/storylines/{storyline_id}", response_model=StorylineDetailOut)
def detail(storyline_id: str, session: SessionDep) -> StorylineDetailOut:
    storyline = storyline_service.get_storyline(session, _uuid(storyline_id, kind="故事线"))
    base = _summary(session, storyline)
    links = storyline_service.chapters_of(session, storyline_id=storyline.id)
    snapshot = storyline_service.current_snapshot(session, storyline=storyline)
    snapshots = storyline_service.list_snapshots(session, storyline_id=storyline.id)
    batches = list(
        session.scalars(
            select(ArchiveBatch)
            .where(ArchiveBatch.storyline_id == storyline.id)
            .order_by(ArchiveBatch.created_at.desc())
            .limit(10)
        ).all()
    )
    return StorylineDetailOut(
        **base.model_dump(),
        chapters=[StorylineChapterOut(**item.to_dict()) for item in links],
        current_snapshot=_snapshot_out(snapshot) if snapshot is not None else None,
        snapshot_count=len(snapshots),
        batches=[
            {
                "id": str(batch.id),
                "status": batch.status,
                "base_snapshot_version": batch.base_snapshot_version,
                "applied_snapshot_version": batch.applied_snapshot_version,
                "error": batch.error,
                "created_at": batch.created_at.isoformat(),
            }
            for batch in batches
        ],
    )


@router.patch("/storylines/{storyline_id}", response_model=StorylineDetailOut)
def patch_storyline(storyline_id: str, payload: StorylinePatch, session: SessionDep) -> StorylineDetailOut:
    row = storyline_service.update_storyline(
        session,
        storyline_id=_uuid(storyline_id, kind="故事线"),
        title=payload.title,
        description=payload.description,
    )
    return detail(str(row.id), session)


@router.delete("/storylines/{storyline_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_storyline(storyline_id: str, session: SessionDep) -> None:
    storyline_service.delete_storyline(session, storyline_id=_uuid(storyline_id, kind="故事线"))


# ---------------------------------------------------------------- 章关联


@router.post("/storylines/{storyline_id}/chapters", response_model=StorylineDetailOut)
def link_chapter(storyline_id: str, payload: StorylineChapterLinkIn, session: SessionDep) -> StorylineDetailOut:
    storyline = storyline_service.get_storyline(session, _uuid(storyline_id, kind="故事线"))
    storyline_service.link_chapter(
        session,
        storyline_id=storyline.id,
        chapter_id=_uuid(payload.chapter_id, kind="章节"),
        scene_order=payload.scene_order,
        note=payload.note,
    )
    return detail(str(storyline.id), session)


@router.delete("/storylines/{storyline_id}/chapters/{chapter_id}", response_model=StorylineDetailOut)
def unlink_chapter(storyline_id: str, chapter_id: str, session: SessionDep) -> StorylineDetailOut:
    storyline = storyline_service.get_storyline(session, _uuid(storyline_id, kind="故事线"))
    storyline_service.unlink_chapter(
        session,
        storyline_id=storyline.id,
        chapter_id=_uuid(chapter_id, kind="章节"),
    )
    return detail(str(storyline.id), session)


# ---------------------------------------------------------------- 快照


@router.get("/storylines/{storyline_id}/snapshots", response_model=list[SnapshotSummaryOut])
def list_snapshots(storyline_id: str, session: SessionDep) -> list[SnapshotSummaryOut]:
    storyline = storyline_service.get_storyline(session, _uuid(storyline_id, kind="故事线"))
    rows = storyline_service.list_snapshots(session, storyline_id=storyline.id)
    return [_snapshot_summary(row) for row in rows]


@router.get("/storylines/{storyline_id}/snapshots/{version}", response_model=SnapshotOut)
def get_snapshot(storyline_id: str, version: int, session: SessionDep) -> SnapshotOut:
    storyline = storyline_service.get_storyline(session, _uuid(storyline_id, kind="故事线"))
    return _snapshot_out(storyline_service.get_snapshot(session, storyline_id=storyline.id, version=version))


# ---------------------------------------------------------------- 归档批次（M2）


@router.post(
    "/storylines/{storyline_id}/archives",
    response_model=ArchiveCreatedOut,
    status_code=status.HTTP_201_CREATED,
)
def create_archive(storyline_id: str, payload: ArchiveCreate, session: SessionDep) -> ArchiveCreatedOut:
    result = archive_service.create_batch(
        session,
        storyline_id=_uuid(storyline_id, kind="故事线"),
        message_ids=payload.message_ids,
        chapter_revisions=[item.model_dump() for item in payload.chapter_revisions],
        request_key=payload.request_key,
    )
    return ArchiveCreatedOut(
        batch_id=str(result.batch.id),
        storyline_id=str(result.batch.storyline_id),
        status=result.batch.status,
        created=result.created,
        job_id=str(result.job.id) if result.job is not None else None,
    )


@router.get("/storylines/{storyline_id}/archives", response_model=list[ArchiveBatchSummaryOut])
def list_archives(
    storyline_id: str, session: SessionDep, status_filter: str | None = Query(default=None, alias="status")
) -> list[ArchiveBatchSummaryOut]:
    storyline = storyline_service.get_storyline(session, _uuid(storyline_id, kind="故事线"))
    rows = archive_service.list_batches(session, storyline_id=storyline.id, status=status_filter)
    return [_batch_summary(row) for row in rows]


@router.get("/archive-batches/{batch_id}", response_model=ArchiveBatchOut)
def get_archive(batch_id: str, session: SessionDep) -> ArchiveBatchOut:
    batch = archive_service.get_batch(session, _uuid(batch_id, kind="归档批次"))
    return ArchiveBatchOut(**archive_service.batch_detail(session, batch))


@router.post("/archive-batches/{batch_id}/apply", response_model=ArchiveAppliedOut)
def apply_archive(batch_id: str, payload: ArchiveApplyIn, session: SessionDep) -> ArchiveAppliedOut:
    outcome = archive_service.apply_batch(
        session,
        batch_id=_uuid(batch_id, kind="归档批次"),
        decisions=[item.model_dump() for item in payload.decisions],
        note=payload.note,
        summary=payload.summary,
    )
    return ArchiveAppliedOut(
        batch_id=batch_id,
        applied_snapshot_version=outcome.snapshot.version,
        already_applied=outcome.already_applied,
        accepted=outcome.accepted,
        rejected=outcome.rejected,
        edited=outcome.edited,
    )


@router.post("/archive-batches/{batch_id}/retry", response_model=ArchiveCreatedOut)
def retry_archive(batch_id: str, session: SessionDep) -> ArchiveCreatedOut:
    result = archive_service.retry_batch(session, batch_id=_uuid(batch_id, kind="归档批次"))
    return ArchiveCreatedOut(
        batch_id=str(result.batch.id),
        storyline_id=str(result.batch.storyline_id),
        status=result.batch.status,
        created=result.created,
        job_id=str(result.job.id) if result.job is not None else None,
    )


def _batch_summary(batch: ArchiveBatch) -> ArchiveBatchSummaryOut:
    return ArchiveBatchSummaryOut(
        id=str(batch.id),
        storyline_id=str(batch.storyline_id),
        status=batch.status,
        status_label=ARCHIVE_STATUS_LABELS.get(batch.status, batch.status),
        base_snapshot_version=batch.base_snapshot_version,
        applied_snapshot_version=batch.applied_snapshot_version,
        prompt_version=batch.prompt_version,
        model_name=batch.model_name,
        error=batch.error,
        attempts=batch.attempts,
        created_at=batch.created_at.isoformat(),
        applied_at=batch.applied_at.isoformat() if batch.applied_at else None,
    )


# ---------------------------------------------------------------- 结案与长期沉淀（M4）


@router.get("/storylines/{storyline_id}/close-preview", response_model=StorylineClosePreviewOut)
def close_preview(storyline_id: str, session: SessionDep) -> StorylineClosePreviewOut:
    """结案前预览：冻结哪些内容、哪些能提成全书资产候选、哪些条目坐标已经对不上。"""
    storyline = storyline_service.get_storyline(session, _uuid(storyline_id, kind="故事线"))
    snapshot = storyline_service.current_snapshot(session, storyline=storyline)
    return StorylineClosePreviewOut(**promotion_service.close_preview(session, storyline=storyline, snapshot=snapshot))


@router.post("/storylines/{storyline_id}/close", response_model=StorylineCloseOut)
def close_storyline(storyline_id: str, payload: StorylineCloseIn, session: SessionDep) -> StorylineCloseOut:
    outcome = storyline_service.close_storyline(
        session,
        storyline_id=_uuid(storyline_id, kind="故事线"),
        note=payload.note,
        promote=payload.promote,
        promote_entry_keys=payload.entry_keys,
    )
    promotion = outcome.promotion
    promoted: dict[str, Any] | None = None
    if promotion is not None and hasattr(promotion, "created"):
        promoted = {
            "created": promotion.created,
            "versioned": promotion.versioned,
            "asset_ids": promotion.asset_ids,
            "missing_evidence": promotion.missing_evidence,
            "skipped": promotion.skipped,
        }
    snapshot = storyline_service.current_snapshot(session, storyline=outcome.storyline)
    return StorylineCloseOut(
        storyline_id=str(outcome.storyline.id),
        status=outcome.storyline.status,
        frozen_version=outcome.frozen_version,
        already_closed=outcome.already_closed,
        promoted=promoted,
        snapshot_version=snapshot.version if snapshot is not None else None,
    )


@router.post("/storylines/{storyline_id}/reopen", response_model=StorylineCloseOut)
def reopen_storyline(storyline_id: str, payload: StorylineReopenIn, session: SessionDep) -> StorylineCloseOut:
    derived = storyline_service.reopen_storyline(
        session, storyline_id=_uuid(storyline_id, kind="故事线"), note=payload.note
    )
    storyline = storyline_service.get_storyline(session, _uuid(storyline_id, kind="故事线"))
    return StorylineCloseOut(
        storyline_id=str(storyline.id),
        status=storyline.status,
        frozen_version=storyline.closed_snapshot_version or 0,
        already_closed=False,
        snapshot_version=derived.version if derived is not None else None,
    )


@router.get("/storylines/{storyline_id}/plot-check", response_model=PlotCheckOut)
def plot_check(storyline_id: str, session: SessionDep) -> PlotCheckOut:
    """章重排之后，快照里的剧情坐标是否还对得上（对不上就交作者复核）。"""
    storyline = storyline_service.get_storyline(session, _uuid(storyline_id, kind="故事线"))
    snapshot = storyline_service.current_snapshot(session, storyline=storyline)
    return PlotCheckOut(**promotion_service.plot_drift(session, storyline=storyline, snapshot=snapshot))


__all__ = ["router"]
