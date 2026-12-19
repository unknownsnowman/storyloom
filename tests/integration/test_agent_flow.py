"""W1/W2 运行链路端到端用例：提议改稿、授权拒绝、幂等、停止、确认、重连。

全程使用本地假模型（`wenmo.testing.fake_model`），不出网。
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.integration.support import make_chapter, make_project, make_session
from wenmo.agent.events import EventType, validate_event_order
from wenmo.testing.fake_model import FakeModel


def make_write_session(client: TestClient, project_id: str, chapter_id: str) -> dict[str, Any]:
    """建会话并**显式**把写入目标设为这一章。

    写正文的请求必须有显式目标（不再回退到"正在浏览的章"），
    所以端到端用例要像真实作者一样先设定目标。
    """
    agent_session = make_session(client, project_id, chapter_id=chapter_id)
    patched = client.patch(f"/api/agent/sessions/{agent_session['id']}", json={"write_target_chapter_id": chapter_id})
    assert patched.status_code == 200, patched.text
    return patched.json()


def wait_terminal(client: TestClient, run_id: str, *, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 未在 {timeout}s 内结束：{client.get(f'/api/agent/runs/{run_id}').json()}")


def run_events(client: TestClient, run_id: str, after: int = 0) -> list[dict[str, Any]]:
    return client.get(f"/api/agent/runs/{run_id}/events?after={after}").json()["events"]


def start_run(
    client: TestClient, session_id: str, message: str, *, key: str | None = None, **extra: Any
) -> dict[str, Any]:
    payload = {
        "session_id": session_id,
        "message": message,
        "request_key": key or uuid.uuid4().hex,
        **extra,
    }
    response = client.post("/api/agent/runs", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_propose_candidate_end_to_end(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="雨夜里，他推开门。")
    session = make_write_session(client, project["id"], chapter["id"])

    fake_model.push(
        {
            "tool_calls": [
                {
                    "name": "chapter_propose",
                    "arguments": {
                        "content": "雨夜里，他推开门，风灌进来。\n他没有回头。",
                        "title": "雨的结尾",
                    },
                }
            ]
        },
        {"text": "我给了你一个更冷的结尾，在编辑器里看差异。"},
    )

    created = start_run(client, session["id"], "帮我给这一章写一个更冷的结尾")
    assert created["created"] is True
    run = wait_terminal(client, created["run_id"])
    assert run["status"] == "finished", run
    assert run["intent"] == "write_content"

    events = run_events(client, created["run_id"])
    types = [EventType(event["type"]) for event in events]
    assert validate_event_order(types) == []
    assert types[0] is EventType.message_start
    assert types[-1] is EventType.run_finished
    assert any(event["type"] == "tool.call" for event in events)

    # 顺序号单调递增，重连可从任意位置续读
    seqs = [event["seq"] for event in events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)

    candidates = client.get(f"/api/chapters/{chapter['id']}/candidates").json()
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate["base_revision"] == 1
    assert candidate["status"] == "proposed"
    assert candidate["run_id"] == created["run_id"]

    # 正文还没变：候选必须等作者确认
    assert client.get(f"/api/chapters/{chapter['id']}").json()["current_revision"] == 1

    applied = client.post(f"/api/candidates/{candidate['id']}/apply", json={})
    assert applied.status_code == 200, applied.text
    assert applied.json()["revision"] == 2

    result = client.get(f"/api/agent/runs/{created['run_id']}/result").json()
    assert result["revisions"][0]["revision"] == 2

    # 上下文来源清单落库（W2 可审计）
    assert run["context_sources"] is not None
    assert "sources" in run["context_sources"]


def test_unauthorized_write_is_denied(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """只讨论的意图下，模型越权调 chapter_propose 必须被服务端拒绝。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="正文。")
    session = make_write_session(client, project["id"], chapter["id"])

    fake_model.push(
        {
            "tool_calls": [
                {"name": "chapter_propose", "arguments": {"content": "模型自作主张的新正文。"}},
            ]
        },
        {"text": "这一章节奏偏慢。"},
    )

    created = start_run(client, session["id"], "这一章写得怎么样？")
    run = wait_terminal(client, created["run_id"])
    assert run["status"] == "finished"
    assert run["intent"] == "discuss"

    # 给模型的 tools 里不应该有改稿工具（双保险的第一层）
    assert "chapter_propose" not in fake_model.tool_names_sent(0)

    results = [event for event in run_events(client, created["run_id"]) if event["type"] == "tool.result"]
    assert results and results[0]["ok"] is False
    assert results[0]["failure_code"] == "NOT_AUTHORIZED_FOR_TASK"
    assert client.get(f"/api/chapters/{chapter['id']}/candidates").json() == []
    assert client.get(f"/api/chapters/{chapter['id']}").json()["current_revision"] == 1


