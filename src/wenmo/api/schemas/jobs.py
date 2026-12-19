"""后台任务响应模型。"""

from __future__ import annotations

from pydantic import BaseModel

from wenmo.jobs.views import JobOut as JobOut


class JobListOut(BaseModel):
    jobs: list[JobOut]
