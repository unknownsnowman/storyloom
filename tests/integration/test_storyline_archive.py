"""M2 验收：归档闭环（选消息 → 后台候选 → 差异 → 审核 → 确认快照）。

对应方案 §7 的四个通过条件：

1. 把三个会话归到同一条线（不同会话的消息可以进同一批次）
2. 重复提交不生成重复快照（同 request_key 返回原批次；重复确认返回同一版本）
3. 审核前不注入（候选只在批次里，`storyline_snapshots` 一行都没有）
4. 并发归档不会覆盖已确认版本（基础快照过期 → `SNAPSHOT_STALE`，一个字都不写）
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.support import make_chapter, make_project, make_session
from wenmo.jobs.handlers import HANDLERS
from wenmo.jobs.scheduler import run_one
from wenmo.storage.models.agent import AgentMessage
from wenmo.storage.models.jobs import Job, JobKind
from wenmo.storage.models.storyline import ArchiveBatch, StorylineSnapshot
from wenmo.storage.session import SessionLocal
from wenmo.testing.fake_model import FakeModel

ARCHIVE_PAYLOAD = {
    "summary": "这一批消息把断剑的来历说清楚了，并定下第 9 章的写法",
    "ops": [
        {
            "op": "add",
            "section": "happened",
            "title": "断剑来自北境",
            "detail": "顾青认出剑身上的砚字，确认这是北境带回来的那把",
            "plot": {"chapter_id": "__CHAPTER_1__", "scene_order": 0, "known_at_chapter_index": 1},
            "sources": ["__MESSAGE_1__"],
            "confidence": "fact",
        },
        {
            "op": "add",
            "section": "decided",
            "title": "第 9 章让沈砚开口",
            "detail": "作者已决定第 9 章由沈砚主动说出断剑来历",
            "plot": {"chapter_id": "__CHAPTER_2__", "scene_order": 1, "reveal_at_chapter_index": 9},
            "sources": ["__MESSAGE_2__"],
            "confidence": "plan",
        },
        {
            "op": "add",
            "section": "open",
            "title": "砚字是谁刻的还没定",
            "detail": "两个会话都提到这个悬念，作者说以后再说",
            "plot": {"chapter_id": "__CHAPTER_2__"},
            "sources": ["__MESSAGE_3__"],
        },
    ],
}


def add_message(session_id: str, *, role: str, text: str) -> str:
    """直接落一条会话消息（归档的输入数据，不需要真跑一次 run）。"""
    with SessionLocal() as db:
        message = AgentMessage(
            session_id=uuid.UUID(session_id),
            role=role,
            parts=[{"type": "text", "text": text}],
        )
        db.add(message)
        db.commit()
        db.refresh(message)
        return str(message.id)


def make_storyline(client: TestClient, project_id: str, title: str) -> dict[str, Any]:
    response = client.post(f"/api/projects/{project_id}/storylines", json={"title": title})
    assert response.status_code == 201, response.text
    return response.json()


def run_pending_archive_job(batch_id: str) -> dict[str, Any]:
    """跑这个批次的待执行归档任务（等同后台 worker 跑一次）。"""
    with SessionLocal() as db:
        job = db.scalars(
            select(Job)
            .where(Job.kind == JobKind.archive_storyline, Job.target_id == batch_id, Job.status == "pending")
            .order_by(Job.created_at.desc())
        ).first()
        assert job is not None, f"批次 {batch_id} 没有待执行的归档任务"
        job.status = "running"
        db.commit()
        done = run_one(db, job, HANDLERS[JobKind.archive_storyline])
        return {"status": done.status, "result": done.result, "error": done.last_error}


def script_archive(fake_model: FakeModel, payload: dict[str, Any] | None = None) -> None:
    fake_model.push({"text": json.dumps(payload or ARCHIVE_PAYLOAD, ensure_ascii=False)})


def test_three_sessions_into_one_storyline(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """把三个会话归到同一条线；审核之前不产生任何快照。"""
    project = make_project(client, created_projects)
    chapter_one = make_chapter(client, project["id"], title="第一章 雨夜", content="雨夜里，顾青认出剑身上的砚字。")
    chapter_two = make_chapter(client, project["id"], title="第二章 断剑", content="断剑被放回桌上，没人说话。")
    storyline = make_storyline(client, project["id"], "断剑线")

    sessions = [make_session(client, project["id"], chapter_id=chapter_one["id"]) for _ in range(3)]
    message_ids = [
        add_message(sessions[0]["id"], role="user", text="这把剑是北境带回来的"),
        add_message(sessions[0]["id"], role="assistant", text="那第 9 章让沈砚自己说出来"),
        add_message(sessions[1]["id"], role="user", text="砚字是谁刻的还没想好，先留着"),
        add_message(sessions[2]["id"], role="user", text="补充：顾青在第一场戏就认出了剑"),
    ]

    payload = json.loads(
        json.dumps(ARCHIVE_PAYLOAD, ensure_ascii=False)
        .replace("__CHAPTER_1__", chapter_one["id"])
        .replace("__CHAPTER_2__", chapter_two["id"])
        .replace("__MESSAGE_1__", message_ids[0])
        .replace("__MESSAGE_2__", message_ids[1])
        .replace("__MESSAGE_3__", message_ids[2])
    )
    script_archive(fake_model, payload)

    created = client.post(
        f"/api/storylines/{storyline['id']}/archives",
        json={
            "message_ids": message_ids,
            "chapter_revisions": [{"chapter_id": chapter_one["id"], "revision": 1}],
            "request_key": uuid.uuid4().hex,
        },
    )
    assert created.status_code == 201, created.text
    batch_id = created.json()["batch_id"]
    assert created.json()["status"] == "pending"
    assert created.json()["created"] is True

    finished = run_pending_archive_job(batch_id)
    assert finished["status"] == "ok", finished

    detail = client.get(f"/api/archive-batches/{batch_id}").json()
    assert detail["status"] == "needs_review"
    assert detail["base_snapshot_version"] == 0
    assert len(detail["sources"]) == 5  # 4 条消息 + 1 个章节修订
    assert {item["key"] for item in detail["entries"]} >= {"断剑来自北境", "第 9 章让沈砚开口"}
    # 章序由服务端按 global_index 算，模型的 chapter_index 不作数
    happened = next(item for item in detail["entries"] if item["key"] == "断剑来自北境")
    assert happened["plot"]["chapter_index"] == chapter_one["global_index"]
    # 差异：全部是新增
    assert detail["diff"]["added_count"] == 3
    assert detail["diff"]["updated_count"] == 0

    # 审核之前：故事线没有快照，任何注入路径都读不到候选
    before = client.get(f"/api/storylines/{storyline['id']}").json()
    assert before["current_snapshot_version"] == 0
    assert before["snapshot_count"] == 0
    assert before["pending_archive_count"] == 1
    with SessionLocal() as db:
        snapshots = db.scalars(
            select(StorylineSnapshot).where(StorylineSnapshot.storyline_id == uuid.UUID(storyline["id"]))
        ).all()
        assert list(snapshots) == []

    applied = client.post(f"/api/archive-batches/{batch_id}/apply", json={"note": "先按这一版走"})
    assert applied.status_code == 200, applied.text
    assert applied.json()["applied_snapshot_version"] == 1
    assert applied.json()["already_applied"] is False

    after = client.get(f"/api/storylines/{storyline['id']}").json()
    assert after["current_snapshot_version"] == 1
    assert after["current_snapshot"]["counts"]["happened"] == 1
    assert after["current_snapshot"]["counts"]["decided"] == 1
    assert after["current_snapshot"]["counts"]["open"] == 1
    assert after["current_snapshot"]["entries"][0]["sources"][0]["id"] == message_ids[0]

    # 重复确认：返回同一版本，不再追加快照
    again = client.post(f"/api/archive-batches/{batch_id}/apply", json={})
    assert again.status_code == 200, again.text
    assert again.json()["applied_snapshot_version"] == 1
    assert again.json()["already_applied"] is True
    assert client.get(f"/api/storylines/{storyline['id']}").json()["snapshot_count"] == 1


def test_same_request_key_returns_same_batch(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """重复提交同批次返回已有任务（不会重复建批次、也不会重复生成快照）。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], title="第一章", content="正文。")
    storyline = make_storyline(client, project["id"], "主线")
    agent_session = make_session(client, project["id"], chapter_id=chapter["id"])
    message_id = add_message(agent_session["id"], role="user", text="顾青认出了这把剑")
    script_archive(fake_model)

    body = {
        "message_ids": [message_id],
        "request_key": "same-key-001",
    }
    first = client.post(f"/api/storylines/{storyline['id']}/archives", json=body)
    second = client.post(f"/api/storylines/{storyline['id']}/archives", json=body)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert second.json()["created"] is False
    assert second.json()["batch_id"] == first.json()["batch_id"]

    with SessionLocal() as db:
        batches = db.scalars(select(ArchiveBatch).where(ArchiveBatch.storyline_id == uuid.UUID(storyline["id"]))).all()
        assert len(list(batches)) == 1


