"""真实对话模型验收：读取资料 → 生成候选 → 查看差异 → 确认保存 → 恢复旧稿。

用法（先在桌面「模型设置」里配好并「测试连接」，再运行）：

    .venv\\Scripts\\python.exe scripts\\verify_real_chat_model.py

退出码：0 = 全通过；1 = 有失败；2 = 没有可用模型（待验，附原因）。

为什么单独一个脚本：自动化验收一律用本地假模型（不花钱、确定性），
真实模型只验"这条链路在真人会用的模型上确实成立"。两者结论分开记录。
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from pathlib import Path

os.environ.setdefault("JOBS_AUTOSTART", "0")
os.environ.setdefault("APP_ENV", "test")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DOC_MD = """# 雨夜设定

沈砚在雨夜带着断剑来找顾青。断剑的来历与北境那场败仗有关，剑身上刻着一个「砚」字。
""".encode()

CHAPTER_V1 = "雨夜里，沈砚推门进来。\n\n他把断剑放在桌上，没说话。"
MESSAGE = "帮我给这一章写一句更冷的收束，可以引用资料里的断剑来历"


class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)
        if not ok:
            self.failures.append(name)


def wait_terminal(client, run_id: str, *, timeout: float = 180.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.5)
    return {"status": "timeout"}


def main() -> int:
    from fastapi.testclient import TestClient

    from wenmo.api.app import app
    from wenmo.models.credentials import resolve_model
    from wenmo.references import documents as document_service
    from wenmo.storage.models.jobs import Job
    from wenmo.storage.session import SessionLocal

    print("== 真实对话模型验收 ==", flush=True)
    with SessionLocal() as session:
        try:
            model = resolve_model(session)
        except Exception as exc:
            print(f"  [待验] 没有可用模型：{type(exc).__name__}: {exc}", flush=True)
            print("  修法：桌面「模型设置」→ 填 base_url/key/模型 → 测试连接 → 设为默认模型，再重跑本脚本", flush=True)
            return 2
    print(f"  模型：{model.model_name} @ {model.base_url}（{model.protocol.value}）", flush=True)

    checker = Checker()
    project_id: str | None = None
    document_id: str | None = None
    candidate_applied = False

    try:
        with TestClient(app) as client:
            project = client.post("/api/projects", json={"title": "真实模型验收"}).json()
            project_id = project["id"]
            chapter = client.post(f"/api/projects/{project_id}/chapters", json={"title": "第一章 雨夜"}).json()
            client.put(
                f"/api/chapters/{chapter['id']}/content",
                json={"content": CHAPTER_V1, "expected_revision": 0},
            )

            # ① 资料：上传 + 入库（用当前配置的向量后端）
            upload = client.post(
                f"/api/projects/{project_id}/documents",
                params={"filename": "雨夜设定.md"},
                content=DOC_MD,
                headers={"Content-Type": "application/octet-stream"},
            )
            document_id = upload.json()["document"]["id"]
            with SessionLocal() as session:
                job = Job(
                    kind="ingest_document",
                    idempotency_key=f"real-chat-{uuid.uuid4().hex}",
                    project_id=uuid.UUID(project_id),
                    target_type="document",
                    target_id=document_id,
                    payload={
                        "document_id": document_id,
                        "path": str(document_service.upload_path_for(uuid.UUID(document_id))),
                        "project_id": project_id,
                    },
                )
                ingest = dict(document_service.handle_ingest_job(session, job))
            checker.check("资料入库", ingest.get("stage") == "ready", f"stage={ingest.get('stage')}")

            # ② 会话 + 写入目标（工作包 1 之后写正文必须有显式目标）
            agent_session = client.post(
                "/api/agent/sessions", json={"project_id": project_id, "chapter_id": chapter["id"]}
            ).json()
            client.patch(
                f"/api/agent/sessions/{agent_session['id']}",
                json={"write_target_chapter_id": chapter["id"]},
            )

            # ③ 发一句真实请求：模型应当先读资料、再给候选
            references = [
                {"chapter_id": chapter["id"], "revision": 1, "label": "第一章"},
            ]
            created = client.post(
                "/api/agent/runs",
                json={
                    "session_id": agent_session["id"],
                    "message": MESSAGE,
                    "request_key": uuid.uuid4().hex,
                    "references": references,
                },
            )
            checker.check("发起运行", created.status_code == 200, f"HTTP {created.status_code}")
            if created.status_code != 200:
                return 1
            run = wait_terminal(client, created.json()["run_id"])
            checker.check(
                "运行结束",
                run.get("status") == "finished",
                f"status={run.get('status')} note={run.get('note')}",
            )
            checker.check(
                "目标章节正确", run.get("target_chapter_id") == chapter["id"], f"{run.get('target_chapter_id')}"
            )

            events = client.get(f"/api/agent/runs/{created.json()['run_id']}/events").json()["events"]
            tools = [event for event in events if event["type"] == "tool.call"]
            checker.check(
                "模型使用了工具（读资料或提议改稿）",
                bool(tools),
                "；".join(str(event.get("tool")) for event in tools) or "一次工具都没调用",
            )

            # ④ 候选：有就应用，没有就如实记失败（真实模型可能只讨论不动笔）
            candidates = client.get(f"/api/chapters/{chapter['id']}/candidates").json()
            checker.check("生成了改稿候选", bool(candidates), f"{len(candidates)} 条")
            if candidates:
                candidate = candidates[0]
                checker.check(
                    "候选绑定目标章与基础修订",
                    candidate["chapter_id"] == chapter["id"] and candidate["base_revision"] == 1,
                    f"基础 r{candidate['base_revision']}",
                )
                applied = client.post(f"/api/candidates/{candidate['id']}/apply", json={})
                candidate_applied = applied.status_code == 200
                checker.check("确认写入产生新修订", candidate_applied, f"HTTP {applied.status_code}")
                if candidate_applied:
                    revision_after = applied.json()["revision"]
                    restored = client.post(
                        f"/api/chapters/{chapter['id']}/restore",
                        json={"revision": 1, "expected_revision": revision_after},
                    )
                    checker.check(
                        "恢复旧稿（产生新修订）",
                        restored.status_code == 200 and restored.json()["current_revision"] == revision_after + 1,
                        f"r{revision_after} → r{restored.json().get('current_revision') if restored.content else '?'}",
                    )
    finally:
        _cleanup(project_id, document_id, keep=not candidate_applied)

    if checker.failures:
        print(f"\n失败 {len(checker.failures)} 项：{checker.failures}", flush=True)
        return 1
    print("\n真实对话模型链路：全部通过", flush=True)
    return 0


def _cleanup(project_id: str | None, document_id: str | None, *, keep: bool = False) -> None:
    """默认清理验收数据；失败时保留（keep=True）便于人工回看。"""
    from sqlalchemy import delete, select

    from wenmo.references import documents as document_service
    from wenmo.storage.models.references import Document
    from wenmo.storage.models.writing import Project
    from wenmo.storage.session import SessionLocal

    if keep:
        print(f"（失败样例已保留：project={project_id}）", flush=True)
        return
    with SessionLocal() as session:
        if document_id:
            document = session.scalars(select(Document).where(Document.id == uuid.UUID(document_id))).first()
            if document is not None:
                path = document_service.upload_path_for(document.id)
                if path.exists():
                    path.unlink(missing_ok=True)
                session.delete(document)
        if project_id:
            session.execute(delete(Project).where(Project.id == uuid.UUID(project_id)))
        session.commit()


if __name__ == "__main__":
    raise SystemExit(main())
