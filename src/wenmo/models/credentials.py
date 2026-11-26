"""凭据服务：加密存储、连接测试、默认模型。

安全红线（V-20 / V-21）：

- 明文 key **只**在 `create/update` 的入参与 `test_connection` 的一瞬间存在；
  入库一律 AES-256-GCM（`wenmo.core.crypto`），出参一律只给 `has_key` + `key_hint`
- 日志、`last_error`、错误响应里**都不出现** key；`last_error` 只放错误码与 HTTP 状态
- 连接失败**绝不静默回退**到别的凭据（D21）

失败分类（F10）：`unauthorized` / `rate_limited` / `server_error` / `http_error` /
`timeout` / `network_error` / `invalid_response`，前端据此给不同提示。
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from wenmo.core.crypto import KEY_VERSION, SecretDecryptionError, decrypt_secret, encrypt_secret, key_hint
from wenmo.core.enums import LOCAL_USER_ID, CredentialStatus, Protocol, TaskKind
from wenmo.core.errors import credential_unreadable, model_not_configured, not_found
from wenmo.models.ssrf import validate_base_url
from wenmo.storage.models.model_config import UserCredential, UserModel

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SECONDS = 10.0

# 错误分类（F10）
ERROR_UNAUTHORIZED = "unauthorized"
ERROR_RATE_LIMITED = "rate_limited"
ERROR_SERVER = "server_error"
ERROR_HTTP = "http_error"
ERROR_TIMEOUT = "timeout"
ERROR_NETWORK = "network_error"
ERROR_INVALID_RESPONSE = "invalid_response"


@dataclass(frozen=True)
class TestResult:
    ok: bool
    error_code: str | None
    message: str
    latency_ms: int
    models: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ResolvedModel:
    """`resolve_model()` 的返回值。`api_key` 加了 `repr=False`，误打日志时不会泄出来。"""

    credential_id: uuid.UUID
    credential_label: str
    base_url: str
    protocol: Protocol
    model_name: str
    api_key: str | None = field(default=None, repr=False)
    key_version: int = KEY_VERSION


# ---------------------------------------------------------------- 查询


def list_credentials(session: Session, *, user_id: str = LOCAL_USER_ID) -> list[UserCredential]:
    return list(
        session.scalars(
            select(UserCredential)
            .where(UserCredential.user_id == user_id)
            .order_by(UserCredential.created_at, UserCredential.id)
        ).all()
    )


def get_credential(session: Session, credential_id: uuid.UUID, *, user_id: str = LOCAL_USER_ID) -> UserCredential:
    credential = session.scalars(
        select(UserCredential).where(UserCredential.id == credential_id, UserCredential.user_id == user_id)
    ).first()
    if credential is None:
        raise not_found("凭据", credential_id)
    return credential


# ---------------------------------------------------------------- 写入


def create_credential(
    session: Session,
    *,
    label: str,
    base_url: str,
    protocol: Protocol = Protocol.openai,
    api_key: str | None = None,
    models: list[str] | None = None,
    user_id: str = LOCAL_USER_ID,
) -> UserCredential:
    normalized_url = validate_base_url(base_url, protocol=protocol)
    credential = UserCredential(
        user_id=user_id,
        label=label.strip(),
        base_url=normalized_url,
        protocol=protocol.value,
        status=CredentialStatus.unverified.value,
    )
    _apply_api_key(credential, api_key, user_id=user_id)
    session.add(credential)
    session.flush()
    _replace_models(session, credential, models or [])
    session.commit()
    session.refresh(credential)
    return credential


def update_credential(
    session: Session,
    credential_id: uuid.UUID,
    *,
    label: str | None = None,
    base_url: str | None = None,
    protocol: Protocol | None = None,
    api_key: str | None = None,
    models: list[str] | None = None,
    user_id: str = LOCAL_USER_ID,
) -> UserCredential:
    """PATCH 语义：`None` = 不修改；`api_key=""` = 清除 key（本地端点）。"""
    credential = get_credential(session, credential_id, user_id=user_id)
    effective_protocol = protocol or Protocol(credential.protocol)

    changed_address = False
    if protocol is not None and protocol.value != credential.protocol:
        credential.protocol = protocol.value
        changed_address = True
    if base_url is not None or changed_address:
        raw_url = base_url if base_url is not None else credential.base_url
        normalized = validate_base_url(raw_url, protocol=effective_protocol)
        if normalized != credential.base_url:
            credential.base_url = normalized
            changed_address = True

    if label is not None:
        credential.label = label.strip()
    if api_key is not None:
        _apply_api_key(credential, api_key, user_id=user_id)
        changed_address = True  # key 变了，之前的已验证状态作废
    if models is not None:
        _replace_models(session, credential, models)

    if changed_address:
        credential.status = CredentialStatus.unverified.value
        credential.verified_at = None
        credential.last_error = None

    session.commit()
    session.refresh(credential)
    return credential


def delete_credential(session: Session, credential_id: uuid.UUID, *, user_id: str = LOCAL_USER_ID) -> None:
    """删除凭据（级联删模型）。之后 `resolve_model()` 会抛 `MODEL_NOT_CONFIGURED`（V-25）。"""
    credential = get_credential(session, credential_id, user_id=user_id)
    session.delete(credential)
    session.commit()
    logger.info("credential deleted: %s", credential_id)


def _apply_api_key(credential: UserCredential, api_key: str | None, *, user_id: str) -> None:
    value = (api_key or "").strip()
    if not value:
        credential.cipher = None
        credential.key_hint = None
        credential.key_version = KEY_VERSION
        return
    credential.cipher = encrypt_secret(value, user_id=user_id, key_version=KEY_VERSION)
    credential.key_hint = key_hint(value)
    credential.key_version = KEY_VERSION


def _replace_models(session: Session, credential: UserCredential, model_names: list[str]) -> None:
    wanted: list[str] = []
    for name in model_names:
        cleaned = name.strip()
        if cleaned and cleaned not in wanted:
            wanted.append(cleaned)

    existing = {model.model_name: model for model in credential.models}
    for name, model in existing.items():
        if name not in wanted:
            session.delete(model)
    for name in wanted:
        if name not in existing:
            session.add(UserModel(credential_id=credential.id, model_name=name))
    session.flush()


def reveal_api_key(credential: UserCredential) -> str | None:
    """解密取明文。**只允许服务内部调用**（连接测试 / 后续模型调用），绝不进响应。"""
    if credential.cipher is None:
        return None
    try:
        return decrypt_secret(credential.cipher, user_id=credential.user_id, key_version=credential.key_version)
    except SecretDecryptionError as exc:
        raise credential_unreadable() from exc


# ---------------------------------------------------------------- 连接测试（F5 / F10）


def test_connection(
    session: Session,
    credential_id: uuid.UUID,
    *,
    user_id: str = LOCAL_USER_ID,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> TestResult:
    """调 `GET {base_url}/models`（OpenAI 兼容），把结果写回 `status/verified_at/last_error`。"""
    credential = get_credential(session, credential_id, user_id=user_id)
    api_key = reveal_api_key(credential)
    # 连接前再校验一次并解析域名：堵住"公网域名指向 127.0.0.1"的绕过
    protocol = Protocol(credential.protocol)
    normalized = validate_base_url(credential.base_url, protocol=protocol, resolve=True)

    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    result = _probe(f"{normalized}/models", headers=headers, timeout=timeout)

    if result.ok:
        credential.status = CredentialStatus.verified.value
        credential.verified_at = _now()
        credential.last_error = None
    else:
        credential.status = CredentialStatus.failed.value
        credential.last_error = (f"{result.error_code}: {result.message}")[:500]

    session.commit()
    session.refresh(credential)
    logger.info(
        "credential test %s → %s%s",
        credential_id,
        "ok" if result.ok else "failed",
        "" if result.ok else f" ({result.error_code})",
    )
    return result


def _probe(url: str, *, headers: dict[str, str], timeout: float) -> TestResult:
    started = time.perf_counter()
    try:
        with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            response = client.get(url, headers=headers)
    except httpx.TimeoutException:
        return _failure(ERROR_TIMEOUT, "连接超时", started)
    except httpx.HTTPError as exc:
        # 只报异常类型，不报请求头（避免任何凭据进日志/响应）
        return _failure(ERROR_NETWORK, f"网络错误（{type(exc).__name__}）", started)

    status = response.status_code
    if status in (401, 403):
        return _failure(ERROR_UNAUTHORIZED, f"鉴权失败（HTTP {status}）", started)
    if status == 429:
        return _failure(ERROR_RATE_LIMITED, f"被限流（HTTP {status}）", started)
    if status >= 500:
        return _failure(ERROR_SERVER, f"服务端错误（HTTP {status}）", started)
    if status >= 400:
        return _failure(ERROR_HTTP, f"HTTP {status}", started)

    models = _extract_models(response)
    if models is None:
        return _failure(ERROR_INVALID_RESPONSE, "响应不是预期的 OpenAI 兼容格式", started)
    latency = int((time.perf_counter() - started) * 1000)
    return TestResult(
        ok=True,
        error_code=None,
        message=f"连接成功，发现 {len(models)} 个模型",
        latency_ms=latency,
        models=models,
    )


def _failure(error_code: str, message: str, started: float) -> TestResult:
    latency = int((time.perf_counter() - started) * 1000)
    return TestResult(ok=False, error_code=error_code, message=message, latency_ms=latency)


def _extract_models(response: httpx.Response) -> list[str] | None:
    """兼容 OpenAI（`data[].id`）与 Ollama（`models[].name`）两种返回。"""
    try:
        body: Any = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    for key, field_name in (("data", "id"), ("models", "name"), ("models", "model")):
        items = body.get(key)
        if isinstance(items, list):
            names = [
                str(item[field_name])
                for item in items
                if isinstance(item, dict) and isinstance(item.get(field_name), str)
            ]
            return names
    return None


def _now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------- 默认模型（F7 / F15）


def set_model_preference(
    session: Session,
    *,
    credential_id: uuid.UUID,
    model_name: str,
    user_id: str = LOCAL_USER_ID,
) -> UserModel:
    credential = get_credential(session, credential_id, user_id=user_id)
    # 同一用户只保留一条默认
    user_credential_ids = select(UserCredential.id).where(UserCredential.user_id == user_id)
    session.execute(update(UserModel).where(UserModel.credential_id.in_(user_credential_ids)).values(is_default=False))

    row = session.scalars(
        select(UserModel).where(UserModel.credential_id == credential.id, UserModel.model_name == model_name.strip())
    ).first()
    if row is None:
        row = UserModel(credential_id=credential.id, model_name=model_name.strip())
        session.add(row)
    row.is_default = True
    session.commit()
    session.refresh(row)
    return row


def resolve_model(
    session: Session,
    *,
    task: TaskKind | None = None,
    user_id: str = LOCAL_USER_ID,
    model_name: str | None = None,
    credential_id: uuid.UUID | None = None,
) -> ResolvedModel:
    """唯一模型解析入口（W1「单一解析入口」）。

    优先级：

    1. `credential_id` + `model_name` 都给了 → 用**本次临时选择**（不改默认）
    2. 只给 `model_name` → 在默认凭据里找同名模型，找不到就用默认凭据的同名模型
    3. 都不给 → 用户设定的默认模型

    没有可用模型 → `409 MODEL_NOT_CONFIGURED`，**绝不回退**到平台默认。
    """
    if credential_id is not None:
        credential = get_credential(session, credential_id, user_id=user_id)
        chosen = model_name or _first_model_name(session, credential.id)
        if chosen is None:
            raise model_not_configured("这个凭据下还没有登记模型名，请先在设置里填写")
        return _resolved(credential, chosen)

    default_row = session.scalars(
        select(UserModel)
        .join(UserCredential, UserModel.credential_id == UserCredential.id)
        .where(UserCredential.user_id == user_id, UserModel.is_default.is_(True))
        .order_by(UserModel.created_at)
    ).first()
    if default_row is None:
        raise model_not_configured()
    if model_name:
        wanted = model_name.strip()
        if wanted != default_row.model_name:
            same_name = session.scalars(
                select(UserModel).where(
                    UserModel.credential_id == default_row.credential_id, UserModel.model_name == wanted
                )
            ).first()
            if same_name is not None:
                return _resolved(default_row.credential, same_name.model_name)
    return _resolved(default_row.credential, default_row.model_name)


def _resolved(credential: UserCredential, model_name: str) -> ResolvedModel:
    return ResolvedModel(
        credential_id=credential.id,
        credential_label=credential.label,
        base_url=credential.base_url,
        protocol=Protocol(credential.protocol),
        model_name=model_name,
        api_key=reveal_api_key(credential),
    )


def _first_model_name(session: Session, credential_id: uuid.UUID) -> str | None:
    row = session.scalars(
        select(UserModel).where(UserModel.credential_id == credential_id).order_by(UserModel.created_at)
    ).first()
    return row.model_name if row is not None else None


def public_models(session: Session, *, user_id: str = LOCAL_USER_ID) -> list[dict[str, object]]:
    """给"本次临时选择"用的模型清单（只列名字与所属凭据，不含任何密钥）。"""
    rows = session.scalars(
        select(UserModel)
        .join(UserCredential, UserModel.credential_id == UserCredential.id)
        .where(UserCredential.user_id == user_id)
        .order_by(UserCredential.created_at, UserModel.created_at)
    ).all()
    return [
        {
            "credential_id": str(row.credential_id),
            "credential_label": row.credential.label,
            "model_name": row.model_name,
            "is_default": row.is_default,
            "protocol": row.credential.protocol,
        }
        for row in rows
    ]


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "ResolvedModel",
    "TestResult",
    "create_credential",
    "delete_credential",
    "get_credential",
    "list_credentials",
    "public_models",
    "resolve_model",
    "reveal_api_key",
    "set_model_preference",
    "test_connection",
    "update_credential",
]
