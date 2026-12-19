"""工具契约与启动期校验（V-26）。

两件事必须成立：

1. `validate_tool` 能指出每一类契约残缺（展示契约 / 权限档位 / 参数 schema / handler …）
2. **应用启动**时就会校验：往注册表塞一个缺展示契约的工具，`import wenmo.api.app` 直接失败
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from wenmo.agent.tools.builtin import builtin_tools
from wenmo.agent.tools.registry import ToolContractError, ToolRegistry, assemble_registry
from wenmo.agent.tools.spec import (
    Access,
    DisplayKind,
    DisplaySpec,
    PermissionLevel,
    validate_tool,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SRC_ROOT = PROJECT_ROOT / "src"
BASE = builtin_tools()[0]


def test_builtin_tools_satisfy_contract() -> None:
    registry = assemble_registry()
    assert registry.names() == [
        "novel_get_context",
        "chapter_read",
        "asset_search",
        "reference_search",
        "web_search",
        "candidate_list",
        "chapter_propose",
        "candidate_apply",
        "book_analysis_submit",
        "book_analysis_status",
        "book_analysis_results",
        "selection_read", "document_read", "document_propose",
    ]
    for tool in registry.all():
        assert validate_tool(tool) == [], tool.name


def test_write_tools_declare_write_grant() -> None:
    """写类工具必须声明"需要写授权"；其中应用候选是高危动作，执行前还要确认。"""
    registry = assemble_registry()
    propose = registry.get("chapter_propose")
    apply_tool = registry.get("candidate_apply")
    assert propose is not None and apply_tool is not None
    for tool in (propose, apply_tool):
        assert tool.requires_write is True
        assert tool.permission[PermissionLevel.review] is Access.deny
        assert tool.display is not None
        assert tool.display.kind is DisplayKind.diff
    # 提议只是生成候选（不写正文）→ 不需要确认；应用候选会改正文 → 必须确认
    assert propose.always_confirm is False
    assert apply_tool.always_confirm is True


@pytest.mark.parametrize(
    ("mutator", "expected_fragment"),
    [
        (lambda tool: replace(tool, display=None), "展示契约"),
        (
            lambda tool: replace(
                tool, display=DisplaySpec(kind=DisplayKind.detail, label="", target="chapter", show_fields=("a",))
            ),
            "display.label",
        ),
        (
            lambda tool: replace(
                tool, display=DisplaySpec(kind=DisplayKind.detail, label="x", target="chapter", show_fields=())
            ),
            "show_fields",
        ),
        (lambda tool: replace(tool, permission={PermissionLevel.plan: Access.allow}), "permission"),
        (lambda tool: replace(tool, parameters={"type": "array"}), "parameters"),
        (lambda tool: replace(tool, handler=None), "handler"),
        (lambda tool: replace(tool, description="短"), "description"),
        (lambda tool: replace(tool, title="   "), "title"),
        (lambda tool: replace(tool, name="Bad-Name"), "snake_case"),
    ],
)
def test_validate_tool_reports_problem(mutator, expected_fragment: str) -> None:  # type: ignore[no-untyped-def]
    problems = "\n".join(validate_tool(mutator(BASE)))
    assert expected_fragment in problems, problems


def test_registry_rejects_broken_tool_immediately() -> None:
    registry = ToolRegistry()
    with pytest.raises(ToolContractError) as excinfo:
        registry.register(replace(BASE, display=None))
    assert "展示契约" in str(excinfo.value)


def test_registry_rejects_duplicate_name() -> None:
    registry = ToolRegistry()
    registry.register(BASE)
    with pytest.raises(ToolContractError) as excinfo:
        registry.register(BASE)
    assert "重名" in str(excinfo.value)


def test_assemble_registry_reports_all_problems() -> None:
    broken = [replace(BASE, display=None), replace(BASE, name="other_tool", handler=None)]
    with pytest.raises(ToolContractError) as excinfo:
        assemble_registry(broken)
    message = str(excinfo.value)
    assert "展示契约" in message and "handler" in message


STARTUP_PROBE = """
import dataclasses

import wenmo.agent.tools.builtin as builtin

_original = builtin.builtin_tools


def _broken_tools():
    tools = _original()
    tools[0] = dataclasses.replace(tools[0], display=None)
    return tools


builtin.builtin_tools = _broken_tools
import wenmo.api.app  # noqa: F401  —— 期望在这里就失败
print("SHOULD_NOT_REACH_HERE")
"""


@pytest.mark.acceptance
def test_v26_missing_display_blocks_startup() -> None:
    """V-26：工具缺展示契约 → **应用启动时**直接报错（真的起一个子进程验证）。"""
    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONPATH": str(SRC_ROOT),
    }
    proc = subprocess.run(
        [sys.executable, "-c", STARTUP_PROBE],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode != 0, f"缺展示契约时启动必须失败，实际退出码 {proc.returncode}：{combined}"
    assert "展示契约" in combined, combined
    assert "ToolContractError" in combined, combined
    assert "SHOULD_NOT_REACH_HERE" not in combined, "启动居然成功了，V-26 未生效"
