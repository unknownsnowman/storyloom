"""W3 记忆域端到端用例：抽取 → 审核 → 召回 → 交接 → 复核。

覆盖清单 W3 的验收路径：

1. 定稿 → 提取并合并资产（锚点由服务端定位，带 UTF-16 区间与摘录哈希）
2. 有证据的正文资产直接参与写作，其他来源的候选仍需确认
3. 交接只传递上下文，**不传递写入授权**
4. 重新定稿后旧证据重验：语境变了 → 资产进待复核
5. 同资产新说法与已确认内容冲突 → 冲突队列 → 裁决
"""

from __future__ import annotations

import json
import time
import uuid
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.support import make_chapter, make_project, make_session
from wenmo.memory import assets as asset_service
from wenmo.memory import extract as extract_service
from wenmo.memory import recall as recall_service
from wenmo.storage.models.jobs import Job
from wenmo.storage.models.memory import Asset, AssetEvidence, AssetVersion
from wenmo.storage.session import SessionLocal
from wenmo.testing.fake_model import FakeModel
from wenmo.writing import chapters as chapter_service

CONTENT = "雨夜里，沈砚推门进来。\n他把断剑放在桌上，没说话。\n\n顾青抬头看了他一眼。"

EXTRACT_PAYLOAD = {
    "items": [
        {
            "kind": "entity",
            "name": "沈砚",
            "aliases": ["沈三"],
            "summary": "雨夜来访的剑客",
            "fields": {"身份": "剑客", "年龄": "约三十"},
            "anchor": "沈砚推门进来",
        },
        {
            "kind": "entity",
            "name": "断剑",
            "summary": "沈砚带来的断剑",
            "fields": {"状态": "断的"},
            "anchor": "他把断剑放在桌上",
        },
        {
            "kind": "relation",
            "name": "沈砚-顾青",
            "summary": "旧识，见面不说话",
            "fields": {"关系": "旧识"},
            "anchor": "顾青抬头看了他一眼",
        },
        {
            "kind": "event",
            "name": "雨夜来访",
            "summary": "沈砚在雨夜带着断剑来找顾青",
            "fields": {},
            "anchor": "雨夜里，沈砚推门进来",
        },
        {
            "kind": "foreshadow",
            "name": "断剑的来历",
            "anchor": "他把断剑放在桌上",
        },
        {
            "kind": "entity",
            "name": "不存在的剑",
            "summary": "锚点不在正文里，应当被丢弃",
            "fields": {},
            "anchor": "他掏出一把不存在的剑",
        },
    ]
}


def wait_terminal(client: TestClient, run_id: str, *, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 未在 {timeout}s 内结束")


def run_extraction(client: TestClient, chapter_id: str, *, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """调用抽取 handler（等同后台 worker 跑一次任务）。"""
    with SessionLocal() as session:
        handle = extract_service.handle_extract_job
        from wenmo.storage.models.writing import Chapter

        chapter = session.scalars(select(Chapter).where(Chapter.id == uuid.UUID(chapter_id))).first()
        assert chapter is not None
        job = Job(
            kind="extract_assets",
            idempotency_key=f"test-{uuid.uuid4().hex}",
            project_id=chapter.project_id,
            target_type="chapter",
            target_id=chapter_id,
            payload={"chapter_id": chapter_id, "revision": chapter.finalized_revision or chapter.current_revision},
        )
        return dict(handle(session, job))


def test_extract_and_search_assets_without_review(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content=CONTENT)

    # 直接定稿，由测试调用抽取 handler，避免后台任务消费同一份假模型脚本。
    with SessionLocal() as db:
        chapter_service.finalize_chapter(db, chapter_id=uuid.UUID(chapter["id"]))

    fake_model.push({"text": json.dumps(EXTRACT_PAYLOAD, ensure_ascii=False)})
    result = run_extraction(client, chapter["id"])
    assert result["created"] == 3, result
    assert any("不存在的剑" in item for item in result["skipped"])

    queue = client.get(f"/api/projects/{project['id']}/assets/queue").json()
    names = {item["name"] for item in queue["confirmed"]}
    assert names == {"沈砚", "断剑", "沈砚-顾青"}

    # 证据：区间 + 摘录 + 哈希（原文按修订切片回来）
    shen = next(item for item in queue["confirmed"] if item["name"] == "沈砚")
    detail = client.get(f"/api/assets/{shen['id']}").json()
    assert detail["evidence"][0]["excerpt"] == "沈砚推门进来"
    assert detail["evidence"][0]["valid"] is True
    assert detail["valid_evidence_count"] == 1
    assert detail["participates"] is True
    assert queue["candidate"] == []

    # 首次模型请求只暴露工具，模型主动查找后才收到资产内容。
    session = make_session(client, project["id"], chapter_id=chapter["id"])
    fake_model.push({"tool_calls": [{"name": "asset_search", "arguments": {"query": "沈三", "kind": "entity"}}]})
    fake_model.push({"text": "沈砚是个剑客。"})
    created = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "沈砚这个人怎么写的？", "request_key": uuid.uuid4().hex},
    )
    run = wait_terminal(client, created.json()["run_id"])
    assert run["status"] == "finished"
    assert run["tool_calls"][0]["status"] == "ok"
    first_request = fake_model.chat_requests[-2]
    assert "asset_search" in str(first_request["tools"])
    assert not any("雨夜来访的剑客" in str(message) for message in first_request["messages"])
    tool_message = next(item for item in fake_model.chat_requests[-1]["messages"] if item["role"] == "tool")
    assets = json.loads(tool_message["content"])["data"]["assets"]
    assert [item["asset_id"] for item in assets] == [shen["id"]]
    assert assets[0]["summary"] == "雨夜来访的剑客"
    assert assets[0]["sources"][0]["chapter_id"] == chapter["id"]


