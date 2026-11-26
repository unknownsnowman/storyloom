"""工具契约（B3 三级权限 / B4 展示契约）。

每个工具必须声明：

- `parameters`：JSON Schema（模型按它填 args）
- `permission`：`plan / build / review` 三档权限矩阵（缺任何一档都不合法）
- `display`：**展示契约**——UI 上长什么样。缺失或残缺则**启动即失败**（V-26）
- `requires_write`：是否需要 B1 的"写正文/改正文"授权（V-17 靠它拒绝）
- `always_confirm`：高危工具，执行前必须用户确认（B3，M5 用）

`ToolResult` 是工具的统一返回：`ok / summary / display / failure_code`（V-31 的 `tool.result` 直接用它）。
`display` 是**给界面看的**精简载荷（如正文只给 preview），`data` 是给模型/后续步骤的完整载荷。
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from sqlalchemy.orm import Session


class PermissionLevel(StrEnum):
    """B3：工具三级权限的三档。"""

    plan = "plan"
    build = "build"
    review = "review"


class Access(StrEnum):
    allow = "allow"
    deny = "deny"


ALL_LEVELS: tuple[PermissionLevel, ...] = (PermissionLevel.plan, PermissionLevel.build, PermissionLevel.review)


class DisplayKind(StrEnum):
    """B4：界面展示形态。M6 前端按这个分支渲染。"""

    detail = "detail"  # 详情卡：标题 + 关键字段 + 预览
    list = "list"  # 列表/目录
    diff = "diff"  # 变更：写入前后的差异概要


@dataclass(frozen=True)
class DisplaySpec:
    """展示契约。`show_fields` 是"卡片上必须出现的字段名"。"""

    kind: DisplayKind
    label: str
    target: str
    show_fields: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolContext:
    """工具执行上下文。`session` 由调用方（运行循环）提供并负责事务。

    - `chapter_id`：作者正在浏览的章（只影响"没给参数时读哪一章"）
    - `target_chapter_id` / `target_base_revision`：本次运行**冻结**的写入目标与修订号
      （候选必须绑在这个基础上，"并发修改不能被旧候选覆盖"由此成立）
    """

    session: Session
    user_id: str
    project_id: uuid.UUID | None = None
    chapter_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    target_chapter_id: uuid.UUID | None = None
    target_base_revision: int | None = None


@dataclass(frozen=True)
class ToolResult:
    """工具统一返回。`display` 必须与工具的 `DisplaySpec.kind` 对应。"""

    ok: bool
    summary: str
    display: dict[str, Any]
    failure_code: str | None = None
    data: dict[str, Any] = field(default_factory=dict)


ToolHandler = Callable[[ToolContext, Mapping[str, Any]], ToolResult]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    title: str
    description: str
    parameters: dict[str, Any]
    permission: dict[PermissionLevel, Access]
    display: DisplaySpec | None = None
    requires_write: bool = False
    always_confirm: bool = False
    handler: ToolHandler | None = None


def allow_all() -> dict[PermissionLevel, Access]:
    return {level: Access.allow for level in ALL_LEVELS}


def validate_tool(tool: ToolSpec) -> list[str]:
    """返回契约问题清单（空 = 合法）。一次性把问题都报出来，便于修。"""
    problems: list[str] = []

    if not tool.name or not tool.name.replace("_", "").isalnum() or not tool.name[0].islower():
        problems.append(f"name 必须是 snake_case：{tool.name!r}")
    if not tool.title.strip():
        problems.append("title 不能为空")
    if len(tool.description.strip()) < 8:
        problems.append("description 太短（至少 8 字，模型要靠它判断何时调用）")

    parameters = tool.parameters
    if not isinstance(parameters, dict) or parameters.get("type") != "object":
        problems.append('parameters 必须是 type="object" 的 JSON Schema')
    elif not isinstance(parameters.get("properties"), dict):
        problems.append("parameters.properties 必须是对象")

    missing_levels = [level.value for level in ALL_LEVELS if level not in tool.permission]
    if missing_levels:
        problems.append(f"permission 缺少档位：{missing_levels}")

    display = tool.display
    if display is None:
        problems.append("缺少展示契约 display（V-26：工具必须有界面形态）")
    else:
        if not isinstance(display.kind, DisplayKind):
            problems.append(f"display.kind 非法：{display.kind!r}")
        if not display.label.strip():
            problems.append("display.label 不能为空")
        if not display.target.strip():
            problems.append("display.target 不能为空")
        if not display.show_fields:
            problems.append("display.show_fields 不能为空（卡片要展示哪些字段）")

    if tool.handler is None:
        problems.append("缺少 handler：工具必须能执行")

    return problems


def iter_problem_messages(tools: Iterable[ToolSpec]) -> list[str]:
    messages: list[str] = []
    for tool in tools:
        for problem in validate_tool(tool):
            messages.append(f"[{tool.name or '<unnamed>'}] {problem}")
    return messages


__all__ = [
    "ALL_LEVELS",
    "Access",
    "DisplayKind",
    "DisplaySpec",
    "PermissionLevel",
    "ToolContext",
    "ToolHandler",
    "ToolResult",
    "ToolSpec",
    "allow_all",
    "iter_problem_messages",
    "validate_tool",
]
