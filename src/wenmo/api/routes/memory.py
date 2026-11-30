"""记忆域路由：资产审核队列 / 资产详情与裁决 / 交接快照。

界面上的"资产审核"三栏（队列 / 字段 / 证据）与"从此处继续"都打这里。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Query

from wenmo.api.deps import SessionDep
from wenmo.api.schemas.memory import (
    AssetConfirmIn,
    AssetDeletedOut,
    AssetDetailOut,
    AssetEditIn,
    AssetRejectIn,
    AssetResolveIn,
    AssetSummaryOut,
    HandoffAttachIn,
    HandoffCreate,
    HandoffOut,
    HandoffPreviewIn,
    HandoffPreviewOut,
    ReviewQueueOut,
)
from wenmo.core.errors import ApiError
from wenmo.memory import assets as asset_service
from wenmo.memory import handoff as handoff_service
from wenmo.storage.models.memory import Asset, AssetStatus, Handoff

router = APIRouter(tags=["memory"])


def _uuid(raw: str, *, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ApiError(422, "INVALID_ID", f"{kind} id 不是合法 UUID", context={"id": raw}) from exc


def _summary(asset: Asset, *, valid_evidence: int = 0) -> AssetSummaryOut:
    return AssetSummaryOut(
        id=str(asset.id),
        kind=asset.kind,
        kind_label=asset_service.KIND_LABELS.get(asset.kind, asset.kind),
        name=asset.name,
        aliases=list(asset.aliases or []),
        status=asset.status,
        note=asset.note,
        current_version=asset.current_version,
        valid_evidence_count=valid_evidence,
        participates=asset.status == AssetStatus.confirmed and valid_evidence > 0,
        updated_at=asset.updated_at.isoformat(),
    )


def _handoff_out(handoff: Handoff) -> HandoffOut:
    return HandoffOut(
        id=str(handoff.id),
        project_id=str(handoff.project_id),
        from_session_id=str(handoff.from_session_id) if handoff.from_session_id else None,
        upto_run_id=str(handoff.upto_run_id) if handoff.upto_run_id else None,
        title=handoff.title,
        summary=handoff.summary,
        created_at=handoff.created_at.isoformat(),
        removed_at=handoff.removed_at.isoformat() if handoff.removed_at else None,
    )


# ---------------------------------------------------------------- 资产


@router.get("/projects/{project_id}/assets", response_model=list[AssetSummaryOut])
def list_assets(
    project_id: str,
    session: SessionDep,
    status: str | None = Query(default=None),
    kind: str | None = Query(default=None),
) -> list[AssetSummaryOut]:
    rows = asset_service.list_assets(session, project_id=_uuid(project_id, kind="作品"), status=status, kind=kind)
    return [_summary(asset) for asset in rows]


@router.get("/projects/{project_id}/assets/queue", response_model=ReviewQueueOut)
def review_queue(project_id: str, session: SessionDep) -> ReviewQueueOut:
    groups = asset_service.review_queue(session, project_id=_uuid(project_id, kind="作品"))
    return ReviewQueueOut(**{name: [AssetSummaryOut(**item) for item in items] for name, items in groups.items()})


@router.get("/assets/{asset_id}", response_model=AssetDetailOut)
def get_asset(asset_id: str, session: SessionDep) -> AssetDetailOut:
    asset = asset_service.get_asset(session, _uuid(asset_id, kind="资产"))
    return AssetDetailOut(**asset_service.detail(session, asset))


@router.patch("/assets/{asset_id}", response_model=AssetDetailOut)
def edit_asset(asset_id: str, payload: AssetEditIn, session: SessionDep) -> AssetDetailOut:
    asset = asset_service.edit_asset(session, asset_id=_uuid(asset_id, kind="资产"), **payload.model_dump())
    return AssetDetailOut(**asset_service.detail(session, asset))


@router.post("/assets/{asset_id}/confirm", response_model=AssetDetailOut)
def confirm_asset(asset_id: str, payload: AssetConfirmIn, session: SessionDep) -> AssetDetailOut:
    asset = asset_service.confirm(session, asset_id=_uuid(asset_id, kind="资产"), version=payload.version)
    return AssetDetailOut(**asset_service.detail(session, asset))


@router.post("/assets/{asset_id}/reject", response_model=AssetDeletedOut)
def reject_asset(asset_id: str, session: SessionDep, _payload: AssetRejectIn | None = None) -> AssetDeletedOut:
    identifier = _uuid(asset_id, kind="资产")
    asset_service.reject(session, asset_id=identifier)
    return AssetDeletedOut(id=str(identifier))


@router.post("/assets/{asset_id}/resolve-conflict", response_model=AssetDetailOut)
def resolve_asset_conflict(asset_id: str, payload: AssetResolveIn, session: SessionDep) -> AssetDetailOut:
    asset = asset_service.resolve_conflict(
        session, asset_id=_uuid(asset_id, kind="资产"), keep_version=payload.keep_version
    )
    return AssetDetailOut(**asset_service.detail(session, asset))


# ---------------------------------------------------------------- 交接


@router.post("/handoffs/preview", response_model=HandoffPreviewOut)
def preview_handoff(payload: HandoffPreviewIn, session: SessionDep) -> HandoffPreviewOut:
    draft = handoff_service.auto_summary(session, session_id=_uuid(payload.session_id, kind="会话"))
    return HandoffPreviewOut(summary=draft.text, turns=draft.turns)


@router.post("/handoffs", response_model=HandoffOut, status_code=201)
def create_handoff(payload: HandoffCreate, session: SessionDep) -> HandoffOut:
    handoff = handoff_service.create(
        session,
        project_id=_uuid(payload.project_id, kind="作品"),
        from_session_id=_uuid(payload.from_session_id, kind="会话") if payload.from_session_id else None,
        summary=payload.summary,
        title=payload.title,
    )
    return _handoff_out(handoff)


@router.get("/projects/{project_id}/handoffs", response_model=list[HandoffOut])
def list_handoffs(
    project_id: str, session: SessionDep, include_removed: bool = Query(default=False)
) -> list[HandoffOut]:
    rows = handoff_service.list_handoffs(
        session, project_id=_uuid(project_id, kind="作品"), include_removed=include_removed
    )
    return [_handoff_out(row) for row in rows]


@router.delete("/handoffs/{handoff_id}", response_model=HandoffOut)
def remove_handoff(handoff_id: str, session: SessionDep) -> HandoffOut:
    return _handoff_out(handoff_service.remove(session, handoff_id=_uuid(handoff_id, kind="交接")))


@router.post("/agent/sessions/{session_id}/handoff", response_model=HandoffOut)
def attach_handoff(session_id: str, payload: HandoffAttachIn, session: SessionDep) -> HandoffOut:
    agent_session = handoff_service.attach_to_session(
        session,
        session_id=_uuid(session_id, kind="会话"),
        handoff_id=_uuid(payload.handoff_id, kind="交接"),
    )
    assert agent_session.handoff_id is not None  # attach 之后必然有值
    return _handoff_out(handoff_service.get(session, agent_session.handoff_id))


__all__ = ["router"]
