"""最小烟雾测试：应用可导入、健康检查可用。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from wenmo.api.app import app

client = TestClient(app)


def test_healthz() -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["env"] == "test"
