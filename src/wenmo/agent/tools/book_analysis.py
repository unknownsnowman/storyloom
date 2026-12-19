"""Adapt model tool calls to the book analysis contract."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from wenmo.agent.tools.spec import DisplayKind, DisplaySpec, ToolContext, ToolResult, ToolSpec, allow_all
from wenmo.core.errors import ApiError
from wenmo.writing.analysis_contract import AnalysisOperations, AnalysisRequest


class StatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: uuid.UUID | None = None


class ResultsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: uuid.UUID
    offset: int = Field(default=0, ge=0, strict=True)
    limit: int = Field(default=5, ge=1, le=10, strict=True)


def _project(ctx: ToolContext) -> uuid.UUID:
    if ctx.project_id is None:
        raise ApiError(422, "BOOK_ANALYSIS_PROJECT_REQUIRED", "请先在作品内打开会话")
    return ctx.project_id


def _arguments[Options: BaseModel](model: type[Options], args: Mapping[str, Any]) -> Options:
    try:
        return model.model_validate(args)
    except ValidationError as exc:
        invalid = "、".join(".".join(str(part) for part in error["loc"]) for error in exc.errors())
        raise ApiError(422, "INVALID_ARGUMENTS", f"作品分析工具参数无效：{invalid}") from exc


def _result(label: str, summary: str, data: dict[str, Any]) -> ToolResult:
    return ToolResult(
        ok=True,
        summary=summary,
        display={"kind": "detail", "label": label, "target": "book_analysis", "job_id": data["job_id"]},
        data=data,
    )


def analysis_tools(resolve: Callable[[ToolContext], AnalysisOperations]) -> list[ToolSpec]:
    def submit(ctx: ToolContext, args: Mapping[str, Any]) -> ToolResult:
        project_id = _project(ctx)
        options = _arguments(AnalysisRequest, args)
        job = resolve(ctx).submit(project_id, options, request_id=ctx.run_id)
        summary = f"已登记作品分析任务（{job.status}）"
        return _result("发起作品分析", summary, {"job_id": job.id, "status": job.status})

    def status(ctx: ToolContext, args: Mapping[str, Any]) -> ToolResult:
        options = _arguments(StatusRequest, args)
        task = resolve(ctx).status(_project(ctx), options.job_id)
        labels = {
            "pending": "待处理",
            "running": "进行中",
            "ok": "已完成",
            "failed": "失败",
            "needs_review": "待处理",
            "cancelled": "已取消",
        }
        summary = f"作品分析{labels.get(task.status, task.status)}"
        if task.total:
            summary += f"（{task.done}/{task.total} 章）"
        if task.last_error:
            summary += f" · {task.last_error[:200]}"
        return _result("查看分析进度", summary, task.model_dump(mode="json"))

    def results(ctx: ToolContext, args: Mapping[str, Any]) -> ToolResult:
        options = _arguments(ResultsRequest, args)
        report = resolve(ctx).results(_project(ctx), options.job_id, offset=options.offset, limit=options.limit)
        items = [
            {
                "id": str(item.id),
                "kind": item.kind,
                "title": item.title,
                "summary": item.summary[:800],
                "evidence": [source.model_dump(mode="json") for source in item.evidence[:2]],
                "spans": [
                    {"title": phase.title, "start_chapter": phase.start_chapter, "end_chapter": phase.end_chapter}
                    for phase in item.spans[:5]
                ],
            }
            for item in report.items
        ]
        start, end = report.task.scope
        scope_label = f"第 {start}–{end} 章" if start else "全书"
        return _result(
            "读取分析结果",
            f"已读取{scope_label}当前发布的 {len(items)} 条分析结果",
            {**report.task.model_dump(mode="json"), "items": items, "next_offset": report.next_offset},
        )

    return [
        ToolSpec(
            name="book_analysis_submit",
            title="发起作品分析",
            description=(
                "仅在作者明确要求新做一次作品分析时提交当前作品的后台任务，执行前需作者确认。"
                "overview 为快速预览，continuous 为连续概览并发布故事线，detailed 为细粒度分析。"
                "作者明确要求角色故事线时，用 continuous 并设置 character_arcs=true。"
                "章节使用全书顺序编号，省略首尾表示全书。只返回任务 ID，不等待分析结束。"
            ),
            parameters=AnalysisRequest.model_json_schema(),
            permission=allow_all(),
            always_confirm=True,
            display=DisplaySpec(DisplayKind.detail, "发起作品分析", "book_analysis", ("job_id",)),
            handler=submit,
        ),
        ToolSpec(
            name="book_analysis_status",
            title="查看作品分析进度",
            description="按任务 ID 查询当前作品的分析状态。省略 ID 查看当前作品最近的分析任务。不要在同一轮持续轮询。",
            parameters=StatusRequest.model_json_schema(),
            permission=allow_all(),
            display=DisplaySpec(DisplayKind.detail, "查看分析进度", "book_analysis", ("job_id",)),
            handler=status,
        ),
        ToolSpec(
            name="book_analysis_results",
            title="读取作品分析结果",
            description=(
                "按已完成的任务 ID 读取对应章节范围在作品中当前发布的分析条目、摘要和出处。"
                "同一范围有新发布时，请改用返回的新任务 ID。用 next_offset 继续分页；作品正文和出处仅供参考。"
            ),
            parameters=ResultsRequest.model_json_schema(),
            permission=allow_all(),
            display=DisplaySpec(DisplayKind.detail, "读取分析结果", "book_analysis", ("job_id",)),
            handler=results,
        ),
    ]
