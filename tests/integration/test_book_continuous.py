from json import dumps, loads
from types import SimpleNamespace
from uuid import UUID, uuid4

from tests.integration.support import make_chapter, make_project
from wenmo.storage.models.jobs import Job
from wenmo.storage.session import SessionLocal
from wenmo.storyline.context import filter_entries
from wenmo.writing import book_character_arcs, book_continuous

FIRST = "沈砚在北门查到了断剑的来历。"
MIDDLE = "城东的守夜人整夜没有等到客人。"
LAST = "改名客居的沈砚终于找到断剑。"


def test_continuous_reuses_unchanged_trace_prefix(client, created_projects, monkeypatch):
    project_id = make_project(client, created_projects)["id"]
    sources = []
    calls = []
    layouts = []
    monkeypatch.setattr(
        book_continuous, "resolve_model", lambda _: SimpleNamespace(base_url="http://localhost", model_name="fixture")
    )

    def add_chapter(index):
        row = make_chapter(client, project_id, title=f"第{index}章", content=f"沈砚记录了第{index}条线索。")
        sources.append({"id": row["id"], "title": row["title"], "revision": 1, "index": index})

    def change_chapter(index):
        source = sources[index - 1]
        updated = client.put(
            f"/api/chapters/{source['id']}/content",
            json={"content": f"沈砚修正了第{index}条线索。", "expected_revision": source["revision"]},
        )
        assert updated.status_code == 200
        source["revision"] += 1

    def model(_session, _job, _model, prompt, content):
        if prompt == book_continuous.READ_PROMPT:
            evidence = content.split("\n", 1)[1]
            return [{"kind": "storyline", "title": "寻剑", "summary": evidence, "evidence": evidence}]
        if prompt == book_continuous.TRACE_PROMPT:
            request = loads(content)
            layouts.append(list(request))
            calls.append([row["chapter"] for row in request["notes"]])
            notes = request["notes"]
            return [{"title": "寻剑", "stage": "追踪线索", "summary": notes[-1]["detail"],
                     "refs": [row["id"] for row in notes]}]
        return []

    monkeypatch.setattr(book_continuous, "model_items", model)

    def run():
        calls.clear()
        with SessionLocal() as db:
            job = Job(kind="continuous_fixture", idempotency_key=uuid4().hex, project_id=UUID(project_id),
                      status="running", payload={"chapters": [dict(row) for row in sources]})
            db.add(job)
            db.commit()
            result = book_continuous.run_continuous(db, job, job.payload)
            db.delete(job)
            db.commit()
            return result

    for index in range(1, 9):
        add_chapter(index)
    first = list(range(1, 9))
    trace_input = book_continuous._trace_input

    def legacy_input(traces, notes):
        request = loads(trace_input(traces, notes))
        return dumps({"history": request["history"], "notes": request["notes"]}, ensure_ascii=False)

    with monkeypatch.context() as legacy:
        legacy.setattr(book_continuous, "_trace_input", legacy_input)
        assert run()["trace_reused"] == 0
    assert calls == [first]
    assert layouts == [["history", "notes"]]

    add_chapter(9)
    result = run()
    assert (result["cached"], result["trace_reused"], result["trace_batch_count"]) == (8, 1, 2)
    assert calls == [[9]]
    assert layouts[-1] == ["notes", "history"]

    change_chapter(9)
    assert run()["trace_reused"] == 1
    assert calls == [[9]]

    change_chapter(3)
    assert run()["trace_reused"] == 0
    assert calls == [first, [9]]
    assert run()["trace_reused"] == 2
    assert calls == []