def test_request_key_is_idempotent(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="正文。")
    session = make_write_session(client, project["id"], chapter["id"])

    key = "req-idempotent-1"
    fake_model.push({"text": "第一次回复。"})
    first = start_run(client, session["id"], "说说这一章", key=key)
    wait_terminal(client, first["run_id"])
    calls_after_first = len(fake_model.chat_requests)

    # 同 key + 同内容：返回原 run，不再调用模型
    second = start_run(client, session["id"], "说说这一章", key=key)
    assert second["created"] is False
    assert second["run_id"] == first["run_id"]
    time.sleep(0.3)
    assert len(fake_model.chat_requests) == calls_after_first

    # 同 key + 不同内容：冲突
    conflict = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "换一句话说", "request_key": key},
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "REQUEST_KEY_CONFLICT"


def test_stop_leaves_no_partial_write(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="正文。")
    session = make_write_session(client, project["id"], chapter["id"])

    fake_model.push({"delay": 1.5, "text": "慢慢想……"}, {"text": "不该被执行到的第二句"})
    created = start_run(client, session["id"], "帮我写个新结尾")

    time.sleep(0.3)
    stopped = client.post(f"/api/agent/runs/{created['run_id']}/stop")
    assert stopped.status_code == 200
    assert stopped.json()["status"] == "stopped"

    run = wait_terminal(client, created["run_id"])
    assert run["status"] == "stopped"
    assert client.get(f"/api/chapters/{chapter['id']}").json()["current_revision"] == 1
    assert client.get(f"/api/chapters/{chapter['id']}/candidates").json() == []


def test_stream_replay_and_resume(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="正文。")
    session = make_write_session(client, project["id"], chapter["id"])

    fake_model.push({"text": "第一句。"})
    created = start_run(client, session["id"], "随便聊聊")
    wait_terminal(client, created["run_id"])

    # 运行状态与末条事件分两次提交，等事件写入完成再记录重放边界。
    from wenmo.jobs import runner

    assert runner.wait_for(uuid.UUID(created["run_id"]), timeout=10)
    total = run_events(client, created["run_id"])
    assert len(total) >= 3
    resumed = run_events(client, created["run_id"], after=total[-2]["seq"] - 1)
    assert [event["seq"] for event in resumed] == [event["seq"] for event in total[-2:]]

    # SSE 端点：从头重放并能自然结束
    with client.stream("GET", f"/api/agent/runs/{created['run_id']}/stream?after=0") as response:
        assert response.status_code == 200
        payloads = [json.loads(line[len("data: ") :]) for line in response.iter_lines() if line.startswith("data: ")]
    assert [payload["seq"] for payload in payloads] == [event["seq"] for event in total]


