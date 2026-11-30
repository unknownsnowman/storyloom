"""E3 收尾：运行**期间**发生的两件真实事故——切章与目标修订过期。

`ELECTRON-MIGRATION.md` E3 最后一条要求"生成时切章 / 断线 / 目标修订过期"都有验收。
断线重连与停止另有 `test_agent_flow.py` / `test_runtime_reliability.py` 覆盖；
这里补最容易出错的两种：

1. **运行中把写入目标改到另一章**：本次运行必须继续落在**冻结的**目标章上
   （否则作者一改目标，正在跑的改稿就写到了他没看过的章），下一次运行才用新目标
2. **运行期间正文被别人改过**：候选基于冻结的修订；确认时必须 `409 STALE_REVISION`，
   而不是覆盖作者后来写的内容

全程本地假模型，不出网。
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.integration.support import make_chapter, make_project, make_session
from wenmo.testing.fake_model import FakeModel


def wait_terminal(client: TestClient, run_id: str, *, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 未在 {timeout}s 内结束")


def make_write_session(client: TestClient, project_id: str, chapter_id: str) -> dict[str, Any]:
    agent_session = make_session(client, project_id, chapter_id=chapter_id)
    patched = client.patch(f"/api/agent/sessions/{agent_session['id']}", json={"write_target_chapter_id": chapter_id})
    assert patched.status_code == 200, patched.text
    return patched.json()


def start_run(client: TestClient, session_id: str, message: str) -> dict[str, Any]:
    response = client.post(
        "/api/agent/runs",
        json={"session_id": session_id, "message": message, "request_key": uuid.uuid4().hex},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_run_and_session_reject_chapter_from_another_project(
    client: TestClient, created_projects: list[str]
) -> None:
    project_a = make_project(client, created_projects, "甲作品")
    project_b = make_project(client, created_projects, "乙作品")
    chapter_b = make_chapter(client, project_b["id"])
    agent_session = make_session(client, project_a["id"])

    patched = client.patch(
        f"/api/agent/sessions/{agent_session['id']}", json={"write_target_chapter_id": chapter_b["id"]}
    )
    assert patched.status_code == 409, patched.text
    assert patched.json()["code"] == "CHAPTER_PROJECT_MISMATCH"

    started = client.post(
        "/api/agent/runs",
        json={
            "session_id": agent_session["id"],
            "message": "帮我改写正文",
            "request_key": uuid.uuid4().hex,
            "target_chapter_id": chapter_b["id"],
        },
    )
    assert started.status_code == 409, started.text
    assert started.json()["code"] == "CHAPTER_PROJECT_MISMATCH"


def test_switching_target_mid_run_keeps_the_frozen_chapter(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    first = make_chapter(client, project["id"], title="第一章", content="第一章正文。")
    second = make_chapter(client, project["id"], title="第二章", content="第二章正文。")
    session = make_write_session(client, project["id"], first["id"])

    # 第一响应就带 tool_calls（否则运行直接以文本结束，根本不会跑工具），
    # 用 delay 拖住它，好在"运行中"把写入目标切走
    fake_model.push(
        {
            "delay": 1.2,
            "tool_calls": [
                {
                    "name": "chapter_propose",
                    "arguments": {"content": "第一章正文。\n\n补一句更冷的结尾。", "title": "冷结尾"},
                }
            ],
        },
        {"text": "改稿候选已生成。"},
    )

    created = start_run(client, session["id"], "帮我给这一章写一个更冷的结尾")
    time.sleep(0.35)  # 运行已经起来了
    # 作者这时把写入目标切到第二章
    switched = client.patch(
        f"/api/agent/sessions/{session['id']}",
        json={"write_target_chapter_id": second["id"]},
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["write_target_chapter_id"] == second["id"]

    run = wait_terminal(client, created["run_id"])
    assert run["status"] == "finished", run
    # 本次运行冻结在第一章：候选必须落在第一章，第二章一条都不能有
    assert run["target_chapter_id"] == first["id"], run
    first_candidates = client.get(f"/api/chapters/{first['id']}/candidates").json()
    assert first_candidates, "候选应该落在冻结的目标章（第一章）"
    assert client.get(f"/api/chapters/{second['id']}/candidates").json() == []
    # 第一章正文没被自动改掉（候选还要作者确认）
    assert client.get(f"/api/chapters/{first['id']}").json()["current_revision"] == 1

    # 下一次运行才用新目标：这里只核对冻结列已经换成第二章
    fake_model.push({"text": "好。"})
    next_run = start_run(client, session["id"], "那第二章呢")
    next_finished = wait_terminal(client, next_run["run_id"])
    assert next_finished["target_chapter_id"] == second["id"], next_finished


def test_stale_target_revision_blocks_candidate_apply(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], title="第一章", content="原正文。")
    session = make_write_session(client, project["id"], chapter["id"])

    fake_model.push(
        {
            "tool_calls": [
                {"name": "chapter_propose", "arguments": {"content": "原正文。\n\n作者没看过的改稿。", "title": "改稿"}}
            ]
        },
        {"text": "候选给你了。"},
    )
    created = start_run(client, session["id"], "帮我给这一章写一个更冷的结尾")
    run = wait_terminal(client, created["run_id"])
    assert run["status"] == "finished", run
    candidate = client.get(f"/api/chapters/{chapter['id']}/candidates").json()[0]
    assert candidate["base_revision"] == 1

    # 运行期间作者自己又写了一版 → 候选的基准过期
    saved = client.put(
        f"/api/chapters/{chapter['id']}/content",
        json={"content": "原正文。\n\n作者自己补的一段。", "expected_revision": 1},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["current_revision"] == 2

    stale = client.post(f"/api/candidates/{candidate['id']}/apply", json={"expected_chapter_revision": 2})
    assert stale.status_code == 409, stale.text
    # 候选过期有自己的错误码（界面据此禁用"确认"）：和"保存冲突"的 STALE_REVISION 区分开
    assert stale.json()["code"] == "CANDIDATE_STALE"
    assert stale.json()["context"]["current_revision"] == 2
    # 正文保持作者那版，没有被旧候选覆盖
    assert "作者自己补的一段" in client.get(f"/api/chapters/{chapter['id']}").json()["content"]

    # 候选列表里这条应显示"已过期/不可应用"（界面靠它禁用确认按钮）
    listed = client.get(f"/api/chapters/{chapter['id']}/candidates").json()[0]
    assert listed["can_apply"] is False
    assert listed["stale"] is True