def test_unconfirmed_asset_is_not_searchable(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content=CONTENT)
    with SessionLocal() as db:
        asset_service.upsert_candidate(
            db, project_id=uuid.UUID(project["id"]), kind="entity", name="沈砚", fields={"身份": "剑客"},
        )

    session = make_session(client, project["id"], chapter_id=chapter["id"])
    fake_model.push({"tool_calls": [{"name": "asset_search", "arguments": {"query": "沈砚"}}]})
    fake_model.push({"text": "我不了解这个人。"})
    created = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "说说沈砚", "request_key": uuid.uuid4().hex},
    )
    run = wait_terminal(client, created.json()["run_id"])
    assert run["status"] == "finished"
    tool_message = next(item for item in fake_model.chat_requests[-1]["messages"] if item["role"] == "tool")
    assert json.loads(tool_message["content"])["data"]["assets"] == []


def test_chapter_updates_merge_into_one_editable_asset(client, created_projects, monkeypatch):
    project = make_project(client, created_projects)
    monkeypatch.setattr(extract_service, "resolve_model", lambda _: object())

    def extract(anchor, summary, fields, name="沈砚"):
        chapter = make_chapter(client, project["id"], content=anchor)
        item = {"kind": "entity", "name": name, "summary": summary, "fields": fields, "anchor": anchor}
        monkeypatch.setattr(
            extract_service, "chat_completion", lambda **_: SimpleNamespace(content=json.dumps({"items": [item]}))
        )
        return run_extraction(client, chapter["id"]), chapter

    extract("沈砚靠替人押镖糊口", "以押镖为生", {"职业": "镖师"})
    _, second = extract("沈砚面对责问一言不发", "话少谨慎", {"性格": "谨慎"})
    queue_path = f"/api/projects/{project['id']}/assets/queue"
    queue = client.get(queue_path).json()
    assert not queue["candidate"] and not queue["conflict"]
    [asset] = queue["confirmed"]
    path = f"/api/assets/{asset['id']}"
    detail = client.get(path).json()
    assert detail["versions"][0]["fields"] == {"职业": "镖师", "性格": "谨慎"}
    assert detail["versions"][0]["summary"] == "以押镖为生\n话少谨慎"
    assert run_extraction(client, second["id"])["versioned"] == 0
    changes = {"expected_version": detail["current_version"], "name": "沈三", "summary": "作者订正",
               "fields": {"职业": "游侠"}}
    edited = client.patch(path, json=changes)
    assert edited.status_code == 200, edited.text
    assert client.patch(path, json=changes).status_code == 409
    extract("沈砚说起早年在北城的日子", "早年住在北城", {"职业": "镖师", "性格": "谨慎", "旧居": "北城"})
    updated = client.get(path).json()
    assert updated["name"] == "沈三"
    assert updated["versions"][0]["fields"] == {"职业": "游侠", "旧居": "北城"}
    assert updated["versions"][0]["summary"] == "作者订正"
    assert updated["valid_evidence_count"] == 3
    assert len(client.get(queue_path).json()["confirmed"]) == 1
    rejected = client.post(f"{path}/reject", json={"reason": "不再需要"})
    assert rejected.status_code == 200
    assert rejected.json() == {"id": asset["id"], "status": "deleted"}
    assert client.get(path).status_code == 404
    with SessionLocal() as db:
        asset_id = uuid.UUID(asset["id"])
        assert db.get(Asset, asset_id) is None
        assert db.scalar(select(AssetVersion.id).where(AssetVersion.asset_id == asset_id)) is None
        assert db.scalar(select(AssetEvidence.id).where(AssetEvidence.asset_id == asset_id)) is None
    assert client.get(f"/api/chapters/{second['id']}").status_code == 200
    assert all(not items for items in client.get(queue_path).json().values())


