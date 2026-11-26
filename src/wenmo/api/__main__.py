"""`python -m wenmo.api`：以开发默认端口起 HTTP 服务。

桌面端通过 HTTP 提交命令、通过 SSE 接收过程，因此服务必须先起来。
"""

from __future__ import annotations

import argparse

import uvicorn


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m wenmo.api", description="起文墨 HTTP 服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8760)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args(argv)
    uvicorn.run("wenmo.api.app:app", host=args.host, port=args.port, reload=args.reload, log_level="info")
    return 0


if __name__ == "__main__":  # pragma: no cover - 手工启动路径
    raise SystemExit(main())
