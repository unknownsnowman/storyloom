"""W2 可靠运行用例：并发互斥、隐私策略、重启核对、上下文预算。

都是"会出事"的地方：同一会话两个任务、外部调用被策略拦住、
服务重启后界面不该显示"永远在生成中"、显式引用超预算要明确报错。
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.support import make_chapter, make_project, make_session
from wenmo.agent import run_log
from wenmo.agent import runs as run_service
from wenmo.jobs import runner
from wenmo.storage.models.agent import AgentRun
from wenmo.storage.session import SessionLocal
from wenmo.testing.fake_model import FakeModel


def wait_terminal(client: TestClient, run_id: str, *, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 未在 {timeout}s 内结束")


def test_only_one_active_run_per_session(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="正文。")
    session = make_session(client, project["id"], chapter_id=chapter["id"])

    fake_model.push({"delay": 1.0, "text": "慢慢写……"})
    first = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "写个开头", "request_key": uuid.uuid4().hex},
    )
    assert first.status_code == 200

    second = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "再写一个", "request_key": uuid.uuid4().hex},
    )
    assert second.status_code == 409
    assert second.json()["code"] == "SESSION_BUSY"
    assert second.json()["context"]["active_run_id"] == first.json()["run_id"]

    # 停止之后可以再发起
    client.post(f"/api/agent/runs/{first.json()['run_id']}/stop")
    wait_terminal(client, first.json()["run_id"])
    third = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "换一个开头", "request_key": uuid.uuid4().hex},
    )
    assert third.status_code == 200, third.text
    wait_terminal(client, third.json()["run_id"])


def test_stop_arriving_before_loop_start_is_honored(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """停止请求早于循环启动时必须生效。

    复现路径：登记 run（`pending`）→ 立刻停止（`stopped`）→ 才起运行线程。
    循环启动时如果无条件写 `running`，就会把 `stopped` 覆盖回去，
    于是会话一直被这次运行占着：作者再点发送只会拿到 `SESSION_BUSY`。
    """
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="正文。")
    agent_session = make_session(client, project["id"], chapter_id=chapter["id"])

    fake_model.push({"delay": 0.0, "text": "这次不该被调用"})

    with SessionLocal() as db:
        started = run_service.start_run(db, session_id=uuid.UUID(agent_session["id"]), user_text="你好")
        run_id = started.run.id
        run_service.request_stop(db, run_id)

    assert runner.start_run(run_id) is True
    assert runner.wait_for(run_id, timeout=10.0), "运行线程没有在 10s 内结束"
    assert runner.wait_until_terminal(run_id, timeout=10.0) == "stopped"

    again = client.post(
        "/api/agent/runs",
        json={"session_id": agent_session["id"], "message": "你好", "request_key": uuid.uuid4().hex},
    )
    assert again.status_code == 200, again.text
    wait_terminal(client, again.json()["run_id"])


def test_local_only_policy_blocks_external_model(
    client: TestClient,
    created_projects: list[str],
    created_credentials: list[str],
    fake_model: FakeModel,
) -> None:
    """作品「仅本地模型」：外部端点（protocol=openai）的调用在发出前被拦下。"""
    # 一个"看起来像公网"的端点：用 localhost 的协议标记区分即可
    created = client.post(
        "/api/settings/credentials",
        json={
            "label": "external",
            "base_url": "https://api.example.com/v1",
            "protocol": "openai",
            "api_key": "sk-test-external-1234",
            "models": ["external-model"],
        },
    )
    assert created.status_code == 201, created.text
    created_credentials.append(created.json()["id"])
    client.put(
        "/api/settings/model-preference",
        json={"credential_id": created.json()["id"], "model_name": "external-model"},
    )

    project = make_project(client, created_projects)
    client.patch(f"/api/projects/{project['id']}", json={"local_only": True})
    chapter = make_chapter(client, project["id"], content="正文。")
    session = make_session(client, project["id"], chapter_id=chapter["id"])

    response = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "聊聊这一章", "request_key": uuid.uuid4().hex},
    )
    assert response.status_code == 200
    run = wait_terminal(client, response.json()["run_id"])
    assert run["status"] == "failed"
    assert "LOCAL_ONLY_POLICY" in (run["note"] or "")
    # 关键：一次外部请求都没发出去
    assert fake_model.chat_requests == []

    # 策略允许本地模型：换成 local 协议就能跑
    client.patch(f"/api/projects/{project['id']}", json={"local_only": False})
    local = client.post(
        "/api/settings/credentials",
        json={
            "label": "local",
            "base_url": fake_model.base_url,
            "protocol": "local",
            "api_key": "sk-mock-only-1234abcd",
            "models": fake_model.models,
        },
    )
    created_credentials.append(local.json()["id"])
    client.put(
        "/api/settings/model-preference",
        json={"credential_id": local.json()["id"], "model_name": fake_model.models[0]},
    )
    fake_model.push({"text": "可以聊。"})
    retried = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "现在聊聊这一章", "request_key": uuid.uuid4().hex},
    )
    assert retried.status_code == 200
    assert wait_terminal(client, retried.json()["run_id"])["status"] == "finished"


def test_restart_reconciles_unfinished_runs(
    client: TestClient,
    created_projects: list[str],
) -> None:
    """服务重启后的中断核对：未结束的 run 标 interrupted 并给出待核对说明。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="正文。")
    session = make_session(client, project["id"], chapter_id=chapter["id"])

    with SessionLocal() as db:
        run = AgentRun(session_id=uuid.UUID(session["id"]), status="running", intent="discuss")
        db.add(run)
        db.commit()
        run_id = run.id

    with SessionLocal() as db:
        recovered = run_service.reconcile_interrupted_runs(db)
    assert recovered >= 1

    view = client.get(f"/api/agent/runs/{run_id}").json()
    assert view["status"] == "interrupted"
    assert "核对" in (view["note"] or "")


