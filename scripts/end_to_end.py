"""端到端走查：从新建作品到写作、修订、资料引用、资产审核，一次跑完并出报告。

用法：

    .venv\\Scripts\\python.exe scripts\\end_to_end.py            # 跑一遍并写 docs/E2E-REPORT.md
    .venv\\Scripts\\python.exe scripts\\end_to_end.py --no-write  # 只跑不写文件

为什么单独做一个脚本（而不是塞进 pytest）：
阶段验收要的是"一条真实链路跑通 + 留下的数据状态能被回看"，
pytest 用例追求的是隔离与断言；两者目的不同，混在一起会互相拖累。
本脚本全程通过 HTTP（TestClient）打接口，与桌面端走的是同一条路径。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

# 后台任务由脚本自己驱动（跑一次 handler 比等 worker 轮询更好断言）
os.environ.setdefault("JOBS_AUTOSTART", "0")
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("EMBEDDING_BACKEND", "fake")

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

from wenmo.api.app import app  # noqa: E402
from wenmo.references import documents as document_service  # noqa: E402
from wenmo.references.documents import content_hash_bytes  # noqa: E402
from wenmo.storage.models.jobs import Job  # noqa: E402
from wenmo.storage.models.writing import Project  # noqa: E402
from wenmo.storage.session import SessionLocal  # noqa: E402
from wenmo.testing.fake_model import DEFAULT_API_KEY, FakeModel  # noqa: E402

CONTENT_V1 = "雨夜里，沈砚推门进来。\n他把断剑放在桌上，没说话。\n\n顾青抬头看了他一眼。"
CONTENT_V2 = "雨夜里，沈砚推门进来，斗笠上的水顺着门槛淌。\n他把断剑放在桌上，没说话。\n\n顾青抬头看了他一眼，认出剑身上的「砚」字。"


def build_note() -> bytes:
    """每次走查生成一份内容唯一、但批内一致的资料（这样"重复上传去重"才可复现）。"""
    batch = uuid.uuid4().hex[:8]
    return (
        f"# 雨夜设定（走查批次 {batch}）\n\n"
        "沈砚在雨夜带着断剑来找顾青，雨声压住了两人的对话。\n\n"
        "断剑的来历与北境那场败仗有关，剑身上刻着一个「砚」字。\n"
    ).encode()


EXTRACT_JSON = {
    "items": [
        {
            "kind": "entity",
            "name": "沈砚",
            "aliases": ["沈三"],
            "summary": "雨夜来访、带着断剑的剑客",
            "fields": {"身份": "剑客", "信物": "断剑"},
            "anchor": "沈砚推门进来",
        },
        {
            "kind": "entity",
            "name": "断剑",
            "summary": "刻着「砚」字的断剑",
            "fields": {"刻字": "砚"},
            "anchor": "他把断剑放在桌上",
        },
        {
            "kind": "foreshadow",
            "name": "剑身上的砚字",
            "summary": "断剑刻字指向沈砚与顾青的旧事",
            "fields": {"待回收": "剑从哪来"},
            "anchor": "认出剑身上的「砚」字",
        },
    ]
}


class Report:
    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []
        self.state: dict[str, Any] = {}

    def step(self, name: str, detail: Any) -> None:
        self.steps.append({"step": name, "detail": detail})
        print(f"  ✓ {name} — {detail}", flush=True)


def wait_terminal(client: TestClient, run_id: str, *, timeout: float = 30.0) -> dict[str, Any]:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.05)
    raise RuntimeError(f"运行 {run_id} 未结束")


def run_own_job(job_id: str) -> dict[str, Any]:
    """只跑"这次走查自己登记的那个任务"。

    走的是真实路径（scheduler.run_one + 注册的 handler），只是跳过了 claim：
    开发库里还有别的残留任务，按 claim_next 会先跑到它们，断言就不可靠了。
    """
    from wenmo.jobs import scheduler
    from wenmo.jobs.handlers import HANDLERS
    from wenmo.storage.models.jobs import JobStatus

    with SessionLocal() as session:
        job = session.scalars(select(Job).where(Job.id == uuid.UUID(job_id))).first()
        if job is None:
            return {"status": "missing"}
        handler = HANDLERS.get(job.kind)
        if handler is None:
            return {"status": job.status, "kind": job.kind, "handler": False}
        job.status = JobStatus.running
        job.attempts += 1
        session.commit()
        finished = scheduler.run_one(session, job, handler)
        return {"status": finished.status, "kind": finished.kind, "result": finished.result, "handler": True}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="文墨端到端走查")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)

    report = Report()
    project_id: str | None = None
    credential_id: str | None = None
    note_md = build_note()

    with (
        FakeModel(
            expected_key=DEFAULT_API_KEY, script=[{"text": json.dumps(EXTRACT_JSON, ensure_ascii=False)}]
        ) as fake,
        TestClient(app) as client,
    ):
        print("== 端到端走查 ==", flush=True)
        health = client.get("/healthz").json()
        report.step("服务就绪", f"version={health['version']} env={health['env']}")

        # ① 模型配置（BYOK，指向本地假模型；生产换成真实端点）
        credential = client.post(
            "/api/settings/credentials",
            json={
                "label": "端到端验收",
                "base_url": fake.base_url,
                "protocol": "local",
                "api_key": DEFAULT_API_KEY,
                "models": fake.models,
            },
        ).json()
        credential_id = credential["id"]
        client.put(
            "/api/settings/model-preference",
            json={"credential_id": credential["id"], "model_name": fake.models[0]},
        )
        report.step("配置模型", f"凭据 {credential['label']}（{credential['protocol']}）→ 默认 {fake.models[0]}")

        # ② 新建作品 / 卷 / 章
        project = client.post("/api/projects", json={"title": "端到端验收作品"}).json()
        project_id = project["id"]
        volume = client.post(f"/api/projects/{project_id}/volumes", json={"title": "第一卷"}).json()
        chapter = client.post(
            f"/api/projects/{project_id}/chapters", json={"title": "第一章 雨夜", "volume_id": volume["id"]}
        ).json()
        client.post(f"/api/projects/{project_id}/chapters", json={"title": "第二章 断剑", "volume_id": volume["id"]})
        tree = client.get(f"/api/projects/{project_id}/tree").json()
        report.step(
            "新建作品与目录",
            f"{len(tree['volumes'])} 卷 / {tree['chapter_count']} 章，全局序号 {[c['global_index'] for v in tree['volumes'] for c in v['chapters']]}",
        )

        # ③ 写作：保存两版正文
        saved = client.put(
            f"/api/chapters/{chapter['id']}/content", json={"content": CONTENT_V1, "expected_revision": 0}
        ).json()
        report.step("写入正文", f"revision={saved['current_revision']}，{saved['word_count']} 字")
        saved2 = client.put(
            f"/api/chapters/{chapter['id']}/content", json={"content": CONTENT_V2, "expected_revision": 1}
        ).json()
        report.step("再写一版", f"revision={saved2['current_revision']}")

        stale = client.put(
            f"/api/chapters/{chapter['id']}/content", json={"content": "并发覆盖", "expected_revision": 1}
        )
        report.step("并发写被拒", f"{stale.status_code} {stale.json()['code']}")

        diff = client.get(f"/api/chapters/{chapter['id']}/diff", params={"from_revision": 1, "to_revision": 2}).json()
        report.step("版本差异", f"+{diff['stats']['added']} / -{diff['stats']['removed']} 行")

        # ④ 修订历史 + 恢复旧稿
        revisions = client.get(f"/api/chapters/{chapter['id']}/revisions").json()
        restored = client.post(
            f"/api/chapters/{chapter['id']}/restore", json={"revision": 1, "expected_revision": 2}
        ).json()
        report.step(
            "恢复旧稿",
            f"历史 {[r['revision'] for r in revisions]} → 恢复后 revision={restored['current_revision']}（产生新修订）",
        )
        # 回到第二版继续（后面抽取用这一版）
        client.put(
            f"/api/chapters/{chapter['id']}/content",
            json={"content": CONTENT_V2, "expected_revision": restored["current_revision"]},
        )

        # ⑤ 定稿 → 抽取 → 审核
        finalized = client.post(f"/api/chapters/{chapter['id']}/finalize").json()
        report.step("定稿", f"status={finalized['chapter']['status']}，抽取任务 {finalized['job_created']}")

        extract_job = run_own_job(finalized["job_id"]) if finalized.get("job_id") else {"status": "none"}
        extract_result = extract_job.get("result") or {}
        report.step(
            "抽取设定候选",
            f"任务 {extract_job.get('status')}，新建 {extract_result.get('created')} 条 / "
            f"证据 {extract_result.get('evidence')} 条 / 丢弃 {len(extract_result.get('skipped') or [])}",
        )

        queue = client.get(f"/api/projects/{project_id}/assets/queue").json()
        first_asset = queue["candidate"][0]
        detail = client.get(f"/api/assets/{first_asset['id']}").json()
        confirmed = client.post(f"/api/assets/{first_asset['id']}/confirm", json={}).json()
        report.step(
            "审核设定",
            f"{detail['kind_label']}·{detail['name']} 证据「{detail['evidence'][0]['excerpt']}」→ {confirmed['status']}",
        )

        # ⑥ 资料库：上传 → 入库 → 检索 → 引用
        upload = client.post(
            f"/api/projects/{project_id}/documents",
            params={"filename": "雨夜设定.md"},
            content=note_md,
            headers={"Content-Type": "application/octet-stream"},
        ).json()
        ingest_job = run_own_job(upload["job_id"]) if upload.get("job_id") else {"status": "none"}
        ingest_result = ingest_job.get("result") or {}
        report.step(
            "上传资料并入库",
            f"任务 {ingest_job.get('status')}，状态 {ingest_result.get('stage')}，{ingest_result.get('chunks')} 块",
        )

        dedupe = client.post(
            f"/api/projects/{project_id}/documents",
            params={"filename": "雨夜设定-副本.md"},
            content=note_md,
            headers={"Content-Type": "application/octet-stream"},
        ).json()
        report.step(
            "重复上传去重", f"deduped={dedupe['document']['deduped']}，job={'有' if dedupe['job_id'] else '无'}"
        )

        search = client.get(f"/api/projects/{project_id}/search", params={"q": "断剑 北境"}).json()
        hit = search["hits"][0]
        report.step(
            "检索资料",
            f"模式 {search['mode']}，命中 {len(search['hits'])} 条，首条「{hit['filename']} {hit['start']}–{hit['end']}」",
        )

        citation = client.post(
            "/api/citations",
            json={"chapter_id": chapter["id"], "document_id": hit["document_id"], "chunk_id": hit["chunk_id"]},
        ).json()
        verify = client.get(f"/api/citations/{citation['id']}/verify").json()
        report.step("建立引用并核对", f"ok={verify['ok']}，摘录「{(verify['excerpt'] or '')[:18]}…」")

        window = client.get(
            f"/api/projects/{project_id}/documents/{hit['document_id']}/read",
            params={"start": hit["start"], "end": hit["end"]},
        ).json()
        report.step(
            "窗口化阅读",
            f"窗口 {window['window_start']}–{window['window_end']} / 全文 {window['total_length']}，高亮 {window['highlight']}",
        )

        # ⑦ Agent 改稿：提议候选 → 预览 → 确认写入
        session = client.post(
            "/api/agent/sessions", json={"project_id": project_id, "chapter_id": chapter["id"]}
        ).json()
        fake.push(
            {
                "tool_calls": [
                    {
                        "name": "chapter_propose",
                        "arguments": {
                            "content": CONTENT_V2 + "\n\n他忽然明白，这把剑是从北境带回来的。",
                            "title": "补一句收束",
                        },
                    }
                ]
            },
            {"text": "我加了一句收束，你在编辑器里看差异再决定。"},
        )
        started = client.post(
            "/api/agent/runs",
            json={
                "session_id": session["id"],
                "message": "帮我给这一章写一句更冷的收束",
                "request_key": uuid.uuid4().hex,
                "target_chapter_id": chapter["id"],
            },
        ).json()
        run = wait_terminal(client, started["run_id"])
        events = client.get(f"/api/agent/runs/{started['run_id']}/events").json()["events"]
        report.step(
            "Agent 运行",
            f"状态 {run['status']}，意图 {run['intent']}，事件 {len(events)} 条（seq {[e['seq'] for e in events]}）",
        )

        candidates = client.get(f"/api/chapters/{chapter['id']}/candidates").json()
        candidate = candidates[0]
        report.step(
            "改稿候选",
            f"{candidate['status']}，基础 r{candidate['base_revision']}，字数 {candidate['word_count_before']} → {candidate['word_count_after']}",
        )
        applied = client.post(f"/api/candidates/{candidate['id']}/apply", json={}).json()
        again = client.post(f"/api/candidates/{candidate['id']}/apply", json={}).json()
        report.step(
            "确认写入",
            f"revision={applied['revision']}；重复确认 already_applied={again['already_applied']}",
        )

        # ⑧ 上下文来源与交接
        run_detail = client.get(f"/api/agent/runs/{started['run_id']}").json()
        sources = (run_detail.get("context_sources") or {}).get("sources") or []
        report.step(
            "上下文来源",
            f"{len(sources)} 条：" + "、".join(f"{s['kind']}/{s.get('label') or '-'}" for s in sources[:5]),
        )
        preview = client.post("/api/handoffs/preview", json={"session_id": session["id"]}).json()
        handoff = client.post(
            "/api/handoffs",
            json={
                "project_id": project_id,
                "from_session_id": session["id"],
                "summary": preview["summary"][:500],
                "title": "雨夜这一章",
            },
        ).json()
        report.step("交接快照", f"已生成（{len(preview['summary'])} 字草稿，{preview['turns']} 轮）")

        # ⑨ 落定状态快照
        tree = client.get(f"/api/projects/{project_id}/tree").json()
        library = client.get(f"/api/projects/{project_id}/library").json()
        queue = client.get(f"/api/projects/{project_id}/assets/queue").json()
        jobs = client.get("/api/jobs", params={"project_id": project_id}).json()["jobs"]
        report.state = {
            "project_id": project_id,
            "chapters": tree["chapter_count"],
            "total_word_count": tree["total_word_count"],
            "asset_queue": {key: len(value) for key, value in queue.items()},
            "library": {"documents": library["documents"], "chunks": library["chunks"]},
            "jobs": [{"kind": job["kind"], "status": job["status"]} for job in jobs],
            "handoff_id": handoff["id"],
        }
        report.step("最终状态", json.dumps(report.state, ensure_ascii=False))

    _cleanup(project_id, credential_id, note_hash=content_hash_bytes(note_md))

    if not args.no_write:
        _write_report(report)
    print("\n端到端走查完成：", len(report.steps), "步", flush=True)
    return 0


def _cleanup(project_id: str | None, credential_id: str | None, *, note_hash: str | None = None) -> None:
    """走查数据不留在开发库里（含这次上传的资料文件与文档行）。"""
    with SessionLocal() as session:
        if note_hash:
            from wenmo.storage.models.references import Document

            for document in session.scalars(select(Document).where(Document.content_hash == note_hash)).all():
                path = document_service.upload_path_for(document.id)
                if path.exists():
                    path.unlink(missing_ok=True)
                session.delete(document)
        if project_id:
            session.execute(delete(Project).where(Project.id == uuid.UUID(project_id)))
        if credential_id:
            from wenmo.storage.models.model_config import UserCredential, UserModel

            session.execute(delete(UserModel).where(UserModel.credential_id == uuid.UUID(credential_id)))
            session.execute(delete(UserCredential).where(UserCredential.id == uuid.UUID(credential_id)))
        session.commit()


def _write_report(report: Report) -> None:
    lines = [
        "# 端到端走查报告",
        "",
        f"> 生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}（脚本：`scripts/end_to_end.py`）",
        "> 全程通过 HTTP 打接口，与桌面端走同一条路径；模型与向量化用本地假服务。",
        "",
        "## 链路",
        "",
        "| # | 环节 | 结果 |",
        "|---|---|---|",
    ]
    for index, step in enumerate(report.steps, start=1):
        detail = str(step["detail"]).replace("|", "\\|")
        lines.append(f"| {index} | {step['step']} | {detail} |")
    lines += [
        "",
        "## 结束时的数据状态",
        "",
        "```json",
        json.dumps(report.state, ensure_ascii=False, indent=2),
        "```",
        "",
        "## 覆盖到的验收点",
        "",
        "| 验收 | 在哪一步 |",
        "|---|---|",
        "| W1-01/02 卷章、修订、恢复旧稿 | 新建作品与目录 / 修订历史 + 恢复旧稿 |",
        "| W1-06/07 提议候选 → 预览 → 确认 | Agent 运行 / 改稿候选 / 确认写入 |",
        "| W2 可靠运行（幂等冲突、事件序号、上下文来源） | 并发写被拒 / Agent 运行 / 上下文来源 |",
        "| W3 抽取 → 审核 → 交接 | 定稿 → 抽取 → 审核 / 上下文来源 / 交接快照 |",
        "| W4 去重、检索、引用回跳、窗口阅读 | 上传资料并入库 / 重复上传去重 / 检索资料 / 建立引用并核对 / 窗口化阅读 |",
        "",
    ]
    path = ROOT / "docs" / "E2E-REPORT.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"报告已写入 {path.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
