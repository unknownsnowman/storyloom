"""授权快照的纯逻辑用例（不需要数据库）。

覆盖 W1「本轮授权」「高风险确认独立生效」的判定：
档位权限（plan/build/review）与写授权（requires_write）是**两条独立判断**，
任一不过就拒；拒绝理由要能说清是哪一条。
"""

from __future__ import annotations

import pytest

from wenmo.agent.authorization import (
    REASON_INTENT,
    REASON_PERMISSION,
    allowed_tool_specs,
    build_authorization,
    ensure_tool_allowed,
)
from wenmo.agent.intent import Intent, parse_intent
from wenmo.agent.tools.builtin import builtin_tools
from wenmo.agent.tools.registry import assemble_registry
from wenmo.agent.tools.spec import Access, DisplayKind, DisplaySpec, PermissionLevel, ToolSpec, allow_all
from wenmo.core.errors import ApiError

ALL_TOOLS = (
    "novel_get_context",
    "chapter_read",
    "asset_search",
    "reference_search", "web_search",
    "candidate_list",
    "chapter_propose",
    "candidate_apply",
    "book_analysis_submit",
    "book_analysis_status",
    "book_analysis_results",
    "selection_read", "document_read", "document_propose",
)
WRITE_TOOLS = ("chapter_propose", "candidate_apply")
TOOLS_WITHOUT_CHAPTER_WRITE = tuple(name for name in ALL_TOOLS if name not in WRITE_TOOLS)


def tools_by_name() -> dict[str, ToolSpec]:
    return {tool.name: tool for tool in builtin_tools()}


def auth_for(utterance: str):
    return build_authorization(parse_intent(utterance), builtin_tools())


def test_write_intent_grants_everything() -> None:
    auth = auth_for("帮我写第三章，主角走进雨夜")
    assert auth.intent is Intent.write_content
    assert auth.grants["write_content"] is True
    assert auth.allowed_tools == ALL_TOOLS
    assert auth.denied_tools == ()


def test_discuss_intent_denies_write_with_intent_reason() -> None:
    auth = auth_for("第三章写得怎么样？")
    assert auth.intent is Intent.discuss
    assert auth.grants["write_content"] is False
    assert auth.allowed_tools == TOOLS_WITHOUT_CHAPTER_WRITE
    assert [(item.tool, item.reason) for item in auth.denied_tools] == [(name, REASON_INTENT) for name in WRITE_TOOLS]


def test_structure_intent_does_not_grant_content_write() -> None:
    """改结构 ≠ 改正文：候选工具仍然被拒。"""
    auth = auth_for("在第二卷后面加一章")
    assert auth.intent is Intent.edit_structure
    assert auth.grants["edit_structure"] is True
    by_name = tools_by_name()
    for name in WRITE_TOOLS:
        assert auth.denial_reason(by_name[name]) == REASON_INTENT


def test_plan_only_intent_does_not_grant_write() -> None:
    auth = auth_for("只要方案，先别写正文")
    assert auth.intent is Intent.plan_only
    assert auth.tier is PermissionLevel.plan
    by_name = tools_by_name()
    assert auth.denial_reason(by_name["chapter_propose"]) == REASON_INTENT


def test_edit_intent_grants_write() -> None:
    """作者看完候选说"就按这个写"——属于改正文，必须授予写。"""
    auth = auth_for("就按这个写进去")
    assert auth.intent is Intent.edit_content
    assert auth.grants["write_content"] is True
    assert auth.allowed_tools == ALL_TOOLS


def test_ensure_tool_allowed_raises_403_with_context() -> None:
    auth = auth_for("这一章写得怎么样？")
    with pytest.raises(ApiError) as info:
        ensure_tool_allowed(auth, tools_by_name()["chapter_propose"])
    error = info.value
    assert error.status_code == 403
    assert error.code == "NOT_AUTHORIZED_FOR_TASK"
    assert error.context == {"tool": "chapter_propose", "intent": "discuss", "reason": REASON_INTENT}


def test_allowed_tool_specs_filters_for_model() -> None:
    auth = auth_for("评价一下这段描写")
    names = [tool.name for tool in allowed_tool_specs(auth, builtin_tools())]
    assert names == list(TOOLS_WITHOUT_CHAPTER_WRITE)


def test_permission_level_deny_is_independent_from_write_grant() -> None:
    """写授权给了，但档位 deny 仍然要拒（两条判断独立）。"""

    def _noop(ctx: object, args: object) -> None:
        return None

    review_denied = ToolSpec(
        name="dangerous_tool",
        title="假装高危",
        description="用于验证档位拒绝与写授权是两条独立判断。",
        parameters={"type": "object", "properties": {}},
        permission={
            PermissionLevel.plan: Access.allow,
            PermissionLevel.build: Access.deny,
            PermissionLevel.review: Access.deny,
        },
        display=DisplaySpec(kind=DisplayKind.detail, label="高危", target="chapter", show_fields=("x",)),
        requires_write=True,
        handler=_noop,  # type: ignore[arg-type]
    )
    auth = build_authorization(parse_intent("帮我写第三章"), [review_denied])
    assert auth.grants["write_content"] is True
    assert auth.denial_reason(review_denied) == REASON_PERMISSION


def test_confirm_flag_is_independent_of_authorization() -> None:
    """`always_confirm` 是工具属性，不因为授权通过就跳过确认。"""
    registry = assemble_registry()
    apply_tool = registry.get("candidate_apply")
    propose_tool = registry.get("chapter_propose")
    assert apply_tool is not None and propose_tool is not None
    assert apply_tool.always_confirm is True
    assert propose_tool.always_confirm is False
    assert set(apply_tool.permission) == set(allow_all())


def test_tools_have_expected_permission_shape() -> None:
    by_name = tools_by_name()
    assert list(by_name) == list(ALL_TOOLS)
    for name in TOOLS_WITHOUT_CHAPTER_WRITE:
        assert by_name[name].requires_write is False
    assert by_name["book_analysis_submit"].always_confirm is True
    for name in WRITE_TOOLS:
        assert by_name[name].requires_write is True
        assert by_name[name].permission[PermissionLevel.review] is Access.deny