def test_continuous_reuses_chapters_and_preserves_gaps(client, created_projects, monkeypatch):
    monkeypatch.setattr(book_character_arcs, "MIN_MENTIONS", 1)
    project_id = make_project(client, created_projects)["id"]
    chapters = [
        make_chapter(client, project_id, title=title, content=content)
        for title, content in zip(["查访", "守夜", "重逢"], [FIRST, MIDDLE, LAST], strict=True)
    ]
    sources = [
        {"id": chapter["id"], "title": chapter["title"], "revision": 1, "index": i}
        for i, chapter in enumerate(chapters, 1)
    ]
    monkeypatch.setattr(
        book_continuous, "resolve_model", lambda _: SimpleNamespace(base_url="http://localhost", model_name="fixture")
    )
    seen = []

    def model(_session, _job, _model, prompt, content):
        if prompt == book_continuous.READ_PROMPT:
            seen.append(content)
            if MIDDLE in content:
                return []
            evidence = FIRST if FIRST in content else LAST
            return [
                {"kind": kind, "title": title, "summary": "变化", "evidence": evidence}
                for kind, title in (("storyline", "寻剑"), ("character", "沈砚"), ("scene", "城门"))
            ]
        if prompt == book_continuous.TRACE_PROMPT:
            return [
                {
                    "title": "寻剑",
                    "stage": "查访" if note["chapter"] == 1 else "寻回",
                    "before": "线索未明",
                    "after": "找到线索",
                    "summary": "沿线索查访",
                    "refs": [note["id"]],
                }
                for note in loads(content)["notes"]
            ]
        if prompt == book_continuous.MAIN_ARC_PROMPT:
            return [
                {"title": "断剑线索", "summary": "沈砚查到断剑来历", "refs": [0]},
                {"title": "寻回断剑", "summary": "沈砚循线寻回失剑", "refs": [1]},
            ]
        if prompt == book_continuous.MAIN_SUMMARY_PROMPT:
            return [{"summary": "沈砚查到断剑的来历，循着这条线索最终寻回失剑。"}]
        return [{"index": 0, "occupation": "调查者", "motivation": "寻找失剑"}]

    monkeypatch.setattr(book_continuous, "model_items", model)

    def run(*, scoped=False):
        with SessionLocal() as db:
            job = Job(
                kind="continuous_fixture",
                idempotency_key=uuid4().hex,
                project_id=UUID(project_id),
                status="running",
                payload={"chapters": sources[2:], "scope": [3, 3]} if scoped else {"chapters": sources},
            )
            db.add(job)
            db.commit()
            result = book_continuous.run_continuous(db, job, job.payload)
            db.delete(job)
            db.commit()
            return result

    result = run()
    assert result["cached"] == 0
    assert len(seen) == 3
    main_id = result["main_storyline_id"]
    main = client.get(f"/api/storylines/{main_id}").json()
    assert main["title"] == "全书主线"
    snapshot = main["current_snapshot"]
    assert snapshot["summary"] == "沈砚查到断剑的来历，循着这条线索最终寻回失剑。"
    assert [entry["plot"]["reveal_at_chapter_index"] for entry in snapshot["entries"]] == [1, 3]
    included, _ = filter_entries(snapshot["entries"], cutoff=2)
    assert [entry["detail"] for entry in included] == ["沈砚查到断剑来历"]
    report = client.get(f"/api/projects/{project_id}/book-analysis").json()["items"]
    assert all(item["kind"] != "scene" for item in report)
    trace = next(item for item in report if item["kind"] == "storyline")
    reuse = client.post(f"/api/projects/{project_id}/book-findings/{trace['id']}/reuse")
    assert reuse.status_code == 422
    assert reuse.json()["code"] == "ASSET_KIND_INVALID"
    assert [(span["start_chapter"], span["end_chapter"]) for span in trace["spans"]] == [(1, 1), (3, 3)]
    assert trace["spans"][1]["evidence"][0]["excerpt"] == LAST
    character = next(item for item in report if item["kind"] == "character")
    assert "身份与职业：调查者" in character["summary"]

    saved = client.put(
        f"/api/projects/{project_id}/book-findings/{trace['id']}",
        json={
            "title": trace["title"],
            "summary": "已订正",
            "aliases": [],
            "expected_version": trace["version"],
            "span_summaries": ["第一阶段订正", "第二阶段订正"],
        },
    )
    assert saved.status_code == 200, saved.text

    assert run()["cached"] == 3
    assert len(seen) == 3
    assert client.get(f"/api/storylines/{main_id}").json()["current_snapshot"]["version"] == 1
    report = client.get(f"/api/projects/{project_id}/book-analysis").json()["items"]
    assert next(item for item in report if item["kind"] == "storyline")["spans"][1]["summary"] == "第二阶段订正"

    updated = client.put(
        f"/api/chapters/{chapters[2]['id']}/content",
        json={
            "content": LAST + "他把剑收回鞘中。",
            "expected_revision": 1,
        },
    )
    assert updated.status_code == 200
    sources[2]["revision"] = 2
    assert run()["cached"] == 2
    assert len(seen) == 4 and "他把剑收回鞘中" in seen[-1]

    full_before = client.get(f"/api/storylines/{main_id}").json()["current_snapshot"]
    scoped = run(scoped=True)
    assert scoped["cached"] == 1
    assert scoped["trace_reused"] == 0
    assert scoped["main_storyline_id"] != main_id
    range_line = client.get(f"/api/storylines/{scoped['main_storyline_id']}").json()
    assert range_line["title"] == "第 3 章主线"
    listed = client.get(f"/api/projects/{project_id}/storylines").json()
    assert {line["id"] for line in listed} == {main_id, scoped["main_storyline_id"]}
    assert client.get(f"/api/storylines/{main_id}").json()["current_snapshot"] == full_before
    assert run()["main_storyline_id"] == main_id
    assert client.get(f"/api/storylines/{scoped['main_storyline_id']}").json()["current_snapshot"] == range_line["current_snapshot"]
    path = f"/api/projects/{project_id}/book-analysis"
    report = client.get(path).json()["items"]
    matching = [item for item in report if item["kind"] == "character"]
    assert [(item["scope_start"], item["scope_end"]) for item in matching] == [(0, 0), (3, 3)]
    assert [source["chapter_id"] for source in matching[1]["evidence"]] == [chapters[2]["id"]]
    item = matching[1]
    item_path = f"/api/projects/{project_id}/book-findings/{item['id']}"
    assert client.delete(item_path, params={"expected_version": item["version"] + 1}).status_code == 409
    assert client.delete(item_path, params={"expected_version": item["version"]}).status_code == 204
    remaining = {item["id"] for item in client.get(path).json()["items"]}
    assert matching[0]["id"] in remaining and item["id"] not in remaining
    assert client.get(f"/api/storylines/{main_id}").status_code == 200
