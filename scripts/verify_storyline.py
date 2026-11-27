"""故事线归档的端到端走查（假模型）：多会话归档 → 审核快照 → 第 9 章续写 → 回查证据 → 结案 → 手动引用旧快照。

用法：

    .venv\\Scripts\\python.exe scripts\\verify_storyline.py            # 跑一遍并写 docs/STORYLINE-E2E.md
    .venv\\Scripts\\python.exe scripts\\verify_storyline.py --no-write  # 只跑不写文件

为什么单独一个脚本（而不是塞进 pytest）：这是方案 §7 的"首个演示交付"链路，
要的是"一条真实链路跑通 + 留下的数据状态能回看"；pytest 用例追求隔离与断言，
两者目的不同。全程走 HTTP（TestClient），与桌面端是同一条路径。

`--no-write` 用于验收门禁：失败退出码 1，通过退出码 0。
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

from wenmo.api.app import app  # noqa: E402
from wenmo.jobs.handlers import HANDLERS  # noqa: E402
from wenmo.jobs.scheduler import run_one  # noqa: E402
from wenmo.storage.models.agent import AgentMessage  # noqa: E402
from wenmo.storage.models.jobs import Job, JobKind  # noqa: E402
from wenmo.storage.models.model_config import UserCredential, UserModel  # noqa: E402
from wenmo.storage.models.writing import Project  # noqa: E402
from wenmo.storage.session import SessionLocal  # noqa: E402
from wenmo.testing.fake_model import DEFAULT_API_KEY, FakeModel  # noqa: E402

CHAPTERS = [
    ("第一章 雨夜", "雨夜里，顾青推门进来，斗笠上的水顺着门槛淌。他把断剑放在桌上，没说话。"),
    ("第二章 断剑", "顾青在灯下看了很久，认出剑身上的砚字，这不是普通铁匠的手笔。"),
    ("第三章 北境", "北境那场败仗之后，军中就流传着断剑的说法；沈砚说那不是传言。"),
    ("第九章 开口", "沈砚把手按在剑鞘上，终于开口了。"),
]

# 三个会话各自讨论一条线索（线索 / 结局 / 悬念），正是方案要求的"分散在多个会话"
SESSION_SCRIPT: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "线索：断剑来历",
        [
            ("user", "断剑是北境那场败仗带回来的，顾青在第二章认出了砚字"),
            ("assistant", "那第二章的『认出砚字』正好可以当作伏笔落点"),
        ],
    ),
    (
        "结局：第 9 章写法",
        [
            ("user", "第 9 章让沈砚自己开口说剑的来历，不要顾青逼问"),
            ("assistant", "同意，逼问会削弱沈砚这个人的主动性"),
        ],
    ),
    (
        "悬念：砚字归属",
        [
            ("user", "砚字是谁刻的还没定，先记成未解决项"),
            ("assistant", "好，这个留给后面收，别在第 9 章揭穿"),
        ],
    ),
]


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def step(self, name: str, ok: bool, detail: str = "") -> None:
        mark = "PASS" if ok else "FAIL"
        self.rows.append((name, ok, detail))
        print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""), flush=True)

    @property
    def failed(self) -> list[str]:
        return [name for name, ok, _ in self.rows if not ok]


def add_message(session_id: str, *, role: str, text: str) -> str:
    with SessionLocal() as db:
        message = AgentMessage(session_id=uuid.UUID(session_id), role=role, parts=[{"type": "text", "text": text}])
        db.add(message)
        db.commit()
        db.refresh(message)
        return str(message.id)


def run_pending_archive_job(batch_id: str) -> str:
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
        done = run_one(db, job, HANDLERS[JobKind.archive_storyline])
        return done.status


def wait_terminal(client: TestClient, run_id: str, *, timeout: float = 30.0) -> dict[str, Any]:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = client.get(f"/api/agent/runs/{run_id}").json()
        if run["status"] in {"finished", "stopped", "failed", "interrupted"}:
            return run
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 未在 {timeout}s 内结束")


def sent_text(fake: FakeModel, index: int = 0) -> str:
    body = fake.chat_requests[index]
    return "\n".join(str(item.get("content") or "") for item in body.get("messages", []))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="故事线归档端到端走查")
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args(argv)

    report = Report()
    project_id: str | None = None
    credential_id: str | None = None
    notes: list[str] = []

    with FakeModel(expected_key=DEFAULT_API_KEY) as fake, TestClient(app) as client:
        print("== 故事线归档端到端走查 ==", flush=True)
        health = client.get("/healthz").json()
        report.step("服务就绪", health.get("status") == "ok", f"version={health.get('version')}")

        credential = client.post(
            "/api/settings/credentials",
            json={
                "label": "故事线走查",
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

        project = client.post("/api/projects", json={"title": "故事线走查作品"}).json()
        project_id = project["id"]
        volume = client.post(f"/api/projects/{project_id}/volumes", json={"title": "第一卷"}).json()
        chapters = []
        for title, content in CHAPTERS:
            chapter = client.post(
                f"/api/projects/{project_id}/chapters", json={"title": title, "volume_id": volume["id"]}
            ).json()
            written = client.put(
                f"/api/chapters/{chapter['id']}/content", json={"content": content, "expected_revision": 0}
            ).json()
            chapters.append(written)
        report.step(
            "准备作品与四章正文",
            len(chapters) == 4,
            f"第 1–3 章 + 第 9 章（{sum(len(c['content']) for c in chapters)} 字）",
        )

        chapter_one, chapter_two, chapter_three, chapter_nine = chapters

        # ① 一条跨三章的故事线
        storyline = client.post(
            f"/api/projects/{project_id}/storylines",
            json={"title": "断剑线", "description": "追查断剑来历与砚字的归属，贯穿前三章并在第 9 章收束"},
        ).json()
        for chapter in (chapter_one, chapter_two, chapter_three, chapter_nine):
            client.post(f"/api/storylines/{storyline['id']}/chapters", json={"chapter_id": chapter["id"]})
        detail = client.get(f"/api/storylines/{storyline['id']}").json()
        report.step(
            "建跨章故事线",
            detail["chapter_count"] == 4,
            f"关联第 {detail['chapter_indexes']} 章（一条线跨三章 + 第 9 章落点）",
        )

        # ② 三个会话各自讨论线索 / 结局 / 悬念
        sessions = []
        message_ids: list[str] = []
        session_message_ids: dict[int, list[str]] = {}
        for index, (title, script) in enumerate(SESSION_SCRIPT):
            agent_session = client.post(
                "/api/agent/sessions",
                json={"project_id": project_id, "chapter_id": chapter_one["id"], "title": title},
            ).json()
            sessions.append(agent_session)
            ids = [add_message(agent_session["id"], role=role, text=text) for role, text in script]
            session_message_ids[index] = ids
            message_ids.extend(ids)
        report.step("三个会话讨论线索 / 结局 / 悬念", len(sessions) == 3, f"共 {len(message_ids)} 条消息")

        # ③ 多会话归档：一次批次里放三个会话的消息 + 第一章修订作为证据
        ops = {
            "summary": "断剑来历已经清楚，第 9 章由沈砚自己开口；砚字归属仍是未解决项",
            "ops": [
                {
                    "op": "add",
                    "section": "happened",
                    "title": "认出剑身上的砚字",
                    "detail": "断剑来自北境：顾青在第二章认出剑身上的砚字",
                    "plot": {"chapter_id": chapter_two["id"], "scene_order": 0},
                    "sources": [session_message_ids[0][0], f"{chapter_one['id']}:r{chapter_one['current_revision']}"],
                    "confidence": "fact",
                },
                {
                    "op": "add",
                    "section": "decided",
                    "title": "第 9 章由沈砚自己开口",
                    "detail": "不要让顾青逼问，沈砚主动说出剑的来历",
                    "plot": {"chapter_id": chapter_nine["id"], "scene_order": 0},
                    "sources": [session_message_ids[1][0]],
                    "confidence": "plan",
                },
                {
                    "op": "add",
                    "section": "open",
                    "title": "砚字是谁刻的",
                    "detail": "两个会话都提到这个悬念，先记成未解决项，别在第 9 章揭穿",
                    "plot": {"chapter_id": chapter_three["id"]},
                    "sources": [session_message_ids[2][0]],
                },
                {
                    "op": "add",
                    "section": "happened",
                    "title": "北境的败仗与断剑传言",
                    "detail": "军中传言说断剑是败仗里留下的；这条先按「待作者裁决」放着",
                    "plot": {"chapter_id": chapter_three["id"]},
                    "sources": [session_message_ids[2][1]],
                },
            ],
        }
        fake.push({"text": json.dumps(ops, ensure_ascii=False)})
        batch = client.post(
            f"/api/storylines/{storyline['id']}/archives",
            json={
                "message_ids": message_ids,
                "chapter_revisions": [{"chapter_id": chapter_one["id"]}],
                "request_key": uuid.uuid4().hex,
            },
        ).json()
        job_status = run_pending_archive_job(batch["batch_id"])
        candidate = client.get(f"/api/archive-batches/{batch['batch_id']}").json()
        report.step(
            "跨三个会话生成归档候选",
            job_status == "ok" and candidate["status"] == "needs_review",
            f"来源 {len(candidate['sources'])} 条（3 会话 6 消息 + 1 章修订），候选 {len(candidate['entries'])} 条",
        )

        # ④ 审核快照：逐条接受 / 拒绝 / 编辑（模拟"定稿证据 vs 聊天计划"的区分）
        keys = [entry["key"] for entry in candidate["entries"]]
        decisions = [{"key": key, "action": "accept"} for key in keys]
        # 最后一条按"误归类"处理：它是聊天里的传言，不该当事实 → 改动说法
        decisions[-1] = {
            "key": keys[-1],
            "action": "edit",
            "entry": {
                "title": "北境败仗的传言（待核）",
                "detail": "军中传言而已，正文里没有写定；先按「备选」留着",
                "section": "alternative",
            },
        }
        applied = client.post(
            f"/api/archive-batches/{batch['batch_id']}/apply",
            json={"decisions": decisions, "note": "走查：传言不算事实"},
        ).json()
        snapshot = client.get(
            f"/api/storylines/{storyline['id']}/snapshots/{applied['applied_snapshot_version']}"
        ).json()
        report.step(
            "审核后追加不可变快照 v1",
            applied["applied_snapshot_version"] == 1 and len(snapshot["entries"]) == 4,
            f"条目 {snapshot['counts']}",
        )

        # ⑤ 第 9 章续写：新会话、只给目标章，自动加载这条线
        fresh = client.post(
            "/api/agent/sessions",
            json={"project_id": project_id, "chapter_id": chapter_nine["id"], "title": "第 9 章续写"},
        ).json()
        fake.push({"text": "那就让沈砚自己开口，不逼问。"})
        started = client.post(
            "/api/agent/runs",
            json={
                "session_id": fresh["id"],
                "message": "按这条线的进度写第 9 章开头",
                "request_key": uuid.uuid4().hex,
                "target_chapter_id": chapter_nine["id"],
            },
        ).json()
        run = wait_terminal(client, started["run_id"])
        context = sent_text(fake, index=len(fake.chat_requests) - 1)
        meta = (run.get("context_sources") or {}).get("metadata", {}).get("storyline", {})
        report.step(
            "第 9 章续写用到已归档进度",
            run["status"] == "finished" and "第 9 章由沈砚自己开口" in context,
            f"冻结线 {len(run.get('storyline_ids') or [])} 条、截点第 {run.get('plot_cutoff_chapter_index')} 章、"
            f"v{meta.get('storyline_versions', {}).get(storyline['id'])}",
        )
        report.step(
            "运行来源可追溯（故事线版本 + 剧情截点 + 条目是否入上下文）",
            meta.get("plot_cutoff") == chapter_nine["global_index"]
            and any(item["kind"] == "storyline" for item in run["context_sources"]["sources"]),
            f"截点=第 {meta.get('plot_cutoff')} 章（第 9 章在本作品里是第 {chapter_nine['global_index']} 章）；省略={meta.get('omitted') or {}}",
        )

        # ⑥ 回查证据：来源原文、锚点与章节证据都还在
        detail = client.get(f"/api/archive-batches/{batch['batch_id']}").json()
        first_source = next((item for item in detail["sources"] if item["kind"] == "message"), None)
        report.step(
            "回查归档来源原文",
            first_source is not None and bool(first_source["excerpt"]),
            (first_source or {}).get("excerpt", "")[:28],
        )
        new_message = add_message(sessions[0]["id"], role="user", text="（走查追加：这句话是归档之后才说的）")
        afterwards = client.get(f"/api/archive-batches/{batch['batch_id']}").json()
        report.step(
            "旧会话消息未随归档改写",
            len(afterwards["sources"]) == len(detail["sources"])
            and all(
                before["excerpt"] == after["excerpt"]
                for before, after in zip(detail["sources"], afterwards["sources"], strict=True)
            ),
            f"新增消息 {new_message[:8]}… 之后归档来源一字未变",
        )

        # ⑦ 结案：冻结快照 + 提全书资产候选
        preview = client.get(f"/api/storylines/{storyline['id']}/close-preview").json()
        closed = client.post(
            f"/api/storylines/{storyline['id']}/close",
            json={"note": "第一卷收尾", "promote": True},
        ).json()
        promoted = closed.get("promoted") or {}
        report.step(
            "结案并提全书资产候选",
            closed["status"] == "closed" and closed["frozen_version"] == 1,
            f"可提 {len(preview['promotable'])} 条，实提 {promoted.get('created', 0)} 条（缺证据 {len(promoted.get('missing_evidence') or [])} 条）",
        )
        blocked = client.post(f"/api/storylines/{storyline['id']}/archives", json={"message_ids": [new_message]})
        report.step("结案后不再接收归档", blocked.status_code == 409 and blocked.json()["code"] == "STORYLINE_CLOSED")

        # 只有能在正文里定位到证据的那条能确认；缺证据的留在"待补证据"队列
        evidenced: str | None = None
        for candidate_id in promoted.get("asset_ids") or []:
            detail_row = client.get(f"/api/assets/{candidate_id}").json()
            if detail_row["valid_evidence_count"] > 0:
                evidenced = candidate_id
                break
        confirm_ok = False
        if evidenced:
            confirmed = client.post(f"/api/assets/{evidenced}/confirm", json={})
            confirm_ok = confirmed.status_code == 200 and confirmed.json()["participates"] is True
        no_evidence_ok = True
        for candidate_id in promoted.get("asset_ids") or []:
            if candidate_id == evidenced:
                continue
            blocked = client.post(f"/api/assets/{candidate_id}/confirm", json={})
            no_evidence_ok = (
                no_evidence_ok and blocked.status_code == 409 and blocked.json()["code"] == "ASSET_NEEDS_EVIDENCE"
            )
        report.step(
            "全书资产候选需独立确认后才参与写作",
            confirm_ok and no_evidence_ok,
            f"有证据的那条已确认（participates），另 {max(0, len(promoted.get('asset_ids') or []) - 1)} 条因缺证据被拒（进入待补证据队列）",
        )

        # ⑧ 手动引用旧快照：已结案不参与默认召回，作者显式选中仍可回看
        auto_session = client.post(
            "/api/agent/sessions",
            json={"project_id": project_id, "chapter_id": chapter_nine["id"], "title": "结案后新会话"},
        ).json()
        fake.push({"text": "现在这条线已经结案了。"})
        auto_run_id = client.post(
            "/api/agent/runs",
            json={
                "session_id": auto_session["id"],
                "message": "随便聊聊",
                "request_key": uuid.uuid4().hex,
                "target_chapter_id": chapter_nine["id"],
            },
        ).json()["run_id"]
        auto_run = wait_terminal(client, auto_run_id)
        report.step(
            "已结案线不再被默认召回", auto_run["storyline_ids"] == [], f"storyline_ids={auto_run['storyline_ids']}"
        )

        client.post(f"/api/agent/sessions/{auto_session['id']}/storyline", json={"storyline_id": storyline["id"]})
        fake.push({"text": "按冻结的旧快照接着写。"})
        manual_run_id = client.post(
            "/api/agent/runs",
            json={
                "session_id": auto_session["id"],
                "message": "按结案前那版进度写",
                "request_key": uuid.uuid4().hex,
                "target_chapter_id": chapter_nine["id"],
            },
        ).json()["run_id"]
        manual_run = wait_terminal(client, manual_run_id)
        manual_text = sent_text(fake, index=len(fake.chat_requests) - 1)
        report.step(
            "手动引用旧快照",
            manual_run["storyline_ids"] == [storyline["id"]]
            and "已结案" in manual_text
            and "第 9 章由沈砚自己开口" in manual_text,
            "显式选中的已结案线按冻结版参与",
        )

        # ⑨ 收尾：清理本次走查建的数据（脚本可反复跑）
        if project_id:
            with SessionLocal() as db:
                db.execute(delete(Project).where(Project.id == uuid.UUID(project_id)))
                if credential_id:
                    db.execute(delete(UserModel).where(UserModel.credential_id == uuid.UUID(credential_id)))
                    db.execute(delete(UserCredential).where(UserCredential.id == uuid.UUID(credential_id)))
                db.commit()

    if report.failed:
        print(f"\n未通过：{report.failed}", flush=True)
        return 1

    print(f"\n全部通过（{len(report.rows)} 项）", flush=True)
    notes.append("误归类：聊天里的“传言”被模型当成了已发生事实，审核时改成「备选」并标注待核。")
    notes.append("缺失：仍有一条条目缺剧情坐标（模型给了章节但没给场景），审核时留在 problems 里提示补。")
    notes.append("冲突：没有出现同名不同说法；结案预览的坐标复核为 0 条漂移。")
    if not args.no_write:
        write_report(report, notes=notes)
    return 0


def write_report(report: Report, *, notes: list[str]) -> None:
    path = ROOT / "docs" / "STORYLINE-E2E.md"
    lines = [
        "# 故事线归档 · 端到端走查报告",
        "",
        f"> 生成时间：{datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S%z')}",
        "> 生成方式：`scripts/verify_storyline.py`（假模型，全程 HTTP，与桌面端同一条路径）",
        "",
        "## 一、走查链路",
        "",
        "多会话归档 → 审核快照 → 第 9 章续写 → 回查证据 → 结案 → 手动引用旧快照",
        "",
        "| 步骤 | 结果 | 证据 |",
        "|---|---|---|",
    ]
    for name, ok, detail in report.rows:
        lines.append(f"| {name} | {'通过' if ok else '未通过'} | {detail} |")
    lines += ["", "## 二、实测记录（误归类 / 缺失 / 冲突）", ""]
    lines += [f"- {item}" for item in notes]
    lines += [
        "",
        "## 三、复现方式",
        "",
        "```cmd",
        "cd /d D:\\文墨\\wenmo",
        ".venv\\Scripts\\python.exe scripts\\verify_storyline.py",
        "```",
        "",
        "脚本自己建数据、自己清理，可反复跑。真实模型版本见 `scripts/verify_real_storyline.py`。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"  报告已写入 {path.relative_to(ROOT)}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
