"""模型调用策略：作品「仅本地模型」在**发出请求之前**拦住外部端点（W2 / M2）。

抽出这个函数是因为现在有三处要发模型请求（Agent 循环、事实抽取、故事线归档），
每处都自己判一遍迟早会漂移；判定规则只在这里写一次。
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import local_only_policy
from wenmo.models.credentials import ResolvedModel
from wenmo.storage.models.writing import Project


def enforce_local_only(
    session: Session, *, project_id: uuid.UUID | None, model: ResolvedModel, tool: str = "chat_completion"
) -> None:
    """作品的「仅本地模型」为真时，只允许 `protocol=local` 的端点。

    私网与环回地址本身由 SSRF 分级放行，所以"本地 Ollama / vLLM"照样能用；
    这里拦的是真正出网的调用（openai 等）。
    """
    if project_id is None:
        return
    local_only = session.scalars(select(Project.local_only).where(Project.id == project_id)).first()
    if local_only and model.protocol.value != "local":
        raise local_only_policy(tool=tool)


__all__ = ["enforce_local_only"]