def test_apply_tool_needs_confirmation(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """`always_confirm` 的工具：不确认就不执行，确认后才写入。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="原正文。")
    session = make_write_session(client, project["id"], chapter["id"])

    candidate = client.post(
        f"/api/chapters/{chapter['id']}/candidates",
        json={"base_revision": 1, "content": "候选正文。"},
    ).json()

    fake_model.push(
        {"tool_calls": [{"name": "candidate_apply", "arguments": {"candidate_id": candidate["id"]}}]},
        {"text": "已经按你的意思写进去了。"},
    )
    created = start_run(client, session["id"], "就按这个写进去")

    # 等 tool.call 出现（此时循环在轮询确认）
    deadline = time.monotonic() + 10
    call_id = None
    while time.monotonic() < deadline:
        events = run_events(client, created["run_id"])
        calls = [event for event in events if event["type"] == "tool.call"]
        if calls:
            call_id = calls[0]["call_id"]
            break
        time.sleep(0.05)
    assert call_id is not None, "没有等到 tool.call"

    # 未确认前正文不变
    assert client.get(f"/api/chapters/{chapter['id']}").json()["current_revision"] == 1

    confirmed = client.post(f"/api/agent/runs/{created['run_id']}/confirm", json={"call_id": call_id})
    assert confirmed.status_code == 200, confirmed.text

    run = wait_terminal(client, created["run_id"])
    assert run["status"] == "finished"
    assert client.get(f"/api/chapters/{chapter['id']}").json()["current_revision"] == 2


def test_session_preferences_and_editor_snapshot(client, created_projects, configured_model, fake_model):
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="已保存的章节")
    session = client.post("/api/agent/sessions", json={"project_id": project["id"]}).json()
    url = f"/api/agent/sessions/{session['id']}"
    model = {"credential_id": configured_model["credential"]["id"], "model_name": configured_model["model"]}
    assert client.patch(url, json={"model_override": model}).status_code == 200
    assert client.get(url).json()["model_override"] == model
    clip = {"reference_id": "ref1", "document_type": "chapter", "document_id": chapter["id"],
            "revision": 1, "start": 0, "end": 4, "snapshot": "草稿片段", "label": "段落", "rewrite": True}
    fake_model.push(
        {"tool_calls": [{"name": "selection_read", "arguments": {"reference_id": "ref1"}}]},
        {"tool_calls": [{"id": "propose", "name": "document_propose", "arguments": {"reference_id": "ref1", "replacement": "修改内容"}}]},
        {"text": "请预览改稿"},
    )
    created = start_run(client, session["id"], "请帮我改写这段文字", selections=[clip])
    run = wait_terminal(client, created["run_id"])
    assert [item["status"] for item in run["tool_calls"]] == ["ok", "ok"], run
    assert client.get(url).json()["title"] == "请帮我改写这段文…"
    assert client.get(url).json()["write_target_chapter_id"] is None
    messages = client.get(url + "/messages").json()
    assert messages[0]["parts"][1]["snapshot"] == "草稿片段"
    assert messages[-1]["parts"][-1]["replacement"] == "修改内容"
    assert client.patch(url, json={"title": "自定义", "model_override": None}).json()["model_override"] is None
    fake_model.push({"text": "好的"})
    wait_terminal(client, start_run(client, session["id"], "继续")["run_id"])
    assert client.get(url).json()["title"] == "自定义"


def test_planning_revision_and_scoped_selection(client, created_projects, configured_model, fake_model):
    project = make_project(client, created_projects)
    other = make_project(client, created_projects)
    root = f"/api/projects/{project['id']}/planning-documents"
    doc = client.post(root, json={"kind": "design", "title": "人物卡"}).json()
    url = f"{root}/{doc['id']}"
    for version, text in enumerate(("原始设定", "修改设定")):
        assert client.put(url, json={"title": "人物卡", "expected_version": version, "content": text}).is_success
    assert client.get(url + "?version=1").json()["content"] == "原始设定"
    assert client.get(url).json()["content"] == "修改设定"
    clip = {"reference_id": "ref2", "document_type": "design", "document_id": doc["id"],
            "revision": 2, "start": 0, "end": 4, "snapshot": "修改设定", "label": "人物卡"}
    foreign = make_session(client, other["id"])
    denied = client.post("/api/agent/runs", json={"session_id": foreign["id"], "message": "分析",
                         "request_key": uuid.uuid4().hex, "selections": [clip]})
    assert denied.status_code == 404
    conversation = make_session(client, project["id"])
    fake_model.push({"tool_calls": [{"name": "document_read", "arguments": {"document_id": doc["id"]}}]},
                    {"text": "已阅读"})
    run = start_run(client, conversation["id"], "分析人物卡", selections=[clip])
    result = wait_terminal(client, run["run_id"])
    assert result["tool_calls"][0]["status"] == "ok"
    assert "document_propose" not in fake_model.tool_names_sent(0)
