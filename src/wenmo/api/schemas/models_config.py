"""模型域请求/响应模型（凭据 / 预设 / 默认模型 / 本次选择）。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CredentialCreate(StrictModel):
    label: str = Field(min_length=1, max_length=80)
    base_url: str = Field(min_length=1)
    protocol: str = "openai"
    api_key: str | None = None
    models: list[str] | None = None


class CredentialPatch(StrictModel):
    label: str | None = Field(default=None, min_length=1, max_length=80)
    base_url: str | None = None
    protocol: str | None = None
    # 缺省或 null = 不改；"" = 清除
    api_key: str | None = None
    models: list[str] | None = None


class CredentialOut(BaseModel):
    """凭据只回显"有没有 key"和末 4 位（**永不回显明文**）。"""

    id: str
    label: str
    base_url: str
    protocol: str
    status: str
    has_key: bool
    key_hint: str | None = None
    verified_at: str | None = None
    last_error: str | None = None
    models: list[str] = []


class PresetOut(BaseModel):
    id: str
    label: str
    base_url: str
    protocol: str
    default_models: list[str]
    requires_key: bool


class ConnectionTestOut(BaseModel):
    ok: bool
    error_code: str | None = None
    message: str
    latency_ms: int
    models: list[str] = []


class ModelPreferenceIn(StrictModel):
    credential_id: str
    model_name: str = Field(min_length=1, max_length=120)


class ModelOptionOut(BaseModel):
    credential_id: str
    credential_label: str
    model_name: str
    is_default: bool
    protocol: str
