"""作品资产：抽取候选、版本、证据、审核。

规则（规格 W3）：

- 抽取永远先落**候选**，绝不直接把模型输出当事实
- 同名同类型在作品内只有一个资产；第二次抽到同一个东西就加一版
- 已确认资产如果又被抽到"说法不一样"，置 `needs_review` 并把差异写进 `note`（冲突裁决入口）
- 只有"已确认 + 至少一条有效证据"的资产参与写作（`recall.py` 负责过滤）
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from wenmo.core.errors import ApiError, not_found
from wenmo.core.text import utf16_slice
from wenmo.storage.models.memory import (
    ASSET_KINDS,
    Asset,
    AssetEvidence,
    AssetKind,
    AssetStatus,
    AssetVersion,
)
from wenmo.writing import chapters as chapter_service

KIND_LABELS = {
    AssetKind.entity: "实体",
    AssetKind.relation: "关系",
    AssetKind.event: "事件",
    AssetKind.rule: "规则",
    AssetKind.foreshadow: "伏笔",
}


@dataclass(frozen=True)
class EvidenceInput:
    """一条待落库的证据（已由服务端定位好区间）。"""

    chapter_id: uuid.UUID
    revision: int
    start: int
    end: int
    excerpt_hash: str
    anchor: str = ""


@dataclass
class UpsertOutcome:
    asset: Asset
    version: AssetVersion
    created: bool
    conflict_fields: tuple[str, ...] = ()
    evidence_count: int = 0
    extras: dict[str, Any] = field(default_factory=dict)


def upsert_candidate(
    session: Session,
    *,
    project_id: uuid.UUID,
    kind: str,
    name: str,
    fields: dict[str, Any],
    summary: str = "",
    aliases: list[str] | None = None,
    evidence: list[EvidenceInput] | None = None,
    created_by: str = "agent",
) -> UpsertOutcome:
    """登记一条候选（或给已有资产加一版）。同一次抽取重复登记是幂等的。"""
    if kind not in ASSET_KINDS:
        raise ApiError(422, "ASSET_KIND_INVALID", f"不支持的资产类型：{kind}", context={"kind": kind})
    clean_name = (name or "").strip()
    if not clean_name:
        raise ApiError(422, "ASSET_NAME_EMPTY", "资产名不能为空")

    asset = session.scalars(
        select(Asset).where(Asset.project_id == project_id, Asset.kind == kind, Asset.name == clean_name)
    ).first()
    created = asset is None
    if asset is None:
        asset = Asset(
            project_id=project_id,
            kind=kind,
            name=clean_name,
            aliases=list(aliases or []),
            status=AssetStatus.candidate,
            current_version=0,
        )
        session.add(asset)
        session.flush()
    elif aliases:
        merged = sorted({*asset.aliases, *[item for item in aliases if item]})
        asset.aliases = merged

    next_version = asset.current_version + 1
    conflict_fields: tuple[str, ...] = ()
    if not created:
        previous = session.scalars(
            select(AssetVersion).where(AssetVersion.asset_id == asset.id, AssetVersion.version == asset.current_version)
        ).first()
        if previous is not None:
            conflict_fields = tuple(
                key for key, value in fields.items() if previous.fields.get(key) not in (None, value)
            )
            if previous.fields == fields and previous.summary == summary:
                # 内容一模一样：不再加版本，只补证据（重跑抽取不应产生新版本）
                added = _attach_evidence(session, asset=asset, version=previous.version, evidence=evidence or [])
                session.commit()
                session.refresh(asset)
                return UpsertOutcome(
                    asset=asset,
                    version=previous,
                    created=False,
                    conflict_fields=(),
                    evidence_count=added,
                    extras={"duplicate": True},
                )

    version = AssetVersion(
        asset_id=asset.id,
        version=next_version,
        fields=fields,
        summary=summary,
        created_by=created_by,
    )
    session.add(version)
    asset.current_version = next_version
    session.flush()

    if asset.status == AssetStatus.confirmed:
        if conflict_fields:
            asset.status = AssetStatus.needs_review
            asset.note = "新抽取与已确认说法不一致：" + "、".join(conflict_fields) + "；请裁决保留哪一版"
        else:
            asset.status = AssetStatus.needs_review
            asset.note = "正文里有新的描述，请复核"
    elif asset.status == AssetStatus.rejected:
        # 作者拒绝过的东西不再自动回到候选队列；只留版本痕迹
        asset.note = "有一条新抽取版本待作者自行决定是否恢复"

    added = _attach_evidence(session, asset=asset, version=next_version, evidence=evidence or [])
    session.commit()
    session.refresh(asset)
    session.refresh(version)
    return UpsertOutcome(
        asset=asset,
        version=version,
        created=created,
        conflict_fields=conflict_fields,
        evidence_count=added,
    )


def _attach_evidence(session: Session, *, asset: Asset, version: int, evidence: list[EvidenceInput]) -> int:
    added = 0
    for item in evidence:
        exists = session.scalars(
            select(AssetEvidence.id).where(
                AssetEvidence.asset_id == asset.id,
                AssetEvidence.chapter_id == item.chapter_id,
                AssetEvidence.start == item.start,
                AssetEvidence.end == item.end,
                AssetEvidence.excerpt_hash == item.excerpt_hash,
            )
        ).first()
        if exists is not None:
            continue
        session.add(
            AssetEvidence(
                asset_id=asset.id,
                version=version,
                chapter_id=item.chapter_id,
                revision=item.revision,
                start=item.start,
                end=item.end,
                excerpt_hash=item.excerpt_hash,
                anchor=item.anchor[:200],
                valid=True,
            )
        )
        added += 1
    session.flush()
    return added


# ---------------------------------------------------------------- 查询


def list_assets(
    session: Session,
    *,
    project_id: uuid.UUID,
    status: str | None = None,
    kind: str | None = None,
) -> list[Asset]:
    query = select(Asset).where(Asset.project_id == project_id)
    if status:
        query = query.where(Asset.status == status)
    if kind:
        query = query.where(Asset.kind == kind)
    return list(session.scalars(query.order_by(Asset.kind, Asset.name)).all())


def get_asset(session: Session, asset_id: uuid.UUID) -> Asset:
    asset = session.scalars(select(Asset).where(Asset.id == asset_id)).first()
    if asset is None:
        raise not_found("资产", asset_id)
    return asset


def current_version(session: Session, asset: Asset) -> AssetVersion | None:
    return session.scalars(
        select(AssetVersion).where(AssetVersion.asset_id == asset.id, AssetVersion.version == asset.current_version)
    ).first()


def detail(session: Session, asset: Asset) -> dict[str, Any]:
    """资产详情：全部版本 + 证据（原文按当前修订切片出来）+ 参与写作的资格。"""
    versions = list(
        session.scalars(
            select(AssetVersion).where(AssetVersion.asset_id == asset.id).order_by(AssetVersion.version.desc())
        ).all()
    )
    evidence_rows = list(
        session.scalars(
            select(AssetEvidence)
            .where(AssetEvidence.asset_id == asset.id)
            .order_by(AssetEvidence.chapter_id, AssetEvidence.start)
        ).all()
    )
    evidence_payload = []
    for row in evidence_rows:
        content = chapter_service.revision_content(session, chapter_id=row.chapter_id, revision=row.revision)
        evidence_payload.append(
            {
                "id": str(row.id),
                "chapter_id": str(row.chapter_id),
                "revision": row.revision,
                "start": row.start,
                "end": row.end,
                "valid": row.valid,
                "invalid_reason": row.invalid_reason,
                "anchor": row.anchor,
                "excerpt": utf16_slice(content, row.start, row.end),
            }
        )
    valid_evidence = [item for item in evidence_payload if item["valid"]]
    return {
        "id": str(asset.id),
        "project_id": str(asset.project_id),
        "kind": asset.kind,
        "kind_label": KIND_LABELS.get(asset.kind, asset.kind),
        "name": asset.name,
        "aliases": list(asset.aliases or []),
        "status": asset.status,
        "note": asset.note,
        "current_version": asset.current_version,
        "participates": asset.status == AssetStatus.confirmed and bool(valid_evidence),
        "created_at": asset.created_at.isoformat(),
        "updated_at": asset.updated_at.isoformat(),
        "versions": [
            {
                "version": row.version,
                "fields": row.fields,
                "summary": row.summary,
                "created_by": row.created_by,
                "created_at": row.created_at.isoformat(),
                "is_current": row.version == asset.current_version,
            }
            for row in versions
        ],
        "evidence": evidence_payload,
        "valid_evidence_count": len(valid_evidence),
    }


def review_queue(session: Session, *, project_id: uuid.UUID) -> dict[str, list[dict[str, Any]]]:
    """审核队列：按"冲突 / 待补证据 / 待审核 / 待复核"分组（界面左栏）。"""
    assets = list_assets(session, project_id=project_id)
    groups: dict[str, list[dict[str, Any]]] = {
        "conflict": [],
        "missing_evidence": [],
        "candidate": [],
        "needs_review": [],
        "confirmed": [],
    }
    counts = dict(
        session.execute(
            select(AssetEvidence.asset_id, func.count())
            .join(Asset, Asset.id == AssetEvidence.asset_id)
            .where(Asset.project_id == project_id, AssetEvidence.valid.is_(True))
            .group_by(AssetEvidence.asset_id)
        ).all()
    )
    for asset in assets:
        valid = int(counts.get(asset.id, 0))
        item = {
            "id": str(asset.id),
            "kind": asset.kind,
            "kind_label": KIND_LABELS.get(asset.kind, asset.kind),
            "name": asset.name,
            "status": asset.status,
            "note": asset.note,
            "current_version": asset.current_version,
            "valid_evidence_count": valid,
        }
        if asset.status == AssetStatus.rejected:
            continue
        if asset.status == AssetStatus.confirmed and valid == 0:
            groups["needs_review"].append(item)
        elif asset.status == AssetStatus.confirmed:
            groups["confirmed"].append(item)
        elif asset.status == AssetStatus.needs_review and "不一致" in asset.note:
            groups["conflict"].append(item)
        elif asset.status == AssetStatus.needs_review:
            groups["needs_review"].append(item)
        elif valid == 0:
            groups["missing_evidence"].append(item)
        else:
            groups["candidate"].append(item)
    return groups


# ---------------------------------------------------------------- 审核动作


def confirm(session: Session, *, asset_id: uuid.UUID, version: int | None = None) -> Asset:
    """确认（可指定确认哪一版）。没有有效证据的资产不允许确认——"无据可查即不可用"。"""
    asset = get_asset(session, asset_id)
    target = version if version is not None else asset.current_version
    row = session.scalars(
        select(AssetVersion).where(AssetVersion.asset_id == asset.id, AssetVersion.version == target)
    ).first()
    if row is None:
        raise ApiError(404, "ASSET_VERSION_NOT_FOUND", f"资产没有第 {target} 版", context={"version": target})
    valid = session.scalars(
        select(AssetEvidence.id).where(AssetEvidence.asset_id == asset.id, AssetEvidence.valid.is_(True))
    ).first()
    if valid is None:
        raise ApiError(
            409,
            "ASSET_NEEDS_EVIDENCE",
            "这条资产没有任何有效证据，不能确认（先补证据或重新定稿抽取）",
            context={"asset_id": str(asset.id)},
        )
    asset.status = AssetStatus.confirmed
    asset.current_version = target
    asset.note = ""
    session.commit()
    session.refresh(asset)
    return asset


def reject(session: Session, *, asset_id: uuid.UUID, reason: str = "") -> Asset:
    asset = get_asset(session, asset_id)
    asset.status = AssetStatus.rejected
    asset.note = reason or "作者已拒绝"
    session.commit()
    session.refresh(asset)
    return asset


def resolve_conflict(session: Session, *, asset_id: uuid.UUID, keep_version: int) -> Asset:
    """冲突裁决：保留某一版为准，清掉冲突提示并置为已确认。"""
    asset = get_asset(session, asset_id)
    row = session.scalars(
        select(AssetVersion).where(AssetVersion.asset_id == asset.id, AssetVersion.version == keep_version)
    ).first()
    if row is None:
        raise ApiError(404, "ASSET_VERSION_NOT_FOUND", f"资产没有第 {keep_version} 版")
    valid = session.scalars(
        select(AssetEvidence.id).where(
            AssetEvidence.asset_id == asset.id,
            AssetEvidence.version == keep_version,
            AssetEvidence.valid.is_(True),
        )
    ).first()
    if valid is None:
        raise ApiError(
            409,
            "ASSET_NEEDS_EVIDENCE",
            "这一版没有有效证据，不能据此裁决；请先补证据",
            context={"keep_version": keep_version},
        )
    asset.current_version = keep_version
    asset.status = AssetStatus.confirmed
    asset.note = ""
    session.commit()
    session.refresh(asset)
    return asset


def bump_to_review(session: Session, asset: Asset, *, note: str) -> Asset:
    asset.status = AssetStatus.needs_review
    asset.note = note
    session.commit()
    session.refresh(asset)
    return asset


__all__ = [
    "KIND_LABELS",
    "EvidenceInput",
    "UpsertOutcome",
    "bump_to_review",
    "confirm",
    "current_version",
    "detail",
    "get_asset",
    "list_assets",
    "reject",
    "resolve_conflict",
    "review_queue",
    "upsert_candidate",
]
