"""`/api` 路由装配。

资源分组与规格 §2 的"数据与运行边界"一一对应：
写作（作品/卷/章/修订/候选）、模型设置、Agent 运行、后台任务。
"""

from __future__ import annotations

from fastapi import APIRouter

from wenmo.api.routes import agent, books, jobs, memory, references, settings, storyline, usage, writing

api_router = APIRouter(prefix="/api")
api_router.include_router(writing.router)
api_router.include_router(books.router)
api_router.include_router(settings.router)
api_router.include_router(agent.router)
api_router.include_router(memory.router)
api_router.include_router(references.router)
api_router.include_router(storyline.router)
api_router.include_router(jobs.router)
api_router.include_router(usage.router)

__all__ = ["api_router"]