def test_legacy_plot_asset_is_retained_but_excluded_from_asset_library(client, created_projects):
    project_id = uuid.UUID(make_project(client, created_projects)["id"])
    chapter = make_chapter(client, str(project_id), content="断剑来自北境")
    chapter_id = uuid.UUID(chapter["id"])
    with SessionLocal() as db:
        asset = Asset(project_id=project_id, kind="event", name="断剑来自北境", status="confirmed", current_version=1)
        db.add(asset)
        db.flush()
        db.add(AssetEvidence(asset_id=asset.id, version=1, chapter_id=chapter_id, revision=1, start=0, end=6,
                             excerpt_hash="0" * 64))
        db.commit()
        asset_id = asset.id
        assert recall_service.recall(db, project_id=project_id, text=asset.name, chapter_id=chapter_id) == []
    assert client.get(f"/api/projects/{project_id}/assets").json() == []
    response = client.get(f"/api/assets/{asset_id}")
    assert response.status_code == 200
    assert response.json()["participates"] is False


def test_revalidate_after_rewrite_marks_needs_review(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """重新定稿后正文改写 → 旧证据失效 → 已确认资产进待复核。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content=CONTENT)
    client.post(f"/api/chapters/{chapter['id']}/finalize")
    fake_model.push({"text": json.dumps(EXTRACT_PAYLOAD, ensure_ascii=False)})
    run_extraction(client, chapter["id"])

    queue = client.get(f"/api/projects/{project['id']}/assets/queue").json()
    shen = next(item for item in queue["confirmed"] if item["name"] == "沈砚")

    # 作者把这段彻底改写：锚点找不到了
    rewritten = "晴天的午后，一个陌生男人推门进来。\n他手里什么都没拿。"
    saved = client.put(
        f"/api/chapters/{chapter['id']}/content",
        json={"content": rewritten, "expected_revision": 1},
    )
    assert saved.status_code == 200, saved.text

    fake_model.push({"text": json.dumps({"items": []}, ensure_ascii=False)})
    result = run_extraction(client, chapter["id"])
    assert result["revalidated"]["invalidated"] >= 1

    detail = client.get(f"/api/assets/{shen['id']}").json()
    assert detail["status"] == "needs_review"
    assert detail["valid_evidence_count"] == 0
    assert "证据" in detail["note"]
    assert detail["participates"] is False

    # 没有有效证据时不允许确认
    retried = client.post(f"/api/assets/{shen['id']}/confirm", json={})
    assert retried.status_code == 409
    assert retried.json()["code"] == "ASSET_NEEDS_EVIDENCE"


def test_conflict_detection_and_resolution(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """同一资产的新说法与已确认内容不一致 → 冲突队列 → 裁决保留哪一版。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content=CONTENT)
    client.post(f"/api/chapters/{chapter['id']}/finalize")
    fake_model.push({"text": json.dumps(EXTRACT_PAYLOAD, ensure_ascii=False)})
    run_extraction(client, chapter["id"])

    queue = client.get(f"/api/projects/{project['id']}/assets/queue").json()
    shen = next(item for item in queue["confirmed"] if item["name"] == "沈砚")

    # 第二次"同一资产、不同说法"：直接走服务层登记新版本。
    # 冲突判定是资产层规则，不该依赖"模型这次恰好返回了什么"（脚本顺序一乱就随机失败）。
    from wenmo.memory import assets as asset_service
    from wenmo.storage.session import SessionLocal

    with SessionLocal() as session:
        from sqlalchemy import select

        from wenmo.storage.models.writing import Chapter

        row = session.scalars(select(Chapter).where(Chapter.id == uuid.UUID(chapter["id"]))).first()
        assert row is not None
        hit = None
        from wenmo.memory import anchors as anchor_service

        hit = anchor_service.locate(CONTENT, "沈砚推门进来")
        assert hit is not None
        outcome = asset_service.upsert_candidate(
            session,
            project_id=uuid.UUID(project["id"]),
            kind="entity",
            name="沈砚",
            fields={"身份": "剑客", "年龄": "约四十"},
            summary="雨夜来访的剑客",
            evidence=[
                asset_service.EvidenceInput(
                    chapter_id=row.id,
                    revision=1,
                    start=hit.start,
                    end=hit.end,
                    excerpt_hash=hit.excerpt_hash,
                    anchor="沈砚推门进来",
                )
            ],
        )
    assert outcome.conflict_fields, "同一资产的字段变化应被识别为冲突"

    queue = client.get(f"/api/projects/{project['id']}/assets/queue").json()
    assert [item["name"] for item in queue["conflict"]] == ["沈砚"]
    detail = client.get(f"/api/assets/{shen['id']}").json()
    assert "不一致" in detail["note"]
    assert detail["current_version"] == 2

    resolved = client.post(f"/api/assets/{shen['id']}/resolve-conflict", json={"keep_version": 1})
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["status"] == "confirmed"
    assert resolved.json()["current_version"] == 1
    assert resolved.json()["note"] == ""


