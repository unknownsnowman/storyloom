"""引用锚到正文（E4 行内引用标记）：锚点必须真的落在那一版正文里。

背景：引用原本只记"来源文档的哪一段"，正文侧没有锚点；于是正文里的引用标记只能拿
来源偏移去套章节文本——两个坐标系混用，标出来的位置是错的。补了 `chapter_start/chapter_end`
之后，这里要钉住三件事：

1. 锚点能存能读（列表里带回来）
2. 锚点必须与当前正文范围一致（越界 / 只有一半 / 空区间都 422）
3. 没锚点的引用仍然合法（历史数据、或作者没选正文就引用），只是不画标记
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from tests.integration.support import make_chapter, make_project, unique_note
from wenmo.references import documents as document_service
from wenmo.storage.models.jobs import Job
from wenmo.storage.session import SessionLocal

NOTE_MD = unique_note("# 雨夜设定\n\n沈砚在雨夜带着断剑来找顾青。\n").encode()


def _upload(client: TestClient, project_id: str) -> dict[str, Any]:
    response = client.post(
        f"/api/projects/{project_id}/documents",
        params={"filename": "雨夜设定.md"},
        content=NOTE_MD,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _ingest(document_id: str) -> None:
    with SessionLocal() as session:
        job = Job(
            kind="ingest_document",
            idempotency_key=f"test-{uuid.uuid4().hex}",
            target_type="document",
            target_id=document_id,
            payload={"document_id": document_id, "path": str(document_service.upload_path_for(document_id))},
        )
        document_service.handle_ingest_job(session, job)


def _prepare(client: TestClient, created_projects: list[str]) -> tuple[str, str, str]:
    project = make_project(client, created_projects, title="引用锚点作品")
    chapter = make_chapter(
        client, project["id"], title="第一章", content="雨夜里，顾青推门进来。\n\n他把断剑放在桌上。\n"
    )
    uploaded = _upload(client, project["id"])
    _ingest(uploaded["document"]["id"])
    return project["id"], chapter["id"], uploaded["document"]["id"]


def test_citation_with_chapter_anchor_is_stored_and_listed(client: TestClient, created_projects: list[str]) -> None:
    project_id, chapter_id, document_id = _prepare(client, created_projects)

    created = client.post(
        "/api/citations",
        json={
            "chapter_id": chapter_id,
            "document_id": document_id,
            "start": 0,
            "end": 12,
            "chapter_start": 4,
            "chapter_end": 12,
            "note": "断剑的来历",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["chapter_start"] == 4
    assert body["chapter_end"] == 12

    listed = client.get(f"/api/projects/{project_id}/citations").json()
    row = next(item for item in listed if item["id"] == body["id"])
    assert row["chapter_start"] == 4
    assert row["chapter_end"] == 12
    # 来源偏移与正文锚点是两套坐标：
    assert (row["start"], row["end"]) == (0, 12)


def test_citation_without_anchor_is_still_valid(client: TestClient, created_projects: list[str]) -> None:
    _project_id, chapter_id, document_id = _prepare(client, created_projects)
    created = client.post(
        "/api/citations",
        json={"chapter_id": chapter_id, "document_id": document_id, "start": 0, "end": 12, "note": "没锚点"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["chapter_start"] is None
    assert created.json()["chapter_end"] is None


def test_invalid_anchors_are_rejected(client: TestClient, created_projects: list[str]) -> None:
    _, chapter_id, document_id = _prepare(client, created_projects)
    base = {"chapter_id": chapter_id, "document_id": document_id, "start": 0, "end": 12}

    half = client.post("/api/citations", json={**base, "chapter_start": 4})
    assert half.status_code == 422
    assert half.json()["code"] == "CITATION_ANCHOR_INVALID"

    empty = client.post("/api/citations", json={**base, "chapter_start": 6, "chapter_end": 6})
    assert empty.status_code == 422
    assert empty.json()["code"] == "CITATION_ANCHOR_INVALID"

    beyond = client.post("/api/citations", json={**base, "chapter_start": 4, "chapter_end": 99999})
    assert beyond.status_code == 422
    assert beyond.json()["code"] == "CITATION_ANCHOR_INVALID"
    assert beyond.json()["context"]["length"] > 0


def test_chapter_anchor_is_utf16_based(client: TestClient, created_projects: list[str]) -> None:
    """emoji 占 2 个 UTF-16 码元：锚点按码元算，锚在 emoji 之后要能对上。"""
    project = make_project(client, created_projects, title="锚点口径")
    text = "他说：「走。」🙂 然后转身。\n"
    chapter = make_chapter(client, project["id"], title="第一章", content=text)
    uploaded = _upload(client, project["id"])
    _ingest(uploaded["document"]["id"])

    # 「走」到 emoji 结束：按 UTF-16 码元数
    start = text.index("走")
    end = text.index("🙂") + 2
    created = client.post(
        "/api/citations",
        json={
            "chapter_id": chapter["id"],
            "document_id": uploaded["document"]["id"],
            "start": 0,
            "end": 12,
            "chapter_start": start,
            "chapter_end": end,
        },
    )
    assert created.status_code == 201, created.text
    assert (created.json()["chapter_start"], created.json()["chapter_end"]) == (start, end)

    # 落库的锚点在同一版正文上切片，正好是选中的那几个字符（含 emoji）
    with SessionLocal() as session:
        from wenmo.storage.models.references import Citation

        row = session.scalars(select(Citation).where(Citation.id == uuid.UUID(created.json()["id"]))).one()
        assert row.chapter_start == start
        assert row.chapter_end == end
