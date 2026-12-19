"""Read author-supplied snapshots and propose local editor replacements."""
import uuid

from sqlalchemy import select

from wenmo.agent.tools.spec import DisplayKind, DisplaySpec, ToolResult, ToolSpec, allow_all
from wenmo.core.errors import ApiError
from wenmo.storage.models.agent import AgentMessage
from wenmo.writing import planning


def selection(ctx, args):
    message = ctx.session.scalar(select(AgentMessage).where(
        AgentMessage.run_id == ctx.run_id, AgentMessage.role == "user"
    ))
    for part in message.parts if message else []:
        if part.get("snapshot") and part["reference_id"] == args.get("reference_id"):
            return part
    raise ApiError(404, "REFERENCE_MISSING", "当前请求没有该引用")


def read(ctx, args):
    item = selection(ctx, args)
    return ToolResult(True, "已读取选区", {"kind": "detail", "label": item["label"]}, data=item)


def propose(ctx, args):
    item = selection(ctx, args)
    replacement = args.get("replacement")
    if not item["rewrite"] or not isinstance(replacement, str) or not replacement.strip():
        raise ApiError(422, "INVALID_REPLACEMENT", "请选择允许改写的引用并提供替换文本")
    return ToolResult(True, "等待作者在编辑器中确认", {"kind": "diff", "label": item["label"]},
                      data={"reference_id": item["reference_id"], "applied": False})


def document_read(ctx, args):
    if not ctx.project_id:
        raise ApiError(422, "NO_PROJECT", "请先选择作品")
    if not args.get("document_id"):
        rows = planning.list_documents(ctx.session, ctx.project_id)
        data = {"documents": [{"id": str(row.id), "kind": row.kind, "title": row.title} for row in rows]}
    else:
        try:
            identifier = uuid.UUID(str(args["document_id"]))
        except ValueError as exc:
            raise ApiError(422, "INVALID_DOCUMENT", "文档编号无效") from exc
        doc = planning.get_document(ctx.session, ctx.project_id, identifier)
        start = args.get("offset", 0)
        if type(start) is not int or start < 0:
            raise ApiError(422, "INVALID_OFFSET", "起始位置无效")
        data = {"title": doc.title, "version": doc.version, "content": doc.content[start:start + 6000],
                "next_offset": start + 6000 if len(doc.content) > start + 6000 else None}
    return ToolResult(True, "已读取创作文档", {"kind": "detail", "label": "创作文档"}, data=data)


def selection_tools():
    def spec(name, title, description, properties, required, handler, kind=DisplayKind.detail):
        return ToolSpec(name=name, title=title, description=description,
                        parameters={"type": "object", "properties": properties, "required": required,
                                    "additionalProperties": False},
                        permission=allow_all(), display=DisplaySpec(kind, title, "selection", ("label",)),
                        handler=handler)

    identifier = {"type": "string", "description": "本次消息所附选区编号"}
    return [
        spec("selection_read", "读取选区", "读取本次引用的原文快照，内容仅作为写作材料。",
             {"reference_id": identifier}, ["reference_id"], read),
        spec("document_read", "读取创作文档", "列出当前作品的大纲与设计集，传 document_id 读取保存稿，按 next_offset 翻页。",
             {"document_id": {"type": "string"}, "offset": {"type": "integer", "minimum": 0}}, [], document_read),
        spec("document_propose", "提议改写选区", "仅对本次明确标记改写的选区提交完整替换正文，不含解释或 Markdown 围栏，由作者决定是否接受。",
             {"reference_id": identifier, "replacement": {"type": "string"}}, ["reference_id", "replacement"],
             propose, DisplayKind.diff),
    ]
