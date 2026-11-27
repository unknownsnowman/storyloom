"""M4 验收：结案与长期沉淀。

通过条件（方案 §7）：

1. **结案后快照停止更新**：归档被拒（`STORYLINE_CLOSED`），当前快照版不再动
2. **结案后停止默认召回**：新会话按目标章自动加载时看不到已结案线
3. **作者可回看**：已结案线仍能显式选中参与，历史快照可查
4. **重新开启从冻结版本派生下一版**（冻结版内容不变）
5. **独立确认后的全书资产可被其他故事线召回**
6. 章重排后坐标对不上的条目要交作者复核
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.integration.support import make_chapter, make_project, make_session
from wenmo.memory import recall as recall_service
from wenmo.storage.session import SessionLocal
from wenmo.storyline import storylines as storyline_service
from wenmo.testing.fake_model import FakeModel


def make_storyline(client: TestClient, project_id: str, title: str) -> dict[str, Any]:
    response = client.post(f"/api/projects/{project_id}/storylines", json={"title": title})
    assert response.status_code == 201, response.text
    return response.json()


def entry(title: str, *, section: str, chapter: dict[str, Any], detail: str = "", reveal_at: int | None = None) -> dict:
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


def run_chat(client: TestClient, session_id: str, *, target_chapter_id: str, text: str = "接着写") -> dict[str, Any]:
    import time

    response = client.post(
        "/api/agent/runs",
        json={
            "session_id": session_id,
            "message": text,
            "request_key": uuid.uuid4().hex,
            "target_chapter_id": target_chapter_id,
        },
    )
    assert response.status_code == 200, response.text
    run_id = response.json()["run_id"]
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.05)
    raise AssertionError("运行未结束")


def test_closed_storyline_stops_archiving_and_default_recall(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """结案后：不再接收归档、不再被默认召回，但作者可以显式用它。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(
        client, project["id"], title="第一章 雨夜", content="雨夜里，顾青认出剑身上的砚字。断剑来自北境。"
    )
    next_chapter = make_chapter(client, project["id"], title="第二章 断剑", content="断剑被放回桌上。")
    line = make_storyline(client, project["id"], "断剑线")
    for item in (chapter, next_chapter):
        client.post(f"/api/storylines/{line['id']}/chapters", json={"chapter_id": item["id"]})
    seed_snapshot(line["id"], [entry("断剑来自北境", section="happened", chapter=chapter)])
    seed_snapshot(
        line["id"],
        [
            entry("断剑来自北境", section="happened", chapter=chapter),
            entry("第 9 章让沈砚开口", section="decided", chapter=chapter, detail="沈砚自己说要写出来"),
        ],
    )

    preview = client.get(f"/api/storylines/{line['id']}/close-preview")
    assert preview.status_code == 200, preview.text
    assert preview.json()["version"] == 2
    assert {item["title"] for item in preview.json()["promotable"]} >= {"断剑来自北境", "第 9 章让沈砚开口"}
    # "断剑来自北境" 能在正文里定位到 → 有证据；"第 9 章让沈砚开口" 定位不到
    by_title = {item["title"]: item for item in preview.json()["promotable"]}
    assert by_title["断剑来自北境"]["has_evidence"] is True
    assert by_title["第 9 章让沈砚开口"]["has_evidence"] is False

    closed = client.post(f"/api/storylines/{line['id']}/close", json={"note": "这一卷收尾"})
    assert closed.status_code == 200, closed.text
    assert closed.json()["status"] == "closed"
    assert closed.json()["frozen_version"] == 2

    # 再点一次结案：幂等，不重复
    again = client.post(f"/api/storylines/{line['id']}/close", json={})
    assert again.json()["already_closed"] is True
    assert again.json()["frozen_version"] == 2

    # 1) 不再接收归档
    agent_session = make_session(client, project["id"], chapter_id=chapter["id"])
    with SessionLocal() as db:
        from wenmo.storage.models.agent import AgentMessage

        message = AgentMessage(
            session_id=uuid.UUID(agent_session["id"]),
            role="user",
            parts=[{"type": "text", "text": "这条线索还想补一句"}],
        )
        db.add(message)
        db.commit()
        db.refresh(message)
        message_id = str(message.id)
    rejected = client.post(f"/api/storylines/{line['id']}/archives", json={"message_ids": [message_id]})
    assert rejected.status_code == 409
    assert rejected.json()["code"] == "STORYLINE_CLOSED"

    # 2) 默认召回不再加载它（新会话按目标章自动加载时看不到）
    auto_session = make_session(client, project["id"], chapter_id=chapter["id"])
    fake_model.push({"text": "随便聊聊。"})
    auto_run = run_chat(client, auto_session["id"], target_chapter_id=chapter["id"])
    assert auto_run["storyline_ids"] == []
    assert "断剑来自北境" not in messages_text(fake_model, 0)

    # 3) 作者显式选中仍可回看（已结案也参与，并标明冻结版）
    explicit_session = make_session(client, project["id"], chapter_id=chapter["id"])
    attached = client.post(f"/api/agent/sessions/{explicit_session['id']}/storyline", json={"storyline_id": line["id"]})
    assert attached.status_code == 200, attached.text
    fake_model.push({"text": "按已结案的设定来。"})
    explicit_run = run_chat(client, explicit_session["id"], target_chapter_id=chapter["id"])
    assert explicit_run["storyline_ids"] == [line["id"]]
    sent = messages_text(fake_model, 1)
    assert "断剑来自北境" in sent
    assert "已结案" in sent

    # 4) 重新开启：从冻结版派生下一版，冻结版内容不变
    reopened = client.post(f"/api/storylines/{line['id']}/reopen", json={"note": "继续写第二卷"})
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["status"] == "active"
    assert reopened.json()["snapshot_version"] == 3
    detail = client.get(f"/api/storylines/{line['id']}").json()
    assert detail["current_snapshot_version"] == 3
    assert detail["closed_snapshot_version"] == 2
    frozen = client.get(f"/api/storylines/{line['id']}/snapshots/2").json()
    derived = client.get(f"/api/storylines/{line['id']}/snapshots/3").json()
    assert frozen["base_version"] is None  # 手工种的第 2 版没有 base_version
    assert derived["base_version"] == 2
    assert [item["title"] for item in frozen["entries"]] == [item["title"] for item in derived["entries"]]

    # 重新开启后又能归档了
    scripted = {
        "summary": "补一条",
        "ops": [
            {
                "op": "add",
                "section": "open",
                "title": "砚字是谁刻的",
                "detail": "还没定",
                "plot": {"chapter_id": chapter["id"]},
                "sources": [message_id],
            }
        ],
    }
    import json

    fake_model.push({"text": json.dumps(scripted, ensure_ascii=False)})
    from tests.integration.test_storyline_archive import run_pending_archive_job

    batch = client.post(f"/api/storylines/{line['id']}/archives", json={"message_ids": [message_id]}).json()
    run_pending_archive_job(batch["batch_id"])
    assert client.get(f"/api/archive-batches/{batch['batch_id']}").json()["status"] == "needs_review"