def test_source_from_other_project_is_rejected(client: TestClient, created_projects: list[str]) -> None:
    """来源归属校验：别的作品的消息不能归档到这条线。"""
    project = make_project(client, created_projects)
    other = make_project(client, created_projects, title="另一部")
    chapter = make_chapter(client, project["id"], title="第一章", content="正文。")
    other_chapter = make_chapter(client, other["id"], title="第一章", content="另一部正文。")
    storyline = make_storyline(client, project["id"], "主线")
    foreign_session = make_session(client, other["id"], chapter_id=other_chapter["id"])
    foreign_message = add_message(foreign_session["id"], role="user", text="别的作品里的话")

    crossed = client.post(f"/api/storylines/{storyline['id']}/archives", json={"message_ids": [foreign_message]})
    assert crossed.status_code == 422
    assert crossed.json()["code"] == "ARCHIVE_SOURCE_INVALID"

    crossed_chapter = client.post(
        f"/api/storylines/{storyline['id']}/archives",
        json={"chapter_revisions": [{"chapter_id": other_chapter["id"]}]},
    )
    assert crossed_chapter.status_code == 422
    assert crossed_chapter.json()["code"] == "ARCHIVE_SOURCE_INVALID"

    empty = client.post(f"/api/storylines/{storyline['id']}/archives", json={})
    assert empty.status_code == 422
    _ = chapter


