"""Agent 资料检索工具（E4 追加项）：让 Agent 自己按需检索，而不是每次运行都把全库塞进上下文。

验收标准（对应 `ELECTRON-MIGRATION.md` E4 的"Agent 自动检索"一条）：

1. 工具真的能命中资料，命中的片段带**可回跳坐标**（`document_id` + `start/end`）
2. 命中片段的文字必须就是原文的那一段（否则界面点"回跳"会跳到不对的地方）
3. 没绑作品 / 没给关键词时**明确失败**，而不是静悄悄返回空列表

这样界面上的运行日志会出现"实际资料命中"，并且每一条都能回跳到原文。
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient

from tests.integration.support import make_chapter, make_project, unique_note
from wenmo.agent.tools.builtin import builtin_tools
from wenmo.agent.tools.registry import assemble_registry
from wenmo.agent.tools.spec import ToolContext
from wenmo.storage.session import SessionLocal

NOTE_MD = unique_note(
    "# 雨夜设定\n\n"
    "沈砚在雨夜带着断剑来找顾青，雨声压住了两人的对话。\n\n"
    "断剑的来历与北境那场败仗有关，剑身上刻着一个「砚」字。\n"
).encode()


def _upload(client: TestClient, project_id: str, filename: str, data: bytes) -> dict[str, Any]:
    response = client.post(
        f"/api/projects/{project_id}/documents",
        params={"filename": filename},
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _ingest(document_id: str) -> dict[str, Any]:
    from wenmo.references import documents as document_service
    from wenmo.storage.models.jobs import Job

    with SessionLocal() as session:
        job = Job(
            kind="ingest_document",
            idempotency_key=f"test-{uuid.uuid4().hex}",
            target_type="document",
            target_id=document_id,
            payload={"document_id": document_id, "path": str(document_service.upload_path_for(document_id))},
        )
        return dict(document_service.handle_ingest_job(session, job))


def _search(project_id: str, args: dict[str, Any]) -> Any:
    tool = assemble_registry().get("reference_search")
    assert tool.handler is not None
    with SessionLocal() as session:
        context = ToolContext(session=session, user_id="test", project_id=uuid.UUID(project_id))
        return tool.handler(context, args)


def test_reference_search_returns_hits_with_jumpable_coordinates(
    client: TestClient, created_projects: list[str]
) -> None:
    project = make_project(client, created_projects, title="检索工具作品")
    make_chapter(client, project["id"], title="第一章", content="正文。\n")
    uploaded = _upload(client, project["id"], "雨夜设定.md", NOTE_MD)
    result = _ingest(uploaded["document"]["id"])
    assert result["stage"] == "ready", result

    tool = _search(project["id"], {"query": "断剑"})
    assert tool.ok, tool
    hits = tool.display["hits"]
    assert hits, f"没有命中：mode={tool.display.get('mode')}"
    assert tool.display["kind"] == "list"
    assert tool.display["query"] == "断剑"

    text = client.get(f"/api/documents/{uploaded['document']['id']}").json()
    assert text["status"] == "ready"
    # 起点/终点必须在正文范围内且有序；界面靠这两个偏移回跳
    for hit in hits:
        assert hit["document_id"] == uploaded["document"]["id"]
        assert isinstance(hit["start"], int) and isinstance(hit["end"], int)
        assert 0 <= hit["start"] < hit["end"]
        assert uuid.UUID(hit["chunk_id"])
        assert "断剑" in hit["text"]
    # 命中的片段就是原文那一段（在浮窗里点开时看到的是同一段字）
    document_text = _document_text(uploaded["document"]["id"])
    assert hits[0]["text"] in document_text, "命中片段与原文对不上：回跳会跳到错的地方"

    # top_k 生效且上限被夹住（参数是模型给的，不能让它一次要 100 段）
    one = _search(project["id"], {"query": "断剑", "top_k": 1})
    assert len(one.display["hits"]) <= 1
    many = _search(project["id"], {"query": "断剑", "top_k": 100})
    assert len(many.display["hits"]) <= 10


def _document_text(document_id: str) -> str:
    from sqlalchemy import select

    from wenmo.storage.models.references import Document

    with SessionLocal() as session:
        row = session.scalars(select(Document).where(Document.id == uuid.UUID(document_id))).first()
        assert row is not None
        return row.normalized_text


def test_reference_search_fails_loudly_without_project_or_query(client: TestClient) -> None:
    tool = assemble_registry().get("reference_search")
    assert tool.handler is not None
    with SessionLocal() as session:
        no_project = tool.handler(ToolContext(session=session, user_id="test"), {"query": "断剑"})
    assert not no_project.ok
    assert no_project.failure_code == "NO_PROJECT"

    empty = _search(str(uuid.uuid4()), {"query": "   "})
    assert not empty.ok
    assert empty.failure_code == "EMPTY_QUERY"


def test_reference_search_without_hits_is_not_a_failure(
    client: TestClient, created_projects: list[str]
) -> None:
    """库里没有任何资料时：`ok=True` + 空命中（"没查到"不是错误，模型可以换个说法再查）。

    注意：**有**资料但检索不到是很难稳定构造的（向量召回会给出低相关但高于阈值的结果），
    所以这里用"空库"这个确定的分支——它对应真后端的 `mode="empty"`。
    """
    project = make_project(client, created_projects, title="空库作品")

    tool = _search(project["id"], {"query": "断剑"})
    assert tool.ok, tool
    assert tool.display["hits"] == []
    assert tool.display["mode"] == "empty"
    assert "没有" in tool.summary


def test_registry_exposes_reference_search_with_display_contract() -> None:
    registry = assemble_registry()
    tool = registry.get("reference_search")
    assert tool.display is not None
    assert tool.display.target == "document"
    assert "hits" in tool.display.show_fields
    assert tool.requires_write is False, "检索不该要求写授权"
    assert tool.always_confirm is False, "检索是只读动作，不该每次要确认"
    assert any(spec.name == "reference_search" for spec in builtin_tools())
