"""记忆域：作品资产（实体/关系/事件/规则/伏笔）、版本、证据、交接快照。

三条硬约束（对应 W3 验收）：

1. **只有已确认且证据有效的资产参与写作**：`status=confirmed` 且至少一条
   `asset_evidence.valid=true`，缺一不进上下文
2. **证据锚点由服务端定位**：模型只给 ≤40 字连续锚点原文，服务端在正文里定位，
   存 `(chapter_id, revision, start, end, excerpt_hash)`；区间按 **UTF-16** 计
3. **重新定稿会重验证据**：正文变了，旧区间可能不再指向原句 →
   重验失败的证据置 `valid=false`；一个资产失去全部有效证据 → `needs_review`

`status` 取值：`candidate`（待审）/ `confirmed`（已确认）/ `rejected`（已拒绝）/
`needs_review`（待复核，通常是证据失效或与现有资产冲突）。
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from wenmo.storage.base import Base


class AssetKind:
    entity = "entity"
    relation = "relation"
    event = "event"
    rule = "rule"
    foreshadow = "foreshadow"


ASSET_KINDS = (AssetKind.entity, AssetKind.relation, AssetKind.event, AssetKind.rule, AssetKind.foreshadow)


class AssetStatus:
    candidate = "candidate"
    confirmed = "confirmed"
    rejected = "rejected"
    needs_review = "needs_review"


class Asset(Base):
    """作品级资产。同名同类型在作品内唯一，抽取第二次会走"新版本"而不是重复建档。"""

    __tablename__ = "assets"
    __table_args__ = (
        UniqueConstraint("project_id", "kind", "name", name="uq_assets_project_kind_name"),
        Index("ix_assets_project_id", "project_id"),
        Index("ix_assets_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    aliases: Mapped[list[str]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'candidate'"))
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    # 冲突/待复核的原因，直接给人看（"与已确认资产《沈砚》的年龄不一致"）
    note: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    versions: Mapped[list[AssetVersion]] = relationship(
        back_populates="asset", cascade="all, delete-orphan", order_by="AssetVersion.version"
    )
    evidence: Mapped[list[AssetEvidence]] = relationship(
        back_populates="asset", cascade="all, delete-orphan", order_by="AssetEvidence.created_at"
    )


class AssetVersion(Base):
    """资产内容的一版。审核通过的是"某一版"，不是"这个资产现在大概是什么"。"""

    __tablename__ = "asset_versions"
    __table_args__ = (UniqueConstraint("asset_id", "version", name="uq_asset_versions_asset_version"),)

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("assets.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    summary: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_by: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'agent'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    asset: Mapped[Asset] = relationship(back_populates="versions")


class AssetEvidence(Base):
    """证据：来自哪一章哪一版正文的哪一段（UTF-16 区间 + 摘录哈希）。"""

    __tablename__ = "asset_evidence"
    __table_args__ = (
        Index("ix_asset_evidence_asset_id", "asset_id"),
        Index("ix_asset_evidence_chapter_id", "chapter_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    asset_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("assets.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    chapter_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("chapters.id", ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    start: Mapped[int] = mapped_column(Integer, nullable=False)
    end: Mapped[int] = mapped_column(Integer, nullable=False)
    excerpt_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    anchor: Mapped[str] = mapped_column(String(200), nullable=False, server_default=text("''"))
    valid: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    invalid_reason: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    asset: Mapped[Asset] = relationship(back_populates="evidence")


class Handoff(Base):
    """交接快照：把一次会话"到哪儿了"写成一段可审阅的文字，交给新会话。

    有意**不**携带写入授权：交接只传递上下文，不传递"允许改正文"。
    `removed_at` 非空表示作者把它移除了（不物理删，便于回看"当时交接过什么"）。
    """

    __tablename__ = "handoffs"
    __table_args__ = (Index("ix_handoffs_project_id", "project_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False
    )
    from_session_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("agent_sessions.id", ondelete="SET NULL"), nullable=True
    )
    upto_run_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False, server_default=text("''"))
    summary: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


__all__ = [
    "ASSET_KINDS",
    "Asset",
    "AssetEvidence",
    "AssetKind",
    "AssetStatus",
    "AssetVersion",
    "Handoff",
]
