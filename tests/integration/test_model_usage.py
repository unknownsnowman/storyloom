"""Account for every model round, including partial usage and background job retries."""

from __future__ import annotations

import uuid

from tests.integration.support import make_chapter, make_project, make_session
from tests.integration.test_w3_memory import wait_terminal
from wenmo.jobs.scheduler import run_one
from wenmo.storage.models.jobs import Job
from wenmo.storage.session import SessionLocal
from wenmo.writing.book_analysis import handle_analysis_job


def test_project_usage_counts_conversation_and_job_requests(client, created_projects, configured_model, fake_model):
    project_id = make_project(client, created_projects)["id"]
    other_id = make_project(client, created_projects)["id"]
    conversation = make_session(client, project_id)
    fake_model.push({
        "text": "可以从雨夜开始。",
        "usage": {"prompt_tokens": 120, "completion_tokens": 30, "prompt_cache_hit_tokens": 60},
    })
    started = client.post("/api/agent/runs", json={
        "session_id": conversation["id"], "message": "说说这个开头", "request_key": uuid.uuid4().hex,
    })
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    assert wait_terminal(client, run_id)["status"] == "finished"

    chapters = [
        make_chapter(client, project_id, title=f"第{i}章", content=f"第{i}章的测试正文。")
        for i in range(1, 4)
    ]
    fake_model.push(
        {"text": '{"items":[]}', "usage": {"prompt_tokens": 80, "completion_tokens": 20}},
        {"text": '{"items":[]}', "usage": {"prompt_tokens": 200, "completion_tokens": 10,
                                             "prompt_tokens_details": {"cached_tokens": 0}}},
        {"error": 429},
    )

    with SessionLocal() as db:
        # Keep the fixture out of the live scheduler's pending queue.
        job = Job(project_id=uuid.UUID(project_id), kind="analyze_book", status="running",
                  idempotency_key=uuid.uuid4().hex, attempts=1, max_attempts=1, payload={
                      "mode": "detailed",
                      "chapters": [
                          {"id": row["id"], "index": row["global_index"], "title": row["title"], "revision": 1}
                          for row in chapters
                      ],
                  })
        db.add(job)
        db.commit()
        assert run_one(db, job, handle_analysis_job).status == "failed"
        job_id = str(job.id)
        db.delete(job)
        db.commit()

    path = f"/api/projects/{project_id}/model-usage"
    report = client.get(path).json()
    assert report["total"] == {
        "calls": 4, "reported_calls": 3, "input_tokens": 400, "output_tokens": 60, "total_tokens": 460,
        "cached_input_tokens": 60, "cache_measured_input_tokens": 320, "cache_reported_calls": 2,
    }
    assert {row["category"]: row["calls"] for row in report["by_category"]} == {"analyze_book": 3, "conversation": 1}
    assert client.get(path, params={"operation_id": run_id}).json()["total"]["total_tokens"] == 150
    assert client.get(path, params={"conversation_id": conversation["id"]}).json()["total"]["calls"] == 1
    assert client.get(path, params={"operation_id": job_id}).json()["total"]["cache_measured_input_tokens"] == 200
    other = client.get(f"/api/projects/{other_id}/model-usage", params={"operation_id": run_id}).json()
    assert other["total"]["calls"] == 0
    assert other["total"]["cached_input_tokens"] is None
