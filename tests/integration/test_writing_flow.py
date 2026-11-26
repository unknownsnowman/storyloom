"""W1 写作闭环的端到端用例（真实库 + 假模型）。

覆盖清单 W1 的验收路径：

1. 生成两条候选（两个结尾）→ 预览三方差异 → 确认其中一条 → 正文产生新修订
2. 恢复旧稿 → 产生**新**修订（历史不可改写）
3. 并发修改不能被旧候选覆盖（`CANDIDATE_STALE`）
4. 重复确认返回同一个提交结果（幂等）
5. 选区候选：UTF-16 区间 + 替换文本 → 应用后只有选区变化
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.integration.support import make_chapter, make_project


def test_propose_apply_restore_roundtrip(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, object],
) -> None:
    """两个结尾 → 选一个 → 确认 → 恢复旧稿。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="开头第一段。\n结尾甲。")
    assert chapter["current_revision"] == 1

    first = client.post(
        f"/api/chapters/{chapter['id']}/candidates",
        json={
            "base_revision": 1,
            "content": "开头第一段。\n结尾甲，改得更狠。",
            "title": "结尾方案一",
        },
    )
    assert first.status_code == 201, first.text
    second = client.post(
        f"/api/chapters/{chapter['id']}/candidates",
        json={
            "base_revision": 1,
            "content": "开头第一段。\n结尾乙，温柔收束。",
            "title": "结尾方案二",
        },
    )
    assert second.status_code == 201, second.text
    candidate = second.json()
    assert candidate["can_apply"] is True
    assert candidate["stale"] is False
    # 三方差异：基础修订 = 当前正文（还没人动过）
    assert candidate["three_way"]["can_fast_forward"] is True
    assert candidate["diff"]["stats"]["added"] >= 1

    applied = client.post(f"/api/candidates/{candidate['id']}/apply", json={})
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["revision"] == 2
    assert body["already_applied"] is False

    current = client.get(f"/api/chapters/{chapter['id']}").json()
    assert current["current_revision"] == 2
    assert "结尾乙" in current["content"]

    # 重复确认：同一个提交结果，不再多写一版
    again = client.post(f"/api/candidates/{candidate['id']}/apply", json={})
    assert again.status_code == 200
    assert again.json() == {**body, "already_applied": True}
    assert client.get(f"/api/chapters/{chapter['id']}").json()["current_revision"] == 2

    # 恢复旧稿：产生新修订，旧正文原样回来
    restored = client.post(
        f"/api/chapters/{chapter['id']}/restore",
        json={"revision": 1, "expected_revision": 2},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["current_revision"] == 3
    assert "结尾甲。" in restored.json()["content"]

    revisions = client.get(f"/api/chapters/{chapter['id']}/revisions").json()
    assert [item["revision"] for item in revisions] == [3, 2, 1]
    assert revisions[-1]["created_by"] == "user"


def test_stale_candidate_never_overwrites(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, object],
) -> None:
    """候选基于旧修订时，确认必须被拒绝，并且一个字都不写。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="原正文。")

    candidate = client.post(
        f"/api/chapters/{chapter['id']}/candidates",
        json={"base_revision": 1, "content": "AI 候选正文。"},
    ).json()

    # 作者在候选生成之后自己改了一版
    edited = client.put(
        f"/api/chapters/{chapter['id']}/content",
        json={"content": "作者自己改的正文。", "expected_revision": 1},
    )
    assert edited.status_code == 200
    assert edited.json()["current_revision"] == 2

    rejected = client.post(f"/api/candidates/{candidate['id']}/apply", json={})
    assert rejected.status_code == 409
    error = rejected.json()
    assert error["code"] == "CANDIDATE_STALE"
    assert error["context"]["base_revision"] == 1
    assert error["context"]["current_revision"] == 2

    current = client.get(f"/api/chapters/{chapter['id']}").json()
    assert current["current_revision"] == 2
    assert current["content"] == "作者自己改的正文。"

    # 过期候选要能看三方差异
    view = client.get(f"/api/candidates/{candidate['id']}").json()
    assert view["stale"] is True
    assert view["can_apply"] is False
    assert view["three_way"]["can_fast_forward"] is False
    assert view["three_way"]["base_vs_current"]["stats"]["added"] >= 1

    # 手动合入之后可以重新应用
    merged = client.post(
        f"/api/candidates/{candidate['id']}/merge",
        json={"content": "作者自己改的正文。\nAI 补一句。"},
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["stale"] is False  # 手动合入把基线前移到当前修订
    assert merged.json()["can_apply"] is True
    ok = client.post(f"/api/candidates/{candidate['id']}/apply", json={})
    assert ok.status_code == 200, ok.text
    assert ok.json()["revision"] == 3
    assert "AI 补一句" in client.get(f"/api/chapters/{chapter['id']}").json()["content"]


def test_selection_candidate_uses_utf16_offsets(
    client: TestClient,
    created_projects: list[str],
    configured_model: dict[str, object],
) -> None:
    """选区候选：按 UTF-16 区间替换，只有选区变了。"""
    project = make_project(client, created_projects)
    original = "雨夜里，他推开门。"
    chapter = make_chapter(client, project["id"], content=original)

    candidate = client.post(
        f"/api/chapters/{chapter['id']}/candidates",
        json={
            "base_revision": 1,
            "replacement": "他轻轻推开门",
            "selection_start": 4,
            "selection_end": 8,
            "title": "改动作",
        },
    )
    assert candidate.status_code == 201, candidate.text
    body = candidate.json()
    assert body["kind"] == "replace_selection"
    assert body["candidate_content"] == "雨夜里，他轻轻推开门。"

    applied = client.post(f"/api/candidates/{body['id']}/apply", json={})
    assert applied.status_code == 200
    assert client.get(f"/api/chapters/{chapter['id']}").json()["content"] == "雨夜里，他轻轻推开门。"


def test_finalize_is_idempotent_per_revision(
    client: TestClient,
    created_projects: list[str],
) -> None:
    """定稿按修订幂等：同一版重复定稿只登记一个抽取任务。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="正文。")

    first = client.post(f"/api/chapters/{chapter['id']}/finalize")
    assert first.status_code == 200, first.text
    assert first.json()["chapter"]["status"] == "final"
    assert first.json()["job_created"] is True

    second = client.post(f"/api/chapters/{chapter['id']}/finalize")
    assert second.status_code == 200
    assert second.json()["job_created"] is False
    assert second.json()["job_id"] == first.json()["job_id"]

    jobs = client.get(f"/api/jobs?project_id={project['id']}").json()["jobs"]
    assert len([job for job in jobs if job["kind"] == "extract_assets"]) == 1
