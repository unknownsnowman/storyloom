from tests.integration.support import make_project


def test_planning_documents_are_separate_from_chapters_and_scoped_to_project(client, created_projects):
    first = make_project(client, created_projects)
    second = make_project(client, created_projects)
    path = f"/api/projects/{first['id']}/planning-documents"
    other_path = f"/api/projects/{second['id']}/planning-documents"

    outline = client.post(path, json={"title": "  全书大纲  ", "kind": "outline"})
    design = client.post(path, json={"title": "人物设定", "kind": "design"})
    assert outline.status_code == design.status_code == 201
    assert outline.json()["title"] == "全书大纲"
    assert outline.json()["content"] == ""
    assert design.json()["content"] == ""
    document = path + "/" + outline.json()["id"]
    foreign_document = other_path + "/" + outline.json()["id"]

    payload = {
        "title": "新版大纲",
        "content": "第一幕🙂",
        "formats": [{"start": 0, "end": 5, "bold": True, "size": 24}, {"start": 0, "end": 0, "indent": True}],
        "expected_version": 0,
    }
    assert client.put(foreign_document, json=payload).status_code == 404
    saved = client.put(document, json=payload)
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 1
    assert client.put(document, json=payload).status_code == 409
    reopened = client.get(document).json()
    assert reopened["title"] == "新版大纲"
    assert reopened["content"] == "第一幕🙂"
    assert reopened["formats"][0]["size"] == 24
    assert reopened["formats"][1]["indent"] is True
    assert client.get(foreign_document).status_code == 404
    assert client.get(other_path).json() == []
    assert [(item["kind"], item["title"]) for item in client.get(path).json()] == [
        ("outline", "新版大纲"),
        ("design", "人物设定"),
    ]
    assert "content" not in client.get(path).json()[0]
    assert client.get(f"/api/projects/{first['id']}/tree").json()["chapter_count"] == 0
