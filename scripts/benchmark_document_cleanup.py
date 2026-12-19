"""Compare Wenmo's ORM purge with PostgreSQL batched DELETE in a disposable container."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tracemalloc
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from time import monotonic, perf_counter, sleep
from uuid import uuid4

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
DATABASE = "wenmo_cleanup_benchmark"


@contextmanager
def isolated_postgres():
    name = f"wenmo-cleanup-benchmark-{uuid4().hex[:12]}"
    password = uuid4().hex
    subprocess.run(
        [
            "docker",
            "run",
            "--pull",
            "never",
            "--rm",
            "-d",
            "--name",
            name,
            "-e",
            "POSTGRES_PASSWORD",
            "-e",
            f"POSTGRES_DB={DATABASE}",
            "-p",
            "127.0.0.1::5432",
            "pgvector/pgvector:pg17",
        ],
        env={**os.environ, "POSTGRES_PASSWORD": password},
        check=True,
        stdout=subprocess.DEVNULL,
    )
    try:
        deadline = monotonic() + 45
        while (
            subprocess.run(
                ["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "postgres", "-d", DATABASE],
                stdout=subprocess.DEVNULL,
            ).returncode
            != 0
        ):
            if monotonic() >= deadline:
                raise RuntimeError("临时 PostgreSQL 未就绪")
            sleep(0.5)
        subprocess.run(
            [
                "docker",
                "exec",
                name,
                "psql",
                "-U",
                "postgres",
                "-d",
                DATABASE,
                "-v",
                "ON_ERROR_STOP=1",
                "-c",
                "CREATE EXTENSION vector",
                "-c",
                "CREATE EXTENSION pg_trgm",
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        address = subprocess.check_output(["docker", "port", name, "5432/tcp"], text=True).strip()
        port = re.fullmatch(r"127\.0\.0\.1:(\d+)", address)
        if port is None:
            raise RuntimeError(f"无法确认临时数据库端口：{address}")
        url = f"postgresql+psycopg://postgres:{password}@127.0.0.1:{port[1]}/{DATABASE}"
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env={**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(ROOT / "src"), "APP_ENV": "test"},
            check=True,
        )
        yield url
    finally:
        subprocess.run(["docker", "stop", name], check=False, stdout=subprocess.DEVNULL)


def seed(session: Session, documents: int, chunks: int) -> None:
    session.execute(text("TRUNCATE projects, documents CASCADE"))
    session.execute(
        text("""
        WITH project AS (
            INSERT INTO projects (id, title) VALUES (gen_random_uuid(), 'Cleanup benchmark') RETURNING id
        )
        INSERT INTO libraries (id, project_id) SELECT gen_random_uuid(), id FROM project
    """)
    )
    session.execute(
        text("""
        INSERT INTO documents
            (id, filename, content_hash, status, normalized_text, deleted_at, restore_until)
        SELECT gen_random_uuid(), 'benchmark-' || i, md5(i::text), CASE WHEN i <= :n THEN 'deleted' ELSE 'ready' END,
            repeat('sample body ', 200),
            CASE WHEN i <= :n + 1 THEN now() - interval '40 days' END,
            CASE WHEN i <= :n THEN now() - interval '1 day'
                 WHEN i = :n + 1 THEN now() + interval '1 day' END
        FROM generate_series(1, :n + 2) AS i
    """),
        {"n": documents},
    )
    session.execute(
        text("""
        INSERT INTO chunks (id, document_id, "index", start, "end", text, text_hash)
        SELECT gen_random_uuid(), d.id, i - 1, (i - 1) * 100, i * 100, repeat('content ', 12), md5(i::text)
        FROM documents AS d CROSS JOIN generate_series(1, :chunks) AS i
    """),
        {"chunks": chunks},
    )
    session.execute(
        text("""
        INSERT INTO library_documents (id, library_id, document_id)
        SELECT gen_random_uuid(), libraries.id, documents.id FROM libraries CROSS JOIN documents
    """)
    )
    session.commit()


DELETE_BATCH = text("""
    WITH expired AS (
        SELECT id FROM documents
        WHERE deleted_at IS NOT NULL AND restore_until <= :cutoff
        ORDER BY restore_until, id
        LIMIT :batch_size
    )
    DELETE FROM documents USING expired
    WHERE documents.id = expired.id
    RETURNING documents.id AS document_id, documents.filename, documents.content_hash
