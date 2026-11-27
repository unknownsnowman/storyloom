"""真实对话模型的故事线归档验收：跨会话归档 → 审核 → 新会话接续。

用法（先在桌面「模型设置」里配好凭据、测试连接、设为默认，再运行）：

    .venv\\Scripts\\python.exe scripts\\verify_real_storyline.py

退出码：0 = 全通过；1 = 有失败；2 = 没有可用模型（待验，附原因）。

为什么单独一个脚本：自动化验收一律用本地假模型（不花钱、确定性），
真实模型只验"这条链路在真人会用的模型上确实成立"——尤其是**结构化归档输出**
（六分区 + 剧情坐标 + 只引用给定来源）这类假模型测不出的地方。两者结论分开记录。
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any

os.environ.setdefault("JOBS_AUTOSTART", "0")
os.environ.setdefault("APP_ENV", "test")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

CHAPTER_ONE = "雨夜里，顾青推门进来，斗笠上的水顺着门槛淌。他把断剑放在桌上，没说话。"
CHAPTER_TWO = "顾青在灯下看了很久，认出剑身上的砚字，这不是普通铁匠的手笔。"
CHAPTER_NINE = "沈砚把手按在剑鞘上，终于开口了。"

SESSIONS = [
    (
        "线索：断剑来历",
        [
            ("user", "断剑是北境那场败仗带回来的，顾青在第二章认出剑身上的砚字"),
            ("assistant", "那第二章的「认出砚字」正好可以当伏笔落点"),
        ],
    ),
    (
        "结局：第 9 章怎么写",
        [
            ("user", "第 9 章让沈砚自己开口说剑的来历，不要顾青逼问，逼问会削弱他"),
            ("assistant", "同意，让他主动说更有分量"),
        ],
    ),
    (
        "悬念：砚字归属",
        [
            ("user", "砚字是谁刻的还没定，先记成未解决项，别在第 9 章揭穿"),
            ("assistant", "好，这个留到后面收"),
        ],
    ),
]


class Checker:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.findings: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> None:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)
        if not ok:
            self.failures.append(name)

    def find(self, text: str) -> None:
        self.findings.append(text)


def wait_terminal(client: Any, run_id: str, *, timeout: float = 180.0) -> dict[str, Any]:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.5)
    return {"status": "timeout"}


def add_message(session_id: str, *, role: str, text: str) -> str:
    from wenmo.storage.models.agent import AgentMessage
    from wenmo.storage.session import SessionLocal

    with SessionLocal() as db:
        message = AgentMessage(session_id=uuid.UUID(session_id), role=role, parts=[{"type": "text", "text": text}])
        db.add(message)
        db.commit()
        db.refresh(message)
        return str(message.id)


def run_archive_job(batch_id: str) -> str:
    from sqlalchemy import select

    from wenmo.jobs.handlers import HANDLERS
    from wenmo.jobs.scheduler import run_one
    from wenmo.storage.models.jobs import Job, JobKind
    from wenmo.storage.session import SessionLocal

    with SessionLocal() as db:
        job = db.scalars(
            select(Job)
            .where(Job.kind == JobKind.archive_storyline, Job.target_id == batch_id, Job.status == "pending")
            .order_by(Job.created_at.desc())
        ).first()
        if job is None:
            return "missing_job"
        job.status = "running"
        db.commit()
        return run_one(db, job, HANDLERS[JobKind.archive_storyline]).status


def main() -> int:
    from fastapi.testclient import TestClient

    from wenmo.api.app import app
    from wenmo.models.credentials import resolve_model
    from wenmo.storage.session import SessionLocal

    print("== 真实对话模型 · 故事线归档验收 ==", flush=True)
    with SessionLocal() as session:
        try:
            model = resolve_model(session)
        except Exception as exc:
            print(f"  [待验] 没有可用模型：{type(exc).__name__}: {exc}", flush=True)
            print(
                "  修法：桌面「模型设置」→ 填 base_url / key / 模型 → 测试连接 → 设为默认模型，再重跑本脚本", flush=True
            )
            return 2
    print(f"  模型：{model.model_name} @ {model.base_url}（{model.protocol.value}）", flush=True)

    checker = Checker()
    project_id: str | None = None
    try:
        with TestClient(app) as client:
            project = client.post("/api/projects", json={"title": "真实模型故事线验收"}).json()
            project_id = project["id"]
            volume = client.post(f"/api/projects/{project_id}/volumes", json={"title": "第一卷"}).json()
            chapters = []
            for title, content in (
                ("第一章 雨夜", CHAPTER_ONE),
                ("第二章 断剑", CHAPTER_TWO),
                ("第九章 开口", CHAPTER_NINE),
            ):
                chapter = client.post(
                    f"/api/projects/{project_id}/chapters", json={"title": title, "volume_id": volume["id"]}
                ).json()
                written = client.put(
                    f"/api/chapters/{chapter['id']}/content",
                    json={"content": content, "expected_revision": 0},
                ).json()
                chapters.append(written)
            chapter_one, chapter_two, chapter_nine = chapters

            storyline = client.post(
                f"/api/projects/{project_id}/storylines",
                json={"title": "断剑线", "description": "追查断剑来历，第 9 章收束"},
            ).json()
            for chapter in (chapter_one, chapter_two, chapter_nine):
                client.post(f"/api/storylines/{storyline['id']}/chapters", json={"chapter_id": chapter["id"]})

            message_ids: list[str] = []
            for title, script in SESSIONS:
                agent_session = client.post(
                    "/api/agent/sessions",
                    json={"project_id": project_id, "chapter_id": chapter_one["id"], "title": title},
                ).json()
                for role, text in script:
                    message_ids.append(add_message(agent_session["id"], role=role, text=text))
            checker.check("准备三个跨会话来源", len(message_ids) == 6, f"{len(message_ids)} 条消息")

            batch = client.post(
                f"/api/storylines/{storyline['id']}/archives",
                json={
                    "message_ids": message_ids,
                    "chapter_revisions": [{"chapter_id": chapter_one["id"]}],
                    "request_key": uuid.uuid4().hex,
                },
            ).json()
            status = run_archive_job(batch["batch_id"])
            detail = client.get(f"/api/archive-batches/{batch['batch_id']}").json()
            checker.check(
                "真实模型生成结构化归档候选",
                status == "ok" and detail["status"] == "needs_review" and bool(detail["entries"]),
                f"候选 {len(detail['entries'])} 条，问题 {len(detail['problems'])} 条",
            )
            if detail.get("error"):
                checker.find(f"归档失败：{detail['error']}")

            # 结构化程度：分区是否合规、是否给了剧情坐标、来源是否都是本批次的
            sections = [str(entry.get("section")) for entry in detail["entries"]]
            legal = {"happened", "decided", "alternative", "discarded", "open", "next_step"}
            with_plot = [entry for entry in detail["entries"] if (entry.get("plot") or {}).get("chapter_id")]
            checker.check(
                "分区与剧情坐标合规",
                all(section in legal for section in sections) and bool(with_plot),
                f"分区 {sorted(set(sections))}；带坐标 {len(with_plot)}/{len(detail['entries'])}",
            )
            known = {item["ref"] for item in detail["sources"]}
            used = {
                source.get("id")
                for entry in detail["entries"]
                for source in (entry.get("sources") or [])
                if source.get("id")
            }
            checker.check("来源只引用本批次选中的", used.issubset(known), f"引用 {len(used)} 个来源")
            if detail["problems"]:
                for problem in detail["problems"][:5]:
                    checker.find(f"模型输出需人复核：{problem}")

            applied = client.post(f"/api/archive-batches/{batch['batch_id']}/apply", json={"note": "真实模型验收"})
            checker.check(
                "审核确认后追加快照",
                applied.status_code == 200 and applied.json()["applied_snapshot_version"] == 1,
                f"v{applied.json().get('applied_snapshot_version')}",
            )

            # 新会话接续：只给目标章，自动加载这条线
            fresh = client.post(
                "/api/agent/sessions",
                json={"project_id": project_id, "chapter_id": chapter_nine["id"], "title": "真实模型续写"},
            ).json()
            started = client.post(
                "/api/agent/runs",
                json={
                    "session_id": fresh["id"],
                    "message": "按故事线进度写第 9 章开头：让沈砚自己开口",
                    "request_key": uuid.uuid4().hex,
                    "target_chapter_id": chapter_nine["id"],
                },
            ).json()
            run = wait_terminal(client, started["run_id"])
            meta = (run.get("context_sources") or {}).get("metadata", {}).get("storyline", {})
            storyline_sources = [
                item
                for item in (run.get("context_sources") or {}).get("sources", [])
                if item.get("kind") == "storyline"
            ]
            checker.check(
                "新会话接续（故事线版本 + 剧情截点可追溯）",
                run["status"] == "finished" and bool(storyline_sources) and meta.get("plot_cutoff") is not None,
                f"状态 {run['status']}；版本 {meta.get('storyline_versions')}；截点 {meta.get('plot_cutoff')}",
            )
            note = run.get("note")
            if note:
                checker.find(f"运行备注：{note}")

            # 长文本：把一条消息写长，确认归档不会因为长度炸掉
            long_text = "这一段是作者对三人关系的长说明。" * 120
            long_id = add_message(
                client.get(f"/api/agent/sessions?project_id={project_id}").json()[0]["id"],
                role="user",
                text=long_text,
            )
            long_batch = client.post(
                f"/api/storylines/{storyline['id']}/archives", json={"message_ids": [long_id]}
            ).json()
            long_status = run_archive_job(long_batch["batch_id"])
            long_detail = client.get(f"/api/archive-batches/{long_batch['batch_id']}").json()
            checker.check(
                "长文本归档不炸",
                long_status == "ok" and long_detail["status"] in {"needs_review", "failed"},
                f"{len(long_text)} 字 → {long_detail['status']}（候选 {len(long_detail['entries'])} 条）",
            )
            if long_detail.get("error"):
                checker.find(f"长文本归档失败：{long_detail['error']}")

            # 互斥方案：同一件事让两个会话给出不同计划，看模型会不会留成冲突
            conflict_session = client.post(
                "/api/agent/sessions",
                json={"project_id": project_id, "chapter_id": chapter_nine["id"], "title": "互斥方案"},
            ).json()
            conflict_id = add_message(
                conflict_session["id"],
                role="user",
                text="换个方案：第 9 章其实不要让沈砚开口，改成顾青逼问他但是问不出来，留到第 12 章再说",
            )
            conflict_batch = client.post(
                f"/api/storylines/{storyline['id']}/archives", json={"message_ids": [conflict_id]}
            ).json()
            conflict_status = run_archive_job(conflict_batch["batch_id"])
            conflict_detail = client.get(f"/api/archive-batches/{conflict_batch['batch_id']}").json()
            checker.check(
                "互斥方案被当成新候选（不静默覆盖已确认版本）",
                conflict_status == "ok"
                and client.get(f"/api/storylines/{storyline['id']}").json()["current_snapshot_version"] == 1,
                f"新批次候选 {len(conflict_detail['entries'])} 条；已确认版本仍是 v1",
            )
            for problem in (conflict_detail.get("problems") or [])[:3]:
                checker.find(f"互斥方案提示：{problem}")

            # 结论记录：真实模型的实际表现（人工可回看的原始数据）
            report_path = ROOT / "scratch" / "real-storyline-candidates.json"
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(
                json.dumps(
                    {
                        "model": model.model_name,
                        "batch": detail,
                        "long_batch": long_detail,
                        "conflict_batch": conflict_detail,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            print(f"  候选原文已留存：{report_path.relative_to(ROOT)}", flush=True)
    finally:
        if project_id:
            from sqlalchemy import delete

            from wenmo.storage.models.writing import Project

            with SessionLocal() as db:
                db.execute(delete(Project).where(Project.id == uuid.UUID(project_id)))
                db.commit()

    print("", flush=True)
    if checker.findings:
        print("== 需要人复核的观察 ==", flush=True)
        for item in checker.findings:
            print(f"  · {item}", flush=True)
    if checker.failures:
        print(f"\n未通过：{checker.failures}", flush=True)
        return 1
    print("全部通过", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
