"""集成用例的数据构造小工具（故意不放进 conftest：普通 import 更直观）。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient


def make_project(client: TestClient, created_projects: list[str], title: str = "测试作品") -> dict[str, Any]:
    response = client.post("/api/projects", json={"title": title})
    assert response.status_code == 201, response.text
    project = response.json()
    created_projects.append(project["id"])
    return project


def make_volume(client: TestClient, project_id: str, title: str = "第二卷") -> dict[str, Any]:
    response = client.post(f"/api/projects/{project_id}/volumes", json={"title": title})
    assert response.status_code == 201, response.text
    return response.json()


def make_chapter(
    client: TestClient,
    project_id: str,
    *,
    title: str = "第一章",
    content: str | None = None,
    volume_id: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"title": title}
    if volume_id:
        payload["volume_id"] = volume_id
    response = client.post(f"/api/projects/{project_id}/chapters", json=payload)
    assert response.status_code == 201, response.text
    chapter = response.json()
    if content is not None:
        written = client.put(
            f"/api/chapters/{chapter['id']}/content",
            json={"content": content, "expected_revision": 0},
        )
        assert written.status_code == 200, written.text
        chapter = written.json()
    return chapter


def make_session(client: TestClient, project_id: str, *, chapter_id: str | None = None) -> dict[str, Any]:
    response = client.post(
        "/api/agent/sessions",
        json={"project_id": project_id, "chapter_id": chapter_id, "title": "测试会话"},
    )
    assert response.status_code == 201, response.text
    return response.json()


__all__ = ["make_chapter", "make_project", "make_session", "make_volume"]
