"""写入目标隔离的回归用例（工作包 1）。

问题（NEXT-WORK §1）：会话把写入目标绑在第三章，作者打开第四章查阅，
再发一句改稿请求 —— 候选却落到了第四章（目标漂移）。

这里从**服务端契约**层面把行为钉死：

1. 不传显式目标时，一律用会话绑定的写入目标；浏览哪一章与它无关
2. 会话还没有写入目标时，**写类请求直接 422**，提示先选章节
   （绝不静默拿"正在浏览的章"顶上去）
3. 显式指定目标只影响**这一次**运行，不会把会话目标粘住
4. 运行与候选都要带上目标章标题，界面才可能显示得一致
5. 切目标、正文被改之后，旧候选仍然可查看，但不能覆盖新正文
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.integration.support import make_chapter, make_project, make_session
from wenmo.testing.fake_model import FakeModel

WRITE_MESSAGE = "帮我给这一章写一句更冷的收束"


def wait_terminal(client: TestClient, run_id: str, *, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 未在 {timeout}s 内结束")


def start_write_run(
    client: TestClient,
    session_id: str,
    *,
    message: str = WRITE_MESSAGE,
    target_chapter_id: str | None = None,
) -> Any:
    payload: dict[str, Any] = {
        "session_id": session_id,
        "message": message,
        "request_key": uuid.uuid4().hex,
    }
    if target_chapter_id is not None:
        payload["target_chapter_id"] = target_chapter_id
    return client.post("/api/agent/runs", json=payload)


def make_four_chapters(client: TestClient, created_projects: list[str]) -> dict[str, Any]:
    project = make_project(client, created_projects, title="目标隔离")
    chapters = [
        make_chapter(client, project["id"], title=f"第{index}章", content=f"第{index}章的正文。")
        for index in ("一", "二", "三", "四")
    ]
    return {"project": project, "chapters": chapters}


def test_browsing_other_chapter_does_not_move_write_target(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """写入目标绑第三章，打开第四章查阅 → 候选仍然落在第三章。"""
    data = make_four_chapters(client, created_projects)
    project, chapters = data["project"], data["chapters"]
    session = make_session(client, project["id"], chapter_id=chapters[0]["id"])

    # 显式把写入目标定为第三章
    patched = client.patch(f"/api/agent/sessions/{session['id']}", json={"write_target_chapter_id": chapters[2]["id"]})
    assert patched.status_code == 200, patched.text
    # 作者打开第四章查阅（只是浏览）
    client.patch(f"/api/agent/sessions/{session['id']}", json={"chapter_id": chapters[3]["id"]})

    fake_model.push(
        {"tool_calls": [{"name": "chapter_propose", "arguments": {"content": "第三章的新结尾。"}}]},
        {"text": "给第三章加了一句收束。"},
    )
    response = start_write_run(client, session["id"])
    assert response.status_code == 200, response.text
    run = wait_terminal(client, response.json()["run_id"])
    assert run["status"] == "finished", run
    # 运行冻结的目标必须是第三章（而不是正在浏览的第四章）
    assert run["target_chapter_id"] == chapters[2]["id"]
    assert run["target_chapter_title"] == "第三章"

    third = client.get(f"/api/chapters/{chapters[2]['id']}/candidates").json()
    fourth = client.get(f"/api/chapters/{chapters[3]['id']}/candidates").json()
    assert len(third) == 1
    assert fourth == []
    assert third[0]["chapter_id"] == chapters[2]["id"]
    assert third[0]["chapter_title"] == "第三章"


def test_write_intent_without_target_is_rejected(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
) -> None:
    """会话没有写入目标时，写类请求要明确拒绝，不能拿浏览章顶上。"""
    data = make_four_chapters(client, created_projects)
    project, chapters = data["project"], data["chapters"]
    session = make_session(client, project["id"], chapter_id=chapters[3]["id"])  # 只打开第四章，未设目标

    response = start_write_run(client, session["id"])
    assert response.status_code == 422, response.text
    error = response.json()
    assert error["code"] == "WRITE_TARGET_REQUIRED"
    assert "目标" in error["message"]

    # 没留下运行记录，也没动任何正文
    assert client.get(f"/api/chapters/{chapters[3]['id']}/candidates").json() == []


def test_explicit_target_only_applies_to_that_run(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """显式指定目标只影响这一次运行，不会把会话目标粘住。"""
    data = make_four_chapters(client, created_projects)
    project, chapters = data["project"], data["chapters"]
    session = make_session(client, project["id"], chapter_id=chapters[0]["id"])
    client.patch(f"/api/agent/sessions/{session['id']}", json={"write_target_chapter_id": chapters[2]["id"]})

    fake_model.push(
        {"tool_calls": [{"name": "chapter_propose", "arguments": {"content": "第四章的版本。"}}]},
        {"text": "按第四章写了一版。"},
    )
    first = start_write_run(client, session["id"], target_chapter_id=chapters[3]["id"])
    assert first.status_code == 200, first.text
    run = wait_terminal(client, first.json()["run_id"])
    assert run["target_chapter_id"] == chapters[3]["id"]

    # 会话目标没有被这次显式指定改掉
    refreshed = client.get(f"/api/agent/sessions/{session['id']}").json()
    assert refreshed["write_target_chapter_id"] == chapters[2]["id"]

    # 下一次不传显式目标 → 回到会话目标（第三章）
    fake_model.push(
        {"tool_calls": [{"name": "chapter_propose", "arguments": {"content": "第三章的版本。"}}]},
        {"text": "回到第三章。"},
    )
    second = start_write_run(client, session["id"])
    assert second.status_code == 200, second.text
    run2 = wait_terminal(client, second.json()["run_id"])
    assert run2["target_chapter_id"] == chapters[2]["id"]


def test_stale_candidate_after_target_chapter_edit_stays_viewable(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """目标章被改过：旧候选变过期但仍可查看，且不能覆盖新正文。"""
    data = make_four_chapters(client, created_projects)
    project, chapters = data["project"], data["chapters"]
    session = make_session(client, project["id"], chapter_id=chapters[2]["id"])
    client.patch(f"/api/agent/sessions/{session['id']}", json={"write_target_chapter_id": chapters[2]["id"]})

    fake_model.push(
        {"tool_calls": [{"name": "chapter_propose", "arguments": {"content": "候选版结尾。"}}]},
        {"text": "生成了一版候选。"},
    )
    created = start_write_run(client, session["id"])
    wait_terminal(client, created.json()["run_id"])
    candidate = client.get(f"/api/chapters/{chapters[2]['id']}/candidates").json()[0]

    # 作者自己改了第一章目标章（产生新修订）
    edited = client.put(
        f"/api/chapters/{chapters[2]['id']}/content",
        json={"content": "第三章作者亲手改过的正文。", "expected_revision": 1},
    )
    assert edited.status_code == 200, edited.text

    # 旧候选仍可查看，并标成过期
    detail = client.get(f"/api/candidates/{candidate['id']}").json()
    assert detail["stale"] is True
    assert detail["can_apply"] is False
    assert detail["base_revision"] == 1
    assert detail["current_revision"] == 2

    # 不能覆盖
    blocked = client.post(f"/api/candidates/{candidate['id']}/apply", json={})
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "CANDIDATE_STALE"
    assert client.get(f"/api/chapters/{chapters[2]['id']}").json()["current_revision"] == 2
