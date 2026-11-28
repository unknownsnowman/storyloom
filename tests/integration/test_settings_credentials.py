"""凭据 PATCH 语义的回归用例（协议不因"只改名字"被悄悄改写）。

背景：Electron 侧的契约测试打到真后端时发现，`PATCH /api/settings/credentials/{id}`
在省略 `protocol` 时会把它默认成 `openai`，于是
1. 本机端点（`protocol=local` + 环回 base_url）被拿公网规则校验 → `422 BASE_URL_BLOCKED`
2. 即使校验通过，也会把 `local` 静默改成 `openai`（悄悄允许外网调用）

PATCH 的正确语义是「`None` = 不改」，这条用例守住它。
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from tests.integration.support import make_project


def _create_local_credential(client: TestClient, created_credentials: list[str]) -> dict[str, Any]:
    response = client.post(
        "/api/settings/credentials",
        json={
            "label": "本机端点",
            "base_url": "http://127.0.0.1:11434/v1",
            "protocol": "local",
            "api_key": "sk-local-1234",
            "models": ["qwen2.5"],
        },
    )
    assert response.status_code == 201, response.text
    credential = response.json()
    created_credentials.append(credential["id"])
    return credential


def test_patch_credential_label_does_not_touch_protocol(client: TestClient, created_credentials: list[str]) -> None:
    created = _create_local_credential(client, created_credentials)
    assert created["protocol"] == "local"

    patched = client.patch(f"/api/settings/credentials/{created['id']}", json={"label": "改个名字"})
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["label"] == "改个名字"
    assert body["protocol"] == "local", "PATCH 没给 protocol 时不能把它改成 openai"
    assert body["base_url"] == "http://127.0.0.1:11434/v1"


def test_patch_credential_can_switch_protocol_explicitly(client: TestClient, created_credentials: list[str]) -> None:
    created = _create_local_credential(client, created_credentials)

    # 显式改成 openai，但 base_url 还是环回 → 必须被拦（不能靠改协议绕开 SSRF 分级）
    blocked = client.patch(f"/api/settings/credentials/{created['id']}", json={"protocol": "openai"})
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "BASE_URL_BLOCKED"

    # 显式改协议 + 换公网地址 → 允许
    switched = client.patch(
        f"/api/settings/credentials/{created['id']}",
        json={"protocol": "openai", "base_url": "https://api.example.com/v1"},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["protocol"] == "openai"
    assert switched.json()["base_url"] == "https://api.example.com/v1"


def test_patch_credential_empty_body_is_noop(client: TestClient, created_credentials: list[str]) -> None:
    created = _create_local_credential(client, created_credentials)
    assert created["protocol"] == "local"
    patched = client.patch(f"/api/settings/credentials/{created['id']}", json={})
    assert patched.status_code == 200, patched.text
    assert patched.json()["protocol"] == "local"
    assert patched.json()["label"] == "本机端点"


def test_project_patch_local_only_still_works(client: TestClient, created_projects: list[str]) -> None:
    """顺带守住 Electron 设置页用的那条动作：作品级「仅本地模型」开关。"""
    project = make_project(client, created_projects)
    patched = client.patch(f"/api/projects/{project['id']}", json={"local_only": True})
    assert patched.status_code == 200, patched.text
    assert patched.json()["local_only"] is True
    again = client.patch(f"/api/projects/{project['id']}", json={"local_only": False})
    assert again.json()["local_only"] is False
