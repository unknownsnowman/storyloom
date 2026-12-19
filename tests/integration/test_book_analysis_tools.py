import json
import os
import shutil
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from pydantic import SecretStr

from tests.integration.support import make_chapter, make_project, make_session
from tests.integration.test_run_target_freeze import start_run, wait_terminal
from wenmo.core.config import settings
from wenmo.core.errors import ApiError
from wenmo.jobs.scheduler import run_one
from wenmo.storage.models.jobs import Job
from wenmo.storage.session import SessionLocal
from wenmo.writing.analysis_contract import AnalysisRequest
from wenmo.writing.analysis_service import analysis_service_for
from wenmo.writing.book_analysis import handle_analysis_job

FIRST = "沈砚把断剑交给了北门守卒。"
SECOND = "旧剑客沈砚最终从北门离开。"


@pytest.fixture(params=["python", "typescript"])
def analysis_backend(request, monkeypatch, repo_root, tmp_path):
    monkeypatch.setattr(settings, "analysis_service_url", "")
    if request.param == "python":
        yield None
        return
    if os.getenv("RUN_TYPESCRIPT_ANALYSIS_TESTS") != "1":
        pytest.skip("set RUN_TYPESCRIPT_ANALYSIS_TESTS=1 to exercise the standalone service")

    node = shutil.which("node")
    assert node, "Node.js 24 is required"
    service = repo_root / "analysis-service"
    assert (service / "node_modules" / "pg").is_dir(), "Run npm ci in analysis-service"
    token = uuid.uuid4().hex + uuid.uuid4().hex
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in {"DATABASE_URL", "SECRET_ENCRYPTION_KEY", "TAVILY_API_KEY"}
    }
    environment.update(
        ANALYSIS_DATABASE_URL=settings.database_url,
        ANALYSIS_SERVICE_PORT="0",
        ANALYSIS_SERVICE_TOKEN=token,
    )
    monkeypatch.setattr(settings, "analysis_service_token", SecretStr(token))
    process = None

    def stop():
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

    def restart(while_stopped=None):
        nonlocal process
        stop()
        if while_stopped is not None:
            while_stopped()
        log_path = tmp_path / "analysis-service.log"
        with log_path.open("wb") as log:
            process = subprocess.Popen(
                [node, "src/server.ts"],
                cwd=service,
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and process.poll() is None:
            for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("WenMo analysis listening on "):
                    address = line.split()[-1]
                    monkeypatch.setattr(settings, "analysis_service_url", address)
                    with httpx.Client(trust_env=False, timeout=3) as http:
                        assert http.get(f"{address}/healthz").status_code == 401
                        ready = http.get(f"{address}/healthz", headers={"Authorization": f"Bearer {token}"})
                        assert ready.status_code == 200, ready.text
                    return
            time.sleep(0.05)
        pytest.fail(log_path.read_text(encoding="utf-8", errors="replace"))

    try:
        restart()
        yield restart
    finally:
        stop()


def _complete(job_id, fake_model, *sources):
    for source in sources:
        fake_model.push(
            {
                "text": (
                    '{"items":[{"kind":"character","title":"沈砚","summary":"北门的剑客","evidence":"' + source + '"}]}'
                )
            }
        )
    with SessionLocal() as session:
        job = session.get(Job, uuid.UUID(job_id))
        outcome = run_one(session, job, handle_analysis_job)
        assert outcome.status == "ok", outcome.last_error


def _wait_for_confirmation(client, run_id):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        events = client.get(f"/api/agent/runs/{run_id}/events").json()["events"]
        for event in events:
            if event["type"] == "tool.call":
                assert event["needs_confirmation"]
                return event["call_id"]
        time.sleep(0.05)
    raise AssertionError("没有等到作品分析确认")


def _tool_data(run, fake_model):
    assert run["status"] == "finished", run
    assert run["tool_calls"][0]["status"] == "ok", run
    replies = [message for message in fake_model.chat_requests[-1]["messages"] if message["role"] == "tool"]
    return json.loads(replies[-1]["content"])["data"]


def test_analysis_tools_and_workbench_share_jobs(
    client, created_projects, configured_model, fake_model, analysis_backend
):
    project = make_project(client, created_projects)["id"]
    other = make_project(client, created_projects)["id"]
    first = make_chapter(client, project, title="第一章", content=FIRST)
    make_chapter(client, project, title="第二章", content=SECOND)
    conversation = make_session(client, project)["id"]
    path = f"/api/projects/{project}/book-analysis"
    with ThreadPoolExecutor(max_workers=2) as callers:
        submissions = [
            callers.submit(client.post, path, json={"mode": "detailed", "angles": ["character"]}) for _ in range(2)
        ]
        responses = [call.result() for call in submissions]
    assert all(response.status_code == 202 for response in responses), [response.text for response in responses]
    full_job = responses[0].json()["id"]
    assert responses[1].json()["id"] == full_job
    if analysis_backend is not None:

        def check_offline():
            unavailable = client.get(path)
            assert unavailable.status_code == 503, unavailable.text
            assert unavailable.json()["code"] == "ANALYSIS_SERVICE_UNAVAILABLE"

        analysis_backend(check_offline)
        assert client.get(path).json()["job"]["id"] == full_job
    assert client.get(f"{path}/tasks/{full_job}/results").status_code == 409

    fake_model.push(
        {"tool_calls": [{"name": "book_analysis_status", "arguments": {}}]},
        {"text": "已找到任务。"},
    )
    started = start_run(client, conversation, "查一下这部作品的分析进度。")
    run = wait_terminal(client, started["run_id"])
    lookup = _tool_data(run, fake_model)
    assert (lookup["job_id"], lookup["status"], lookup["scope"]) == (full_job, "pending", [0, 0])
    _complete(full_job, fake_model, FIRST, SECOND)

    options = {"mode": "detailed", "angles": ["character"], "start_chapter": 1, "end_chapter": 1}
    fake_model.push(
        {"tool_calls": [{"name": "book_analysis_submit", "arguments": options}]},
        {"text": "已提交分析。"},
    )
    started = start_run(client, conversation, "请分析第一章的角色。")
    run_id = started["run_id"]
    call_id = _wait_for_confirmation(client, run_id)
    assert client.get(path).json()["job"]["id"] == full_job
    assert client.post(f"/api/agent/runs/{run_id}/confirm", json={"call_id": call_id}).status_code == 200
    run = wait_terminal(client, run_id)
    scoped_job = _tool_data(run, fake_model)["job_id"]
    assert client.get(path).json()["job"]["id"] == scoped_job
    assert client.post(path, json=options).json()["id"] == scoped_job
    assert client.post(path, json={"mode": "overview"}).status_code == 409
    assert client.get(f"/api/projects/{other}/book-analysis/tasks/{scoped_job}").status_code == 404
    assert client.get(f"/api/projects/{other}/book-analysis/tasks/{scoped_job}/results").status_code == 404

    def reject_provider(_session, _job):
        raise ApiError(400, "MODEL_ERROR", "测试拒绝", context={"error_code": "request_rejected"})

    with SessionLocal() as session:
        row = session.get(Job, uuid.UUID(scoped_job))
        assert run_one(session, row, reject_provider).status == "failed"
    assert client.get(f"{path}/tasks/{scoped_job}").json()["retryable"]
    assert client.post(f"/api/jobs/{scoped_job}/retry").json()["id"] == scoped_job
    _complete(scoped_job, fake_model, FIRST)
    with SessionLocal() as session:
        repeated = analysis_service_for(session).submit(
            uuid.UUID(project),
            AnalysisRequest.model_validate(options),
            request_id=uuid.UUID(run_id),
        )
        assert repeated.id == scoped_job

    report = client.get(path).json()
    assert {(item["scope_start"], item["scope_end"]) for item in report["items"]} == {(0, 0), (1, 1)}
    fake_model.push(
        {"tool_calls": [{"name": "book_analysis_results", "arguments": {"job_id": scoped_job}}]},
        {"text": "已读取第一章的结果。"},
    )
    started = start_run(client, conversation, "读取刚才第一章的人物分析")
    run = wait_terminal(client, started["run_id"])
    scoped_result = _tool_data(run, fake_model)
    assert scoped_result["scope"] == [1, 1]
    assert scoped_result["items"][0]["evidence"][0]["chapter_id"] == first["id"]

    replacement_job = client.post(path, json=options).json()["id"]
    _complete(replacement_job, fake_model, FIRST)
    superseded = client.get(f"{path}/tasks/{scoped_job}/results")
    assert superseded.status_code == 409, superseded.text
    assert superseded.json()["context"]["job_id"] == replacement_job
    assert client.get(f"{path}/tasks/{full_job}/results").status_code == 200

    invalid_arcs = client.post(path, json={**options, "character_arcs": True})
    assert invalid_arcs.status_code == 422, invalid_arcs.text
    arcs_options = {"mode": "continuous", "character_arcs": True}
    arcs = client.post(path, json=arcs_options)
    assert arcs.status_code == 202, arcs.text
    assert client.post(path, json=arcs_options).json()["id"] == arcs.json()["id"]
    assert client.post(path, json={"mode": "continuous"}).status_code == 409
    with SessionLocal() as session:
        row = session.get(Job, uuid.UUID(arcs.json()["id"]))
        assert row.payload["character_arcs"] is True