""")


def purge_batched(session: Session, batch_size: int) -> dict:
    cutoff = datetime.now(UTC)
    receipt = []
    while True:
        rows = session.execute(DELETE_BATCH, {"cutoff": cutoff, "batch_size": batch_size}).mappings().all()
        receipt.extend({**row, "document_id": str(row["document_id"])} for row in rows)
        session.commit()
        if len(rows) < batch_size:
            return {"purged": len(receipt), "receipt": receipt}


def measure(session: Session, purge: Callable, documents: int, chunks: int, *, memory=False):
    seed(session, documents, chunks)
    statements = 0
    bind = session.get_bind()

    def count_statement(*_args):
        nonlocal statements
        statements += 1

    event.listen(bind, "before_cursor_execute", count_statement)
    if memory:
        tracemalloc.start()
    started = perf_counter()
    try:
        result = purge(session)
        elapsed = perf_counter() - started
        peak = tracemalloc.get_traced_memory()[1] if memory else 0
    finally:
        if memory:
            tracemalloc.stop()
        event.remove(bind, "before_cursor_execute", count_statement)
    if result["purged"] != documents or len({row["document_id"] for row in result["receipt"]}) != documents:
        raise RuntimeError("删除回执与测试数据不一致")
    remaining = session.execute(text("SELECT filename FROM documents ORDER BY filename")).scalars().all()
    if set(remaining) != {f"benchmark-{documents + 1}", f"benchmark-{documents + 2}"}:
        raise RuntimeError("未到期文档或有效文档的保留结果不正确")
    for table, expected in (("chunks", chunks * 2), ("library_documents", 2)):
        if session.scalar(text(f"SELECT count(*) FROM {table}")) != expected:
            raise RuntimeError(f"{table} 的级联删除结果不正确")
    session.commit()
    return elapsed, statements, peak


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documents", type=int, default=1000, help="每轮到期文档数")
    parser.add_argument("--chunks", type=int, default=8, help="每篇文档的分块数")
    parser.add_argument("--batch-size", type=int, default=200, help="每个 SQL 删除事务的文档上限")
    parser.add_argument("--repeats", type=int, default=3, help="每种方式的计时次数")
    args = parser.parse_args()
    if min(args.documents, args.chunks, args.batch_size, args.repeats) < 1:
        parser.error("参数均须大于 0")

    sys.path.insert(0, str(ROOT / "src"))
    with isolated_postgres() as url:
        os.environ["DATABASE_URL"] = url
        os.environ["APP_ENV"] = "test"
        from wenmo.references.documents import purge_expired

        engine = create_engine(url)
        with Session(engine) as session:
            methods = [("现有 ORM", purge_expired), ("批量 SQL", lambda db: purge_batched(db, args.batch_size))]
            timings = {name: [] for name, _ in methods}
            for index in range(args.repeats):
                order = methods if index % 2 == 0 else reversed(methods)
                for name, purge in order:
                    timings[name].append(measure(session, purge, args.documents, args.chunks))
            print(f"每轮 {args.documents} 篇到期文档 × {args.chunks} 个分块，SQL 批大小 {args.batch_size}")
            print("方式\t耗时中位数 (s)\tSQL 执行次数\tPython 峰值分配 (MiB)")
            for name, purge in methods:
                _, _, peak = measure(session, purge, args.documents, args.chunks, memory=True)
                samples = timings[name]
                print(
                    f"{name}\t{median(s[0] for s in samples):.3f}\t{median(s[1] for s in samples):g}\t{peak / 2**20:.2f}"
                )
        engine.dispose()


if __name__ == "__main__":
    main()
