"""内置工具（W1：只读 + 提议改稿；高风险操作需确认）。

| 工具 | 权限 | 展示 | 说明 |
|---|---|---|---|
| `novel_get_context` | 三档 allow | list | 读作品与章节目录 |
| `chapter_read` | 三档 allow | detail | 读章节正文（可截断） |
| `candidate_list` | 三档 allow | list | 看这一章已有的改稿候选 |
| `chapter_propose` | plan/build allow、review deny | diff | **生成改稿候选**（不写正文，必须经写授权） |
| `candidate_apply` | 同上 | diff | 应用候选 → 落成新修订；`always_confirm`（高风险确认独立生效） |

为什么不给模型"直接写正文"的工具：正文的每一次变化都必须是作者确认过的
不可变修订。模型只能**提议**，确认是人的动作（也可以在对话里说"就按这个写"，
由 `candidate_apply` + 确认按钮完成，路径仍然是同一套校验）。
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import select

from wenmo.agent.tools.spec import (
    Access,
    DisplayKind,
    DisplaySpec,
    PermissionLevel,
    ToolContext,
    ToolResult,
    ToolSpec,
    allow_all,
)
from wenmo.storage.models.writing import Chapter
from wenmo.writing import candidates as candidate_service
from wenmo.writing import structure

# review 档是"只讨论/只评价"，不允许改正文；plan 与 build 允许
WRITE_PERMISSION: dict[PermissionLevel, Access] = {
    PermissionLevel.plan: Access.allow,
    PermissionLevel.build: Access.allow,
    PermissionLevel.review: Access.deny,
}

PREVIEW_CHARS = 280


class ToolArgumentError(Exception):
    """工具参数不合法（循环会把它转成 `tool.result.ok=false`）。"""


def _require_uuid(args: Mapping[str, Any], key: str, *, ctx_value: uuid.UUID | None) -> uuid.UUID:
    raw = args.get(key) or ctx_value
    if raw is None:
        raise ToolArgumentError(f"缺少 {key}（参数与会话上下文都没有）")
    if isinstance(raw, uuid.UUID):
        return raw
    try:
        return uuid.UUID(str(raw))
    except ValueError as exc:
        raise ToolArgumentError(f"{key} 不是合法 UUID：{raw!r}") from exc


def _optional_int(raw: Any, *, key: str, allow_zero: bool = False, minimum: int | None = None) -> int | None:
    """把模型给的数字/字符串转成整数；`None` 表示"没给"。"""
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        raise ToolArgumentError(f"{key} 必须是整数")
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ToolArgumentError(f"{key} 必须是整数：{raw!r}") from exc
    floor = minimum if minimum is not None else (0 if allow_zero else 1)
    if value < floor:
        raise ToolArgumentError(f"{key} 必须 ≥ {floor}")
    return value


def _resolve_base_revision(ctx: ToolContext, chapter: Chapter) -> int:
    """候选绑定的基础修订：冻结目标优先，其它章用当前修订。"""
    if (
        ctx.target_chapter_id is not None
        and chapter.id == ctx.target_chapter_id
        and ctx.target_base_revision is not None
    ):
        return ctx.target_base_revision
    return chapter.current_revision


# ---------------------------------------------------------------- 只读


def novel_get_context(ctx: ToolContext, args: Mapping[str, Any]) -> ToolResult:
    project_id = _require_uuid(args, "project_id", ctx_value=ctx.project_id)
    tree = structure.project_tree(ctx.session, project_id)

    volumes = [
        {
            "volume_id": str(volume.id),
            "title": volume.title,
            "order_index": volume.order_index,
            "chapters": [
                {
                    "chapter_id": str(node.chapter.id),
                    "title": node.chapter.title,
                    "order_index": node.chapter.order_index,
                    "global_index": node.chapter.global_index,
                    "status": node.chapter.status,
                    "word_count": node.word_count,
                    "current_revision": node.chapter.current_revision,
                }
                for node in tree.chapters_by_volume.get(volume.id, [])
            ],
        }
        for volume in tree.volumes
    ]
    summary = f"《{tree.project.title}》：{len(volumes)} 卷 / {tree.chapter_count} 章，共 {tree.total_word_count} 字"
    return ToolResult(
        ok=True,
        summary=summary,
        display={
            "kind": DisplayKind.list.value,
            "label": "作品目录",
            "title": tree.project.title,
            "chapters": tree.chapter_count,
            "words": tree.total_word_count,
        },
        data={
            "project_id": str(tree.project.id),
            "title": tree.project.title,
            "chapter_count": tree.chapter_count,
            "total_word_count": tree.total_word_count,
            "volumes": volumes,
        },
    )


def chapter_read(ctx: ToolContext, args: Mapping[str, Any]) -> ToolResult:
    chapter_id = _require_uuid(args, "chapter_id", ctx_value=ctx.chapter_id)
    node = structure.get_chapter_node(ctx.session, chapter_id)

    content = node.content
    max_chars = _optional_int(args.get("max_chars"), key="max_chars")
    truncated = max_chars is not None and len(content) > max_chars
    if max_chars is not None and truncated:
        content = content[:max_chars]

    summary = f"读取《{node.chapter.title}》（全书第 {node.chapter.global_index} 章，{node.word_count} 字）"
    if truncated:
        summary += f"；本次只取前 {max_chars} 字"
    return ToolResult(
        ok=True,
        summary=summary,
        display={
            "kind": DisplayKind.detail.value,
            "label": "读取章节",
            "chapter_id": str(node.chapter.id),
            "title": node.chapter.title,
            "revision": node.chapter.current_revision,
            "word_count": node.word_count,
            "preview": content[:PREVIEW_CHARS],
            "truncated": truncated,
        },
        data={
            "chapter_id": str(node.chapter.id),
            "title": node.chapter.title,
            "revision": node.chapter.current_revision,
            "word_count": node.word_count,
            "content": content,
            "truncated": truncated,
        },
    )


def candidate_list(ctx: ToolContext, args: Mapping[str, Any]) -> ToolResult:
    chapter_id = _require_uuid(args, "chapter_id", ctx_value=ctx.target_chapter_id or ctx.chapter_id)
    rows = candidate_service.list_candidates(ctx.session, chapter_id=chapter_id)
    items = [
        {
            "candidate_id": str(row.id),
            "title": row.title,
            "status": row.status,
            "base_revision": row.base_revision,
            "selection_start": row.selection_start,
            "selection_end": row.selection_end,
            "chars": len(row.content),
        }
        for row in rows[:20]
    ]
    return ToolResult(
        ok=True,
        summary=f"这一章有 {len(rows)} 条改稿候选" + ("" if rows else "（还没有）"),
        display={
            "kind": DisplayKind.list.value,
            "label": "改稿候选",
            "chapter_id": str(chapter_id),
            "count": len(rows),
            "candidates": items,
        },
        data={"chapter_id": str(chapter_id), "candidates": items},
    )


# ---------------------------------------------------------------- 提议改稿


def chapter_propose(ctx: ToolContext, args: Mapping[str, Any]) -> ToolResult:
    chapter_id = _require_uuid(args, "chapter_id", ctx_value=ctx.target_chapter_id or ctx.chapter_id)
    chapter = ctx.session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
    if chapter is None:
        raise ToolArgumentError(f"章节不存在：{chapter_id}")

    selection_start = _optional_int(args.get("selection_start"), key="selection_start", allow_zero=True)
    selection_end = _optional_int(args.get("selection_end"), key="selection_end", allow_zero=True)
    content = args.get("content")
    replacement = args.get("replacement")
    if not isinstance(content, str) or not content.strip():
        content = None
    if not isinstance(replacement, str) or not replacement.strip():
        replacement = None
    if content is None and replacement is None:
        raise ToolArgumentError("要给出 content（整章）或 replacement（选区替换）")

    base_revision = _resolve_base_revision(ctx, chapter)
    candidate = candidate_service.propose(
        ctx.session,
        chapter_id=chapter.id,
        base_revision=base_revision,
        content=content,
        replacement=replacement,
        selection_start=selection_start,
        selection_end=selection_end,
        run_id=ctx.run_id,
        title=str(args.get("title") or f"改稿建议 · {chapter.title}"),
        note=str(args.get("note") or ""),
        origin="agent",
    )
    display = candidate_service.display_payload(candidate)
    scope = "整章" if candidate.kind == "replace_whole" else "选区"
    summary = (
        f"已生成改稿候选（{scope}）：基于 revision={base_revision}，"
        f"生成后约 {len(candidate.content)} 字；在编辑器里看差异并确认后才会写入正文"
    )
    return ToolResult(
        ok=True,
        summary=summary,
        display=display,
        data={
            "candidate_id": str(candidate.id),
            "chapter_id": str(candidate.chapter_id),
            "base_revision": candidate.base_revision,
            "kind": candidate.kind,
            "content": candidate.content,
        },
    )


def candidate_apply(ctx: ToolContext, args: Mapping[str, Any]) -> ToolResult:
    candidate_id = _require_uuid(args, "candidate_id", ctx_value=None)
    candidate = candidate_service.get_candidate(ctx.session, candidate_id)
    before_revision = ctx.session.scalars(
        select(Chapter.current_revision).where(Chapter.id == candidate.chapter_id)
    ).first()
    outcome = candidate_service.apply(
        ctx.session,
        candidate_id=candidate_id,
        expected_chapter_revision=candidate.base_revision,
        created_by="agent",
    )
    summary = (
        f"该候选此前已经应用过：revision {outcome.revision}（没有重复写入）"
        if outcome.already_applied
        else f"已应用候选：revision {outcome.revision - 1} → {outcome.revision}"
    )
    return ToolResult(
        ok=True,
        summary=summary,
        display={
            "kind": DisplayKind.diff.value,
            "label": "应用改稿",
            "target": "chapter",
            "candidate_id": str(candidate_id),
            "chapter_id": str(candidate.chapter_id),
            "revision_from": before_revision,
            "revision_to": outcome.revision,
            "already_applied": outcome.already_applied,
        },
        data={
            "candidate_id": str(candidate_id),
            "chapter_id": str(candidate.chapter_id),
            "revision": outcome.revision,
            "already_applied": outcome.already_applied,
        },
    )


# ---------------------------------------------------------------- 注册表


def builtin_tools() -> list[ToolSpec]:
    """每次调用返回新列表，方便测试里替换其中之一。"""
    return [
        ToolSpec(
            name="novel_get_context",
            title="读取作品目录",
            description="读取指定作品的卷与章节目录（不含正文），用于确认有哪些章节、各自字数与状态。",
            parameters={
                "type": "object",
                "properties": {
                    "project_id": {"type": "string", "description": "作品 id；省略则用会话绑定作品"},
                },
                "additionalProperties": False,
            },
            permission=allow_all(),
            display=DisplaySpec(
                kind=DisplayKind.list,
                label="作品目录",
                target="project",
                show_fields=("title", "chapters", "words"),
            ),
            handler=novel_get_context,
        ),
        ToolSpec(
            name="chapter_read",
            title="读取章节正文",
            description="读取某一章的当前正文。可用 max_chars 只取前若干字，避免一次塞满上下文。",
            parameters={
                "type": "object",
                "properties": {
                    "chapter_id": {"type": "string", "description": "章节 id；省略则用会话当前章"},
                    "max_chars": {"type": "integer", "minimum": 1, "description": "最多取多少字"},
                },
                "additionalProperties": False,
            },
            permission=allow_all(),
            display=DisplaySpec(
                kind=DisplayKind.detail,
                label="读取章节",
                target="chapter",
                show_fields=("title", "revision", "word_count", "preview"),
            ),
            handler=chapter_read,
        ),
        ToolSpec(
            name="candidate_list",
            title="查看改稿候选",
            description="列出某一章已有的改稿候选（含状态与基础修订），用于确认哪一条还没处理。",
            parameters={
                "type": "object",
                "properties": {"chapter_id": {"type": "string", "description": "章节 id；省略则用写入目标"}},
                "additionalProperties": False,
            },
            permission=allow_all(),
            display=DisplaySpec(
                kind=DisplayKind.list,
                label="改稿候选",
                target="chapter",
                show_fields=("count", "candidates"),
            ),
            handler=candidate_list,
        ),
        ToolSpec(
            name="chapter_propose",
            title="提议改稿",
            description=(
                "生成一条改稿候选交给作者预览：整章替换用 content，局部改写用 replacement + selection_start/end。"
                "此工具**不写入正文**，作者确认后才会落成新修订。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "chapter_id": {"type": "string", "description": "章节 id；省略则用本次写入目标"},
                    "content": {"type": "string", "description": "整章候选正文"},
                    "replacement": {"type": "string", "description": "选区替换后的文本"},
                    "selection_start": {"type": "integer", "minimum": 0, "description": "选区起点（UTF-16）"},
                    "selection_end": {"type": "integer", "minimum": 0, "description": "选区终点（UTF-16）"},
                    "title": {"type": "string", "description": "候选标题"},
                    "note": {"type": "string", "description": "给作者看的一句话说明"},
                },
                "additionalProperties": False,
            },
            permission=WRITE_PERMISSION,
            display=DisplaySpec(
                kind=DisplayKind.diff,
                label="改稿候选",
                target="candidate",
                show_fields=("chapter_id", "base_revision", "word_count", "preview"),
            ),
            requires_write=True,
            handler=chapter_propose,
        ),
        ToolSpec(
            name="candidate_apply",
            title="应用改稿候选",
            description=(
                "把一条已存在的改稿候选落成新修订。仅在作者明确说「就按这个写」时调用；"
                "执行前会等作者确认。基于旧修订的候选会被拒绝（不会覆盖别人的修改）。"
            ),
            parameters={
                "type": "object",
                "properties": {"candidate_id": {"type": "string", "description": "候选 id"}},
                "required": ["candidate_id"],
                "additionalProperties": False,
            },
            permission=WRITE_PERMISSION,
            display=DisplaySpec(
                kind=DisplayKind.diff,
                label="应用改稿",
                target="chapter",
                show_fields=("chapter_id", "revision_from", "revision_to"),
            ),
            requires_write=True,
            always_confirm=True,
            handler=candidate_apply,
        ),
    ]


__all__ = [
    "PREVIEW_CHARS",
    "WRITE_PERMISSION",
    "ToolArgumentError",
    "builtin_tools",
    "candidate_apply",
    "candidate_list",
    "chapter_propose",
    "chapter_read",
    "novel_get_context",
]
