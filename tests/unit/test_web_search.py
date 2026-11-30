from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr

from wenmo.agent.tools.spec import ToolContext
from wenmo.agent.tools.web_search import web_search
from wenmo.core.config import settings
from wenmo.storage.models.writing import Project


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setattr(settings, "tavily_api_key", SecretStr("test-only"))
    project_id = uuid4()
    db = Mock()
    db.get.return_value = Project(id=project_id, title="测试作品", local_only=False)
    return ToolContext(session=db, user_id="test", project_id=project_id)


def test_web_search_returns_source_links(context, monkeypatch):
    request = Mock(
        return_value=httpx.Response(
            200,
            request=httpx.Request("POST", "https://api.tavily.com/search"),
            json={
                "results": [
                    {
                        "url": "https://example.com/source",
                        "title": "资料",
                        "content": "原文摘录",
                        "published_date": "2026-01-01",
                    },
                    {"url": "file:///example.txt"},
                ]
            },
        )
    )
    monkeypatch.setattr(httpx, "post", request)
    outcome = web_search(context, {"query": " 公开资料 "})
    assert outcome.ok
    assert outcome.display["results"] == [
        {
            "url": "https://example.com/source",
            "title": "资料",
            "text": "原文摘录",
            "published_date": "2026-01-01",
        }
    ]
    assert request.call_args.kwargs["json"]["query"] == "公开资料"


def test_web_search_blocks_local_only_before_request(context, monkeypatch):
    request = Mock()
    monkeypatch.setattr(httpx, "post", request)
    context.session.get.return_value.local_only = True
    assert web_search(context, {"query": "资料"}).failure_code == "WEB_SEARCH_LOCAL_ONLY"
    request.assert_not_called()


@pytest.mark.parametrize(("status", "code"), [(401, "WEB_SEARCH_AUTH"), (429, "WEB_SEARCH_LIMIT")])
def test_web_search_reports_provider_failure(context, monkeypatch, status, code):
    monkeypatch.setattr(httpx, "post", Mock(return_value=httpx.Response(status)))
    assert web_search(context, {"query": "资料"}).failure_code == code


def test_web_search_reports_timeout_and_missing_key(context, monkeypatch):
    request = Mock(side_effect=httpx.ReadTimeout("timeout"))
    monkeypatch.setattr(httpx, "post", request)
    assert web_search(context, {"query": "资料"}).failure_code == "WEB_SEARCH_TIMEOUT"
    request.reset_mock()
    monkeypatch.setattr(settings, "tavily_api_key", SecretStr(""))
    assert web_search(context, {"query": "资料"}).failure_code == "WEB_SEARCH_UNCONFIGURED"
    request.assert_not_called()