def test_concurrent_archive_does_not_overwrite_confirmed_version(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """两批归档并行：过期的那一批不能覆盖已确认版本，重新生成后才能确认。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], title="第一章", content="顾青认出剑。")
    storyline = make_storyline(client, project["id"], "主线")
    agent_session = make_session(client, project["id"], chapter_id=chapter["id"])
    message_a = add_message(agent_session["id"], role="user", text="先把断剑来历写进第 8 章")
    message_b = add_message(agent_session["id"], role="user", text="第 9 章让沈砚开口")

    def ops_for(title: str, message_id: str) -> dict[str, Any]:
        return {
            "summary": title,
            "ops": [
                {
                    "op": "add",
                    "section": "happened",
                    "title": title,
                    "detail": f"{title} 的说明",
                    "plot": {"chapter_id": chapter["id"], "scene_order": 0},
                    "sources": [message_id],
                }
            ],
        }

    # 两批都基于 v0 生成候选
    script_archive(fake_model, ops_for("第一批的条目", message_a))
    first = client.post(f"/api/storylines/{storyline['id']}/archives", json={"message_ids": [message_a]}).json()
    run_pending_archive_job(first["batch_id"])

    script_archive(fake_model, ops_for("第二批的条目", message_b))
    second = client.post(f"/api/storylines/{storyline['id']}/archives", json={"message_ids": [message_b]}).json()
    run_pending_archive_job(second["batch_id"])

    # 第一批先确认 → v1
    applied = client.post(f"/api/archive-batches/{first['batch_id']}/apply", json={})
    assert applied.status_code == 200, applied.text
    assert applied.json()["applied_snapshot_version"] == 1

    # 第二批还基于 v0：确认必须被拒，且不写任何东西
    stale = client.post(f"/api/archive-batches/{second['batch_id']}/apply", json={})
    assert stale.status_code == 409
    assert stale.json()["code"] == "SNAPSHOT_STALE"
    assert stale.json()["context"]["base_version"] == 0
    assert stale.json()["context"]["current_version"] == 1
    assert client.get(f"/api/storylines/{storyline['id']}").json()["current_snapshot_version"] == 1
    assert client.get(f"/api/archive-batches/{second['batch_id']}").json()["status"] == "stale"

    # 重新生成（基于 v1 的当前快照）后可以确认
    script_archive(fake_model, ops_for("第二批的条目", message_b))
    retried = client.post(f"/api/archive-batches/{second['batch_id']}/retry")
    assert retried.status_code == 200, retried.text
    assert retried.json()["status"] == "pending"
    run_pending_archive_job(second["batch_id"])

    rebased = client.get(f"/api/archive-batches/{second['batch_id']}").json()
    assert rebased["status"] == "needs_review"
    assert rebased["base_snapshot_version"] == 1
    # 新候选是在 v1 的条目上追加的，所以能同时看到两批的成果
    titles = {item["title"] for item in rebased["entries"]}
    assert {"第一批的条目", "第二批的条目"} <= titles

    confirmed = client.post(f"/api/archive-batches/{second['batch_id']}/apply", json={})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["applied_snapshot_version"] == 2
    final = client.get(f"/api/storylines/{storyline['id']}").json()
    assert final["current_snapshot_version"] == 2
    assert len(final["current_snapshot"]["entries"]) == 2


def test_apply_decisions_can_reject_and_edit(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """逐条接受 / 编辑 / 拒绝：拒绝的不进快照，编辑后的说法进快照。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], title="第一章", content="正文。")
    storyline = make_storyline(client, project["id"], "主线")
    agent_session = make_session(client, project["id"], chapter_id=chapter["id"])
    message_id = add_message(agent_session["id"], role="user", text="三件事都要记")
    script_archive(fake_model)

    batch = client.post(f"/api/storylines/{storyline['id']}/archives", json={"message_ids": [message_id]}).json()
    run_pending_archive_job(batch["batch_id"])

    detail = client.get(f"/api/archive-batches/{batch['batch_id']}").json()
    keys = [item["key"] for item in detail["entries"]]
    assert len(keys) == 3

    applied = client.post(
        f"/api/archive-batches/{batch['batch_id']}/apply",
        json={
            "decisions": [
                {"key": keys[0], "action": "accept"},
                {"key": keys[1], "action": "reject"},
                {"key": keys[2], "action": "edit", "entry": {"title": "砚字的来历（改写）"}},
            ],
            "note": "第二条先不要",
        },
    )
    assert applied.status_code == 200, applied.text
    assert applied.json()["rejected"] == 1
    assert applied.json()["edited"] == 1

    snapshot = client.get(f"/api/storylines/{storyline['id']}/snapshots/1").json()
    titles = [item["title"] for item in snapshot["entries"]]
    assert "第 9 章让沈砚开口" not in titles
    assert "砚字的来历（改写）" in titles
    review = client.get(f"/api/archive-batches/{batch['batch_id']}").json()["review"]
    assert review["rejected"] == 1
    assert review["note"] == "第二条先不要"


