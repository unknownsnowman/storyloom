"""生成 Electron ↔ 后端的**真实 API 契约**用例（Electron 侧 `tests/contract.test.ts` 读这份 JSON）。

用法（在仓库根执行）：

    .venv\\Scripts\\python.exe electron\\scripts\\verify-api-contract.py

做两件事：

1. 用真实的 FastAPI 应用（TestClient，走真实路由/校验/序列化）把 Electron **开放的动作**
   逐条打一遍，记录：HTTP 方法、路径模板、请求体键、响应字段、状态码
2. 顺带验证冲突契约：过期的 `expected_revision` 必须回 `409 STALE_REVISION`
   且 `context.current_revision` 是最新版本（Electron 靠它把草稿挂到新基准上）

Electron 侧的测试再拿这份记录去对账 `resolveAction()` 生成的请求，
所以"前端以为的接口"与"后端真实接口"不会各说各话。
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("JOBS_AUTOSTART", "0")
os.environ.setdefault("EMBEDDING_BACKEND", "fake")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

ARC_CH_NAME = "契约故事线"
ARCHIVE_CANDIDATE = {
    "summary": "契约候选",
    "entries": [
        {
            "key": "契约条目",
            "section": "happened",
            "section_label": "已发生",
            "title": "契约条目",
            "detail": "契约说明",
            "plot": {"chapter_id": None, "chapter_index": 1, "scene_order": 0},
            "plot_complete": True,
            "sources": [],
        }
    ],
    "problems": [],
    "ops_applied": 1,
    "diff": {
        "added": [{"key": "契约条目", "title": "契约条目"}],
        "updated": [],
        "discarded": [],
        "unchanged": 0,
        "added_count": 1,
        "updated_count": 0,
        "discarded_count": 0,
    },
}

from wenmo.api.app import app  # noqa: E402
from wenmo.storage.models.agent import AgentMessage  # noqa: E402
from wenmo.storage.models.references import Document  # noqa: E402
from wenmo.storage.models.writing import Project  # noqa: E402
from wenmo.storage.session import SessionLocal  # noqa: E402

OUT = ROOT / "electron" / "tests" / "fixtures" / "api-contract.json"


def fields_of(payload: Any) -> list[str]:
    """响应字段清单：对象取键，数组取第一个元素的键（空数组就没有字段）。"""
    if isinstance(payload, dict):
        return sorted(payload.keys())
    if isinstance(payload, list) and payload and isinstance(payload[0], dict):
        return sorted(payload[0].keys())
    return []


def main() -> int:
    calls: list[dict[str, Any]] = []
    problems: list[str] = []

    with TestClient(app) as client:
        project = client.post("/api/projects", json={"title": "Electron 契约作品"}).json()
        project_id = project["id"]
        volume = client.post(f"/api/projects/{project_id}/volumes", json={"title": "第一卷"}).json()
        chapter = client.post(
            f"/api/projects/{project_id}/chapters", json={"title": "第一章 雨夜", "volume_id": volume["id"]}
        ).json()
        chapter_id = chapter["id"]
        empty_chapter = client.post(
            f"/api/projects/{project_id}/chapters", json={"title": "第二章 空稿", "volume_id": volume["id"]}
        ).json()

        def record(
            action: str,
            method: str,
            response: Any,
            *,
            path_template: str | None = None,
            request_body: dict[str, Any] | None = None,
            expected_status: int = 200,
            note: str = "",
        ) -> None:
            status = response.status_code
            if status != expected_status:
                problems.append(f"{action}: 期望 {expected_status}，实际 {status}：{response.text[:160]}")
                return
            calls.append(
                {
                    "action": action,
                    "method": method,
                    "path_template": path_template,
                    "request_body": request_body,
                    "status": status,
                    "fields": fields_of(response.json()) if response.content else [],
                    **({"note": note} if note else {}),
                }
            )

        # ---- 读：健康、作品、目录、章节
        record("healthz", "GET", client.get("/healthz"), path_template="/healthz")
        record("projects.list", "GET", client.get("/api/projects"), path_template="/api/projects")
        record(
            "projects.get", "GET", client.get(f"/api/projects/{project_id}"), path_template="/api/projects/{projectId}"
        )
        record(
            "projects.tree",
            "GET",
            client.get(f"/api/projects/{project_id}/tree"),
            path_template="/api/projects/{projectId}/tree",
        )
        record(
            "chapters.get", "GET", client.get(f"/api/chapters/{chapter_id}"), path_template="/api/chapters/{chapterId}"
        )

        # ---- 写：正文（首次写入 → 冲突 → 再写）
        first_save = client.put(
            f"/api/chapters/{chapter_id}/content",
            json={"content": "雨夜里，顾青推门进来。\n\n他把断剑放在桌上。\n", "expected_revision": 0},
        )
        record(
            "chapters.save",
            "PUT",
            first_save,
            path_template="/api/chapters/{chapterId}/content",
            request_body={"content": "…", "expected_revision": 0},
            note="首次写入 r0 → r1",
        )
        stale = client.put(
            f"/api/chapters/{chapter_id}/content",
            json={"content": "冲突写入", "expected_revision": 0},
        )
        if stale.status_code != 409 or stale.json().get("code") != "STALE_REVISION":
            problems.append(f"冲突契约不成立：{stale.status_code} {stale.text[:160]}")
        else:
            context = stale.json().get("context") or {}
            if context.get("current_revision") != 1:
                problems.append(f"冲突上下文缺 current_revision：{context}")
            calls.append(
                {
                    "action": "chapters.save",
                    "method": "PUT",
                    "path_template": "/api/chapters/{chapterId}/content",
                    "request_body": {"content": "…", "expected_revision": 0},
                    "status": 409,
                    "fields": sorted(stale.json().keys()),
                    "error_code": "STALE_REVISION",
                    "error_context_keys": sorted(context.keys()),
                    "note": "过期修订必须 409，且带 current_revision",
                }
            )

        second_save = client.put(
            f"/api/chapters/{chapter_id}/content",
            json={"content": "雨夜里，顾青推门进来。\n\n他把断剑放在桌上。\n\n没人说话。\n", "expected_revision": 1},
        )
        record("chapters.save", "PUT", second_save, path_template="/api/chapters/{chapterId}/content", note="r1 → r2")

        # ---- 修订：列表、单版、差异、恢复、定稿、取消定稿
        record(
            "chapters.revisions",
            "GET",
            client.get(f"/api/chapters/{chapter_id}/revisions"),
            path_template="/api/chapters/{chapterId}/revisions",
        )
        record(
            "chapters.revision",
            "GET",
            client.get(f"/api/chapters/{chapter_id}/revisions/1"),
            path_template="/api/chapters/{chapterId}/revisions/{revision}",
        )
        record(
            "chapters.diff",
            "GET",
            client.get(f"/api/chapters/{chapter_id}/diff", params={"from_revision": 1, "to_revision": 2}),
            path_template="/api/chapters/{chapterId}/diff",
            note="查询串 from_revision/to_revision",
        )
        record(
            "chapters.restore",
            "POST",
            client.post(f"/api/chapters/{chapter_id}/restore", json={"revision": 1, "expected_revision": 2}),
            path_template="/api/chapters/{chapterId}/restore",
            request_body={"revision": 1, "expected_revision": 2},
            note="恢复旧稿 = 再写一版（历史不回改）",
        )
        record(
            "chapters.finalize",
            "POST",
            client.post(f"/api/chapters/{chapter_id}/finalize"),
            path_template="/api/chapters/{chapterId}/finalize",
        )
        record(
            "chapters.reopen",
            "POST",
            client.post(f"/api/chapters/{chapter_id}/reopen"),
            path_template="/api/chapters/{chapterId}/reopen",
        )
        record(
            "chapters.get",
            "GET",
            client.get(f"/api/chapters/{empty_chapter['id']}"),
            path_template="/api/chapters/{chapterId}",
            note="空章：current_revision=0、content 为空串",
        )

        # ---- 候选（E2 的选区改写闭环）
        chapters_before = client.get(f"/api/chapters/{chapter_id}").json()
        base_revision = chapters_before["current_revision"]
        created = client.post(
            f"/api/chapters/{chapter_id}/candidates",
            json={
                "base_revision": base_revision,
                "selection_start": 0,
                "selection_end": 4,
                "replacement": "雨夜更深了",
                "title": "选区改写",
            },
        )
        record(
            "candidates.create",
            "POST",
            created,
            path_template="/api/chapters/{chapterId}/candidates",
            request_body={
                "base_revision": 0,
                "selection_start": 0,
                "selection_end": 4,
                "replacement": "…",
                "title": "…",
            },
            expected_status=201,
            note="选区候选：只替换 [start,end)",
        )
        candidate_id = created.json().get("id") if created.status_code == 201 else None

        record(
            "candidates.list",
            "GET",
            client.get(f"/api/chapters/{chapter_id}/candidates"),
            path_template="/api/chapters/{chapterId}/candidates",
        )
        if candidate_id:
            record(
                "candidates.get",
                "GET",
                client.get(f"/api/candidates/{candidate_id}"),
                path_template="/api/candidates/{candidateId}",
            )
            # 正文在候选之后被改过 → 应用必须 409（候选过期）
            client.put(
                f"/api/chapters/{chapter_id}/content",
                json={"content": "候选之后又改了一次正文。\n", "expected_revision": base_revision},
            )
            stale_apply = client.post(f"/api/candidates/{candidate_id}/apply", json={})
            if stale_apply.status_code != 409:
                problems.append(f"过期候选应 409，实际 {stale_apply.status_code}：{stale_apply.text[:120]}")
            else:
                calls.append(
                    {
                        "action": "candidates.apply",
                        "method": "POST",
                        "path_template": "/api/candidates/{candidateId}/apply",
                        "request_body": {},
                        "status": 409,
                        "fields": sorted(stale_apply.json().keys()),
                        "error_code": stale_apply.json()["code"],
                        "note": "候选过期必须 409，不能覆盖正文",
                    }
                )
            reject = client.post(f"/api/candidates/{candidate_id}/reject", json={})
            record(
                "candidates.reject",
                "POST",
                reject,
                path_template="/api/candidates/{candidateId}/reject",
                note="拒绝候选（留痕）",
            )

        # 新开一条候选并按当前修订应用，验证 apply 成功路径
        current = client.get(f"/api/chapters/{chapter_id}").json()
        fresh = client.post(
            f"/api/chapters/{chapter_id}/candidates",
            json={
                "base_revision": current["current_revision"],
                "content": "整章替换的候选正文。\n",
                "title": "整章候选",
            },
        )
        if fresh.status_code == 201:
            applied = client.post(f"/api/candidates/{fresh.json()['id']}/apply", json={})
            record(
                "candidates.apply",
                "POST",
                applied,
                path_template="/api/candidates/{candidateId}/apply",
                note="确认候选 → 新修订（幂等：重复确认返回同一版）",
            )
            again = client.post(f"/api/candidates/{fresh.json()['id']}/apply", json={})
            if again.status_code != 200 or not again.json().get("already_applied"):
                problems.append(f"重复确认应幂等，实际 {again.status_code}：{again.text[:120]}")

        # ---- 会话与运行（E3）：不需要真实模型也能固定"创建/读取/停止"的契约
        session_created = client.post(
            "/api/agent/sessions", json={"project_id": project_id, "chapter_id": chapter_id, "title": "契约会话"}
        )
        record(
            "sessions.create",
            "POST",
            session_created,
            path_template="/api/agent/sessions",
            request_body={"project_id": "…", "title": "…"},
            expected_status=201,
        )
        session_id = session_created.json()["id"]
        record(
            "sessions.list",
            "GET",
            client.get("/api/agent/sessions", params={"project_id": project_id}),
            path_template="/api/agent/sessions",
            note="查询串 project_id",
        )
        record(
            "sessions.get",
            "GET",
            client.get(f"/api/agent/sessions/{session_id}"),
            path_template="/api/agent/sessions/{sessionId}",
        )
        patched = client.patch(f"/api/agent/sessions/{session_id}", json={"write_target_chapter_id": chapter_id})
        record(
            "sessions.patch",
            "PATCH",
            patched,
            path_template="/api/agent/sessions/{sessionId}",
            request_body={"write_target_chapter_id": "…"},
            note="写入目标与会话浏览章分离",
        )
        record("models.list", "GET", client.get("/api/settings/models"), path_template="/api/settings/models")

        # runs.create：没有可用模型时 run 会异步失败，但**创建契约与响应形状**不变
        created_run = client.post(
            "/api/agent/runs",
            json={
                "session_id": session_id,
                "message": "帮我改写这段",
                "request_key": f"contract-{uuid.uuid4().hex[:8]}",
                "target_chapter_id": chapter_id,
                "references": [
                    {
                        "chapter_id": chapter_id,
                        "revision": 1,
                        "selection_start": 0,
                        "selection_end": 4,
                        "label": "契约选区",
                    }
                ],
            },
        )
        record(
            "runs.create",
            "POST",
            created_run,
            path_template="/api/agent/runs",
            request_body={
                "session_id": "…",
                "message": "…",
                "request_key": "…",
                "target_chapter_id": "…",
                "references": ["…"],
            },
            note="选区引用按 UTF-16 传 selection_start/end",
        )
        run_id = created_run.json().get("run_id") if created_run.status_code == 200 else None
        if run_id:
            # 等同一次幂等重发：同 key 同内容返回原 run
            same = client.post(
                "/api/agent/runs",
                json={
                    "session_id": session_id,
                    "message": "帮我改写这段",
                    "request_key": str(created_run.json().get("request_key", "")) or "same-key",
                    "target_chapter_id": chapter_id,
                },
            )
            if same.status_code not in {200, 409}:
                problems.append(f"重复提交应 200/409，实际 {same.status_code}")

            for _ in range(60):
                snapshot = client.get(f"/api/agent/runs/{run_id}").json()
                if snapshot["status"] in {"finished", "stopped", "failed", "interrupted"}:
                    break
                time.sleep(0.1)
            record(
                "runs.get",
                "GET",
                client.get(f"/api/agent/runs/{run_id}"),
                path_template="/api/agent/runs/{runId}",
            )
            record(
                "runs.events",
                "GET",
                client.get(f"/api/agent/runs/{run_id}/events", params={"after": 0}),
                path_template="/api/agent/runs/{runId}/events",
                note="查询串 after=seq",
            )
            record(
                "runs.stop",
                "POST",
                client.post(f"/api/agent/runs/{run_id}/stop"),
                path_template="/api/agent/runs/{runId}/stop",
                note="停止只置状态；界面等真实终态",
            )
            # 放在创建运行之后：此时会话里至少有一条 user 消息，字段清单才有意义
            record(
                "sessions.messages",
                "GET",
                client.get(f"/api/agent/sessions/{session_id}/messages"),
                path_template="/api/agent/sessions/{sessionId}/messages",
            )

        disposable = client.post("/api/projects", json={"title": "待删除的契约作品"}).json()
        record(
            "projects.delete", "DELETE", client.delete(f"/api/projects/{disposable['id']}"),
            path_template="/api/projects/{projectId}", expected_status=204,
        )
        patched_project = client.patch(f"/api/projects/{project_id}", json={"local_only": True})
        record(
            "projects.patch",
            "PATCH",
            patched_project,
            path_template="/api/projects/{projectId}",
            request_body={"local_only": True},
            note="作品级「仅本地模型」开关",
        )
        client.patch(f"/api/projects/{project_id}", json={"local_only": False})

        # ---- 设置：凭据 CRUD / 预设 / 向量化（不碰"默认模型"这一全局状态）
        credential = client.post(
            "/api/settings/credentials",
            json={
                "label": "契约凭据",
                "base_url": "http://127.0.0.1:1/v1",
                "protocol": "local",
                "api_key": "sk-contract-0001",
                "models": ["contract-model"],
            },
        )
        record(
            "settings.createCredential",
            "POST",
            credential,
            path_template="/api/settings/credentials",
            request_body={"label": "…", "base_url": "…", "protocol": "…", "api_key": "…", "models": ["…"]},
            expected_status=201,
        )
        credential_id = credential.json()["id"] if credential.status_code == 201 else None
        record(
            "settings.credentials",
            "GET",
            client.get("/api/settings/credentials"),
            path_template="/api/settings/credentials",
        )
        if credential_id:
            # 记录"连接失败也返回 200 + error_code"的形状（不猜网络细节）
            record(
                "settings.testCredential",
                "POST",
                client.post(f"/api/settings/credentials/{credential_id}/test"),
                path_template="/api/settings/credentials/{credentialId}/test",
                note="连接测试总返回 200，失败放在 ok/error_code 里",
            )
            record(
                "settings.patchCredential",
                "PATCH",
                client.patch(f"/api/settings/credentials/{credential_id}", json={"label": "契约凭据-改名"}),
                path_template="/api/settings/credentials/{credentialId}",
                request_body={"label": "…"},
            )
        record(
            "settings.providerPresets",
            "GET",
            client.get("/api/settings/provider-presets"),
            path_template="/api/settings/provider-presets",
        )
        record(
            "settings.embedding", "GET", client.get("/api/settings/embedding"), path_template="/api/settings/embedding"
        )

        # ---- 交接：预览 / 创建 / 列表 / 挂到会话
        preview = client.post("/api/handoffs/preview", json={"session_id": session_id})
        record(
            "handoffs.preview",
            "POST",
            preview,
            path_template="/api/handoffs/preview",
            request_body={"session_id": "…"},
        )
        handoff = client.post(
            "/api/handoffs",
            json={
                "project_id": project_id,
                "from_session_id": session_id,
                "summary": "契约交接摘要",
                "title": "契约交接",
            },
        )
        record(
            "handoffs.create",
            "POST",
            handoff,
            path_template="/api/handoffs",
            request_body={"project_id": "…", "from_session_id": "…", "summary": "…", "title": "…"},
            expected_status=201,
        )
        handoff_id = handoff.json().get("id") if handoff.status_code == 201 else None
        record(
            "handoffs.list",
            "GET",
            client.get(f"/api/projects/{project_id}/handoffs"),
            path_template="/api/projects/{projectId}/handoffs",
        )
        if handoff_id:
            record(
                "handoffs.attach",
                "POST",
                client.post(f"/api/agent/sessions/{session_id}/handoff", json={"handoff_id": handoff_id}),
                path_template="/api/agent/sessions/{sessionId}/handoff",
                request_body={"handoff_id": "…"},
                note="只手交上下文，不携带写入授权",
            )

        # ---- 资料库（E4 读路径）：上传 → 列表 → 检索 → 阅读 → 引用 → 核对
        note = f"# 契约资料\n\n断剑的来历与北境那场败仗有关，剑身上刻着砚字。\n\n(run: {uuid.uuid4().hex[:8]})\n"
        uploaded = client.post(
            f"/api/projects/{project_id}/documents",
            params={"filename": "契约资料.md"},
            content=note.encode("utf-8"),
            headers={"Content-Type": "application/octet-stream"},
        )
        document_id = uploaded.json().get("document", {}).get("id") if uploaded.status_code in {200, 201} else None
        if document_id:
            # JOBS_AUTOSTART=0：自己跑一次入库 handler（等同后台 worker 跑一次）
            from wenmo.references import documents as document_service

            with SessionLocal() as session:
                from wenmo.storage.models.jobs import Job

                job = Job(
                    kind="ingest_document",
                    idempotency_key=f"contract-{uuid.uuid4().hex}",
                    target_type="document",
                    target_id=document_id,
                    payload={
                        "document_id": document_id,
                        "path": str(document_service.upload_path_for(document_id)),
                    },
                )
                document_service.handle_ingest_job(session, job)

            # 取第一块作为引用锚点（不依赖检索结果，契约更稳定）
            from sqlalchemy import select as sa_select

            from wenmo.storage.models.references import Chunk

            with SessionLocal() as session:
                first_chunk = session.scalars(
                    sa_select(Chunk).where(Chunk.document_id == uuid.UUID(document_id)).order_by(Chunk.index).limit(1)
                ).first()
                chunk_snapshot = (
                    {
                        "id": str(first_chunk.id),
                        "start": first_chunk.start,
                        "end": first_chunk.end,
                    }
                    if first_chunk is not None
                    else None
                )
        record(
            "documents.list",
            "GET",
            client.get(f"/api/projects/{project_id}/documents"),
            path_template="/api/projects/{projectId}/documents",
            note="原始字节上传（octet-stream），不是 multipart",
        )
        record(
            "library.get",
            "GET",
            client.get(f"/api/projects/{project_id}/library"),
            path_template="/api/projects/{projectId}/library",
        )
        if document_id:
            record(
                "documents.read",
                "GET",
                client.get(
                    f"/api/projects/{project_id}/documents/{document_id}/read", params={"start": 0, "size": 300}
                ),
                path_template="/api/projects/{projectId}/documents/{documentId}/read",
                note="start/end 是高亮区间，窗口向两侧补上下文",
            )
            for _ in range(80):
                listing = client.get(f"/api/projects/{project_id}/documents").json()
                row = next((item for item in listing if item["id"] == document_id), None)
                if row and row["status"] in {"ready", "failed"}:
                    break
                time.sleep(0.1)
            record(
                "search.references",
                "GET",
                client.get(f"/api/projects/{project_id}/search", params={"q": "断剑", "top_k": 5}),
                path_template="/api/projects/{projectId}/search",
                note="mode 可能是 lexical_only / model_mismatch（如实告知，不假装语义命中）",
            )
            if chunk_snapshot:
                citation = client.post(
                    "/api/citations",
                    json={
                        "chapter_id": chapter_id,
                        "document_id": document_id,
                        "chunk_id": chunk_snapshot["id"],
                        "start": chunk_snapshot["start"],
                        "end": chunk_snapshot["end"],
                        "note": "契约引用",
                        # 正文锚点（E4 行内引用标记）：引用落在正文的哪一段
                        "chapter_start": 0,
                        "chapter_end": 4,
                    },
                )
                record(
                    "citations.create",
                    "POST",
                    citation,
                    path_template="/api/citations",
                    request_body={"chapter_id": "…", "document_id": "…", "chunk_id": "…", "start": 0, "end": 0},
                    expected_status=201,
                )
                citation_id = citation.json().get("id") if citation.status_code == 201 else None
                if citation_id:
                    record(
                        "citations.verify",
                        "GET",
                        client.get(f"/api/citations/{citation_id}/verify"),
                        path_template="/api/citations/{citationId}/verify",
                        note="reason ∈ ok / source_withdrawn / excerpt_changed / document_missing",
                    )
            record(
                "citations.list",
                "GET",
                client.get(f"/api/projects/{project_id}/citations"),
                path_template="/api/projects/{projectId}/citations",
            )

        # ---- 资产审核（E4）：用真实抽取入口造一条带证据的候选
        from wenmo.memory import anchors as anchor_service
        from wenmo.memory import assets as asset_service
        from wenmo.storage.session import SessionLocal as AssetSession

        chapter_content = client.get(f"/api/chapters/{chapter_id}").json()
        revision = chapter_content["current_revision"]
        content_text = chapter_content["content"] or ""
        # 正文此时已被候选改写过，用"正文开头 6 个字"当锚点（真实存在于当前修订里）
        anchor_text = "".join(content_text.split())[:6]
        hit = anchor_service.locate(content_text, anchor_text) if anchor_text else None
        if hit is not None:
            with AssetSession() as session:
                created_asset = asset_service.upsert_candidate(
                    session,
                    project_id=uuid.UUID(project_id),
                    kind="entity",
                    name="契约实体",
                    fields={"契约": True},
                    summary="契约测试用资产",
                    evidence=[
                        asset_service.EvidenceInput(
                            chapter_id=uuid.UUID(chapter_id),
                            revision=revision,
                            start=hit.start,
                            end=hit.end,
                            excerpt_hash=hit.excerpt_hash,
                            anchor=anchor_text,
                        )
                    ],
                )
                asset_id = str(created_asset.asset.id)
            record(
                "assets.queue",
                "GET",
                client.get(f"/api/projects/{project_id}/assets/queue"),
                path_template="/api/projects/{projectId}/assets/queue",
                note="分组：conflict / missing_evidence / candidate / needs_review / confirmed",
            )
            record(
                "assets.list",
                "GET",
                client.get(f"/api/projects/{project_id}/assets"),
                path_template="/api/projects/{projectId}/assets",
            )
            record(
                "assets.get",
                "GET",
                client.get(f"/api/assets/{asset_id}"),
                path_template="/api/assets/{assetId}",
                note="detail 带版本、证据与 participates",
            )
            record(
                "assets.confirm",
                "POST",
                client.post(f"/api/assets/{asset_id}/confirm", json={}),
                path_template="/api/assets/{assetId}/confirm",
                note="没有有效证据会被 409 ASSET_NEEDS_EVIDENCE 拒绝",
            )
            # 再抽一次不同说法 → 变成冲突，验证裁决入口
            with AssetSession() as session:
                asset_service.upsert_candidate(
                    session,
                    project_id=uuid.UUID(project_id),
                    kind="entity",
                    name="契约实体",
                    fields={"契约": "改了口径"},
                    summary="另一种说法",
                    evidence=[],
                )
            record(
                "assets.resolveConflict",
                "POST",
                client.post(f"/api/assets/{asset_id}/resolve-conflict", json={"keep_version": 1}),
                path_template="/api/assets/{assetId}/resolve-conflict",
                request_body={"keep_version": 1},
            )
            # 另一条没有证据的候选用来验证拒绝入口
            with AssetSession() as session:
                second = asset_service.upsert_candidate(
                    session,
                    project_id=uuid.UUID(project_id),
                    kind="entity",
                    name="用于删除的契约实体",
                    fields={},
                    summary="没有证据的候选",
                    evidence=[],
                )
                second_id = str(second.asset.id)
            record(
                "assets.reject",
                "POST",
                client.post(f"/api/assets/{second_id}/reject", json={"reason": "契约拒绝"}),
                path_template="/api/assets/{assetId}/reject",
                request_body={"reason": "…"},
            )

        # 会话显式选线（M3）：先建一条线，再挂到会话上，最后摘掉
        attach_line = client.post(
            f"/api/projects/{project_id}/storylines",
            json={"title": "选线契约", "description": "契约测试"},
        )
        attach_line_id = attach_line.json().get("id") if attach_line.status_code == 201 else None
        if attach_line_id:
            record(
                "sessions.storyline",
                "POST",
                client.post(f"/api/agent/sessions/{session_id}/storyline", json={"storyline_id": attach_line_id}),
                path_template="/api/agent/sessions/{sessionId}/storyline",
                request_body={"storyline_id": "…"},
                note="null = 移除显式选线，回到按目标章自动加载",
            )

        # ---- 故事线与归档批次（E4）：本机无模型，候选用服务层直接造（只为固定接口形状）
        storyline = client.post(
            f"/api/projects/{project_id}/storylines",
            json={"title": "契约故事线", "description": "契约测试"},
        )
        record(
            "storylines.list",
            "GET",
            client.get(f"/api/projects/{project_id}/storylines"),
            path_template="/api/projects/{projectId}/storylines",
        )
        storyline_id = storyline.json().get("id") if storyline.status_code == 201 else None
        if storyline_id:
            client.post(f"/api/storylines/{storyline_id}/chapters", json={"chapter_id": chapter_id})
            record(
                "storylines.detail",
                "GET",
                client.get(f"/api/storylines/{storyline_id}"),
                path_template="/api/storylines/{storylineId}",
            )
            record(
                "storylines.snapshots",
                "GET",
                client.get(f"/api/storylines/{storyline_id}/snapshots"),
                path_template="/api/storylines/{storylineId}/snapshots",
            )
            record(
                "storylines.closePreview",
                "GET",
                client.get(f"/api/storylines/{storyline_id}/close-preview"),
                path_template="/api/storylines/{storylineId}/close-preview",
            )

            # 造一个"待审核"批次：先经 API 建批次（会登记任务），再把候选直接写进库
            with SessionLocal() as session:
                from sqlalchemy import update as sa_update

                from wenmo.storage.models.storyline import ArchiveBatch

                first_message = session.scalars(
                    select(AgentMessage.id).where(AgentMessage.session_id == uuid.UUID(session_id)).limit(1)
                ).first()
                source_id = str(first_message) if first_message else None
            if source_id:
                archived = client.post(
                    f"/api/storylines/{storyline_id}/archives",
                    json={"message_ids": [source_id], "request_key": f"contract-{uuid.uuid4().hex[:8]}"},
                )
                record(
                    "storylines.archive",
                    "POST",
                    archived,
                    path_template="/api/storylines/{storylineId}/archives",
                    request_body={"message_ids": ["…"], "request_key": "…"},
                    expected_status=201,
                    note="登记归档任务（幂等：同 request_key 回同一批次）",
                )
                batch_id = archived.json().get("batch_id") if archived.status_code == 201 else None
                if batch_id:
                    with SessionLocal() as session:
                        session.execute(
                            sa_update(ArchiveBatch)
                            .where(ArchiveBatch.id == uuid.UUID(batch_id))
                            .values(
                                status="needs_review",
                                candidate=dict(
                                    ARCHIVE_CANDIDATE,
                                    entries=[
                                        dict(
                                            ARCHIVE_CANDIDATE["entries"][0],
                                            plot={"chapter_id": chapter_id, "chapter_index": 1, "scene_order": 0},
                                        )
                                    ],
                                ),
                                base_snapshot_version=0,
                            )
                        )
                        session.commit()
                    record(
                        "archiveBatches.get",
                        "GET",
                        client.get(f"/api/archive-batches/{batch_id}"),
                        path_template="/api/archive-batches/{batchId}",
                        note="候选条目/差异/问题/来源一次给全",
                    )
                    record(
                        "archiveBatches.retry",
                        "POST",
                        client.post(f"/api/archive-batches/{batch_id}/retry"),
                        path_template="/api/archive-batches/{batchId}/retry",
                        note="重新生成候选（基于当前快照）",
                    )
                    # retry 会把批次打回 pending 并清空候选，这里再造一次待审核态给 apply 用
                    with SessionLocal() as session:
                        session.execute(
                            sa_update(ArchiveBatch)
                            .where(ArchiveBatch.id == uuid.UUID(batch_id))
                            .values(status="needs_review", candidate=ARCHIVE_CANDIDATE)
                        )
                        session.commit()
                    record(
                        "archiveBatches.apply",
                        "POST",
                        client.post(
                            f"/api/archive-batches/{batch_id}/apply",
                            json={"decisions": [{"key": "契约条目", "action": "accept"}], "note": "契约确认"},
                        ),
                        path_template="/api/archive-batches/{batchId}/apply",
                        request_body={"decisions": ["…"], "note": "…"},
                        note="确认后追加快照；基础版本过期会 409 SNAPSHOT_STALE",
                    )
            # 后台任务（任务面板）：归档刚登记了一个任务，正好拿它固定 jobs.* 的形状
            listed_jobs = client.get("/api/jobs", params={"project_id": project_id, "limit": 20})
            record(
                "jobs.list",
                "GET",
                listed_jobs,
                path_template="/api/jobs",
                note="按创建时间倒序；retryable 由后端判定",
            )
            job_id = None
            if listed_jobs.status_code == 200:
                rows = listed_jobs.json().get("jobs") or []
                job_id = rows[0].get("id") if rows else None
            if job_id:
                record(
                    "jobs.get",
                    "GET",
                    client.get(f"/api/jobs/{job_id}"),
                    path_template="/api/jobs/{jobId}",
                )
                record(
                    "jobs.retry",
                    "POST",
                    client.post(f"/api/jobs/{job_id}/retry"),
                    path_template="/api/jobs/{jobId}/retry",
                    note="只有 failed/needs_review/cancelled 可重试，否则 409 JOB_NOT_RETRYABLE",
                )

            record(
                "storylines.close",
                "POST",
                client.post(f"/api/storylines/{storyline_id}/close", json={"note": "契约结案", "promote": False}),
                path_template="/api/storylines/{storylineId}/close",
                request_body={"note": "…", "promote": False},
            )
            record(
                "storylines.reopen",
                "POST",
                client.post(f"/api/storylines/{storyline_id}/reopen", json={"note": "契约重开"}),
                path_template="/api/storylines/{storylineId}/reopen",
                request_body={"note": "…"},
            )
            record(
                "storylines.snapshot",
                "GET",
                client.get(f"/api/storylines/{storyline_id}/snapshots/1"),
                path_template="/api/storylines/{storylineId}/snapshots/{version}",
                note="快照不可变：版本历史只追加",
            )

        # ---- 目录维护（E1 需要）
        record(
            "volumes.create",
            "POST",
            client.post(f"/api/projects/{project_id}/volumes", json={"title": "第二卷"}),
            path_template="/api/projects/{projectId}/volumes",
            request_body={"title": "…"},
            expected_status=201,
        )
        record(
            "chapters.create",
            "POST",
            client.post(f"/api/projects/{project_id}/chapters", json={"title": "第三章", "volume_id": volume["id"]}),
            path_template="/api/projects/{projectId}/chapters",
            request_body={"title": "…", "volume_id": "…"},
            expected_status=201,
        )
        record(
            "chapters.get", "GET", client.get(f"/api/chapters/{chapter_id}"), path_template="/api/chapters/{chapterId}"
        )

        # 清理：项目 + 本次建的凭据 + 本次上传的资料（不留测试数据到开发库）
        if document_id:
            with SessionLocal() as db:
                db.execute(delete(Document).where(Document.id == uuid.UUID(document_id)))
                db.commit()
        if credential_id:
            client.delete(f"/api/settings/credentials/{credential_id}")
        with SessionLocal() as db:
            db.execute(delete(Project).where(Project.id == uuid.UUID(project_id)))
            db.commit()

    fixture = {
        "generated_by": "electron/scripts/verify-api-contract.py",
        "note": "由真实 FastAPI 应用生成；Electron 侧用它对齐动作表与响应字段",
        "ids": {
            "projectId": "11111111-1111-4111-8111-111111111111",
            "volumeId": "33333333-3333-4333-8333-333333333333",
            "chapterId": "22222222-2222-4222-8222-222222222222",
        },
        "calls": calls,
        "problems": problems,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(fixture, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"写入 {OUT.relative_to(ROOT)}：{len(calls)} 条契约记录")
    if problems:
        print("契约问题：")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("契约自检通过：所有动作都与真实后端一致，409 STALE_REVISION 含 current_revision")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
