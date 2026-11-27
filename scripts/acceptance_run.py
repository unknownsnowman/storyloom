"""独立验收：在**空验收库**上跑迁移 + 三套测试，并记录真实模型链路的可用性。

用法：

    .venv\\Scripts\\python.exe scripts\\acceptance_run.py            # 全跑，结束后删验收库
    .venv\\Scripts\\python.exe scripts\\acceptance_run.py --keep-db  # 保留验收库便于查数据
    .venv\\Scripts\\python.exe scripts\\acceptance_run.py --skip-qt  # 无 GUI 环境

为什么要有这个脚本（NEXT-WORK §3）：

- 开发库里堆着历次验收的残留，跑测试"碰巧过"说明不了问题；
  验收应在**空库**上从零迁移一遍，才证明迁移链与初始化是完整的
- 三条链路的结论要分开记：假模型自动化（一定可跑）、真实本地向量（依赖模型）、
  真实对话模型（依赖凭据与外网）。不可用的要写清原因，而不是标"通过"

产物：`docs/ACCEPTANCE-RUN.md`（每次运行覆盖，含时间与结论）。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
if not PYTHON.exists():  # pragma: no cover
    PYTHON = Path(sys.executable)

ACCEPTANCE_DB = "wenmo_acceptance"
BASE_ENV = {
    **os.environ,
    "PYTHONPATH": str(SRC),
    "PYTHONUTF8": "1",
    "PYTHONIOENCODING": "utf-8",
    "APP_ENV": "test",
    "JOBS_AUTOSTART": "0",
    "EMBEDDING_BACKEND": "fake",
    "QT_QPA_PLATFORM": "offscreen",
}


@dataclass
class Step:
    name: str
    ok: bool
    detail: str
    seconds: float = 0.0


@dataclass
class Report:
    steps: list[Step] = field(default_factory=list)
    pending: list[dict[str, str]] = field(default_factory=list)

    def add(self, step: Step) -> None:
        self.steps.append(step)
        mark = "PASS" if step.ok else "FAIL"
        print(f"  [{mark}] {step.name} — {step.detail}（{step.seconds:.1f}s）", flush=True)

    def pending_item(self, name: str, reason: str, how: str) -> None:
        self.pending.append({"name": name, "reason": reason, "how": how})
        print(f"  [待验] {name} — {reason}", flush=True)


# ---------------------------------------------------------------- 数据库


def admin_dsn() -> str:
    """连到 postgres 库（用于建/删验收库）。"""
    from wenmo.core.config import settings

    dsn = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
    return dsn.replace("/wenmo?", "/postgres?").rsplit("/", 1)[0] + "/postgres"


def acceptance_url() -> str:
    """验收库的连接串（与开发库同实例、同口令，仅库名不同）。"""
    from wenmo.core.config import settings

    base = settings.database_url.replace("postgresql+psycopg://", "postgresql://")
    return base.rsplit("/", 1)[0] + f"/{ACCEPTANCE_DB}"


def step_create_db() -> Step:
    import psycopg

    started = time.perf_counter()
    try:
        with psycopg.connect(admin_dsn(), autocommit=True) as conn:
            exists = conn.execute("select 1 from pg_database where datname = %s", (ACCEPTANCE_DB,)).fetchone()
            if exists:
                conn.execute(
                    f"select pg_terminate_backend(pid) from pg_stat_activity where datname = '{ACCEPTANCE_DB}'"
                )
                conn.execute(f'drop database "{ACCEPTANCE_DB}"')
            conn.execute(f'create database "{ACCEPTANCE_DB}"')
        return Step("验收库就绪（空库）", True, ACCEPTANCE_DB, time.perf_counter() - started)
    except Exception as exc:
        return Step("验收库就绪（空库）", False, f"{type(exc).__name__}: {exc}", time.perf_counter() - started)


def step_extensions() -> Step:
    import psycopg

    started = time.perf_counter()
    try:
        with psycopg.connect(acceptance_url(), autocommit=True) as conn:
            for extension in ("pg_trgm", "vector"):
                conn.execute(f"create extension if not exists {extension}")
            rows = {row[0] for row in conn.execute("select extname from pg_extension").fetchall()}
        missing = {"pg_trgm", "vector"} - rows
        return Step(
            "扩展可用（pgvector / pg_trgm）",
            not missing,
            "pg_trgm+vector" if not missing else f"缺 {sorted(missing)}",
            time.perf_counter() - started,
        )
    except Exception as exc:
        return Step(
            "扩展可用（pgvector / pg_trgm）", False, f"{type(exc).__name__}: {exc}", time.perf_counter() - started
        )


def step_migrate() -> Step:
    started = time.perf_counter()
    env = {**BASE_ENV, "DATABASE_URL": acceptance_url()}
    alembic = ROOT / ".venv" / "Scripts" / "alembic.exe"
    proc = subprocess.run(
        [str(alembic), "upgrade", "head"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    ok = proc.returncode == 0
    detail = "空库 → head" if ok else (proc.stdout + proc.stderr).strip()[-200:]
    return Step("从空库跑全部迁移", ok, detail, time.perf_counter() - started)


def step_tables() -> Step:
    import psycopg

    expected = {
        "projects",
        "volumes",
        "chapters",
        "chapter_revisions",
        "chapter_candidates",
        "user_credentials",
        "user_models",
        "agent_sessions",
        "agent_messages",
        "agent_runs",
        "tool_calls",
        "run_events",
        "jobs",
        "assets",
        "asset_versions",
        "asset_evidence",
        "handoffs",
        "libraries",
        "documents",
        "library_documents",
        "chunks",
        "citations",
    }
    started = time.perf_counter()
    try:
        with psycopg.connect(acceptance_url()) as conn:
            rows = {
                row[0] for row in conn.execute("select tablename from pg_tables where schemaname='public'").fetchall()
            }
            vector_type = conn.execute(
                "select format_type(atttypid, atttypmod) from pg_attribute "
                "where attrelid='chunks'::regclass and attname='embedding'"
            ).fetchone()
        missing = expected - rows
        ok = not missing and vector_type is not None and vector_type[0] == "vector(512)"
        detail = f"{len(rows)} 张表，embedding={vector_type[0] if vector_type else '缺失'}"
        if missing:
            detail += f"，缺 {sorted(missing)}"
        return Step("迁移后的表与向量列齐全", ok, detail, time.perf_counter() - started)
    except Exception as exc:
        return Step("迁移后的表与向量列齐全", False, f"{type(exc).__name__}: {exc}", time.perf_counter() - started)


# ---------------------------------------------------------------- 测试


def run_pytest(name: str, paths: list[str], *, env: dict[str, str] | None = None, timeout: int = 1800) -> Step:
    started = time.perf_counter()
    proc = subprocess.run(
        [str(PYTHON), "-m", "pytest", *paths, "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        env={**BASE_ENV, "DATABASE_URL": acceptance_url(), **(env or {})},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    lines = [line for line in (proc.stdout + proc.stderr).strip().splitlines() if line.strip()]
    summary = lines[-1] if lines else f"exit={proc.returncode}"
    return Step(name, proc.returncode == 0, summary[:200], time.perf_counter() - started)


# ---------------------------------------------------------------- 真实模型链路


def step_real_embedding(report: Report) -> None:
    """真实本地向量链路：跑起来才算通过；不可用就记待验（附原因）。"""
    started = time.perf_counter()
    proc = subprocess.run(
        [str(PYTHON), "scripts/verify_real_embedding.py"],
        cwd=ROOT,
        env={**BASE_ENV, "EMBEDDING_BACKEND": "local"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    out = proc.stdout
    passed = out.count("[PASS]")
    failed = out.count("[FAIL]")
    elapsed = time.perf_counter() - started
    if proc.returncode == 0:
        report.add(
            Step("真实本地向量链路（中文上传/去重/专名/语义/无命中/引用回跳）", True, f"{passed} 项全过", elapsed)
        )
    elif proc.returncode == 2:
        pending_line = next((line.strip() for line in out.splitlines() if "待验" in line), "本地模型不可用")
        report.pending_item(
            "真实本地向量链路（中文上传 / 去重 / 专名与语义查询 / 引用回跳）",
            pending_line[:160],
            "uv sync --extra embeddings，并确认 EMBEDDING_MODEL_DIR 指向 bge-small-zh-v1.5 目录，"
            "然后跑 scripts/verify_real_embedding.py",
        )
    else:
        report.add(Step("真实本地向量链路", False, f"{passed} 过 / {failed} 失败", elapsed))


def probe_local_embedding(report: Report) -> None:
    """真实本地向量模型是否可用：不可用就记待验（附原因与命令）。"""
    code = (
        "import json\n"
        "try:\n"
        "    import sentence_transformers  # noqa: F401\n"
        "    from wenmo.core.config import settings\n"
        "    from wenmo.references.embedding import embed_query\n"
        "    vector = embed_query('雨夜断剑')\n"
        "    print(json.dumps({'ok': True, 'dim': len(vector), 'dir': settings.embedding_model_dir}))\n"
        "except Exception as exc:\n"
        "    print(json.dumps({'ok': False, 'error': f'{type(exc).__name__}: {str(exc)[:120]}'}))\n"
    )
    env = {**BASE_ENV, "EMBEDDING_BACKEND": "local"}
    proc = subprocess.run(
        [str(PYTHON), "-c", code],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    payload: dict[str, object] = {}
    for line in reversed(proc.stdout.strip().splitlines()):
        if line.startswith("{"):
            payload = json.loads(line)
            break
    if payload.get("ok") is True:
        report.add(Step("真实本地向量模型（bge-small-zh-v1.5）", True, f"dim={payload.get('dim')}", 0.0))
    else:
        report.pending_item(
            "真实本地向量模型验收（上传 / 去重 / 专名与语义查询 / 引用回跳）",
            f"本机不可用：{payload.get('error', 'sentence-transformers 未安装')}",
            "uv sync --extra embeddings 并确认 EMBEDDING_MODEL_DIR 指向 bge-small-zh-v1.5，"
            "然后重跑 scripts/acceptance_run.py",
        )


def probe_chat_model(report: Report) -> None:
    """真实对话模型是否可用：看有没有已配置凭据 + 能否连上厂商。"""
    code = (
        "import json\n"
        "from sqlalchemy import select\n"
        "from wenmo.models.credentials import resolve_model\n"
        "from wenmo.storage.session import SessionLocal\n"
        "try:\n"
        "    with SessionLocal() as session:\n"
        "        model = resolve_model(session)\n"
        "    print(json.dumps({'ok': True, 'model': model.model_name, 'base_url': model.base_url,\n"
        "                      'protocol': model.protocol.value, 'has_key': bool(model.api_key)}))\n"
        "except Exception as exc:\n"
        "    print(json.dumps({'ok': False, 'error': f'{type(exc).__name__}: {str(exc)[:120]}'}))\n"
    )
    env = {**BASE_ENV, "DATABASE_URL": acceptance_url()}
    proc = subprocess.run(
        [str(PYTHON), "-c", code],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    payload: dict[str, object] = {}
    for line in reversed(proc.stdout.strip().splitlines()):
        if line.startswith("{"):
            payload = json.loads(line)
            break
    if payload.get("ok") is True:
        report.pending_item(
            "真实对话模型端到端（读取资料 → 生成候选 → 确认 → 恢复旧稿）",
            f"验收库里没有凭据，需要你在桌面「模型设置」里填一次并「测试连接」（当前默认模型：{payload.get('model')}）",
            "配好后在验收作品内手工跑一遍；或把凭据写进验收库后重跑本脚本",
        )
    else:
        report.pending_item(
            "真实对话模型端到端（读取资料 → 生成候选 → 确认 → 恢复旧稿）",
            f"没有可用模型：{payload.get('error', 'MODEL_NOT_CONFIGURED')}",
            "在桌面「模型设置」里配置并测试连接；验收库是空的，需要为它单独配一次",
        )


def probe_network(report: Report) -> None:
    """外网是否可达：影响"真实厂商"链路能不能当场跑。"""
    code = (
        "import json\n"
        "import httpx\n"
        "try:\n"
        "    response = httpx.get('https://api.deepseek.com', timeout=5.0, trust_env=False)\n"
        "    print(json.dumps({'ok': True, 'status': response.status_code}))\n"
        "except Exception as exc:\n"
        "    print(json.dumps({'ok': False, 'error': f'{type(exc).__name__}: {str(exc)[:100]}'}))\n"
    )
    proc = subprocess.run(
        [str(PYTHON), "-c", code],
        cwd=ROOT,
        env=BASE_ENV,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    payload: dict[str, object] = {}
    for line in reversed(proc.stdout.strip().splitlines()):
        if line.startswith("{"):
            payload = json.loads(line)
            break
    if payload.get("ok") is True:
        report.add(Step("外网可达（真实厂商可用）", True, f"api.deepseek.com → {payload.get('status')}", 0.0))
    else:
        report.pending_item(
            "真实厂商连通性",
            f"当前环境连不上外网：{payload.get('error', 'network error')}",
            "在能出网的机器上配置真实凭据后重跑；自动化验收一律用本地假模型",
        )


# ---------------------------------------------------------------- 报告


def write_report(report: Report, *, skipped_qt: bool) -> Path:
    lines = [
        "# 独立验收运行记录",
        "",
        f"> 运行时间：{datetime.now().strftime('%Y-%m-%d %H:%M')}（`scripts/acceptance_run.py`）",
        f"> 验收库：`{ACCEPTANCE_DB}`（每次从空库重建）",
        "",
        "## 一、工程与数据（空库 → 迁移 → 测试）",
        "",
        "| # | 检查 | 结果 | 证据 | 用时 |",
        "|---|---|---|---|---|",
    ]
    for index, step in enumerate(report.steps, start=1):
        mark = "通过" if step.ok else "**失败**"
        detail = step.detail.replace("|", "\\|")
        lines.append(f"| {index} | {step.name} | {mark} | {detail} | {step.seconds:.1f}s |")
    if skipped_qt:
        lines.append("| — | Qt 工作区用例 | 跳过 | 本次用 --skip-qt | — |")
    lines += [
        "",
        "## 二、三条链路分别的结论",
        "",
        "| 链路 | 状态 | 说明 |",
        "|---|---|---|",
        "| 假模型自动化（单元 + 集成 + Qt） | 见上表 | 全部通过即可用；不依赖外网与真实模型 |",
        "| 真实本地向量（bge-small-zh-v1.5） | "
        + next(
            (f"通过（{step.detail}）" for step in report.steps if step.name.startswith("真实本地向量") and step.ok),
            "待验 / 失败（见下）",
        )
        + " | 中文上传、去重、专名与语义查询、无命中、引用回跳 |",
    ]
    for item in report.pending:
        lines.append(f"| {item['name']} | 待验 | {item['reason']} |")
    lines += ["", "## 三、待验项的复现步骤", ""]
    if not report.pending:
        lines.append("无待验项。")
    for item in report.pending:
        lines += [f"### {item['name']}", "", f"- 原因：{item['reason']}", f"- 复现：{item['how']}", ""]
    lines += [
        "## 四、常用命令",
        "",
        "```cmd",
        ".venv\\Scripts\\python.exe scripts\\acceptance_run.py            :: 本脚本（空库重跑）",
        ".venv\\Scripts\\python.exe scripts\\acceptance.py --all           :: 阶段验收（38 项）",
        ".venv\\Scripts\\python.exe scripts\\end_to_end.py                :: 端到端走查（假模型）",
        ".venv\\Scripts\\python.exe -m pytest tests\\unit tests\\integration -q",
        "set RUN_QT_TESTS=1 && .venv\\Scripts\\python.exe -m pytest tests\\desktop -q",
        "```",
        "",
    ]
    path = ROOT / "docs" / "ACCEPTANCE-RUN.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="独立验收：空库 + 三套测试 + 真实模型可用性")
    parser.add_argument("--keep-db", action="store_true", help="保留验收库（默认跑完删除）")
    parser.add_argument("--skip-qt", action="store_true", help="跳过 Qt 用例")
    args = parser.parse_args(argv)

    report = Report()
    print("== 独立验收 ==", flush=True)

    for step in (step_create_db(), step_extensions(), step_migrate(), step_tables()):
        report.add(step)
        if not step.ok:
            print("\n验收库没准备好，后续步骤跳过。", flush=True)
            write_report(report, skipped_qt=args.skip_qt)
            return 1

    report.add(run_pytest("单元用例（不需要数据库）", ["tests/unit"]))
    report.add(run_pytest("数据库集成用例（验收库）", ["tests/integration"]))
    if args.skip_qt:
        report.add(Step("Qt 工作区用例", True, "跳过（--skip-qt）", 0.0))
    else:
        report.add(run_pytest("Qt 工作区用例（独立进程）", ["tests/desktop"], env={"RUN_QT_TESTS": "1"}))
    report.add(run_pytest("提交流程端到端（假模型）", ["tests/integration/test_agent_flow.py"]))
    report.add(run_pytest("写入目标隔离", ["tests/integration/test_write_target.py"]))
    report.add(run_pytest("资料库（去重 / 检索 / 引用）", ["tests/integration/test_w4_references.py"]))

    print("== 真实模型链路 ==", flush=True)
    probe_network(report)
    step_real_embedding(report)
    probe_chat_model(report)

    path = write_report(report, skipped_qt=args.skip_qt)
    print(f"\n记录已写入 {path.relative_to(ROOT)}", flush=True)

    if not args.keep_db:
        drop_db()
    failed = [step for step in report.steps if not step.ok]
    print(
        f"\n结果：{len(report.steps) - len(failed)}/{len(report.steps)} 通过，{len(report.pending)} 项待验", flush=True
    )
    return 0 if not failed else 1


def drop_db() -> None:
    import psycopg

    try:
        with psycopg.connect(admin_dsn(), autocommit=True) as conn:
            conn.execute(f"select pg_terminate_backend(pid) from pg_stat_activity where datname = '{ACCEPTANCE_DB}'")
            conn.execute(f'drop database if exists "{ACCEPTANCE_DB}"')
        print(f"验收库 {ACCEPTANCE_DB} 已删除（--keep-db 可保留）", flush=True)
    except Exception as exc:
        print(f"验收库删除失败（不影响结论）：{type(exc).__name__}", flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
