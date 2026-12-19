import uuid
from unittest.mock import Mock

import pytest

from wenmo.agent.tools.book_analysis import analysis_tools
from wenmo.agent.tools.spec import ToolContext
from wenmo.core.errors import ApiError
from wenmo.writing.analysis_contract import AnalysisRequest, AnalysisTask, PublishedAnalysis


def test_analysis_tools_work_through_service_without_database():
    project_id, run_id, job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    task = AnalysisTask(job_id=job_id, mode="continuous", scope=(2, 4), status="ok", stage="published")
    service = Mock()
    service.submit.return_value = Mock(id=str(job_id), status="pending")
    service.status.return_value = task
    service.results.return_value = PublishedAnalysis(task=task, items=[])
    submit, status, results = analysis_tools(lambda _: service)
    ctx = ToolContext(session=Mock(), user_id="author", project_id=project_id, run_id=run_id)
    assert submit.always_confirm and not submit.requires_write
    options = {"mode": "continuous", "start_chapter": 2, "end_chapter": 4}
    assert submit.handler(ctx, options).data["job_id"] == str(job_id)
    service.submit.assert_called_once_with(project_id, AnalysisRequest(**options), request_id=run_id)
    assert status.handler(ctx, {}).data["scope"] == [2, 4]
    service.status.assert_called_once_with(project_id, None)
    assert results.handler(ctx, {"job_id": str(job_id), "offset": 3, "limit": 4}).data["items"] == []
    service.results.assert_called_once_with(project_id, job_id, offset=3, limit=4)
    assert ctx.session.mock_calls == []


def test_analysis_tools_reject_model_supplied_project_and_require_session_scope():
    service = Mock()
    submit, status, _ = analysis_tools(lambda _: service)
    ctx = ToolContext(session=Mock(), user_id="author", project_id=uuid.uuid4())
    with pytest.raises(ApiError) as invalid:
        submit.handler(ctx, {"mode": "overview", "project_id": str(uuid.uuid4())})
    assert invalid.value.code == "INVALID_ARGUMENTS"
    with pytest.raises(ApiError) as missing:
        status.handler(ToolContext(session=Mock(), user_id="author"), {})
    assert missing.value.code == "BOOK_ANALYSIS_PROJECT_REQUIRED"
    assert service.mock_calls == []