def test_handoff_carries_context_not_write_grant(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content=CONTENT)
    session = make_session(client, project["id"], chapter_id=chapter["id"])

    fake_model.push({"text": "这一章的开头偏慢，结尾留白不错。"})
    first = client.post(
        "/api/agent/runs",
        json={"session_id": session["id"], "message": "这一章开头怎么样？", "request_key": uuid.uuid4().hex},
    )
    wait_terminal(client, first.json()["run_id"])

    preview = client.post("/api/handoffs/preview", json={"session_id": session["id"]})
    assert preview.status_code == 200
    assert "作者：" in preview.json()["summary"]

    handoff = client.post(
        "/api/handoffs",
        json={
            "project_id": project["id"],
            "from_session_id": session["id"],
            "summary": "已定：开头偏慢，结尾留白；下一步把雨夜那段收紧。",
            "title": "雨夜这一章",
        },
    )
    assert handoff.status_code == 201, handoff.text
    handoff_id = handoff.json()["id"]

    resumed = client.post(
        "/api/agent/sessions",
        json={"project_id": project["id"], "chapter_id": chapter["id"], "handoff_id": handoff_id},
    )
    assert resumed.status_code == 201, resumed.text
    assert resumed.json()["handoff_id"] == handoff_id

    # 新会话：交接摘要进上下文，但**不**授予写正文
    fake_model.push(
        {"tool_calls": [{"name": "chapter_propose", "arguments": {"content": "模型自作主张的新正文。"}}]},
        {"text": "好的，我记住了。"},
    )
    created = client.post(
        "/api/agent/runs",
        json={
            "session_id": resumed.json()["id"],
            "message": "接着上次说，这段该怎么收？",
            "request_key": uuid.uuid4().hex,
        },
    )
    run = wait_terminal(client, created.json()["run_id"])
    assert run["intent"] == "discuss"
    sources = (run.get("context_sources") or {}).get("sources") or []
    assert any(source["kind"] == "handoff" for source in sources)
    assert "chapter_propose" not in fake_model.tool_names_sent(-1)
    results = [
        event
        for event in client.get(f"/api/agent/runs/{run['id']}/events").json()["events"]
        if event["type"] == "tool.result"
    ]
    assert results and results[0]["failure_code"] == "NOT_AUTHORIZED_FOR_TASK"

    # 交接可移除：移除后挂不上去了
    removed = client.delete(f"/api/handoffs/{handoff_id}")
    assert removed.status_code == 200
    assert removed.json()["removed_at"] is not None
    again = client.post(
        "/api/agent/sessions",
        json={"project_id": project["id"], "handoff_id": handoff_id},
    )
    assert again.status_code == 409
    assert again.json()["code"] == "HANDOFF_REMOVED"
    listed = client.get(f"/api/projects/{project['id']}/handoffs").json()
    assert listed == []


def test_recall_prefers_exact_name(
    client: TestClient,
    created_projects: list[str],
) -> None:
    """精确命中优先于相似度补召回（词法相似度只做补充）。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content=CONTENT)
    project_id = uuid.UUID(project["id"])
    chapter_id = uuid.UUID(chapter["id"])

    from wenmo.memory import anchors as anchor_service
    from wenmo.memory import recall as recall_service

    with SessionLocal() as session:
        from wenmo.storage.models.writing import Chapter

        row = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
        assert row is not None
        content = CONTENT
        for name, anchor in (("沈砚", "沈砚推门进来"), ("断剑", "他把断剑放在桌上")):
            hit = anchor_service.locate(content, anchor)
            assert hit is not None
            asset_service.upsert_candidate(
                session,
                project_id=project_id,
                kind="entity",
                name=name,
                fields={},
                summary=f"{name}的说明",
                evidence=[
                    asset_service.EvidenceInput(
                        chapter_id=chapter_id,
                        revision=1,
                        start=hit.start,
                        end=hit.end,
                        excerpt_hash=hit.excerpt_hash,
                        anchor=anchor,
                    )
                ],
            )
            asset = asset_service.list_assets(session, project_id=project_id, kind="entity")
            target = next(item for item in asset if item.name == name)
            asset_service.confirm(session, asset_id=target.id)

        recalled = recall_service.recall(session, project_id=project_id, text="沈砚的来历", chapter_id=chapter_id)
        assert recalled[0].asset.name == "沈砚"
        assert recalled[0].matched == recall_service.MATCH_EXACT_NAME
