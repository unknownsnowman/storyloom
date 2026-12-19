from uuid import UUID

from tests.integration.support import make_project
from wenmo.jobs.scheduler import run_one
from wenmo.storage.models.books import BookFinding
from wenmo.storage.models.jobs import Job
from wenmo.storage.session import SessionLocal
from wenmo.writing.book_analysis import handle_analysis_job

FIRST = "沈砚把断剑交给了北门守卒。"
SECOND = "旧剑客沈砚最终从北门离开。"


def test_bulk_delete_validates_the_entire_batch(client, created_projects):
    first = make_project(client, created_projects)
    other = make_project(client, created_projects)
    with SessionLocal() as session:
        rows = [
            BookFinding(project_id=UUID(project["id"]), kind="character", identity=title, title=title,
                        aliases=[], evidence=[], summary="", version=1)
            for project, title in ((first, "甲"), (first, "乙"), (other, "丙"))
        ]
        session.add_all(rows)
        session.commit()
        a, b, c = (str(row.id) for row in rows)
    root = f"/api/projects/{first['id']}"

    def delete(*entries):
        return client.post(f"{root}/book-findings/batch-delete", json={
            "items": [{"id": item_id, "expected_version": version} for item_id, version in entries],
        })

    assert delete((a, 1), (b, 2)).status_code == 409
    assert delete((a, 1), (c, 1)).status_code == 404
    assert delete((a, 1), (a, 1)).status_code == 422
    assert {item["id"] for item in client.get(f"{root}/book-analysis").json()["items"]} == {a, b}
    assert delete((a, 1), (b, 1)).status_code == 204
    assert client.get(f"{root}/book-analysis").json()["items"] == []
    assert client.get(f"/api/projects/{other['id']}/book-analysis").json()["items"][0]["id"] == c


def _response():
    return (
        {
            "text": '{"items":[{"kind":"character","title":"沈砚","aliases":["旧剑客"],'
            '"summary":"把断剑托付给守卒","evidence":"' + FIRST + '"},'
            '{"kind":"storyline","title":"断剑归还","summary":"在北门交出断剑","evidence":"' + FIRST + '"},'
            '{"kind":"setting","title":"虚构结果","summary":"无对应出处","evidence":"abcdefghijk"}]}'
        },
        {
            "text": '{"items":[{"kind":"character","title":"旧剑客","aliases":["沈砚"],'
            '"summary":"最终从北门离开","evidence":"' + SECOND + '"},'
            '{"kind":"storyline","title":"断剑归还","summary":"交剑后离开北门","evidence":"' + SECOND + '"}]}'
        },
    )


def _run(job_id):
    with SessionLocal() as session:
        job = session.get(Job, UUID(job_id))
        report = run_one(session, job, handle_analysis_job)
        assert report.status == "ok", report.last_error
        assert report.result["done"] == 2


def test_book_import_and_auto_publication_allow_correction(
    client,
    created_projects,
    configured_model,
    fake_model,
):
    parsed = client.post(
        "/api/book-imports", params={"filename": "完稿.txt"}, content=f"第一章\n🙂{FIRST}\n第二章\n{SECOND}".encode()
    )
    assert parsed.status_code == 201, parsed.text
    preview = parsed.json()
    assert len(preview["chapters"]) == 2
    commit = f"/api/book-imports/{preview['id']}/commit"
    payload = {
        "title": "分析验收",
        "chapters": [{"title": "交剑", "volume": "卷一"}, {"title": "离开", "volume": "卷一"}],
    }
    imported = client.post(commit, json=payload)
    assert imported.status_code == 200, imported.text
    project = imported.json()["id"]
    created_projects.append(project)
    assert client.post(commit, json=payload).json()["id"] == project
    tree = client.get(f"/api/projects/{project}/tree").json()
    assert [item["title"] for item in tree["volumes"][0]["chapters"]] == ["交剑", "离开"]

    path = f"/api/projects/{project}/book-analysis"
    job = client.post(path)
    assert job.status_code == 202, job.text
    assert client.post(path).json()["id"] == job.json()["id"]
    fake_model.push(*_response())
    _run(job.json()["id"])
    report = client.get(path).json()
    assets = {item["kind"]: item for item in report["items"]}
    assert set(assets) == {"storyline", "character"}
    character = assets["character"]
    assert character["aliases"] == ["旧剑客"]
    assert [item["excerpt"] for item in character["evidence"]] == [FIRST, SECOND]
    assert character["evidence"][0]["start"] == 2
    assert character["evidence"][0]["chapter_title"] == "交剑"
    assert not character["corrected"]

    reused = f"/api/projects/{project}/book-findings/{character['id']}/reuse"
    adopted = client.post(reused)
    assert adopted.status_code == 200, adopted.text
    assert client.post(reused).json() == adopted.json()
    asset = client.get("/api/assets/" + adopted.json()["asset_id"]).json()
    assert asset["status"] == "confirmed"
    assert asset["evidence"]

    fake_model.push(*_response())
    detailed = client.post(path, json={"mode": "detailed", "angles": ["storyline"]})
    assert detailed.status_code == 202, detailed.text
    _run(detailed.json()["id"])
    assert {item["kind"] for item in client.get(path).json()["items"]} == {"character", "storyline"}
    assert client.post(path, json={"mode": "detailed", "angles": []}).status_code == 422

    data = {
        "title": "沈砚（作者订正）",
        "summary": "作者版本",
        "aliases": ["旧剑客"],
        "hidden": True,
        "expected_version": character["version"],
    }
    correction = f"/api/projects/{project}/book-findings/{character['id']}"
    other = make_project(client, created_projects)["id"]
    assert client.put(f"/api/projects/{other}/book-findings/{character['id']}", json=data).status_code == 404
    saved = client.put(correction, json=data)
    assert saved.status_code == 200, saved.text
    assert client.put(correction, json=data).status_code == 409

    fake_model.push(*_response())
    _run(client.post(path).json()["id"])
    report = client.get(path).json()
    preserved = next(item for item in report["items"] if item["id"] == character["id"])
    assert preserved["corrected"] and preserved["hidden"]
    assert preserved["summary"] == "作者版本"
    assert len(report["items"]) == 2


def test_preview_merge_keeps_the_fragment_text(client, created_projects):
    response = client.post(
        "/api/book-imports",
        params={"filename": "误分.txt"},
        content="第一章\n前面的正文。\n第二章\n误拆的原文。".encode(),
    )
    assert response.status_code == 201, response.text
    commit = f"/api/book-imports/{response.json()['id']}/commit"
    payload = {
        "title": "合并验收",
        "chapters": [
            {"title": "真正的第一章", "volume": "第一卷"},
            {"title": "误分段", "volume": "第一卷", "merge_with_previous": True},
        ],
    }
    result = client.post(commit, json=payload)
    assert result.status_code == 200, result.text
    project = result.json()["id"]
    created_projects.append(project)
    chapters = client.get(f"/api/projects/{project}/tree").json()["volumes"][0]["chapters"]
    assert len(chapters) == 1
    saved = client.get(f"/api/chapters/{chapters[0]['id']}").json()
    assert saved["content"] == "前面的正文。\n\n第二章\n误拆的原文。"
