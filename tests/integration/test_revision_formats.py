from tests.integration.support import make_chapter, make_project


def test_formats_round_trip_through_save_selection_rewrite_and_restore(client, created_projects):
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="甲🙂x\n\n乙")
    url = f"/api/chapters/{chapter['id']}"
    assert client.get(url).json()["formats"] is None

    formats = [
        {"start": 0, "end": 3, "bold": True, "color": "#a12435"},
        {"start": 6, "end": 7, "italic": True, "size": 24},
        {"start": 6, "end": 6, "align": "right", "indent": True},
    ]
    invalid = client.put(
        url + "/content",
        json={
            "content": "甲🙂x\n\n乙",
            "expected_revision": 1,
            "formats": [{"start": 2, "end": 3, "bold": True}],
        },
    )
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "INVALID_FORMAT_RANGE"

    saved = client.put(
        url + "/content",
        json={
            "content": "甲🙂x\n\n乙",
            "expected_revision": 1,
            "formats": formats,
        },
    )
    assert saved.status_code == 200, saved.text
    saved_formats = saved.json()["formats"]
    assert saved_formats[0]["color"] == "#a12435"
    assert saved_formats[1]["size"] == 24
    assert client.get(url + "/revisions/2").json()["formats"] == saved_formats

    candidate = client.post(
        url + "/candidates",
        json={
            "base_revision": 2,
            "selection_start": 1,
            "selection_end": 4,
            "replacement": "明天",
        },
    )
    assert candidate.status_code == 201, candidate.text
    applied = client.post(f"/api/candidates/{candidate.json()['id']}/apply", json={"expected_chapter_revision": 2})
    assert applied.status_code == 200, applied.text
    current = client.get(url).json()
    assert current["content"] == "甲明天\n\n乙"
    assert [(span["start"], span["end"]) for span in current["formats"]] == [(0, 1), (5, 6), (5, 5)]
    assert current["formats"][2]["align"] == "right"
    assert current["formats"][2]["indent"] is True

    restored = client.post(url + "/restore", json={"revision": 2, "expected_revision": 3})
    assert restored.status_code == 200, restored.text
    assert restored.json()["formats"] == saved_formats
    assert restored.json()["content"] == "甲🙂x\n\n乙"
