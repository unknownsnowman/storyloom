"""设置路由：厂商预设 / 凭据 / 默认模型 / 本次可选模型。

安全口径：响应**永不**包含明文密钥（只有 `has_key` 与末 4 位），
日志也只放 credential_id 与错误码。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Response, status

from wenmo.api.deps import SessionDep
from wenmo.api.schemas import (
    ConnectionTestOut,
    CredentialCreate,
    CredentialOut,
    CredentialPatch,
    ModelOptionOut,
    ModelPreferenceIn,
    PresetOut,
)
from wenmo.core.enums import Protocol
from wenmo.core.errors import ApiError
from wenmo.models import credentials as credential_service
from wenmo.models import providers
from wenmo.storage.models.model_config import UserCredential

router = APIRouter(prefix="/settings", tags=["settings"])


def _uuid(raw: str, *, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ApiError(422, "INVALID_ID", f"{kind} id 不是合法 UUID", context={"id": raw}) from exc


def _protocol(raw: str) -> Protocol:
    try:
        return Protocol(raw)
    except ValueError as exc:
        raise ApiError(422, "PROTOCOL_INVALID", "protocol 只能是 openai 或 local", context={"protocol": raw}) from exc


def credential_out(credential: UserCredential) -> CredentialOut:
    return CredentialOut(
        id=str(credential.id),
        label=credential.label,
        base_url=credential.base_url,
        protocol=credential.protocol,
        status=credential.status,
        has_key=bool(credential.cipher),
        key_hint=credential.key_hint,
        verified_at=credential.verified_at.isoformat() if credential.verified_at else None,
        last_error=credential.last_error,
        models=sorted(model.model_name for model in credential.models),
    )


@router.get("/provider-presets", response_model=list[PresetOut])
def list_presets() -> list[PresetOut]:
    """只是 UI 填充模板：只支持 OpenAI 兼容协议，厂商不是代码分支。"""
    return [
        PresetOut(
            id=preset.id,
            label=preset.label,
            base_url=preset.base_url,
            protocol=preset.protocol.value,
            default_models=[preset.default_model, *preset.models] if preset.default_model else list(preset.models),
            requires_key=preset.protocol.value != "local",
        )
        for preset in providers.list_presets()
    ]


@router.get("/credentials", response_model=list[CredentialOut])
def list_credentials(session: SessionDep) -> list[CredentialOut]:
    return [credential_out(item) for item in credential_service.list_credentials(session)]


@router.post("/credentials", response_model=CredentialOut, status_code=status.HTTP_201_CREATED)
def create_credential(payload: CredentialCreate, session: SessionDep) -> CredentialOut:
    credential = credential_service.create_credential(
        session,
        label=payload.label,
        base_url=payload.base_url,
        protocol=_protocol(payload.protocol or "openai"),
        api_key=payload.api_key,
        models=payload.models,
    )
    return credential_out(credential)


@router.patch("/credentials/{credential_id}", response_model=CredentialOut)
def update_credential(credential_id: str, payload: CredentialPatch, session: SessionDep) -> CredentialOut:
    credential = credential_service.update_credential(
        session,
        _uuid(credential_id, kind="凭据"),
        label=payload.label,
        base_url=payload.base_url,
        # PATCH 语义：没给 protocol 就是「不改」。这里曾默认成 openai，
        # 结果"只改个名字"会拿公网规则去校验本机端点，被 422 BASE_URL_BLOCKED 拦下，
        # 而且会在用户不知情时把 local 改成 openai（远程调用风险）。
        protocol=None if payload.protocol is None else _protocol(payload.protocol),
        api_key=payload.api_key,
        models=payload.models,
    )
    return credential_out(credential)


@router.delete("/credentials/{credential_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
def delete_credential(credential_id: str, session: SessionDep) -> Response:
    credential_service.delete_credential(session, _uuid(credential_id, kind="凭据"))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/credentials/{credential_id}/test", response_model=ConnectionTestOut)
def test_credential(credential_id: str, session: SessionDep) -> ConnectionTestOut:
    """连接测试：失败分成 7 类，失败时**保留表单与凭据**（只改 status/last_error）。"""
    credential_uuid = _uuid(credential_id, kind="凭据")
    result = credential_service.test_connection(session, credential_uuid)
    return ConnectionTestOut(
        ok=result.ok,
        error_code=result.error_code,
        message=result.message,
        latency_ms=result.latency_ms,
        models=result.models,
    )


@router.put("/model-preference", response_model=ModelOptionOut)
def set_model_preference(payload: ModelPreferenceIn, session: SessionDep) -> ModelOptionOut:
    row = credential_service.set_model_preference(
        session,
        credential_id=_uuid(payload.credential_id, kind="凭据"),
        model_name=payload.model_name,
    )
    credential = credential_service.get_credential(session, row.credential_id)
    return ModelOptionOut(
        credential_id=str(credential.id),
        credential_label=credential.label,
        model_name=row.model_name,
        is_default=True,
        protocol=credential.protocol,
    )


@router.get("/models", response_model=list[ModelOptionOut])
def list_models(session: SessionDep) -> list[ModelOptionOut]:
    return [ModelOptionOut(**item) for item in credential_service.public_models(session)]


__all__ = ["credential_out", "router"]
