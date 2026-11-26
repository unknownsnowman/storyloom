"""工具注册表（B4 的"启动即校验"落点，V-26）。

`assemble_registry()` 在 `wenmo.api.app` 的**导入期**被调用：
任何工具缺展示契约、缺权限档位、缺 handler，都会让应用**起不来**，
而不是等到某次对话里 UI 渲染不出来才发现。
"""

from __future__ import annotations

from collections.abc import Iterable

from wenmo.agent.tools.spec import ToolSpec, validate_tool


class ToolContractError(RuntimeError):
    """工具契约不满足：应用启动阶段直接失败（V-26）。"""


class ToolRegistry:
    """按名字索引的工具表。顺序即注册顺序（传给模型时保持稳定）。"""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, tool: ToolSpec) -> None:
        if tool.name in self._tools:
            raise ToolContractError(f"工具重名：{tool.name}")
        problems = validate_tool(tool)
        if problems:
            detail = "；".join(problems)
            raise ToolContractError(f"工具契约不合法（{tool.name or '<unnamed>'}）：{detail}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def all(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def names(self) -> list[str]:
        return list(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)


def assemble_registry(tools: Iterable[ToolSpec] | None = None) -> ToolRegistry:
    """装配注册表。`tools` 为空时用内置的三个工具。"""
    if tools is None:
        from wenmo.agent.tools.builtin import builtin_tools

        tools = builtin_tools()

    registry = ToolRegistry()
    problems: list[str] = []
    for tool in tools:
        try:
            registry.register(tool)
        except ToolContractError as exc:
            problems.append(str(exc))
    if problems:
        raise ToolContractError("工具注册失败（应用拒绝启动，V-26）：\n  - " + "\n  - ".join(problems))
    return registry


__all__ = ["ToolContractError", "ToolRegistry", "assemble_registry"]