def test_local_only_project_blocks_archive_model_call(
    client: TestClient,
    created_projects: list[str],
    created_credentials: list[str],
    fake_model: FakeModel,
) -> None:
    """作品「仅本地模型」：归档同样受后端策略约束，且一次外部请求都没发出去。

    失败还必须把批次置成 `failed` 并留下原因 —— 不能让它永远停在"生成候选"。
    """
    credential = client.post(
        "/api/settings/credentials",
        json={
            "label": "external",
            "base_url": "https://api.example.com/v1",
            "protocol": "openai",
            "api_key": "sk-test-external-1234",
            "models": ["external-model"],
        },
    )
    assert credential.status_code == 201, credential.text
    created_credentials.append(credential.json()["id"])
    client.put(
        "/api/settings/model-preference",
        json={"credential_id": credential.json()["id"], "model_name": "external-model"},
    )

    project = make_project(client, created_projects)
    client.patch(f"/api/projects/{project['id']}", json={"local_only": True})
    chapter = make_chapter(client, project["id"], title="第一章", content="正文。")
    storyline = make_storyline(client, project["id"], "主线")
    agent_session = make_session(client, project["id"], chapter_id=chapter["id"])
    message_id = add_message(agent_session["id"], role="user", text="这段线索要记下来")

    batch = client.post(f"/api/storylines/{storyline['id']}/archives", json={"message_ids": [message_id]}).json()
    finished = run_pending_archive_job(batch["batch_id"])
    # 任务本身按调度器规则回到 pending（可重试）；批次必须是 failed 且写明错误码
    assert finished["status"] == "pending"
    assert (finished["error"] or "").strip()
    assert fake_model.chat_requests == []

    detail = client.get(f"/api/archive-batches/{batch['batch_id']}").json()
    assert detail["status"] == "failed"
    assert "LOCAL_ONLY_POLICY" in detail["error"]
    # 失败不能写成快照
    assert client.get(f"/api/storylines/{storyline['id']}").json()["snapshot_count"] == 0
