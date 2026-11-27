"""M3 验收：新会话接续（按目标章的剧情时点过滤 + 预算 + 来源清单）。

三个通过条件（方案 §7）：

1. 写第 9 章能使用第 8 章的已知进度
2. 默认不会看到第 11 章才揭晓的内容
3. 新会话能继续已归档计划

判定不止看"来源清单里写了什么"，还要看**真正发给模型的文本**里有没有那段内容
（`fake_model.chat_requests` 记录了整份 messages）。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.integration.support import make_chapter, make_project, make_session
from wenmo.storage.session import SessionLocal
from wenmo.storyline import storylines as storyline_service
from wenmo.testing.fake_model import FakeModel


def make_storyline(client: TestClient, project_id: str, title: str) -> dict[str, Any]:
    response = client.post(f"/api/projects/{project_id}/storylines", json={"title": title})
    assert response.status_code == 201, response.text
    return response.json()


def entry(
    title: str,
    *,
    section: str,
    chapter: dict[str, Any],
    detail: str = "",
    reveal_at: int | None = None,
) -> dict[str, Any]:
    return {
        "section": section,
        "title": title,
        "detail": detail or f"{title} 的说明",
        "plot": {
            "chapter_id": chapter["id"],
            "chapter_index": chapter["global_index"],
            "scene_order": 0,
            "reveal_at_chapter_index": reveal_at,
        },
    }


def seed_snapshot(storyline_id: str, entries: list[dict[str, Any]]) -> int:
    with SessionLocal() as db:
        snapshot = storyline_service.create_snapshot(
            db, storyline_id=uuid.UUID(storyline_id), entries=entries, created_by="author"
        )
        return snapshot.version


def messages_text(fake_model: FakeModel, index: int = 0) -> str:
    body = fake_model.chat_requests[index]
    return "\n".join(str(item.get("content") or "") for item in body.get("messages", []))


def run_chat(
    client: TestClient, session_id: str, *, message: str = "接着写这一章", target_chapter_id: str | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "session_id": session_id,
        "message": message,
        "request_key": uuid.uuid4().hex,
    }
    if target_chapter_id is not None:
        payload["target_chapter_id"] = target_chapter_id
    response = client.post("/api/agent/runs", json=payload)
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    wait_terminal(client, run_id)
    return client.get(f"/api/agent/runs/{run_id}").json()


def wait_terminal(client: TestClient, run_id: str, *, timeout: float = 20.0) -> dict[str, Any]:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 未在 {timeout}s 内结束")


def build_line(
    client: TestClient, project: dict[str, Any], chapters: list[dict[str, Any]], title: str
) -> dict[str, Any]:
    line = make_storyline(client, project["id"], title)
    for chapter in chapters:
        response = client.post(f"/api/storylines/{line['id']}/chapters", json={"chapter_id": chapter["id"]})
        assert response.status_code == 200, response.text
    return line


def test_writes_chapter_nine_with_chapter_eight_progress_only(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """写第 9 章：能用第 8 章的进度；第 10 章之后的事、第 11 章才揭晓的真相都看不到。"""
    project = make_project(client, created_projects)
    chapters = [
        make_chapter(client, project["id"], title=f"第 {index} 章", content=f"第 {index} 章的正文。")
        for index in range(1, 13)
    ]
    chapter_one, chapter_eight, chapter_nine, chapter_ten, chapter_eleven = (
        chapters[0],
        chapters[7],
        chapters[8],
        chapters[9],
        chapters[10],
    )
    # 第 1 章就要进线：剧透条目的剧情坐标在目标章之前，但揭晓位置在之后
    line = build_line(client, project, [chapter_one, chapter_eight, chapter_nine, chapter_ten], "断剑线")

    seed_snapshot(
        line["id"],
        [
            entry("断剑来历已交代", section="happened", chapter=chapter_eight, detail="第 8 章顾青已问出断剑来自北境"),
            entry(
                "第 9 章让沈砚开口",
                section="decided",
                chapter=chapter_eight,
                detail="已决定第 9 章由沈砚主动说出断剑的来历",
            ),
            entry(
                "砚字是沈砚自己刻的",
                section="happened",
                chapter=chapter_one,
                detail="这个真相计划第 11 章才揭晓，属于剧透内容",
                reveal_at=11,
            ),
            entry("雨夜伏击已完成", section="happened", chapter=chapter_ten, detail="第 10 章才发生的战斗"),
            {"section": "open", "title": "砚字的来历待定", "detail": "还没有坐标"},
        ],
    )

    # 新会话：只给目标章（第 9 章），没显式选线 → 按目标章关联的进行中线自动加载
    agent_session = make_session(client, project["id"], chapter_id=chapter_nine["id"])
    fake_model.push({"text": "好，我按第 8 章的进度接上。"})
    run = run_chat(client, agent_session["id"], target_chapter_id=chapter_nine["id"])

    sent = messages_text(fake_model)
    # 能用的：第 8 章的事实 + 已决定待写的计划
    assert "断剑来历已交代" in sent
    assert "第 9 章让沈砚开口" in sent
    # 看不到的：目标章之后的事实、目标章之后才揭晓的真相
    assert "砚字是沈砚自己刻的" not in sent
    assert "雨夜伏击已完成" not in sent
    # 缺坐标的条目也不进上下文（但会被记为省略）
    assert "砚字的来历待定" not in sent
    assert "【故事线进度" in sent

    # 运行详情：故事线 id、快照版本、剧情截点、每条来源是否进上下文
    assert run["storyline_ids"] == [line["id"]]
    assert run["plot_cutoff_chapter_index"] == 9
    sources = run["context_sources"]["sources"]
    storyline_meta = run["context_sources"]["metadata"]["storyline"]
    assert storyline_meta["plot_cutoff"] == 9
    assert storyline_meta["storyline_versions"][line["id"]] == 1
    assert storyline_meta["omitted"]["revealed_after_target"] == 1
    assert storyline_meta["omitted"]["after_target"] == 1
    assert storyline_meta["omitted"]["missing_plot_position"] == 1
    kinds = {item["kind"] for item in sources}
    assert "storyline" in kinds and "storyline_entry" in kinds
    omitted_reasons = {item["omitted_reason"] for item in sources if not item["included"]}
    assert {"revealed_after_target", "after_target", "missing_plot_position"} <= omitted_reasons

    # 同一份记忆，写第 11 章时那段真相就该出现（过滤是"按目标章"，不是永久屏蔽）
    fake_model.push({"text": "第 11 章可以揭晓了。"})
    late_session = make_session(client, project["id"], chapter_id=chapter_eleven["id"])
    client.post(f"/api/storylines/{line['id']}/chapters", json={"chapter_id": chapter_eleven["id"]})
    client.post(f"/api/storylines/{line['id']}/chapters", json={"chapter_id": chapter_one["id"]})
    run_chat(client, late_session["id"], target_chapter_id=chapter_eleven["id"])
    late_text = messages_text(fake_model, 1)
    assert "砚字是沈砚自己刻的" in late_text
    assert "雨夜伏击已完成" in late_text  # 第 10 章的事，到第 11 章已经是已知进度


def test_explicit_storyline_selection_and_removal(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """作者也可以显式选择故事线；移除后回到"按目标章自动加载"。"""
    project = make_project(client, created_projects)
    chapter_one = make_chapter(client, project["id"], title="第一章", content="正文。")
    chapter_five = make_chapter(client, project["id"], title="第五章", content="正文。")
    linked = build_line(client, project, [chapter_one], "被关联的线")
    # 显式线只关联第 5 章：所以按目标章（第 1 章）自动加载时不会选到它
    explicit = build_line(client, project, [chapter_five], "显式选中的线")
    seed_snapshot(
        linked["id"],
        [entry("自动加载才会出现", section="happened", chapter=chapter_one)],
    )
    seed_snapshot(
        explicit["id"],
        [entry("显式选中才出现", section="decided", chapter=chapter_one)],
    )

    agent_session = make_session(client, project["id"], chapter_id=chapter_one["id"])

    attached = client.post(
        f"/api/agent/sessions/{agent_session['id']}/storyline", json={"storyline_id": explicit["id"]}
    )
    assert attached.status_code == 200, attached.text
    assert attached.json()["storyline_id"] == explicit["id"]

    fake_model.push({"text": "按显式选中的线来。"})
    run = run_chat(client, agent_session["id"], target_chapter_id=chapter_one["id"])
    sent = messages_text(fake_model)
    assert "显式选中才出现" in sent
    assert "自动加载才会出现" not in sent
    assert run["storyline_ids"] == [explicit["id"]]

    removed = client.post(f"/api/agent/sessions/{agent_session['id']}/storyline", json={"storyline_id": None})
    assert removed.status_code == 200, removed.text
    assert removed.json()["storyline_id"] is None

    fake_model.push({"text": "回到自动加载。"})
    run_chat(client, agent_session["id"], target_chapter_id=chapter_one["id"])
    auto_text = messages_text(fake_model, 1)
    assert "自动加载才会出现" in auto_text
    assert "显式选中才出现" not in auto_text


def test_archived_plan_continues_in_new_session(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """新会话能继续已归档计划：归档（审核确认）→ 新会话按目标章取到那份计划。"""
    import json

    project = make_project(client, created_projects)
    chapter_nine = make_chapter(client, project["id"], title="第九章 开口", content="正文。")
    line = build_line(client, project, [chapter_nine], "断剑线")

    # 归档一条"已决定待写"的计划（走完整链路：选来源 → 候选 → 确认）
    agent_session = make_session(client, project["id"], chapter_id=chapter_nine["id"])
    with SessionLocal() as db:
        from wenmo.storage.models.agent import AgentMessage

        message = AgentMessage(
            session_id=uuid.UUID(agent_session["id"]),
            role="user",
            parts=[{"type": "text", "text": "第 9 章让沈砚主动说出断剑来历，别让顾青逼问"}],
        )
        db.add(message)
        db.commit()
        db.refresh(message)
        message_id = str(message.id)

    payload = {
        "summary": "定了第 9 章的写法",
        "ops": [
            {
                "op": "add",
                "section": "decided",
                "title": "第 9 章由沈砚主动开口",
                "detail": "不要让顾青逼问，沈砚自己说",
                "plot": {"chapter_id": chapter_nine["id"], "scene_order": 0},
                "sources": [message_id],
            }
        ],
    }
    fake_model.push({"text": json.dumps(payload, ensure_ascii=False)})

    from tests.integration.test_storyline_archive import run_pending_archive_job

    batch = client.post(f"/api/storylines/{line['id']}/archives", json={"message_ids": [message_id]}).json()
    run_pending_archive_job(batch["batch_id"])
    applied = client.post(f"/api/archive-batches/{batch['batch_id']}/apply", json={})
    assert applied.status_code == 200, applied.text

    # 全新会话：只带目标章，就能拿到这份计划
    fresh = make_session(client, project["id"], chapter_id=chapter_nine["id"])
    fake_model.push({"text": "按已归档的计划写。"})
    run = run_chat(client, fresh["id"], target_chapter_id=chapter_nine["id"])
    sent = messages_text(fake_model, 1)
    assert "第 9 章由沈砚主动开口" in sent
    assert "不要让顾青逼问" in sent
    assert run["context_sources"]["metadata"]["storyline"]["storyline_versions"][line["id"]] == 1
