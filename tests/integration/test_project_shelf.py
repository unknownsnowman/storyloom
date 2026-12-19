from uuid import UUID, uuid4

from tests.integration.support import make_chapter, make_project
from wenmo.storage.models.jobs import Job
from wenmo.storage.session import SessionLocal


def test_shelf_edits_and_deletes_only_the_selected_project(client, created_projects):
    project = make_project(client, created_projects)
    other = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="书架测试正文。")
    path = f"/api/projects/{project['id']}"
    edited = client.patch(path, json={"title": "编辑后的作品", "description": "作品简介"})
    assert edited.status_code == 200
    assert edited.json()["description"] == "作品简介"

    with SessionLocal() as session:
        job = Job(project_id=UUID(project["id"]), kind="analyze_book", idempotency_key=uuid4().hex)
        session.add(job)
        session.commit()
        job_id = job.id
    blocked = client.delete(path)
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "PROJECT_BUSY"
    with SessionLocal() as session:
        job = session.get(Job, job_id)
        job.status = "ok"
        session.commit()

    assert client.delete(path).status_code == 204
    assert client.get(path).status_code == 404
    assert client.get(f"/api/chapters/{chapter['id']}").status_code == 404
    assert client.get(f"/api/projects/{other['id']}").status_code == 200
    with SessionLocal() as session:
        assert session.get(Job, job_id) is None
