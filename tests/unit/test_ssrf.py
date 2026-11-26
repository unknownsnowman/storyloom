"""`base_url` 校验（SSRF）单测，不需要数据库、不出网。"""

from __future__ import annotations

import pytest

from wenmo.core.enums import Protocol
from wenmo.core.errors import ApiError
from wenmo.models.ssrf import validate_base_url


def _code(url: str, protocol: Protocol) -> str | None:
    try:
        validate_base_url(url, protocol=protocol)
    except ApiError as exc:
        return exc.code
    return None


@pytest.mark.parametrize(
    ("url", "protocol", "expected"),
    [
        # 云元数据 / 链路本地：两种协议都拒绝（V-22）
        ("http://169.254.169.254/latest/meta-data/", Protocol.openai, "BASE_URL_BLOCKED"),
        ("http://169.254.169.254/latest/meta-data/", Protocol.local, "BASE_URL_BLOCKED"),
        ("http://[fe80::1]/v1", Protocol.local, "BASE_URL_BLOCKED"),
        # 私网：远程厂商拒绝，本地端点放行（V-23 / V-24）
        ("http://10.0.0.1/v1", Protocol.openai, "BASE_URL_BLOCKED"),
        ("http://192.168.1.1/v1", Protocol.openai, "BASE_URL_BLOCKED"),
        ("http://172.16.0.9/v1", Protocol.openai, "BASE_URL_BLOCKED"),
        ("http://10.0.0.5:8000/v1", Protocol.local, None),
        ("http://192.168.1.50:8000/v1", Protocol.local, None),
        # 环回：远程厂商拒绝，本地端点放行（V-24）
        ("http://127.0.0.1:11434/v1", Protocol.openai, "BASE_URL_BLOCKED"),
        ("http://127.0.0.1:11434/v1", Protocol.local, None),
        ("http://[::1]:11434/v1", Protocol.openai, "BASE_URL_BLOCKED"),
        ("http://[::1]:11434/v1", Protocol.local, None),
        # 本机主机名
        ("http://localhost:11434/v1", Protocol.openai, "BASE_URL_BLOCKED"),
        ("http://localhost:11434/v1", Protocol.local, None),
        ("http://nas.local/v1", Protocol.openai, "BASE_URL_BLOCKED"),
        ("http://nas.local/v1", Protocol.local, None),
        ("http://metadata.google.internal/v1", Protocol.local, "BASE_URL_BLOCKED"),
        # 未指定 / 保留段
        ("http://0.0.0.0:8000/v1", Protocol.local, "BASE_URL_BLOCKED"),
        ("http://240.0.0.1/v1", Protocol.local, "BASE_URL_BLOCKED"),
        # 公网：两种协议都放行
        ("https://api.deepseek.com", Protocol.openai, None),
        ("https://api.deepseek.com/v1/", Protocol.openai, None),
        ("http://1.1.1.1/v1", Protocol.openai, None),
        ("http://1.1.1.1/v1", Protocol.local, None),
        # 格式非法
        ("ftp://api.deepseek.com", Protocol.openai, "BASE_URL_INVALID"),
        ("api.deepseek.com", Protocol.openai, "BASE_URL_INVALID"),
        ("http://user:pass@api.deepseek.com", Protocol.openai, "BASE_URL_INVALID"),
        ("https://api.deepseek.com/v1?x=1", Protocol.openai, "BASE_URL_INVALID"),
        ("https://api.deepseek.com/v1#frag", Protocol.openai, "BASE_URL_INVALID"),
        ("", Protocol.openai, "BASE_URL_INVALID"),
        ("http://api.deepseek.com:not-a-port/v1", Protocol.openai, "BASE_URL_INVALID"),
    ],
)
def test_validate_base_url(url: str, protocol: Protocol, expected: str | None) -> None:
    assert _code(url, protocol) == expected


def test_validate_normalizes_url() -> None:
    assert validate_base_url("  HTTPS://API.DEEPSEEK.COM/v1/  ", protocol=Protocol.openai) == (
        "https://api.deepseek.com/v1"
    )
    assert validate_base_url("http://127.0.0.1:11434/", protocol=Protocol.local) == "http://127.0.0.1:11434"


def test_resolve_path_accepts_literal_ip() -> None:
    # 连接前的解析校验：IP 字面量不需要 DNS
    assert validate_base_url("http://127.0.0.1:11434/v1", protocol=Protocol.local, resolve=True) == (
        "http://127.0.0.1:11434/v1"
    )