def test_explicit_reference_over_budget_is_rejected(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """显式引用太长：明确报 422 让作者缩小范围，而不是静默截断。"""
    project = make_project(client, created_projects)
    long_content = "雨" * 12000
    chapter = make_chapter(client, project["id"], content=long_content)
    session = make_session(client, project["id"], chapter_id=chapter["id"])

    response = client.post(
        "/api/agent/runs",
        json={
            "session_id": session["id"],
            "message": "看看这段",
            "request_key": uuid.uuid4().hex,
            "references": [{"chapter_id": chapter["id"], "revision": 1}],
        },
    )
    assert response.status_code == 422, response.text
    error = response.json()
    assert error["code"] == "REFERENCE_TOO_LONG"
    assert error["context"]["budget"] > 0
    # 没有留下一个必然失败的 run（连用户消息都不该落库）
    assert client.get(f"/api/agent/sessions/{session['id']}/messages").json() == []


def test_context_sources_are_recorded(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """进入模型的来源清单要落库：显式引用在前、近期轮次在后。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="雨夜里，他推开门。")
    session = make_session(client, project["id"], chapter_id=chapter["id"])

    fake_model.push({"text": "第一次回答。"}, {"text": "第二次回答。"})
    first = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "第一句", "request_key": uuid.uuid4().hex},
    )
    wait_terminal(client, first.json()["run_id"])

    second = client.post(
        "/api/agent/runs",
        json={
            "session_id": session["id"],
            "message": "第二句",
            "request_key": uuid.uuid4().hex,
            "references": [{"chapter_id": chapter["id"], "revision": 1, "label": "第一章"}],
        },
    )
    run = wait_terminal(client, second.json()["run_id"])
    sources = (run.get("context_sources") or {}).get("sources") or []
    kinds = [source.get("kind") for source in sources]
    assert "chapter_reference" in kinds
    assert "history_turn" in kinds
    assert sources[0]["kind"] == "chapter_reference"  # 显式引用权重最高，排在前面
    assert (run.get("context_sources") or {}).get("budget_tokens", 0) > 0


def test_events_survive_reconnect_after_terminal(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """终态之后重连：SSE 立刻把全部事件重放完并关闭（不会挂住）。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="正文。")
    session = make_session(client, project["id"], chapter_id=chapter["id"])

    fake_model.push({"text": "一句话。"})
    created = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "聊聊", "request_key": uuid.uuid4().hex},
    )
    wait_terminal(client, created.json()["run_id"])
    with SessionLocal() as db:
        total = run_log.read_events(db, uuid.UUID(created.json()["run_id"]))
    assert len(total) >= 3

    started = time.monotonic()
    events: list[dict[str, Any]] = []
    with client.stream("GET", f"/api/agent/runs/{created.json()['run_id']}/stream?after=1") as response:
        for line in response.iter_lines():
            if line.startswith("data: "):
                events.append(__import__("json").loads(line[6:]))
    assert time.monotonic() - started < 10
    assert events and events[0]["seq"] == 2
    assert events[-1]["type"] == "run.finished"
    with SessionLocal() as db:
        status = db.scalars(select(AgentRun.status).where(AgentRun.id == uuid.UUID(created.json()["run_id"]))).first()
    assert status == "finished"
