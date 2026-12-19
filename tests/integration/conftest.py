"""集成测试夹具：真实数据库 + 假模型 + HTTP 客户端。

每个用例自建数据、跑完清理：

- `created_projects`：建过的作品，结束时逐个删除（卷 / 章 / 修订 / 会话级联）
- `created_credentials`：建过的凭据，结束时删除
- `fake_model`：127.0.0.1 上的脚本化假模型
- `configured_model`：把默认模型指向假模型（省掉每个用例的样板）
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from wenmo.api.app import app
from wenmo.jobs import runner as run_runner
from wenmo.storage.models.model_config import UserCredential, UserModel
from wenmo.storage.models.writing import Project
from wenmo.storage.session import SessionLocal
from wenmo.testing.fake_model import DEFAULT_API_KEY, FakeModel


def drain_runs(timeout: float = 30.0) -> None:
    """等后台运行线程收尾再删数据。

    停止/中断的 run 已经进了终态，但线程可能还卡在模型调用里；
    这时删作品会让它写 assistant 消息时撞外键（真实踩到过）。
    超时未清干净说明有用例没等运行结束——直接失败，别让它悄悄污染下一个用例。
    """
    for run_id in run_runner.active_runs():
        finished = run_runner.wait_for(uuid.UUID(run_id), timeout=timeout)
        if not finished:
            raise RuntimeError(
                f"运行线程 {run_id} 在 {timeout:.0f}s 内没有结束：上一个用例可能没有等运行进入终态（会污染后续用例）"
            )


@pytest.fixture()
def client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
        # 用例结束后必须没有任何运行线程残留：
        # 残留线程会打到**下一个**用例的假模型上，把它的脚本吃掉（实测随机失败）
        drain_runs(timeout=60)


@pytest.fixture()
def created_projects() -> Iterator[list[str]]:
    projects: list[str] = []
    yield projects
    if not projects:
        return
    drain_runs()
    with SessionLocal() as session:
        for project_id in projects:
            session.execute(delete(Project).where(Project.id == uuid.UUID(str(project_id))))
        session.commit()


@pytest.fixture()
def created_credentials() -> Iterator[list[str]]:
    credentials: list[str] = []
    yield credentials
    if not credentials:
        return
    drain_runs()
    with SessionLocal() as session:
        ids = [uuid.UUID(str(item)) for item in credentials]
        session.execute(delete(UserModel).where(UserModel.credential_id.in_(ids)))
        session.execute(delete(UserCredential).where(UserCredential.id.in_(ids)))
        session.commit()


@pytest.fixture()
def fake_model() -> Iterator[FakeModel]:
    with FakeModel(expected_key=DEFAULT_API_KEY) as model:
        yield model


@pytest.fixture()
def configured_model(
    client: TestClient,
    fake_model: FakeModel,
    created_credentials: list[str],
) -> Iterator[dict[str, Any]]:
    """建一个指向假模型的凭据并设为默认模型。"""
    response = client.post(
        "/api/settings/credentials",
        json={
            "label": "fake",
            "base_url": fake_model.base_url,
            "protocol": "local",
            "api_key": DEFAULT_API_KEY,
            "models": fake_model.models,
        },
    )
    assert response.status_code == 201, response.text
    credential = response.json()
    created_credentials.append(credential["id"])
    previous = next((m for m in client.get("/api/settings/models").json() if m["is_default"]), None)
    preference = client.put(
        "/api/settings/model-preference",
        json={"credential_id": credential["id"], "model_name": fake_model.models[0]},
    )
    assert preference.status_code == 200, preference.text
    yield {"credential": credential, "model": fake_model.models[0]}
    if previous:
        current = client.get("/api/settings/models").json()
        if any(m["is_default"] and m["credential_id"] == credential["id"] for m in current):
            client.put("/api/settings/model-preference", json={
                "credential_id": previous["credential_id"], "model_name": previous["model_name"],
            }).raise_for_status()
