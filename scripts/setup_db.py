"""一次性运维脚本：给 `wenmo` 库装扩展（pgvector / pg_trgm）。

迁移里不建扩展：生产环境常常由 DBA 统一安装，应用账号不一定有权限。
部署时跑一次即可（幂等）：

    .venv\\Scripts\\python.exe scripts\\setup_db.py
"""

from __future__ import annotations

import argparse

import psycopg

from wenmo.core.config import settings

EXTENSIONS = ("pg_trgm", "vector")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="装数据库扩展并打印表清单")
    parser.add_argument("--url", default=None, help="覆盖 DATABASE_URL（默认取 .env）")
    args = parser.parse_args(argv)

    url = args.url or settings.database_url
    with psycopg.connect(url.replace("postgresql+psycopg://", "postgresql://"), autocommit=True) as conn:
        for extension in EXTENSIONS:
            try:
                conn.execute(f"create extension if not exists {extension}")
                print(f"ok: {extension}")
            except psycopg.Error as exc:
                # vector 可能没装：W3 不需要它，W4 才用
                print(f"skip: {extension}（{type(exc).__name__}）")
        rows = conn.execute("select extname from pg_extension order by 1").fetchall()
        print("extensions:", [row[0] for row in rows])
        tables = conn.execute("select tablename from pg_tables where schemaname='public' order by 1").fetchall()
        print("tables:", len(tables))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