def test_promoted_asset_is_confirmable_and_recallable(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, Any],
    fake_model: FakeModel,
) -> None:
    """结案时提成全书资产候选 → 作者独立确认 → 别的故事线/章节能召回它。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(
        client, project["id"], title="第一章 雨夜", content="雨夜里，顾青认出剑身上的砚字。断剑来自北境。"
    )
    other_chapter = make_chapter(client, project["id"], title="第五章 北境", content="北境的风很硬。")
    line = make_storyline(client, project["id"], "断剑线")
    other_line = make_storyline(client, project["id"], "北境线")
    client.post(f"/api/storylines/{other_line['id']}/chapters", json={"chapter_id": other_chapter["id"]})
    seed_snapshot(
        line["id"],
        [
            entry(
                "断剑来自北境",
                section="happened",
                chapter=chapter,
                detail="断剑来自北境，是沈砚带回来的",
            )
        ],
    )

    closed = client.post(f"/api/storylines/{line['id']}/close", json={"promote": True})
    assert closed.status_code == 200, closed.text
    promoted = closed.json()["promoted"]
    assert promoted["created"] == 1
    assert promoted["missing_evidence"] == []
    asset_id = promoted["asset_ids"][0]

    # 提成的是**候选**，还没参与写作
    asset = client.get(f"/api/assets/{asset_id}").json()
    assert asset["status"] == "candidate"
    assert asset["participates"] is False
    with SessionLocal() as db:
        recalled = recall_service.recall(
            db,
            project_id=uuid.UUID(project["id"]),
            text="断剑来自北境这事还要不要写",
            chapter_id=uuid.UUID(other_chapter["id"]),
        )
    assert recalled == []

    # 作者独立确认后 → 参与写作，并能在别的故事线/章节被召回
    confirmed = client.post(f"/api/assets/{asset_id}/confirm", json={})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["participates"] is True

    with SessionLocal() as db:
        recalled = recall_service.recall(
            db,
            project_id=uuid.UUID(project["id"]),
            text="断剑来自北境这事还要不要写",
            chapter_id=uuid.UUID(other_chapter["id"]),
        )
    assert [item.asset.name for item in recalled] == ["断剑来自北境"]

    # 另一条故事线的运行里也能看到它（全书资产不跟故事线绑定）
    agent_session = make_session(client, project["id"], chapter_id=other_chapter["id"])
    client.post(f"/api/agent/sessions/{agent_session['id']}/storyline", json={"storyline_id": other_line["id"]})
    fake_model.push({"text": "那就按全书设定写。"})
    run = run_chat(
        client, agent_session["id"], target_chapter_id=other_chapter["id"], text="断剑来自北境，第五章怎么用？"
    )
    assert run["storyline_ids"] == [other_line["id"]]
    sent = messages_text(fake_model, 0)
    assert "断剑来自北境" in sent
    assert "【已确认的作品设定" in sent


def test_plot_check_flags_entries_after_chapter_reorder(client: TestClient, created_projects: list[str]) -> None:
    """章重排改了剧情顺序：快照里记的章序对不上时要能被查出来（交作者复核）。"""
    project = make_project(client, created_projects)
    volume = client.post(f"/api/projects/{project['id']}/volumes", json={"title": "第一卷"}).json()
    first = make_chapter(client, project["id"], title="第一章", content="顾青认出断剑。", volume_id=volume["id"])
    second = make_chapter(client, project["id"], title="第二章", content="断剑放回桌上。", volume_id=volume["id"])
    line = make_storyline(client, project["id"], "断剑线")
    seed_snapshot(
        line["id"],
        [
            entry("第二章才有的事", section="happened", chapter=second),
            entry("第一章的事", section="happened", chapter=first),
        ],
    )

    before = client.get(f"/api/storylines/{line['id']}/plot-check").json()
    assert before["ok"] is True
    assert before["drifted"] == []

    # 把第二章移到第一章前面 → 章序重排
    moved = client.post(f"/api/chapters/{second['id']}/move", json={"volume_id": volume["id"], "index": 1})
    assert moved.status_code == 200, moved.text

    after = client.get(f"/api/storylines/{line['id']}/plot-check").json()
    assert after["ok"] is False
    drifted = {item["title"]: item for item in after["drifted"]}
    assert drifted["第二章才有的事"]["recorded_chapter_index"] == 2
    assert drifted["第二章才有的事"]["current_chapter_index"] == 1

    # 快照本身不可变：结案预览里照样提示"坐标已经变了"
    preview = client.get(f"/api/storylines/{line['id']}/close-preview").json()
    # 两章互换位置后，两条条目的记录章序都对不上了
    assert {item["title"] for item in preview["drifted"]} == {"第一章的事", "第二章才有的事"}
