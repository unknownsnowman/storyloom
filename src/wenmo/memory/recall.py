"""资产召回：先精确匹配，再用词法相似度补（W3-6）。

顺序是有意的：

1. **精确命中**：实体名 / 别名出现在这次输入（或目标章节标题）里 → 一定要进上下文
2. **章节关联**：证据落在这次要写的章节里 → 也该进
3. **相似度补**：用 `pg_trgm` 的 similarity 在名字与摘要上补召回（阈值 0.3）

第 3 步在 W4 会换成向量召回（`references/` 域），但**接口不变**：
调用方只拿 `RecalledAsset` 列表，不关心是词法还是语义。

只有 `status=confirmed` 且至少一条 `valid` 证据的资产会被召回（规格硬约束）。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from wenmo.storage.models.memory import ASSET_KINDS, Asset, AssetEvidence, AssetStatus, AssetVersion

SIMILARITY_THRESHOLD = 0.3
DEFAULT_LIMIT = 12

MATCH_EXACT_NAME = "exact_name"
MATCH_ALIAS = "alias"
MATCH_CHAPTER = "chapter"
MATCH_SIMILARITY = "similarity"

_SCORE = {
    MATCH_EXACT_NAME: 3.0,
    MATCH_ALIAS: 2.5,
    MATCH_CHAPTER: 2.0,
    MATCH_SIMILARITY: 1.0,
}


@dataclass(frozen=True)
class RecalledAsset:
    asset: Asset
    version: AssetVersion | None
    matched: str
    score: float
    evidence_count: int

    def to_source(self) -> dict[str, Any]:
        return {
            "kind": "asset",
            "order": 0,
            "ref_id": str(self.asset.id),
            "label": f"{self.asset.kind}/{self.asset.name}",
            "revision": None,
            "chars": len(self.version.summary) if self.version is not None else 0,
            "tokens": 0,
            "included": True,
            "omitted_reason": None,
            "matched": self.matched,
            "score": self.score,
        }


def recall(
    session: Session,
    *,
    project_id: uuid.UUID,
    text: str,
    chapter_id: uuid.UUID | None = None,
    limit: int = DEFAULT_LIMIT,
) -> list[RecalledAsset]:
    """召回可参与写作的资产（只含已确认 + 有有效证据）。"""
    normalized = (text or "").strip()
    valid_exists = exists().where(
        AssetEvidence.asset_id == Asset.id,
        AssetEvidence.valid.is_(True),
    )
    candidates = list(
        session.scalars(
            select(Asset)
            .where(
                Asset.project_id == project_id,
                Asset.kind.in_(ASSET_KINDS),
                Asset.status == AssetStatus.confirmed,
                valid_exists,
            )
            .order_by(Asset.kind, Asset.name)
        ).all()
    )
    if not candidates:
        return []

    evidence_counts = dict(
        session.execute(
            select(AssetEvidence.asset_id, func.count())
            .where(AssetEvidence.valid.is_(True), AssetEvidence.asset_id.in_([asset.id for asset in candidates]))
            .group_by(AssetEvidence.asset_id)
        ).all()
    )
    chapter_assets = (
        set(
            session.scalars(
                select(AssetEvidence.asset_id)
                .where(AssetEvidence.chapter_id == chapter_id, AssetEvidence.valid.is_(True))
                .distinct()
            ).all()
        )
        if chapter_id is not None
        else set()
    )

    versions = {
        asset.id: session.scalars(
            select(AssetVersion).where(AssetVersion.asset_id == asset.id, AssetVersion.version == asset.current_version)
        ).first()
        for asset in candidates
    }

    results: list[RecalledAsset] = []
    for asset in candidates:
        matched = _match_kind(asset, text=normalized, chapter_assets=chapter_assets)
        if matched is None:
            similarity = _similarity(session, asset, text=normalized)
            if similarity < SIMILARITY_THRESHOLD:
                continue
            matched = MATCH_SIMILARITY
        results.append(
            RecalledAsset(
                asset=asset,
                version=versions.get(asset.id),
                matched=matched,
                score=_SCORE[matched],
                evidence_count=int(evidence_counts.get(asset.id, 0)),
            )
        )

    results.sort(key=lambda item: (-item.score, item.asset.name))
    return results[:limit]


def _match_kind(asset: Asset, *, text: str, chapter_assets: set[uuid.UUID]) -> str | None:
    if not text:
        return MATCH_CHAPTER if asset.id in chapter_assets else None
    if asset.name and asset.name in text:
        return MATCH_EXACT_NAME
    for alias in asset.aliases or []:
        if alias and alias in text:
            return MATCH_ALIAS
    if asset.id in chapter_assets:
        return MATCH_CHAPTER
    return None


def _similarity(session: Session, asset: Asset, *, text: str) -> float:
    """`pg_trgm` 相似度：拿"名字 + 当前版摘要"跟这次输入比。

    这是"语义召回"的占位实现：不需要模型，也能在作者提到相关词时补上资产。
    """
    if not text:
        return 0.0
    version = session.scalars(
        select(AssetVersion).where(AssetVersion.asset_id == asset.id, AssetVersion.version == asset.current_version)
    ).first()
    haystack = f"{asset.name} {' '.join(asset.aliases or [])} {version.summary if version else ''}"
    try:
        value = session.execute(select(func.similarity(haystack, text))).scalar()
    except Exception:
        # 没装 pg_trgm 时不该让召回整体挂掉：退化成"只做精确匹配"
        session.rollback()
        return 0.0
    return float(value or 0.0)


def render_context_block(recalled: list[RecalledAsset]) -> str:
    """把召回结果写成给模型看的一段（只给"已确认的事实"，不给候选）。"""
    if not recalled:
        return ""
    lines = ["【已确认的作品设定（只可参考，不要自行改写）】"]
    for item in recalled:
        summary = item.version.summary if item.version is not None else ""
        fields = item.version.fields if item.version is not None else {}
        detail = _format_fields(fields)
        piece = f"- {item.asset.kind}/{item.asset.name}"
        if item.asset.aliases:
            piece += f"（别名：{'、'.join(item.asset.aliases)}）"
        if summary:
            piece += f"：{summary}"
        if detail:
            piece += f" [{detail}]"
        lines.append(piece)
    return "\n".join(lines)


def _format_fields(fields: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, value in fields.items():
        if value in (None, "", [], {}):
            continue
        if isinstance(value, list):
            value = "、".join(str(item) for item in value)
        elif isinstance(value, dict):
            value = "；".join(f"{k}={v}" for k, v in value.items())
        parts.append(f"{key}={value}")
    return "；".join(parts[:6])


__all__ = [
    "DEFAULT_LIMIT",
    "MATCH_ALIAS",
    "MATCH_CHAPTER",
    "MATCH_EXACT_NAME",
    "MATCH_SIMILARITY",
    "SIMILARITY_THRESHOLD",
    "RecalledAsset",
    "recall",
    "render_context_block",
]
