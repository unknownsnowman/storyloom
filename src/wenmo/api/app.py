"""应用入口：`uvicorn wenmo.api.app:app`（或 `python -m wenmo.api`）。

三条"启动即失败"的硬约束（都是有意为之）：

1. 导入 `wenmo.core.config` 即实例化 Settings → 缺 `SECRET_ENCRYPTION_KEY` 启动失败
2. `assemble_registry()` 在导入期校验工具契约 → 任何工具缺展示契约启动失败
3. 服务是**唯一写入入口**：桌面端与 HTTP 端共用同一套服务层（不做双份实现）

启动时还会做一次**中断核对**：上一进程留下的未结束 run 一律标 `interrupted`，
避免界面显示"永远在生成中"（W2）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from wenmo import __version__
from wenmo.agent import runs as run_service
from wenmo.agent.tools.registry import assemble_registry
from wenmo.api.errors import register_error_handlers
from wenmo.api.router import api_router
from wenmo.core.config import settings
from wenmo.jobs import scheduler
from wenmo.jobs.handlers import HANDLERS
from wenmo.storage.session import SessionLocal

# 启动期校验工具注册表；缺展示契约 / 权限档位 / handler 都会让进程起不来
tool_registry = assemble_registry()

# 后台任务 worker（W0 只有占位 handler；W3/W4 注册真实现）
job_worker = scheduler.JobWorker(HANDLERS)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    with SessionLocal() as session:
        interrupted = run_service.reconcile_interrupted_runs(session)
    if interrupted:
        import logging

        logging.getLogger(__name__).warning("%d 个未结束的运行已标记为 interrupted", interrupted)
    if settings.jobs_autostart:
        job_worker.start()
    try:
        yield
    finally:
        job_worker.stop()


def create_app() -> FastAPI:
    application = FastAPI(title="文墨 WenMo", version=__version__, lifespan=lifespan)
    application.state.tool_registry = tool_registry
    application.state.job_worker = job_worker
    register_error_handlers(application)
    application.include_router(api_router)
    return application


app = create_app()


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """就绪探针：不碰数据库，只证明进程与配置已加载。"""
    return {"status": "ok", "version": __version__, "env": settings.app_env.value}


__all__ = ["app", "create_app", "job_worker", "tool_registry"]
