"""W4 资料库端到端用例：上传去重、跨作品越权、检索、引用回跳、软删除、清理。

对应清单 W4 的四条验收：

1. 重复上传只向量化一次
2. 跨作品越权拒绝
3. 引用区间可回跳（含来源撤回的辨识状态）
4. 删除一个共享关联后其他作品仍可读取
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import event, select, update

from tests.integration.support import make_chapter, make_project, unique_note
from wenmo.references import documents as document_service
from wenmo.references import embedding
from wenmo.storage.models.references import Document, Library
from wenmo.storage.session import SessionLocal, engine

NOTE_MD = (
    "# 雨夜设定\n\n"
    "沈砚在雨夜带着断剑来找顾青。雨声压住了两人的对话。\n\n"
    "断剑的来历与北境那场败仗有关，剑身上刻着一个「砚」字。\n\n"
    "顾青在灯下看了很久，最后只说了一句：这不是你的剑。\n"
)
NOTE_MD = unique_note(NOTE_MD).encode()

OTHER_MD = unique_note("# 无关资料\n\n股票基金的收益率与市场流动性相关，本段与小说写作无关。\n").encode()


def upload(client: TestClient, project_id: str, filename: str, data: bytes) -> dict[str, Any]:
    response = client.post(
        f"/api/projects/{project_id}/documents",
        params={"filename": filename},
        content=data,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 201, response.text
    return response.json()


def assert_ready(client: TestClient, document_id: str) -> dict[str, Any]:
    """入库必须真的 ready（失败时把文档状态整条扔出来，方便定位）。"""
    document = client.get(f"/api/documents/{document_id}").json()
    assert document["status"] == "ready", document
    assert document["chunk_count"] >= 1, document
    return document


def run_ingest(client: TestClient, document_id: str) -> dict[str, Any]:
    """跑一次入库 handler（等同后台 worker）。"""
    with SessionLocal() as session:
        from wenmo.storage.models.jobs import Job

        job = Job(
            kind="ingest_document",
            idempotency_key=f"test-{uuid.uuid4().hex}",
            target_type="document",
            target_id=document_id,
            payload={"document_id": document_id, "path": str(document_service.upload_path_for(document_id))},
        )
        return dict(document_service.handle_ingest_job(session, job))


def test_first_documents_and_library_requests_can_run_concurrently(client, created_projects) -> None:
    project_id = make_project(client, created_projects)["id"]
    checked = Event()
    first_reads = Barrier(2, action=checked.set, timeout=10)

    def after_select(_conn, _cursor, statement, _parameters, _context, _executemany):
        # Let both requests see the missing library before either can create it.
        if not checked.is_set() and statement.startswith("SELECT libraries.") and "FROM libraries" in statement:
            first_reads.wait()

    event.listen(engine, "after_cursor_execute", after_select)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            documents = pool.submit(client.get, f"/api/projects/{project_id}/documents")
            library = pool.submit(client.get, f"/api/projects/{project_id}/library")
            response = documents.result()
            assert response.status_code == 200, response.text
            assert response.json() == []
            response = library.result()
            assert response.status_code == 200, response.text
            assert response.json()["documents"] == 0
    finally:
        event.remove(engine, "after_cursor_execute", after_select)

    with SessionLocal() as session:
        assert session.scalars(select(Library).where(Library.project_id == uuid.UUID(project_id))).one()


def test_upload_ingest_and_dedupe(
    client: TestClient,
    created_projects: list[str],
) -> None:
    """重复上传只解析/向量化一次。"""
    project = make_project(client, created_projects)
    embedding.reset_call_stats()

    first = upload(client, project["id"], "雨夜设定.md", NOTE_MD)
    assert first["document"]["status"] == "uploaded"
    assert first["document"]["deduped"] is False
    assert first["job_id"] is not None

    result = run_ingest(client, first["document"]["id"])
    assert result["stage"] == "ready", result
    assert result["chunks"] >= 1
    calls_after_first = embedding.call_stats()["calls"]
    assert calls_after_first >= 1

    # 同一份内容再传一次：复用文档，不再入库、不再向量化
    second = upload(client, project["id"], "雨夜设定-副本.md", NOTE_MD)
    assert second["document"]["deduped"] is True
    assert second["document"]["id"] == first["document"]["id"]
    assert second["job_id"] is None
    assert embedding.call_stats()["calls"] == calls_after_first

    library = client.get(f"/api/projects/{project['id']}/library").json()
    assert library["documents"] == 1
    assert library["chunks"] == result["chunks"]

    detail = client.get(f"/api/documents/{first['document']['id']}").json()
    assert detail["status"] == "ready"
    assert detail["chunk_count"] == result["chunks"]


def test_search_finds_relevant_chunk_and_limits_per_document(
    client: TestClient,
    created_projects: list[str],
) -> None:
    project = make_project(client, created_projects)
    uploaded = upload(client, project["id"], "雨夜设定.md", NOTE_MD)
    first_ingest = run_ingest(client, uploaded["document"]["id"])
    assert first_ingest["stage"] == "ready", first_ingest
    assert_ready(client, uploaded["document"]["id"])
    other = upload(client, project["id"], "无关.md", OTHER_MD)
    other_ingest = run_ingest(client, other["document"]["id"])
    assert other_ingest["stage"] == "ready", other_ingest
    assert_ready(client, other["document"]["id"])

    response = client.get(f"/api/projects/{project['id']}/search", params={"q": "断剑 北境 败仗"})
    assert response.status_code == 200, response.text
    body = response.json()
    documents = client.get(f"/api/projects/{project['id']}/documents").json()
    assert body["hits"], f"检索无命中：mode={body['mode']} degraded={body.get('degraded_reason')} documents={documents}"
    assert body["mode"] in {"vector_lexical", "lexical_only"}
    hits = body["hits"]
    assert hits
    # 只断言"该命中的文档在结果里、且命中片段确实相关"。
    # 不断言 `hits[0].filename`：排序是"向量 + 词法"融合出来的，本机切到纯词法/加载真模型时
    # 名次会变（历史上这条断言让全量跑偶发变红，单跑又绿——那是测排序，不是测检索能不能用）。
    relevant = [hit for hit in hits if hit["document_id"] == uploaded["document"]["id"]]
    assert relevant, f"本作品的资料没有命中：hits={[(hit['filename'], hit['score']) for hit in hits]}"
    assert any("断剑" in hit["text"] for hit in relevant)
    # 同一文档最多两条
    per_doc: dict[str, int] = {}
    for hit in hits:
        per_doc[hit["document_id"]] = per_doc.get(hit["document_id"], 0) + 1
    assert all(count <= 2 for count in per_doc.values())

    empty = client.get(f"/api/projects/{project['id']}/search", params={"q": "量子纠缠退相干"})
    assert empty.status_code == 200
    assert empty.json()["hits"] == []


def test_citation_roundtrip_and_verification(
    client: TestClient,
    created_projects: list[str],
) -> None:
    project = make_project(client, created_projects)
    chapter = make_chapter(client, project["id"], content="开头一段。")
    uploaded = upload(client, project["id"], "雨夜设定.md", NOTE_MD)
    run_ingest(client, uploaded["document"]["id"])

    hits = client.get(f"/api/projects/{project['id']}/search", params={"q": "断剑 北境"}).json()["hits"]
    hit = hits[0]

    # 引用四元组：文档 + 分块 + 章修订 + UTF-16 区间
    created = client.post(
        "/api/citations",
        json={"chapter_id": chapter["id"], "document_id": hit["document_id"], "chunk_id": hit["chunk_id"]},
    )
    assert created.status_code == 201, created.text
    citation = created.json()
    assert citation["revision"] == 1
    assert citation["start"] == hit["start"] and citation["end"] == hit["end"]

    verified = client.get(f"/api/citations/{citation['id']}/verify").json()
    assert verified["ok"] is True
    assert "断剑" in (verified["excerpt"] or "")

    # 窗口化阅读：能按区间回跳并给出高亮
    window = client.get(
        f"/api/projects/{project['id']}/documents/{hit['document_id']}/read",
        params={"start": hit["start"], "end": hit["end"]},
    ).json()
    assert window["highlight"] == [hit["start"], hit["end"]]
    assert window["chunk_bounds"] == [hit["start"], hit["end"]]
    assert window["total_length"] > 0
    assert window["next_start"] is not None or window["window_end"] == window["total_length"]

    listed = client.get(f"/api/projects/{project['id']}/citations").json()
    assert [item["id"] for item in listed] == [citation["id"]]


def test_cross_project_access_is_denied(
    client: TestClient,
    created_projects: list[str],
) -> None:
    """A 作品的文档，B 作品既搜不到也读不到、也引用不了。"""
    project_a = make_project(client, created_projects, title="作品A")
    project_b = make_project(client, created_projects, title="作品B")
    uploaded = upload(client, project_a["id"], "雨夜设定.md", NOTE_MD)
    run_ingest(client, uploaded["document"]["id"])
    document_id = uploaded["document"]["id"]

    # 搜索：B 的库里没有它
    hits = client.get(f"/api/projects/{project_b['id']}/search", params={"q": "断剑"}).json()["hits"]
    assert hits == []

    # 阅读：越权被拒
    read = client.get(f"/api/projects/{project_b['id']}/documents/{document_id}/read", params={"start": 0})
    assert read.status_code == 403
    assert read.json()["code"] == "DOCUMENT_NOT_IN_LIBRARY"

    # 引用：章节在 B，文档在 A → 也拒绝
    chapter_b = make_chapter(client, project_b["id"], content="B 的正文。")
    created = client.post(
        "/api/citations",
        json={"chapter_id": chapter_b["id"], "document_id": document_id, "start": 0, "end": 20},
    )
    assert created.status_code == 403
    assert created.json()["code"] == "DOCUMENT_NOT_IN_LIBRARY"


def test_shared_document_survives_unlink_from_other_project(
    client: TestClient,
    created_projects: list[str],
) -> None:
    """同一份文档共享给两个作品：从一个作品移除关联，另一个仍可读。"""
    project_a = make_project(client, created_projects, title="共享A")
    project_b = make_project(client, created_projects, title="共享B")
    uploaded = upload(client, project_a["id"], "雨夜设定.md", NOTE_MD)
    document_id = uploaded["document"]["id"]
    run_ingest(client, document_id)

    # B 上传同一份内容 → 只建关联，不再解析
    linked = upload(client, project_b["id"], "雨夜设定.md", NOTE_MD)
    assert linked["document"]["deduped"] is True
    assert linked["document"]["id"] == document_id

    # 从 A 移除关联
    unlinked = client.delete(f"/api/projects/{project_a['id']}/documents/{document_id}/link")
    assert unlinked.status_code == 200, unlinked.text
    assert client.get(f"/api/projects/{project_a['id']}/documents").json() == []

    # B 仍然能读、能搜
    hits = client.get(f"/api/projects/{project_b['id']}/search", params={"q": "断剑"}).json()["hits"]
    assert hits
    window = client.get(f"/api/projects/{project_b['id']}/documents/{document_id}/read", params={"start": 0})
    assert window.status_code == 200
    assert window.json()["total_length"] > 0
    # 文档本身还在（只是少了一个关联）
    assert client.get(f"/api/documents/{document_id}").json()["status"] == "ready"


def test_soft_delete_restore_and_purge_receipt(
    client: TestClient,
    created_projects: list[str],
) -> None:
    project = make_project(client, created_projects)
    uploaded = upload(client, project["id"], "雨夜设定.md", NOTE_MD)
    document_id = uploaded["document"]["id"]
    run_ingest(client, document_id)

    receipt = client.delete(f"/api/projects/{project['id']}/documents/{document_id}")
    assert receipt.status_code == 200, receipt.text
    assert receipt.json()["restore_until"] is not None
    assert receipt.json()["affected_libraries"]
    assert client.get(f"/api/documents/{document_id}").json()["status"] == "deleted"

    # 删除期间读不到（可辨识的状态而不是"文件不存在"）
    read = client.get(f"/api/projects/{project['id']}/documents/{document_id}/read", params={"start": 0})
    assert read.status_code == 404
    assert read.json()["code"] == "NOT_FOUND"

    restored = client.post(f"/api/projects/{project['id']}/documents/{document_id}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "ready"
    assert client.get(f"/api/projects/{project['id']}/documents").json()

    # 把恢复期改成过去 → 清理任务产出删除回执
    with SessionLocal() as session:
        session.execute(
            update(Document)
            .where(Document.id == uuid.UUID(document_id))
            .values(deleted_at=datetime.now(UTC), restore_until=datetime.now(UTC) - timedelta(days=1))
        )
        session.commit()
        result = document_service.purge_expired(session)
    assert result["purged"] == 1
    assert result["receipt"][0]["document_id"] == document_id
    with SessionLocal() as session:
        assert session.scalars(select(Document).where(Document.id == uuid.UUID(document_id))).first() is None


def test_unsupported_pdf_reports_actionable_failure(
    client: TestClient,
    created_projects: list[str],
) -> None:
    """PDF 没装依赖：任务失败要说清原因与可执行动作，而不是假装成功。"""
    project = make_project(client, created_projects)
    uploaded = upload(client, project["id"], "资料.pdf", b"%PDF-1.4 fake content")
    result = run_ingest(client, uploaded["document"]["id"])
    assert result["stage"] == "failed"
    assert result["retryable"] is False
    document = client.get(f"/api/documents/{uploaded['document']['id']}").json()
    assert document["status"] == "failed"
    assert "pypdf" in document["error"] or "OCR" in document["error"]
