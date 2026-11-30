"""Public web search through the Tavily API."""

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx

from wenmo.agent.tools.spec import ToolContext, ToolResult
from wenmo.core.config import settings
from wenmo.storage.models.writing import Project


def web_search(ctx: ToolContext, args: Mapping[str, Any]) -> ToolResult:
    query = args.get("query")
    display: dict[str, Any] = {"kind": "list", "label": "联网搜索", "results": []}

    def failure(code: str, message: str) -> ToolResult:
        return ToolResult(ok=False, summary=message, display=display, failure_code=code)

    project = ctx.session.get(Project, ctx.project_id) if ctx.project_id else None
    if project is None or project.local_only:
        return failure("WEB_SEARCH_LOCAL_ONLY", "联网搜索需要允许外部请求的作品")
    if not isinstance(query, str) or not query.strip() or len(query) > 400:
        return failure("WEB_SEARCH_INVALID_QUERY", "请提供 1 至 400 字的公开网页检索词")
    key = settings.tavily_api_key.get_secret_value()
    if not key:
        return failure("WEB_SEARCH_UNCONFIGURED", "请在后端配置 TAVILY_API_KEY")
    try:
        response = httpx.post(
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {key}"},
            json={
                "query": query.strip(),
                "search_depth": "basic",
                "max_results": 5,
                "include_answer": False,
                "include_raw_content": False,
                "include_published_date": True,
            },
            timeout=10.0,
            follow_redirects=False,
        )
        if response.status_code in (401, 403):
            return failure("WEB_SEARCH_AUTH", "Tavily 凭据无效或没有搜索权限")
        if response.status_code in (402, 429, 432, 433):
            return failure("WEB_SEARCH_LIMIT", "Tavily 额度不足或请求过于频繁")
        response.raise_for_status()
        payload = response.json()
    except httpx.TimeoutException:
        return failure("WEB_SEARCH_TIMEOUT", "Tavily 搜索超时")
    except (httpx.HTTPError, ValueError):
        return failure("WEB_SEARCH_UNAVAILABLE", "Tavily 搜索暂时不可用")

    rows = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return failure("WEB_SEARCH_UNAVAILABLE", "Tavily 返回的数据不可读")
    results = []
    for row in rows[:5]:
        if not isinstance(row, dict):
            continue
        url = row.get("url")
        if not isinstance(url, str) or len(url) > 2048:
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
            continue
        results.append(
            {
                "url": url,
                "title": str(row.get("title") or parsed.hostname)[:250],
                "text": str(row.get("content") or "")[:900],
                "published_date": str(row.get("published_date") or "")[:64],
            }
        )
    display["results"] = results
    return ToolResult(
        ok=True,
        summary=f"联网搜索命中 {len(results)} 条",
        display=display,
        data={"results": results},
    )
