"""真实本地向量模型验收：中文资料的上传、去重、专名/语义查询、引用回跳。

用法：

    .venv\\Scripts\\python.exe scripts\\verify_real_embedding.py

前提：`EMBEDDING_BACKEND=local` + `sentence-transformers` + 本地 bge-small-zh-v1.5。
不满足时脚本会打印"待验"并给可执行原因（退出码 2），不会假装通过。

为什么单独跑：清单 §3 要求"真实本地向量"与"假模型自动化"分开记录——
假模型验的是**链路**，这个脚本验的是**中文语义真的找得到**。
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

os.environ["EMBEDDING_BACKEND"] = "local"
os.environ.setdefault("JOBS_AUTOSTART", "0")
os.environ.setdefault("APP_ENV", "test")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

DOC_MD = """# 雨夜设定

沈砚在雨夜带着断剑来找顾青。雨声压住了两人的对话，谁也没先开口。

断剑的来历与北境那场败仗有关，剑身上刻着一个「砚」字。

顾青在灯下看了很久，最后只说了一句：这不是你的剑。
""".encode()

# 语义查询：不含"断剑"两个字，但要能命中"断剑的来历"那一段
SEMANTIC_QUERY = "那把断掉的兵器是从哪场战役带回来的"
NAME_QUERY = "沈砚"
NOISE_QUERY = "股票基金的收益率与流动性"


class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        mark = "PASS" if ok else "FAIL"
        print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""), flush=True)
        if not ok:
            self.failures.append(name)


def main() -> int:
    from fastapi.testclient import TestClient

    from wenmo.api.app import app
    from wenmo.references import embedding
    from wenmo.storage.session import SessionLocal

    print("== 真实本地向量验收 ==", flush=True)
    status = embedding.status()
    if not status.available:
        print(f"  [待验] 本地向量模型不可用：{status.hint}", flush=True)
        return 2
    print(f"  模型：{status.signature}（{status.dim} 维，仅本地={status.local_only}）", flush=True)

    checker = Checker()
    project_id: str | None = None
    document_id: str | None = None

    from wenmo.references import documents as document_service
    from wenmo.storage.models.jobs import Job

    def run_ingest(doc_id: str, project: str) -> dict[str, object]:
        with SessionLocal() as session:
            job = Job(
                kind="ingest_document",
                idempotency_key=f"real-embed-{uuid.uuid4().hex}",
                project_id=uuid.UUID(project),
                target_type="document",
                target_id=doc_id,
                payload={
                    "document_id": doc_id,
                    "path": str(document_service.upload_path_for(uuid.UUID(doc_id))),
                    "project_id": project,
                },
            )
            return dict(document_service.handle_ingest_job(session, job))

    try:
        with TestClient(app) as client:
            project = client.post("/api/projects", json={"title": "真实向量验收"}).json()
            project_id = project["id"]

            upload = client.post(
                f"/api/projects/{project_id}/documents",
                params={"filename": "雨夜设定.md"},
                content=DOC_MD,
                headers={"Content-Type": "application/octet-stream"},
            )
            checker.check("中文资料上传（原始字节）", upload.status_code == 201, f"HTTP {upload.status_code}")
            body = upload.json()
            document_id = body["document"]["id"]

            ingest = run_ingest(document_id, project_id)
            checker.check(
                "真实模型向量化入库",
                ingest.get("stage") == "ready",
                f"stage={ingest.get('stage')} chunks={ingest.get('chunks')}",
            )

            detail = client.get(f"/api/documents/{document_id}").json()
            checker.check(
                "文档记录向量模型签名",
                detail["embedding_model"] == status.signature,
                f"{detail['embedding_model']}",
            )

            again = client.post(
                f"/api/projects/{project_id}/documents",
                params={"filename": "雨夜设定-副本.md"},
                content=DOC_MD,
                headers={"Content-Type": "application/octet-stream"},
            ).json()
            checker.check(
                "重复上传去重（不再向量化）",
                again["document"]["deduped"] is True and again["job_id"] is None,
                f"deduped={again['document']['deduped']}",
            )

            name_hits = client.get(f"/api/projects/{project_id}/search", params={"q": NAME_QUERY}).json()
            checker.check(
                "专名查询命中",
                bool(name_hits["hits"]) and "沈砚" in name_hits["hits"][0]["text"],
                f"mode={name_hits['mode']} hits={len(name_hits['hits'])}",
            )

            semantic = client.get(f"/api/projects/{project_id}/search", params={"q": SEMANTIC_QUERY}).json()
            semantic_text = " ".join(hit["text"] for hit in semantic["hits"])
            checker.check(
                "语义查询命中（不含原词也能找到）",
                bool(semantic["hits"]) and ("断剑" in semantic_text or "北境" in semantic_text),
                f"mode={semantic['mode']} hits={len(semantic['hits'])}",
            )

            noise = client.get(f"/api/projects/{project_id}/search", params={"q": NOISE_QUERY}).json()
            checker.check("无关查询无命中", noise["hits"] == [], f"mode={noise['mode']}")

            hit = semantic["hits"][0] if semantic["hits"] else None
            if hit is not None:
                window = client.get(
                    f"/api/projects/{project_id}/documents/{hit['document_id']}/read",
                    params={"start": hit["start"], "end": hit["end"]},
                ).json()
                checker.check(
                    "引用区间可回跳原文",
                    window["highlight"] == [hit["start"], hit["end"]] and bool(window["text"]),
                    f"highlight={window['highlight']}",
                )

                chapter = client.post(f"/api/projects/{project_id}/chapters", json={"title": "引用验证"}).json()
                client.put(
                    f"/api/chapters/{chapter['id']}/content",
                    json={"content": "开头。", "expected_revision": 0},
                )
                citation = client.post(
                    "/api/citations",
                    json={
                        "chapter_id": chapter["id"],
                        "document_id": hit["document_id"],
                        "chunk_id": hit["chunk_id"],
                    },
                ).json()
                verified = client.get(f"/api/citations/{citation['id']}/verify").json()
                checker.check(
                    "引用四元组校验通过",
                    verified["ok"] is True,
                    f"excerpt={(verified.get('excerpt') or '')[:18]}…",
                )
            else:
                checker.check("引用区间可回跳原文", False, "没有命中可用于引用")

            # 真实模型的向量空间：相关文本应当比无关文本更近
            vectors = {
                "base": embedding.embed_query("沈砚带着断剑来找顾青"),
                "related": embedding.embed_query("他带来的那把断剑"),
                "unrelated": embedding.embed_query("股票基金收益率"),
            }

            def cosine(a: list[float], b: list[float]) -> float:
                return sum(x * y for x, y in zip(a, b, strict=True))

            related_cos = cosine(vectors["base"], vectors["related"])
            unrelated_cos = cosine(vectors["base"], vectors["unrelated"])
            checker.check(
                "语义相近度可区分",
                related_cos > unrelated_cos,
                f"相关={related_cos:.3f} vs 无关={unrelated_cos:.3f}",
            )
    finally:
        _cleanup(project_id, document_id)

    if checker.failures:
        print(f"\n失败 {len(checker.failures)} 项：{checker.failures}", flush=True)
        return 1
    print("\n真实本地向量链路：全部通过", flush=True)
    return 0


def _cleanup(project_id: str | None, document_id: str | None) -> None:
    """验收数据不留在库里（含落盘文件）。"""
    from sqlalchemy import delete, select

    from wenmo.references import documents as document_service
    from wenmo.storage.models.references import Document
    from wenmo.storage.models.writing import Project
    from wenmo.storage.session import SessionLocal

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
