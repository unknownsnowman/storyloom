"""桌面端 HTTP 客户端：所有写操作都经服务层。

为什么桌面端不直接调服务层（同进程直调）而是走 HTTP：

- 规格 §1 明确"桌面端通过 HTTP 提交命令，通过 SSE 接收过程"
- 服务是**唯一写入入口**，桌面端不能有第二套写路径
- 断线重连、幂等、中断核对这些协议都在服务端，桌面端只消费

本模块不 import Qt：控制器逻辑（错误翻译、状态归并）可以在没有 GUI 的环境里测。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8760"
REQUEST_TIMEOUT = 30.0
# 一次 chat 可能等用户确认（最长 120 秒），SSE 不能按常规超时掐断
STREAM_TIMEOUT = 300.0


@dataclass(frozen=True)
class ApiError(Exception):
    """服务端错误：结构固定 `code / message / context`，界面按 code 分支。"""

    code: str
    message: str
    status_code: int
    context: dict[str, Any]

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


class ApiClient:
    """薄 HTTP 客户端。方法名与界面术语对齐，不逐条映射后端路径。"""

    def __init__(self, base_url: str = DEFAULT_BASE_URL, *, token: str | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._http = httpx.Client(base_url=f"{self.base_url}/api", timeout=REQUEST_TIMEOUT, trust_env=False)

    # ------------------------------------------------------------ 基础

    def close(self) -> None:
        self._http.close()

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._http.request(method, path, headers=self._headers(), **kwargs)
        return _decode(response)

    def healthz(self) -> dict[str, Any]:
        response = httpx.get(f"{self.base_url}/healthz", timeout=5.0, trust_env=False)
        return _decode(response)

    # ------------------------------------------------------------ 写作

    def list_projects(self) -> list[dict[str, Any]]:
        return self._request("GET", "/projects")

    def create_project(self, title: str, description: str = "") -> dict[str, Any]:
        return self._request("POST", "/projects", json={"title": title, "description": description})

    def project(self, project_id: str) -> dict[str, Any]:
        return self._request("GET", f"/projects/{project_id}")

    def patch_project(self, project_id: str, **fields: Any) -> dict[str, Any]:
        return self._request("PATCH", f"/projects/{project_id}", json=fields)

    def tree(self, project_id: str) -> dict[str, Any]:
        return self._request("GET", f"/projects/{project_id}/tree")

    def create_volume(self, project_id: str, title: str) -> dict[str, Any]:
        return self._request("POST", f"/projects/{project_id}/volumes", json={"title": title})

    def create_chapter(self, project_id: str, title: str, volume_id: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"title": title}
        if volume_id:
            payload["volume_id"] = volume_id
        return self._request("POST", f"/projects/{project_id}/chapters", json=payload)

    def chapter(self, chapter_id: str) -> dict[str, Any]:
        return self._request("GET", f"/chapters/{chapter_id}")

    def rename_chapter(self, chapter_id: str, title: str) -> dict[str, Any]:
        return self._request("PATCH", f"/chapters/{chapter_id}", json={"title": title})

    def move_chapter(self, chapter_id: str, volume_id: str, index: int) -> dict[str, Any]:
        return self._request("POST", f"/chapters/{chapter_id}/move", json={"volume_id": volume_id, "index": index})

    def save_content(self, chapter_id: str, content: str, expected_revision: int) -> dict[str, Any]:
        return self._request(
            "PUT",
            f"/chapters/{chapter_id}/content",
            json={"content": content, "expected_revision": expected_revision},
        )

    def revisions(self, chapter_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/chapters/{chapter_id}/revisions")

    def diff(self, chapter_id: str, from_revision: int, to_revision: int) -> dict[str, Any]:
        return self._request(
            "GET",
            f"/chapters/{chapter_id}/diff",
            params={"from_revision": from_revision, "to_revision": to_revision},
        )

    def restore(self, chapter_id: str, revision: int, expected_revision: int) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/chapters/{chapter_id}/restore",
            json={"revision": revision, "expected_revision": expected_revision},
        )

    def finalize(self, chapter_id: str) -> dict[str, Any]:
        return self._request("POST", f"/chapters/{chapter_id}/finalize")

    def reopen(self, chapter_id: str) -> dict[str, Any]:
        return self._request("POST", f"/chapters/{chapter_id}/reopen")

    # ------------------------------------------------------------ 候选

    def candidates(self, chapter_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/chapters/{chapter_id}/candidates")

    def candidate(self, candidate_id: str) -> dict[str, Any]:
        return self._request("GET", f"/candidates/{candidate_id}")

    def create_candidate(self, chapter_id: str, **payload: Any) -> dict[str, Any]:
        return self._request("POST", f"/chapters/{chapter_id}/candidates", json=payload)

    def apply_candidate(self, candidate_id: str, expected_chapter_revision: int | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if expected_chapter_revision is not None:
            body["expected_chapter_revision"] = expected_chapter_revision
        return self._request("POST", f"/candidates/{candidate_id}/apply", json=body)

    def reject_candidate(self, candidate_id: str) -> dict[str, Any]:
        return self._request("POST", f"/candidates/{candidate_id}/reject")

    def merge_candidate(self, candidate_id: str, content: str) -> dict[str, Any]:
        return self._request("POST", f"/candidates/{candidate_id}/merge", json={"content": content})

    # ------------------------------------------------------------ 模型设置

    def presets(self) -> list[dict[str, Any]]:
        return self._request("GET", "/settings/provider-presets")

    def credentials(self) -> list[dict[str, Any]]:
        return self._request("GET", "/settings/credentials")

    def create_credential(self, **payload: Any) -> dict[str, Any]:
        return self._request("POST", "/settings/credentials", json=payload)

    def update_credential(self, credential_id: str, **fields: Any) -> dict[str, Any]:
        return self._request("PATCH", f"/settings/credentials/{credential_id}", json=fields)

    def delete_credential(self, credential_id: str) -> None:
        self._request("DELETE", f"/settings/credentials/{credential_id}")

    def test_credential(self, credential_id: str) -> dict[str, Any]:
        return self._request("POST", f"/settings/credentials/{credential_id}/test")

    def models(self) -> list[dict[str, Any]]:
        return self._request("GET", "/settings/models")

    def set_model_preference(self, credential_id: str, model_name: str) -> dict[str, Any]:
        return self._request(
            "PUT", "/settings/model-preference", json={"credential_id": credential_id, "model_name": model_name}
        )

    # ------------------------------------------------------------ 会话与运行

    def sessions(self, project_id: str) -> list[dict[str, Any]]:
        return self._request("GET", "/agent/sessions", params={"project_id": project_id})

    def create_session(
        self, project_id: str, chapter_id: str | None = None, title: str | None = None
    ) -> dict[str, Any]:
        return self._request(
            "POST", "/agent/sessions", json={"project_id": project_id, "chapter_id": chapter_id, "title": title}
        )

    def patch_session(self, session_id: str, **fields: Any) -> dict[str, Any]:
        return self._request("PATCH", f"/agent/sessions/{session_id}", json=fields)

    def messages(self, session_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/agent/sessions/{session_id}/messages")

    def create_run(
        self,
        *,
        session_id: str,
        message: str,
        request_key: str,
        target_chapter_id: str | None = None,
        references: list[dict[str, Any]] | None = None,
        model_name: str | None = None,
        credential_id: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "session_id": session_id,
            "message": message,
            "request_key": request_key,
            "references": references or [],
        }
        if target_chapter_id:
            payload["target_chapter_id"] = target_chapter_id
        if model_name:
            payload["model_name"] = model_name
        if credential_id:
            payload["credential_id"] = credential_id
        return self._request("POST", "/agent/runs", json=payload)

    def run(self, run_id: str) -> dict[str, Any]:
        return self._request("GET", f"/agent/runs/{run_id}")

    def run_events(self, run_id: str, after: int = 0) -> dict[str, Any]:
        return self._request("GET", f"/agent/runs/{run_id}/events", params={"after": after})

    def run_result(self, run_id: str) -> dict[str, Any]:
        return self._request("GET", f"/agent/runs/{run_id}/result")

    def stop_run(self, run_id: str) -> dict[str, Any]:
        return self._request("POST", f"/agent/runs/{run_id}/stop")

    def confirm_tool(self, run_id: str, call_id: str) -> dict[str, Any]:
        return self._request("POST", f"/agent/runs/{run_id}/confirm", json={"call_id": call_id})

    def stream_events(
        self, run_id: str, after: int = 0, *, timeout: float = STREAM_TIMEOUT
    ) -> Iterator[dict[str, Any]]:
        """按序号续读事件流。客户端断开只影响这条流，不影响运行本身。"""
        url = f"{self.base_url}/api/agent/runs/{run_id}/stream"
        with httpx.stream(
            "GET",
            url,
            params={"after": after},
            timeout=timeout,
            headers=self._headers(),
            trust_env=False,
        ) as response:
            if response.status_code >= 400:
                response.read()
                raise _error_from(response)
            for line in response.iter_lines():
                if not line.startswith("data: "):
                    continue
                yield json.loads(line[len("data: ") :])

    # ------------------------------------------------------------ 记忆（W3）

    def review_queue(self, project_id: str) -> dict[str, list[dict[str, Any]]]:
        return self._request("GET", f"/projects/{project_id}/assets/queue")

    def assets(self, project_id: str, *, status: str | None = None) -> list[dict[str, Any]]:
        params = {"status": status} if status else None
        return self._request("GET", f"/projects/{project_id}/assets", params=params)

    def asset(self, asset_id: str) -> dict[str, Any]:
        return self._request("GET", f"/assets/{asset_id}")

    def confirm_asset(self, asset_id: str, version: int | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if version is not None:
            payload["version"] = version
        return self._request("POST", f"/assets/{asset_id}/confirm", json=payload)

    def reject_asset(self, asset_id: str, reason: str = "") -> dict[str, Any]:
        return self._request("POST", f"/assets/{asset_id}/reject", json={"reason": reason})

    def resolve_asset_conflict(self, asset_id: str, keep_version: int) -> dict[str, Any]:
        return self._request("POST", f"/assets/{asset_id}/resolve-conflict", json={"keep_version": keep_version})

    def handoffs(self, project_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/projects/{project_id}/handoffs")

    def handoff_preview(self, session_id: str) -> dict[str, Any]:
        return self._request("POST", "/handoffs/preview", json={"session_id": session_id})

    def create_handoff(
        self,
        *,
        project_id: str,
        from_session_id: str | None = None,
        summary: str | None = None,
        title: str = "",
    ) -> dict[str, Any]:
        return self._request(
            "POST",
            "/handoffs",
            json={
                "project_id": project_id,
                "from_session_id": from_session_id,
                "summary": summary,
                "title": title,
            },
        )

    def remove_handoff(self, handoff_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/handoffs/{handoff_id}")

    def attach_handoff(self, session_id: str, handoff_id: str) -> dict[str, Any]:
        return self._request("POST", f"/agent/sessions/{session_id}/handoff", json={"handoff_id": handoff_id})

    # ------------------------------------------------------------ 资料库（W4）

    def embedding_status(self) -> dict[str, Any]:
        return self._request("GET", "/settings/embedding")

    def reindex_document(self, project_id: str, document_id: str) -> dict[str, Any]:
        return self._request("POST", f"/projects/{project_id}/documents/{document_id}/reindex")

    def library(self, project_id: str) -> dict[str, Any]:
        return self._request("GET", f"/projects/{project_id}/library")

    def documents(self, project_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/projects/{project_id}/documents")

    def upload_document(self, project_id: str, filename: str, data: bytes) -> dict[str, Any]:
        response = self._http.post(
            f"/projects/{project_id}/documents",
            params={"filename": filename},
            content=data,
            headers={"Content-Type": "application/octet-stream", **self._headers()},
            timeout=120.0,
        )
        return _decode(response)

    def delete_document(self, project_id: str, document_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/projects/{project_id}/documents/{document_id}")

    def restore_document(self, project_id: str, document_id: str) -> dict[str, Any]:
        return self._request("POST", f"/projects/{project_id}/documents/{document_id}/restore")

    def unlink_document(self, project_id: str, document_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/projects/{project_id}/documents/{document_id}/link")

    def search_references(self, project_id: str, query: str, *, top_k: int = 8) -> dict[str, Any]:
        return self._request("GET", f"/projects/{project_id}/search", params={"q": query, "top_k": top_k})

    def read_reference(
        self, project_id: str, document_id: str, *, start: int = 0, end: int | None = None
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"start": start}
        if end is not None:
            params["end"] = end
        return self._request("GET", f"/projects/{project_id}/documents/{document_id}/read", params=params)

    def create_citation(
        self,
        *,
        chapter_id: str,
        document_id: str,
        chunk_id: str | None = None,
        start: int | None = None,
        end: int | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chapter_id": chapter_id,
            "document_id": document_id,
            "note": note,
        }
        if chunk_id:
            payload["chunk_id"] = chunk_id
        if start is not None and end is not None:
            payload["start"] = start
            payload["end"] = end
        return self._request("POST", "/citations", json=payload)

    def verify_citation(self, citation_id: str) -> dict[str, Any]:
        return self._request("GET", f"/citations/{citation_id}/verify")

    def citations(self, project_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/projects/{project_id}/citations")

    # ------------------------------------------------------------ 任务

    def jobs(self, project_id: str | None = None) -> list[dict[str, Any]]:
        params = {"project_id": project_id} if project_id else None
        return self._request("GET", "/jobs", params=params)["jobs"]

    # ---------------------------------------------------------------- 故事线（M1–M4）

    def storylines(self, project_id: str, *, status: str | None = None) -> list[dict[str, Any]]:
        params = {"status": status} if status else None
        return self._request("GET", f"/projects/{project_id}/storylines", params=params)

    def create_storyline(self, project_id: str, title: str, description: str = "") -> dict[str, Any]:
        return self._request(
            "POST", f"/projects/{project_id}/storylines", json={"title": title, "description": description}
        )

    def storyline_detail(self, storyline_id: str) -> dict[str, Any]:
        return self._request("GET", f"/storylines/{storyline_id}")

    def patch_storyline(self, storyline_id: str, **fields: Any) -> dict[str, Any]:
        return self._request("PATCH", f"/storylines/{storyline_id}", json=fields)

    def link_storyline_chapter(self, storyline_id: str, chapter_id: str, **fields: Any) -> dict[str, Any]:
        return self._request("POST", f"/storylines/{storyline_id}/chapters", json={"chapter_id": chapter_id, **fields})

    def unlink_storyline_chapter(self, storyline_id: str, chapter_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/storylines/{storyline_id}/chapters/{chapter_id}")

    def storyline_snapshots(self, storyline_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/storylines/{storyline_id}/snapshots")

    def storyline_snapshot(self, storyline_id: str, version: int) -> dict[str, Any]:
        return self._request("GET", f"/storylines/{storyline_id}/snapshots/{version}")

    def create_archive(
        self,
        storyline_id: str,
        *,
        message_ids: list[str] | None = None,
        chapter_revisions: list[dict[str, Any]] | None = None,
        request_key: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "message_ids": message_ids or [],
            "chapter_revisions": chapter_revisions or [],
        }
        if request_key:
            payload["request_key"] = request_key
        return self._request("POST", f"/storylines/{storyline_id}/archives", json=payload)

    def storyline_archives(self, storyline_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/storylines/{storyline_id}/archives")

    def archive_batch(self, batch_id: str) -> dict[str, Any]:
        return self._request("GET", f"/archive-batches/{batch_id}")

    def apply_archive(
        self,
        batch_id: str,
        *,
        decisions: list[dict[str, Any]] | None = None,
        note: str = "",
        summary: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"decisions": decisions or [], "note": note}
        if summary is not None:
            payload["summary"] = summary
        return self._request("POST", f"/archive-batches/{batch_id}/apply", json=payload)

    def retry_archive(self, batch_id: str) -> dict[str, Any]:
        return self._request("POST", f"/archive-batches/{batch_id}/retry")

    def storyline_close_preview(self, storyline_id: str) -> dict[str, Any]:
        return self._request("GET", f"/storylines/{storyline_id}/close-preview")

    def close_storyline(
        self,
        storyline_id: str,
        *,
        note: str = "",
        promote: bool = False,
        entry_keys: list[str] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"note": note, "promote": promote, "entry_keys": entry_keys or []}
        return self._request("POST", f"/storylines/{storyline_id}/close", json=payload)

    def reopen_storyline(self, storyline_id: str, note: str = "") -> dict[str, Any]:
        return self._request("POST", f"/storylines/{storyline_id}/reopen", json={"note": note})

    def storyline_plot_check(self, storyline_id: str) -> dict[str, Any]:
        return self._request("GET", f"/storylines/{storyline_id}/plot-check")

    def attach_storyline(self, session_id: str, storyline_id: str | None) -> dict[str, Any]:
        return self._request("POST", f"/agent/sessions/{session_id}/storyline", json={"storyline_id": storyline_id})

    def retry_job(self, job_id: str) -> dict[str, Any]:
        return self._request("POST", f"/jobs/{job_id}/retry")


# ---------------------------------------------------------------- 工具函数


def new_request_key() -> str:
    """每次发送生成一个幂等键：双击发送不会产生两个运行。"""
    return uuid.uuid4().hex


def _decode(response: httpx.Response) -> Any:
    if response.status_code >= 400:
        raise _error_from(response)
    if response.status_code == 204 or not response.content:
        return None
    return response.json()


def _error_from(response: httpx.Response) -> ApiError:
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    return ApiError(
        code=str(payload.get("code") or f"HTTP_{response.status_code}"),
        message=str(payload.get("message") or response.text[:200] or "请求失败"),
        status_code=response.status_code,
        context=dict(payload.get("context") or {}),
    )


def stream_in_thread(
    client: ApiClient,
    run_id: str,
    after: int,
    on_event: Callable[[dict[str, Any]], None],
    *,
    should_stop: Callable[[], bool] | None = None,
) -> None:
    """阻塞式消费事件流（由调用方放进后台线程）。"""
    for payload in client.stream_events(run_id, after):
        on_event(payload)
        if should_stop is not None and should_stop():
            return


__all__ = ["DEFAULT_BASE_URL", "ApiClient", "ApiError", "new_request_key", "stream_in_thread"]
