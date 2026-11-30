import httpx
from pydantic import SecretStr

from tests.integration.support import make_project, make_session
from tests.integration.test_run_target_freeze import start_run, wait_terminal
from wenmo.core.config import settings


def test_agent_search_persists_sources_in_run(client, created_projects, configured_model, fake_model, monkeypatch):
    project = make_project(client, created_projects)
    session = make_session(client, project["id"])
    monkeypatch.setattr(settings, "tavily_api_key", SecretStr("test-only"))

    def search(url, **options):
        assert url == "https://api.tavily.com/search"
        assert options["json"]["query"] == "明代北京城门"
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"results": [{"title": "城门资料", "url": "https://example.org/city", "content": "资料摘录"}]},
        )

    monkeypatch.setattr(httpx, "post", search)
    fake_model.push(
        {"tool_calls": [{"name": "web_search", "arguments": {"query": "明代北京城门"}}]},
        {"text": "参考 https://example.org/city"},
    )
    created = start_run(client, session["id"], "请联网搜索明代北京城门")
    run = wait_terminal(client, created["run_id"])
    assert run["status"] == "finished", run
    tool = next(call for call in run["tool_calls"] if call["tool"] == "web_search")
    assert tool["status"] == "ok"
    assert tool["result"]["display"]["results"] == [
        {"title": "城门资料", "url": "https://example.org/city", "text": "资料摘录", "published_date": ""}
    ]
