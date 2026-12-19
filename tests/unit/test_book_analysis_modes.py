from itertools import pairwise
from json import loads
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from wenmo.core.errors import ApiError
from wenmo.jobs.scheduler import run_one
from wenmo.storage.models.jobs import Job, JobKind, JobStatus
from wenmo.writing import book_analysis, book_continuous


def test_overview_queues_at_most_24_evenly_distributed_chapters(monkeypatch):
    project_id = uuid4()
    chapters = [SimpleNamespace(id=uuid4(), current_revision=1, title=str(number), global_index=number) for number in range(1, 1002)]
    session = Mock()
    session.scalars.side_effect = [SimpleNamespace(first=lambda: SimpleNamespace(id=project_id)), chapters]
    monkeypatch.setattr(book_analysis, "latest_job", lambda *_, **__: None)
    monkeypatch.setattr(book_analysis, "resolve_model", lambda _: None)
    monkeypatch.setattr(book_analysis, "enforce_local_only", lambda *_, **__: None)
    enqueue = Mock()
    monkeypatch.setattr(book_analysis.scheduler, "enqueue", enqueue)

    book_analysis.queue_analysis(session, project_id, mode="overview")
    payload = enqueue.call_args.kwargs["payload"]
    sample = payload["chapters"]
    assert len(sample) == 24
    assert [sample[0]["title"], sample[-1]["title"]] == ["1", "1001"]
    assert all(
        43 <= int(right["title"]) - int(left["title"]) <= 44 for left, right in pairwise(sample)
    )
    assert set(payload["angles"]) == {"character", "scene", "setting"}


@pytest.mark.parametrize("mode", ["overview", "continuous", "detailed"])
def test_analysis_queues_only_selected_saved_chapters(monkeypatch, mode):
    project_id = uuid4()
    chapters = [SimpleNamespace(id=uuid4(), current_revision=1, title=str(i), global_index=i) for i in range(1, 10)]
    session = Mock()
    session.scalars.side_effect = [SimpleNamespace(first=lambda: SimpleNamespace(id=project_id)), chapters]
    monkeypatch.setattr(book_analysis, "latest_job", lambda *_, **__: None)
    monkeypatch.setattr(book_analysis, "resolve_model", lambda _: None)
    monkeypatch.setattr(book_analysis, "enforce_local_only", lambda *_, **__: None)
    enqueue = Mock()
    monkeypatch.setattr(book_analysis.scheduler, "enqueue", enqueue)

    book_analysis.queue_analysis(session, project_id, mode=mode, start_chapter=2, end_chapter=4)
    payload = enqueue.call_args.kwargs["payload"]
    assert [row["index"] for row in payload["chapters"]] == [2, 3, 4]
    assert payload["scope"] == [2, 4]
    if mode == "continuous":
        assert set(payload["angles"]) == {"character", "setting", "storyline"}


def test_continuous_stage_keeps_one_summary():
    traces = {}
    stage = {"title": "寻剑", "stage": "追查失剑", "refs": [0], "summary": "查到断剑来历。"}
    book_continuous.add_trace(traces, stage, [{"chapter": 1, "evidence": []}])
    stage["summary"] = "沈砚沿线索追查失剑，在城外发现剑的去向。"
    book_continuous.add_trace(traces, stage, [{"chapter": 2, "evidence": []}])

    [span] = next(iter(traces.values()))["spans"]
    assert span["summary"] == stage["summary"]
    assert (span["start_chapter"], span["end_chapter"]) == (1, 2)


def test_repeated_stage_joins_sparse_chapters_and_keeps_evidence():
    traces = {}
    row = {"title": "寻剑", "stage": "追查线索", "refs": [0], "summary": "北门查到线索"}
    book_continuous.add_trace(traces, row, [{"chapter": 4, "evidence": [{"chapter_id": "a", "start": 0}]}])
    row["summary"] = "依照线索寻回失剑"
    book_continuous.add_trace(traces, row, [{"chapter": 10, "evidence": [{"chapter_id": "b", "start": 0}]}])
    book_continuous._join_repeated_stages(traces)
    [span] = next(iter(traces.values()))["spans"]
    assert (span["start_chapter"], span["end_chapter"]) == (4, 10)
    assert [source["chapter_id"] for source in span["evidence"]] == ["a", "b"]


def test_main_arc_groups_related_fragments_across_an_interleaved_plot(monkeypatch):
    spans = [
        (4, 8, "医院解谜与准备"),
        (6, 7, "城中支线"),
        (8, 8, "大厅决战"),
        (9, 10, "胜利后分队"),
    ]
    batch = [
        {"title": title, "summary": title, "start_chapter": start, "end_chapter": end,
         "evidence": [{"chapter_id": str(i), "start": 0, "chapter_index": end}]}
        for i, (start, end, title) in enumerate(spans)
    ]

    def group(_db, _job, _model, prompt, content):
        assert prompt == book_continuous.MAIN_ARC_PROMPT
        assert [(item["start_chapter"], item["end_chapter"]) for item in loads(content)] == [
            (start, end) for start, end, _ in spans
        ]
        return [
            {"title": "医院副本", "summary": "解开医院谜团，击败对手后分队。", "refs": [0, 2, 3]},
            {"title": "城中支线", "summary": "追查城中消息。", "refs": [1]},
        ]

    monkeypatch.setattr(book_continuous, "model_items", group)
    hospital, side = book_continuous._combine_main_batch(None, None, None, batch)
    assert (hospital["start_chapter"], hospital["end_chapter"]) == (4, 10)
    assert [source["chapter_id"] for source in hospital["evidence"]] == ["0", "2", "3"]
    assert [source["chapter_id"] for source in side["evidence"]] == ["1"]


@pytest.mark.parametrize(
    ("code", "status"),
    [("content_filtered", JobStatus.failed), ("request_rejected", JobStatus.failed), ("timeout", JobStatus.pending)],
)
def test_book_job_reports_passage_and_retries_only_transient_errors(code, status):
    def analyze(_session, _job):
        with book_analysis.chapter_request({"index": 3, "title": "Chapter II"}, 2):
            raise ApiError(502, "MODEL_REQUEST_FAILED", "诊断信息", context={"error_code": code})

    job = Job(id=uuid4(), kind=JobKind.analyze_book, status=JobStatus.running, attempts=1, max_attempts=3)
    run_one(Mock(), job, analyze)
    assert job.status == status
    assert job.last_error == "第 3 章「Chapter II」第 2 段 · 诊断信息"
