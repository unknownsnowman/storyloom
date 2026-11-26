"""B1 意图 → B3 三级权限 → 本次 run 的授权快照（V-17 / V-32）。

`RunAuthorization` 是**可审计的授权凭据**：run 开始时算一次，序列化进
`agent_runs.authorization`，之后每一次工具调用都拿它判定，
即使以后意图规则改了也能回看"当时为什么允许/拒绝"。

判定顺序（两者都通过才允许）：

1. **档位权限**：工具在本次 intent 对应的档位（plan/build/review）必须是 allow
2. **写授权**：声明了 `requires_write` 的工具，必须是"写正文/改正文"意图

所以"第三章写得怎么样？"（discuss → review 档）里的 `chapter_write` 会同时
踩到两条拒绝理由；这里先报档位/授权中更具体的那条（`intent_not_granted`）。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from wenmo.agent.intent import Intent, IntentResult
from wenmo.agent.tools.spec import Access, PermissionLevel, ToolSpec
from wenmo.core.errors import not_authorized_for_task

AUTH_VERSION = 1

# 意图 → 本次 run 的操作档位
INTENT_TIER: dict[Intent, PermissionLevel] = {
    Intent.write_content: PermissionLevel.build,
    Intent.edit_content: PermissionLevel.build,
    Intent.edit_structure: PermissionLevel.build,
    Intent.plan_only: PermissionLevel.plan,
    Intent.discuss: PermissionLevel.review,
}

# 只有这两个意图授予"写正文"
CONTENT_WRITE_INTENTS = frozenset({Intent.write_content, Intent.edit_content})
STRUCTURE_WRITE_INTENTS = frozenset({Intent.edit_structure})

REASON_PERMISSION = "tool_permission_denied"
REASON_INTENT = "intent_not_granted"


@dataclass(frozen=True)
class DeniedTool:
    tool: str
    reason: str


@dataclass(frozen=True)
class RunAuthorization:
    intent: Intent
    tier: PermissionLevel
    grants: dict[str, bool]
    allowed_tools: tuple[str, ...]
    denied_tools: tuple[DeniedTool, ...]
    confirmed: bool = True

    def denial_reason(self, tool: ToolSpec) -> str | None:
        """返回拒绝理由；None 表示允许。"""
        if tool.name in self.allowed_tools:
            return None
        for denied in self.denied_tools:
            if denied.tool == tool.name:
                return denied.reason
        return REASON_INTENT

    def allows(self, tool: ToolSpec) -> bool:
        return self.denial_reason(tool) is None

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": AUTH_VERSION,
            "intent": self.intent.value,
            "tier": self.tier.value,
            "confirmed": self.confirmed,
            "grants": dict(self.grants),
            "allowed_tools": list(self.allowed_tools),
            "denied_tools": [{"tool": item.tool, "reason": item.reason} for item in self.denied_tools],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunAuthorization:
        grants_raw = data.get("grants") or {}
        denied_raw = data.get("denied_tools") or []
        return cls(
            intent=Intent(data["intent"]),
            tier=PermissionLevel(data["tier"]),
            grants={str(key): bool(value) for key, value in grants_raw.items()},
            allowed_tools=tuple(str(name) for name in (data.get("allowed_tools") or [])),
            denied_tools=tuple(DeniedTool(tool=str(item["tool"]), reason=str(item["reason"])) for item in denied_raw),
            confirmed=bool(data.get("confirmed", True)),
        )


def build_authorization(intent: IntentResult, tools: Iterable[ToolSpec]) -> RunAuthorization:
    """把意图解析结果 + 工具清单，算成本次 run 的授权快照。"""
    tier = INTENT_TIER[intent.intent]
    grants = {
        "write_content": intent.intent in CONTENT_WRITE_INTENTS,
        "edit_structure": intent.intent in STRUCTURE_WRITE_INTENTS,
    }

    allowed: list[str] = []
    denied: list[DeniedTool] = []
    for tool in tools:
        reason = _denial_reason(tool, tier=tier, grants=grants)
        if reason is None:
            allowed.append(tool.name)
        else:
            denied.append(DeniedTool(tool=tool.name, reason=reason))

    return RunAuthorization(
        intent=intent.intent,
        tier=tier,
        grants=grants,
        allowed_tools=tuple(allowed),
        denied_tools=tuple(denied),
        confirmed=intent.confirmed,
    )


def _denial_reason(tool: ToolSpec, *, tier: PermissionLevel, grants: dict[str, bool]) -> str | None:
    # 写授权更具体，优先报它（V-17 的说明就是"本次未授予写正文"）
    if tool.requires_write and not grants["write_content"]:
        return REASON_INTENT
    if tool.permission.get(tier) is not Access.allow:
        return REASON_PERMISSION
    return None


def ensure_tool_allowed(authorization: RunAuthorization, tool: ToolSpec) -> None:
    """工具执行前的服务端闸门：拒绝 → 403 `NOT_AUTHORIZED_FOR_TASK`。

    M5 的派发器必须**在真正执行前**调用它——即使工具出现在给模型的 tools 列表里，
    未授权也一律拒绝（V-17）。
    """
    reason = authorization.denial_reason(tool)
    if reason is None:
        return
    raise not_authorized_for_task(tool=tool.name, intent=authorization.intent.value, reason=reason)


def allowed_tool_specs(authorization: RunAuthorization, tools: Iterable[ToolSpec]) -> list[ToolSpec]:
    """本次 run 可以暴露给模型的工具（M5 组 tools 列表时用这个，别直接用全量）。"""
    return [tool for tool in tools if authorization.allows(tool)]


__all__ = [
    "AUTH_VERSION",
    "CONTENT_WRITE_INTENTS",
    "INTENT_TIER",
    "REASON_INTENT",
    "REASON_PERMISSION",
    "STRUCTURE_WRITE_INTENTS",
    "DeniedTool",
    "RunAuthorization",
    "allowed_tool_specs",
    "build_authorization",
    "ensure_tool_allowed",
]
