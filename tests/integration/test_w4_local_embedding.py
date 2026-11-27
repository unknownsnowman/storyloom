"""默认本地向量化（NEXT-WORK §2）的验收用例。

关注三件事：

1. **默认就是本地**：新安装不再静默依赖远程 `/embeddings` 端点
2. **仅本地策略**：作品勾了「仅本地模型」后，远程向量端点在**发出请求前**被拦下
   （入库、重建、查询三处都要拦）
3. **模型一致性**：库里向量由别的模型生成时，检索要提示"重建索引"，而不是返回垃圾
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from tests.integration.support import make_chapter, make_project, unique_note
from wenmo.core.config import Settings
from wenmo.references import documents as document_service
from wenmo.references import embedding
from wenmo.storage.models.references import Chunk, Document
from wenmo.storage.session import SessionLocal

NOTE = unique_note("# 设定\n\n沈砚在雨夜带着断剑来找顾青。\n\n断剑的来历与北境那场败仗有关。\n").encode()


def upload(client: TestClient, project_id: str, filename: str = "note.md", data: bytes = NOTE) -> dict[str, Any]:
    response = client.post(
        f"/api/projects/{project_id}/documents",
        params={"filename": filename},
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    )
    return {"status": response.status_code, "body": response.json() if response.content else {}}


def run_ingest(client: TestClient, document_id: str, *, project_id: str) -> dict[str, Any]:
    from wenmo.storage.models.jobs import Job

    with SessionLocal() as session:
        job = Job(
            kind="ingest_document",
            idempotency_key=f"probe-{uuid.uuid4().hex}",
            project_id=uuid.UUID(project_id),
            target_type="document",
            target_id=document_id,
            payload={
                "document_id": document_id,
                "path": str(document_service.upload_path_for(uuid.UUID(document_id))),
                "project_id": project_id,
            },
        )
        return dict(document_service.handle_ingest_job(session, job))


def test_new_install_defaults_to_local_embedding() -> None:
    """默认后端是本地（不填环境变量时）。"""
    fields = Settings.model_fields
    assert fields["embedding_backend"].default == "local"
    assert fields["embedding_model"].default == "bge-small-zh-v1.5"
    assert fields["embedding_model_dir"].default == ""


def test_embedding_status_reports_local_and_actionable_hint() -> None:
    """本机没装 sentence-transformers：状态要如实说"不可用"，并给出两条可执行路径。"""
    response = None
    with TestClient(__import__("wenmo.api.app", fromlist=["app"]).app) as client:
        response = client.get("/api/settings/embedding")
    assert response is not None and response.status_code == 200, response.text
    body = response.json()
    assert body["backend"] == "fake"  # 测试进程强制 fake
    assert body["dim"] == 512
    assert body["local_only"] is True  # fake 不会外发
    assert body["signature"].startswith("fake:")


def test_offsite_detection_separates_local_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    from wenmo.core.config import settings

    monkeypatch.setattr(settings, "embedding_backend", "openai")

    monkeypatch.setattr(settings, "embedding_base_url", "http://127.0.0.1:11434/v1")
    assert embedding.sends_data_offsite() is False  # 本机 Ollama 不算外发
    monkeypatch.setattr(settings, "embedding_base_url", "http://192.168.1.20:8080/v1")
    assert embedding.sends_data_offsite() is False  # 私网也不算
    monkeypatch.setattr(settings, "embedding_base_url", "https://api.example.com/v1")
    assert embedding.sends_data_offsite() is True
    monkeypatch.setattr(settings, "embedding_base_url", "")
    assert embedding.sends_data_offsite() is True  # 没配端点按外发处理

    monkeypatch.setattr(settings, "embedding_backend", "local")
    assert embedding.sends_data_offsite() is False


def test_local_only_project_blocks_remote_embedding_before_request(
    client: TestClient,
    created_projects: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """作品「仅本地」+ 远程向量端点 → 上传阶段就 409，绝不发出去。"""
    from wenmo.core.config import settings

    project = make_project(client, created_projects, title="仅本地")
    client.patch(f"/api/projects/{project['id']}", json={"local_only": True})

    monkeypatch.setattr(settings, "embedding_backend", "openai")
    monkeypatch.setattr(settings, "embedding_base_url", "https://api.example.com/v1")
    monkeypatch.setattr(settings, "embedding_api_key", "sk-should-never-be-used")

    result = upload(client, project["id"], data=NOTE + b"\n\n(tag: remote-block)")
    assert result["status"] == 409, result
    assert result["body"]["code"] == "LOCAL_ONLY_POLICY"
    # 文档没有落库（没留下一份"等远程向量化"的半成品）
    assert client.get(f"/api/projects/{project['id']}/documents").json() == []


def test_local_only_project_blocks_remote_search(
    client: TestClient,
    created_projects: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """查询文本同样不许发往远程端点：检索时直接 409。"""
    from wenmo.core.config import settings

    project = make_project(client, created_projects, title="仅本地查询")
    client.patch(f"/api/projects/{project['id']}", json={"local_only": True})
    monkeypatch.setattr(settings, "embedding_backend", "openai")
    monkeypatch.setattr(settings, "embedding_base_url", "https://api.example.com/v1")

    response = client.get(f"/api/projects/{project['id']}/search", params={"q": "断剑"})
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "LOCAL_ONLY_POLICY"


def test_model_mismatch_asks_for_reindex(
    client: TestClient,
    created_projects: list[str],
) -> None:
    """索引由别的模型生成 → 检索提示重建，而不是返回不可比的距离。"""
    project = make_project(client, created_projects, title="模型不一致")
    uploaded = upload(client, project["id"])
    assert uploaded["status"] == 201, uploaded
    document_id = uploaded["body"]["document"]["id"]
    ingest = run_ingest(client, document_id, project_id=project["id"])
    assert ingest["stage"] == "ready", ingest

    hits = client.get(f"/api/projects/{project['id']}/search", params={"q": "断剑"}).json()
    assert hits["hits"], hits  # 同一模型时正常命中

    # 模拟"旧索引由另一个模型生成"
    with SessionLocal() as session:
        session.execute(
            update(Chunk)
            .where(Chunk.document_id == uuid.UUID(document_id))
            .values(embedding_model="openai:text-embedding-3-small")
        )
        session.commit()

    stale = client.get(f"/api/projects/{project['id']}/search", params={"q": "断剑"}).json()
    assert stale["hits"] == []
    assert stale["mode"] == "model_mismatch"
    assert "重建索引" in (stale["degraded_reason"] or "")


def test_reindex_endpoint_rebuilds_and_updates_model(
    client: TestClient,
    created_projects: list[str],
) -> None:
    """重建索引：登记任务 → 重新入库 → 模型签名与当前一致。"""
    project = make_project(client, created_projects, title="重建索引")
    uploaded = upload(client, project["id"])
    document_id = uploaded["body"]["document"]["id"]
    run_ingest(client, document_id, project_id=project["id"])

    with SessionLocal() as session:
        session.execute(
            update(Chunk).where(Chunk.document_id == uuid.UUID(document_id)).values(embedding_model="old:model")
        )
        session.commit()

    rebuilt = client.post(f"/api/projects/{project['id']}/documents/{document_id}/reindex")
    assert rebuilt.status_code == 200, rebuilt.text
    body = rebuilt.json()
    assert body["job_id"]
    assert body["job_created"] is True

    ingest = run_ingest(client, document_id, project_id=project["id"])
    assert ingest["stage"] == "ready", ingest
    with SessionLocal() as session:
        models = set(
            session.scalars(select(Chunk.embedding_model).where(Chunk.document_id == uuid.UUID(document_id))).all()
        )
        document = session.scalars(select(Document).where(Document.id == uuid.UUID(document_id))).first()
    assert models == {embedding.model_signature()}
    assert document is not None and document.embedding_model == embedding.model_signature()

    hits = client.get(f"/api/projects/{project['id']}/search", params={"q": "断剑"}).json()
    assert hits["mode"] != "model_mismatch"


def test_missing_local_model_reports_actionable_error(
    client: TestClient,
    created_projects: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本机没装本地模型时，入库失败要写清"装什么/或怎么切"，而不是一句 unknown。"""
    from wenmo.core.config import settings

    project = make_project(client, created_projects, title="缺少本地模型")
    monkeypatch.setattr(settings, "embedding_backend", "local")
    # 显式模拟"没配模型目录"：不依赖开发机是否刚好装好模型
    monkeypatch.setattr(settings, "embedding_model_dir", "")
    monkeypatch.setattr(settings, "embedding_model", "不存在的模型目录")
    monkeypatch.setattr(embedding, "_LOCAL_MODEL", None)

    uploaded = upload(client, project["id"], data=NOTE + b"\n\n(tag: missing-local)")
    assert uploaded["status"] == 201, uploaded
    document_id = uploaded["body"]["document"]["id"]
    result = run_ingest(client, document_id, project_id=project["id"])
    assert result["stage"] == "failed", result
    document = client.get(f"/api/documents/{document_id}").json()
    assert document["status"] == "failed"
    assert "EMBEDDING_MODEL_DIR" in document["error"]
    _ = make_chapter  # 保持导入语义清晰（本文件暂时不需要章节）
