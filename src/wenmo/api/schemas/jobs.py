"""后台任务响应模型。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class JobOut(BaseModel):
    id: str
    kind: str
    status: str
    stage: str
    attempts: int
    max_attempts: int
    project_id: str | None
    target_type: str
    target_id: str
    last_error: str
    result: dict[str, Any] | None = None
    retryable: bool
    created_at: str
    started_at: str | None = None
    ended_at: str | None = None


class JobListOut(BaseModel):
    jobs: list[JobOut]
