"""M1 验收：故事线的数据与作用域。

三个通过条件（方案 §7）都在这一个文件里：

1. **作品隔离**：两部作品可以有同名故事线，但列表、详情、章关联都互不可见
2. **同章多线**：同一章可以同时关联两条故事线，解除一条不影响另一条
3. **章重排不跑偏**：关联存稳定章 ID，章移动后顺序跟着变、指向仍是原章

另加快照的"只追加"约束（版本号单调、旧版内容不变）。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.support import make_chapter, make_project
from wenmo.storage.models.storyline import Storyline
from wenmo.storage.session import SessionLocal
from wenmo.storyline import storylines as storyline_service


def make_storyline(client: TestClient, project_id: str, title: str, description: str = "") -> dict[str, Any]:
    response = client.post(f"/api/projects/{project_id}/storylines", json={"title": title, "description": description})
    assert response.status_code == 201, response.text
    return response.json()


def list_storylines(client: TestClient, project_id: str) -> list[dict[str, Any]]:
    response = client.get(f"/api/projects/{project_id}/storylines")
    assert response.status_code == 200, response.text
    rows: list[dict[str, Any]] = response.json()
    return rows


def test_same_title_in_two_projects_is_invisible(client: TestClient, created_projects: list[str]) -> None:
    """两部作品有同名故事线也互不可见。"""
    first = make_project(client, created_projects, title="雨夜长篇")
    second = make_project(client, created_projects, title="北境短篇")

    line_a = make_storyline(client, first["id"], "北境线", "追查断剑来历")
    line_b = make_storyline(client, second["id"], "北境线", "另一部作品的同名线")
    assert line_a["id"] != line_b["id"]

    rows_a = list_storylines(client, first["id"])
    rows_b = list_storylines(client, second["id"])
    assert [row["id"] for row in rows_a] == [line_a["id"]]
    assert [row["id"] for row in rows_b] == [line_b["id"]]
    assert all(row["project_id"] == first["id"] for row in rows_a)
    assert all(row["project_id"] == second["id"] for row in rows_b)

    # 同一作品内再建同名 → 明确冲突（作品内唯一，才谈得上"互不可见"）
    duplicated = client.post(f"/api/projects/{first['id']}/storylines", json={"title": "北境线"})
    assert duplicated.status_code == 409
    assert duplicated.json()["code"] == "STORYLINE_TITLE_TAKEN"

    # 跨作品串联章必须被拦（不能把另一部作品的章挂到这条线上）
    chapter_b = make_chapter(client, second["id"], title="第一章 雪原")
    crossed = client.post(f"/api/storylines/{line_a['id']}/chapters", json={"chapter_id": chapter_b["id"]})
    assert crossed.status_code == 422
    assert crossed.json()["code"] == "STORYLINE_CHAPTER_MISMATCH"

    # 另一部作品的线在第一个作品里看不到（按作品取线一律 404）
    with SessionLocal() as db:
        try:
            storyline_service.get_storyline_in_project(
                db, storyline_id=uuid.UUID(line_b["id"]), project_id=uuid.UUID(first["id"])
            )
        except Exception as exc:  # noqa: BLE001 - 只关心错误码
            assert getattr(exc, "code", None) == "STORYLINE_NOT_FOUND"
        else:  # pragma: no cover - 走不到
            raise AssertionError("跨作品取故事线应该 404")


def test_one_chapter_belongs_to_two_storylines(client: TestClient, created_projects: list[str]) -> None:
    """同章可关联两条故事线；解除一条不影响另一条。"""
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], title="第八章 雨停")
    main_line = make_storyline(client, project["id"], "主线")
    sub_line = make_storyline(client, project["id"], "暗线")

    for line in (main_line, sub_line):
        response = client.post(f"/api/storylines/{line['id']}/chapters", json={"chapter_id": chapter["id"]})
        assert response.status_code == 200, response.text
        assert [item["chapter_id"] for item in response.json()["chapters"]] == [chapter["id"]]

    detail_main = client.get(f"/api/storylines/{main_line['id']}").json()
    assert detail_main["chapter_count"] == 1
    assert detail_main["chapter_indexes"] == [chapter["global_index"]]

    removed = client.delete(f"/api/storylines/{sub_line['id']}/chapters/{chapter['id']}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["chapter_count"] == 0

    still_there = client.get(f"/api/storylines/{main_line['id']}").json()
    assert still_there["chapter_count"] == 1


def test_chapter_reorder_keeps_link_on_same_chapter(client: TestClient, created_projects: list[str]) -> None:
    """章重排后关联仍指向原章（存的是稳定章 ID，不是序号）。"""
    project = make_project(client, created_projects)
    volume_response = client.post(f"/api/projects/{project['id']}/volumes", json={"title": "第一卷"})
    assert volume_response.status_code == 201, volume_response.text
    volume = volume_response.json()

    first = make_chapter(client, project["id"], title="第一章", volume_id=volume["id"])
    second = make_chapter(client, project["id"], title="第二章", volume_id=volume["id"])
    third = make_chapter(client, project["id"], title="第三章", volume_id=volume["id"])

    line = make_storyline(client, project["id"], "追剑线")
    for chapter in (second, third):
        response = client.post(f"/api/storylines/{line['id']}/chapters", json={"chapter_id": chapter["id"]})
        assert response.status_code == 200, response.text

    before = client.get(f"/api/storylines/{line['id']}").json()
    assert [item["chapter_id"] for item in before["chapters"]] == [second["id"], third["id"]]
    assert before["chapter_indexes"] == [2, 3]

    # 把第三章移到第一章前面 → 全局序号重排
    moved = client.post(f"/api/chapters/{third['id']}/move", json={"volume_id": volume["id"], "index": 1})
    assert moved.status_code == 200, moved.text
    assert moved.json()["global_index"] == 1

    after = client.get(f"/api/storylines/{line['id']}").json()
    # 顺序跟着剧情走，但仍然是原来那两章（ID 没变，只是先后变了）
    assert [item["chapter_id"] for item in after["chapters"]] == [third["id"], second["id"]]
    assert after["chapter_indexes"] == [1, 3]
    _ = first


def test_snapshot_versions_are_append_only(client: TestClient, created_projects: list[str]) -> None:
    """快照只追加：新版本不改旧版本，指针只在故事线上移动。"""
    project = make_project(client, created_projects)
    chapter_one = make_chapter(client, project["id"], title="第一章")
    chapter_two = make_chapter(client, project["id"], title="第二章")
    line = make_storyline(client, project["id"], "主线")

    def entry(title: str, chapter: dict[str, Any], section: str = "happened") -> dict[str, Any]:
        return {
            "section": section,
            "title": title,
            "detail": f"{title} 的说明",
            "plot": {
                "chapter_id": chapter["id"],
                "chapter_index": chapter["global_index"],
                "scene_order": 0,
            },
            "sources": [{"kind": "chapter_revision", "id": chapter["id"], "chapter_id": chapter["id"]}],
        }

    with SessionLocal() as db:
        version_one = storyline_service.create_snapshot(
            db,
            storyline_id=uuid.UUID(line["id"]),
            entries=[entry("破庙相遇", chapter_one)],
            created_by="agent",
            prompt_version="storyline-archive.v1",
        )
        assert version_one.version == 1

        version_two = storyline_service.create_snapshot(
            db,
            storyline_id=uuid.UUID(line["id"]),
            entries=[entry("破庙相遇", chapter_one), entry("断剑归还", chapter_two, "decided")],
            base_version=1,
            created_by="author",
        )
        assert version_two.version == 2

        reloaded = db.scalars(select(Storyline).where(Storyline.id == uuid.UUID(line["id"]))).first()
        assert reloaded is not None
        assert reloaded.current_snapshot_version == 2

        old = storyline_service.get_snapshot(db, storyline_id=uuid.UUID(line["id"]), version=1)
        assert len(old.entries) == 1
        assert old.entries[0]["title"] == "破庙相遇"

    detail = client.get(f"/api/storylines/{line['id']}").json()
    assert detail["current_snapshot_version"] == 2
    assert detail["snapshot_count"] == 2
    assert detail["current_snapshot"]["counts"]["happened"] == 1
    assert detail["current_snapshot"]["counts"]["decided"] == 1

    history = client.get(f"/api/storylines/{line['id']}/snapshots").json()
    assert [item["version"] for item in history] == [2, 1]

    missing = client.get(f"/api/storylines/{line['id']}/snapshots/9")
    assert missing.status_code == 404
    assert missing.json()["code"] == "SNAPSHOT_NOT_FOUND"
