"""迁移 002：模型凭据与模型清单。

设计要点（决策 D19/D20/D26）：

- `cipher` 存 **AES-256-GCM 密文**（base64：nonce ‖ ciphertext+tag），**永不存明文**
- `key_hint` 只存末 4 位，用于回显"哪个 key"（D20：永不回显完整 key）
- `key_version` 是 D26 的主密钥轮换预留：V1 恒为 1
- `status` / `verified_at` / `last_error` 记录最近一次连接测试结果（F5、F10）
- `user_models.is_default` 是"全局默认模型"的落点；`resolve_model()` 只读它
"""

from __future__ import annotations

import uuid
from datetime import datetime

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
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from wenmo.core.enums import LOCAL_USER_ID, CredentialStatus, Protocol
from wenmo.storage.base import Base


class UserCredential(Base):
    __tablename__ = "user_credentials"
    __table_args__ = (Index("ix_user_credentials_user_id", "user_id"),)

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # 迭代 1 单用户；接账号体系后改成外键
    user_id: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text(f"'{LOCAL_USER_ID}'"))
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    # openai | local（见 wenmo/core/enums.py 与 wenmo/services/ssrf.py）
    protocol: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text(f"'{Protocol.openai.value}'"))
    # base64(nonce ‖ ciphertext)；NULL 表示该端点不需要 key（如本机 Ollama）
    cipher: Mapped[str | None] = mapped_column(Text, nullable=True)
    key_hint: Mapped[str | None] = mapped_column(String(8), nullable=True)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text(f"'{CredentialStatus.unverified.value}'")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 只放错误码与简短说明，绝不放响应体或 key（V-21）
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    models: Mapped[list[UserModel]] = relationship(
        back_populates="credential",
        cascade="all, delete-orphan",
        order_by="UserModel.model_name",
    )


class UserModel(Base):
    __tablename__ = "user_models"
    __table_args__ = (
        UniqueConstraint("credential_id", "model_name", name="uq_user_models_credential_model"),
        Index("ix_user_models_credential_id", "credential_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    credential_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), ForeignKey("user_credentials.id", ondelete="CASCADE"), nullable=False
    )
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    # 全局默认模型：同一用户至多一条为 true（由服务层保证）
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    credential: Mapped[UserCredential] = relationship(back_populates="models")


__all__ = ["UserCredential", "UserModel"]
