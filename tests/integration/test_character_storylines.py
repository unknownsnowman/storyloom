from json import loads
from uuid import UUID

from tests.integration.support import make_chapter, make_project
from wenmo.jobs.scheduler import run_one
from wenmo.storage.models.jobs import Job
from wenmo.storage.session import SessionLocal
from wenmo.writing import book_character_arcs, book_continuous
from wenmo.writing.book_analysis import handle_analysis_job

FIRST = "沈砚离开北门，决定独自寻找失落的断剑。"
NARRATOR_INTRO = "沈砚回忆录"
NARRATOR_EVENT = "我藏起了地图，决定暗中返回矿坑。"
DIALOGUE = "我已经把地图烧掉，谁也找不到了。"
NARRATION_PREFIX = "🙂" + "北门依然空无一人。\n" * 260
SOLO_A = "沈砚在北城取得地图，决定独自去矿坑。"
SOLO_B = "顾青在南门得知关卡已关闭，于是改走山路。"
MEETING = "沈砚把地图交给顾青，两人约定从矿坑救出守卒。"


def test_character_arcs_publish_separate_events_and_one_evidenced_meeting(
    client,
    created_projects,
    configured_model,
    monkeypatch,
):
    monkeypatch.setattr(book_character_arcs, "MIN_MENTIONS", 1)
    project = make_project(client, created_projects)["id"]
    chapters = []
    for i, text in enumerate(
        (
            f"{NARRATOR_INTRO}\n\n{FIRST}",
            f"{SOLO_A}\n\n{SOLO_B}",
            MEETING,
            f"{NARRATION_PREFIX}{NARRATOR_EVENT}\n\n顾青说：“{DIALOGUE}”",
        ),
        1,
    ):
        chapters.append(make_chapter(client, project, title=f"第 {i} 章", content=text))
    reading = []
    focused = set()
    character_calls = []

    def model(_session, _job, _model, prompt, content):
        if prompt in (book_continuous.READ_PROMPT, book_continuous.READ_WITH_CHARACTER_EVENTS_PROMPT):
            quote = content.split("\n", 1)[1]
            reading.append(quote)
            if NARRATOR_EVENT in quote:
                return []
            items = [{"kind": "storyline", "title": "追踪断剑", "summary": "查访有进展", "evidence": quote}]
            for role, evidence in (("林·顾青", SOLO_B), ("林·顾青", MEETING)):
                if evidence in quote:
                    items.append({"kind": "character", "title": role, "summary": evidence, "evidence": evidence})
            if prompt == book_continuous.READ_WITH_CHARACTER_EVENTS_PROMPT:
                turns = [(SOLO_A, ["沈砚"]), ("错误的原文引用，不应该阻止补读。", ["顾青"])] if SOLO_A in quote else []
                if MEETING in quote:
                    turns.append((MEETING, ["沈砚", "顾青"]))
                for evidence, names in turns:
                    items.append(
                        {
                            "kind": "character_event",
                            "title": evidence[:10],
                            "summary": evidence,
                            "evidence": evidence,
                            "interaction": "决定合作" if len(names) > 1 else "",
                            "roles": [{"name": name, "change": f"{name}作出了选择"} for name in names],
                        }
                    )
                    items.extend({"kind": "character_review", "name": name, "status": "complete"} for name in names)
            return items
        if prompt == book_continuous.TRACE_PROMPT:
            refs = [note["id"] for note in loads(content)["notes"]]
            return [{"title": "追踪断剑", "stage": "追查", "summary": "沿地图追查", "refs": refs}]
        if prompt == book_continuous.CHARACTER_ARC_PROMPT:
            data = loads(content)
            roles = {
                name: role["character"] for role in data["characters"] for name in (role["name"], *role["aliases"])
            }
            focus = data["focus"]
            focused.add(data["characters"][focus]["name"])
            assert len({passage["chapter"] for passage in data["passages"]}) == 1
            character_calls.append(data["passages"][0]["chapter"])
            rows = []
            for quote, names in (
                (FIRST, ["沈砚"]),
                (SOLO_A, ["沈砚"]),
                (SOLO_B, ["顾青"]),
                (SOLO_A, ["沈砚", "顾青"]),
                (f"{SOLO_A}\n\n{SOLO_B}", ["沈砚", "顾青"]),
                (MEETING, ["沈砚", "顾青"]),
            ):
                for passage in data["passages"]:
                    if (
                        quote in passage["text"]
                        and all(name in roles for name in names)
                        and focus in (roles[name] for name in names)
                    ):
                        rows.append(
                            {
                                "ref": passage["ref"],
                                "title": quote[:10],
                                "summary": quote,
                                "interaction": "决定合作" if len(names) > 1 else "",
                                "evidence": quote,
                                "roles": [{"character": roles[name], "change": f"{name}作出了选择"} for name in names],
                            }
                        )
                        break
            for passage in data["passages"]:
                if NARRATOR_EVENT not in passage["text"] or passage["narrator"] is None:
                    continue
                for quote in (NARRATOR_EVENT, DIALOGUE):
                    rows.append(
                        {
                            "ref": passage["ref"],
                            "title": quote,
                            "summary": quote,
                            "evidence": quote,
                            "roles": [{"character": roles["沈砚"], "change": quote, "narrator": True}],
                        }
                    )
            return rows
        return []

    monkeypatch.setattr(book_continuous, "model_items", model)
    path = f"/api/projects/{project}/book-analysis"

    def analyze(options):
        response = client.post(path, json=options)
        assert response.status_code == 202, response.text
        with SessionLocal() as session:
            job = session.get(Job, UUID(response.json()["id"]))
            finished = run_one(session, job, handle_analysis_job)
            assert finished.status == "ok", finished.last_error
            return finished.result

    old = analyze({"mode": "continuous"})
    assert len(reading) == 4
    line_path = f"/api/storylines/{old['main_storyline_id']}"
    assert client.get(line_path).json()["current_snapshot"]["character_graph"] is None

    expanded = analyze({"mode": "continuous", "character_arcs": True})
    assert len(reading) == 4 and expanded["cached"] == 4
    assert focused == {"沈砚", "林·顾青"}
    snapshot = client.get(line_path).json()["current_snapshot"]
    graph = snapshot["character_graph"]
    assert {role["name"] for role in graph["characters"]} == {"沈砚", "林·顾青"}
    assert len(graph["events"]) == 5
    chapter_four = [event for event in graph["events"] if event["chapter_start"] == 4]
    assert len(chapter_four) == 1
    assert chapter_four[0]["evidence"][0]["excerpt"] == NARRATOR_EVENT
    assert chapter_four[0]["evidence"][0]["start"] == len(NARRATION_PREFIX) + 1
    chapter_two = [event for event in graph["events"] if event["chapter_start"] == 2]
    assert len(chapter_two) == 2 and all(len(event["participants"]) == 1 for event in chapter_two)
    shared = [event for event in graph["events"] if len(event["participants"]) == 2]
    assert len(shared) == 1
    assert shared[0]["evidence"][0]["excerpt"] == MEETING
    assert shared[0]["phase_key"] in {entry["key"] for entry in snapshot["entries"]}
    assert shared[0]["shares_main_evidence"] is True

    calls = list(character_calls)
    scope_options = {"mode": "continuous", "character_arcs": True, "start_chapter": 1, "end_chapter": 3}
    scoped = analyze(scope_options)
    assert scoped["main_storyline_id"] != expanded["main_storyline_id"]
    assert character_calls == calls
    assert scoped["character_batches_reused"] == calls.count(1) + calls.count(2) + calls.count(3)
    scoped_line = client.get(f"/api/storylines/{scoped['main_storyline_id']}").json()
    assert len(scoped_line["current_snapshot"]["character_graph"]["events"]) == 4
    assert client.get(line_path).json()["current_snapshot"]["character_graph"] == graph

    changed = client.put(
        f"/api/chapters/{chapters[1]['id']}/content",
        json={"content": f"{SOLO_A}\n\n{SOLO_B}\n\n夜深了。", "expected_revision": 1},
    )
    assert changed.status_code == 200, changed.text
    refreshed = analyze(scope_options)
    assert character_calls[len(calls) :] == [2]
    assert refreshed["character_reading_events"] == 1
    assert refreshed["character_reread_calls"] == 1
    assert refreshed["character_batches_reused"] == calls.count(1) + calls.count(3)

    changed_meeting = client.put(
        f"/api/chapters/{chapters[2]['id']}/content",
        json={"content": f"{MEETING}\n\n一切就绪。", "expected_revision": 1},
    )
    assert changed_meeting.status_code == 200, changed_meeting.text
    refreshed_again = analyze(scope_options)
    assert character_calls[len(calls) :] == [2]
    assert refreshed_again["character_reading_events"] == 2
    assert refreshed_again["character_reread_calls"] == 0
    events = client.get(f"/api/storylines/{refreshed_again['main_storyline_id']}").json()["current_snapshot"][
        "character_graph"
    ]["events"]
    shared = [event for event in events if len(event["participants"]) == 2]
    assert len(shared) == 1 and shared[0]["evidence"][0]["revision"] == 2
