"""会话与运行：登记、幂等、冻结目标、状态流转、重启核对。

一次 run 的授权在**开始时**算好并存进 `agent_runs.authorization`：

```
用户原话 → parse_intent（B1） → build_authorization（B3） → agent_runs.authorization
```

之后每次工具调用都从这份快照判定（`ensure_tool_allowed`），
所以"当时为什么拒绝"永远可回溯。

幂等（W2）：`POST /runs` 带 `request_key`。同一会话内：

- 同 key + 同内容指纹 → 返回**原 run**（不新建、不再跑一遍）
- 同 key + 不同内容 → 409 `REQUEST_KEY_CONFLICT`
- 会话已有别的活跃 run → 409 `SESSION_BUSY`（数据库层面的"一次只跑一个"）
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.agent.authorization import CONTENT_WRITE_INTENTS, RunAuthorization, build_authorization
from wenmo.agent.context import DEFAULT_BUDGET_TOKENS, estimate_references_tokens
from wenmo.agent.intent import parse_intent
from wenmo.agent.tools.registry import ToolRegistry, assemble_registry
from wenmo.core.text import estimate_tokens
from wenmo.core.enums import TERMINAL_RUN_STATUSES, RunStatus
from wenmo.core.errors import (
    ApiError,
    not_found,
    reference_too_long,
    request_key_conflict,
    session_busy,
    write_target_required,
)
from wenmo.storage.models.agent import AgentMessage, AgentRun, AgentSession
from wenmo.storage.models.writing import Chapter, Project
from wenmo.storyline import context as storyline_context


@dataclass(frozen=True)
class RunStart:
    """登记结果：`created=False` 表示命中幂等键，返回的是原来的 run。"""

    run: AgentRun
    created: bool


def create_session(
    session: Session,
    *,
    project_id: uuid.UUID | None = None,
    chapter_id: uuid.UUID | None = None,
    title: str | None = None,
    handoff_id: uuid.UUID | None = None,
    storyline_id: uuid.UUID | None = None,
) -> AgentSession:
    if project_id is not None:
        _require_project(session, project_id)
    if chapter_id is not None:
        _require_chapter(session, chapter_id, project_id=project_id)
    if handoff_id is not None:
        _require_handoff(session, handoff_id, project_id=project_id)
    if storyline_id is not None:
        _require_storyline(session, storyline_id, project_id=project_id)

    agent_session = AgentSession(
        project_id=project_id,
        chapter_id=chapter_id,
        title=title,
        handoff_id=handoff_id,
        storyline_id=storyline_id,
    )
    session.add(agent_session)
    session.commit()
    session.refresh(agent_session)
    return agent_session


def get_session(session: Session, session_id: uuid.UUID) -> AgentSession:
    agent_session = session.scalars(select(AgentSession).where(AgentSession.id == session_id)).first()
    if agent_session is None:
        raise not_found("会话", session_id)
    return agent_session


def list_sessions(session: Session, *, project_id: uuid.UUID) -> list[AgentSession]:
    return list(
        session.scalars(
            select(AgentSession)
            .where(AgentSession.project_id == project_id)
            .order_by(AgentSession.updated_at.desc(), AgentSession.created_at.desc())
        ).all()
    )


def update_session_target(
    session: Session,
    *,
    session_id: uuid.UUID,
    chapter_id: uuid.UUID | None = None,
    write_target_chapter_id: uuid.UUID | None = None,
    title: str | None = None,
    model_override: dict[str, str] | None = None,
    change_model: bool = False,
) -> AgentSession:
    """更新"正在看的章"与"固定的写入目标"（两者独立）。"""
    agent_session = get_session(session, session_id)
    if chapter_id is not None:
        _require_chapter(session, chapter_id, project_id=agent_session.project_id)
        agent_session.chapter_id = chapter_id
    if write_target_chapter_id is not None:
        _require_chapter(session, write_target_chapter_id, project_id=agent_session.project_id)
        agent_session.write_target_chapter_id = write_target_chapter_id
    if title is not None:
        agent_session.title = title.strip()[:200]
    if change_model:
        if model_override:
            from wenmo.models.credentials import public_models

            if not any(str(row["credential_id"]) == model_override["credential_id"]
                       and row["model_name"] == model_override["model_name"] for row in public_models(session)):
                raise ApiError(422, "MODEL_NOT_FOUND", "请重新选择可用模型")
        agent_session.model_override = model_override
    session.commit()
    session.refresh(agent_session)
    return agent_session


def set_session_storyline(session: Session, *, session_id: uuid.UUID, storyline_id: uuid.UUID | None) -> AgentSession:
    """显式选中（或移除）这个会话使用的故事线。

    `None` = 移除显式选择，回到"按目标章关联的进行中线自动加载"。
    已结案的故事线也可以显式选中：作者明确要它参与，就让它参与。
    """
    agent_session = get_session(session, session_id)
    if storyline_id is not None:
        _require_storyline(session, storyline_id, project_id=agent_session.project_id)
    agent_session.storyline_id = storyline_id
    session.commit()
    session.refresh(agent_session)
    return agent_session


def start_run(
    session: Session,
    *,
    session_id: uuid.UUID,
    user_text: str,
    request_key: str | None = None,
    references: list[dict[str, Any]] | None = None,
    target_chapter_id: uuid.UUID | None = None,
    model_name: str | None = None,
    credential_id: uuid.UUID | None = None,
    tools: ToolRegistry | None = None,
) -> RunStart:
    """登记一次运行：幂等、冻结写入目标、算授权、落用户消息。"""
    agent_session = get_session(session, session_id)
    if not credential_id and not model_name and agent_session.model_override:
        credential_id = uuid.UUID(agent_session.model_override["credential_id"])
        model_name = agent_session.model_override["model_name"]
    registry = tools or assemble_registry()
    refs = references or []
    selections = [ref for ref in refs if "snapshot" in ref]
    rewrite = any(ref.get("rewrite") for ref in selections)
    if len({ref["reference_id"] for ref in selections}) != len(selections):
        raise ApiError(422, "INVALID_REFERENCE", "选区编号重复")
    for ref in selections:
        try:
            document_id = uuid.UUID(ref["document_id"])
        except ValueError as exc:
            raise ApiError(422, "INVALID_REFERENCE", "文档标识无效") from exc
        if ref["document_type"] == "chapter":
            _require_chapter(session, document_id, project_id=agent_session.project_id)
        else:
            from wenmo.writing.planning import get_document

            document = get_document(session, agent_session.project_id, document_id)
            if document.kind != ref["document_type"]:
                raise ApiError(422, "INVALID_REFERENCE", "文档类型不一致")
        if ref["end"] - ref["start"] != len(ref["snapshot"].encode("utf-16-le")) // 2:
            raise ApiError(422, "INVALID_REFERENCE", "选区长度不一致")

    # 显式引用超预算：登记之前就报错，让作者在发送前缩小选区
    # （否则会留下一个必然失败的 run，界面还得解释"为什么一发送就失败"）
    reference_tokens = estimate_references_tokens(session, refs)
    reference_tokens += sum(estimate_tokens(ref["snapshot"]) for ref in selections)
    if reference_tokens > DEFAULT_BUDGET_TOKENS:
        raise reference_too_long(chars=reference_tokens, budget=DEFAULT_BUDGET_TOKENS)

    frozen_chapter_id, base_revision = _freeze_target(session, agent_session, explicit_chapter_id=target_chapter_id)
    storyline_ids, plot_cutoff = _freeze_storylines(session, agent_session, target_chapter_id=frozen_chapter_id)
    fingerprint = _fingerprint(
        user_text=user_text,
        target_chapter_id=frozen_chapter_id,
        base_revision=base_revision,
        references=refs,
        model_name=model_name,
        credential_id=credential_id,
        storyline_ids=storyline_ids,
    )

    if request_key:
        existing = session.scalars(
            select(AgentRun).where(AgentRun.session_id == agent_session.id, AgentRun.request_key == request_key)
        ).first()
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise request_key_conflict(request_key=request_key, existing_run_id=existing.id)
            return RunStart(run=existing, created=False)

    active = session.scalars(
        select(AgentRun)
        .where(AgentRun.session_id == agent_session.id, AgentRun.status.notin_(TERMINAL_RUN_STATUSES))
        .order_by(AgentRun.started_at.desc())
    ).first()
    if active is not None:
        raise session_busy(active_run_id=active.id)

    intent = parse_intent(user_text)
    # 写正文/改正文必须有显式写入目标：没有就明确拒绝，而不是静默写成"正在浏览的那一章"
    if intent.intent in CONTENT_WRITE_INTENTS and frozen_chapter_id is None and not rewrite:
        raise write_target_required()
    authorization = build_authorization(intent, registry.all())
    excluded = set()
    if not selections:
        excluded.add("selection_read")
    if not rewrite:
        excluded.add("document_propose")
    else:
        excluded.update(("chapter_propose", "candidate_apply"))
    authorization = replace(authorization, allowed_tools=tuple(
        name for name in authorization.allowed_tools if name not in excluded
    ))

    run = AgentRun(
        session_id=agent_session.id,
        status=RunStatus.pending.value,
        intent=intent.intent.value,
        authorization=authorization.to_dict(),
        request_key=request_key,
        request_fingerprint=fingerprint,
        target_chapter_id=frozen_chapter_id,
        target_base_revision=base_revision,
        storyline_ids=storyline_ids,
        plot_cutoff_chapter_index=plot_cutoff,
        model_name=model_name,
        credential_id=credential_id,
    )
    session.add(run)
    session.flush()
    if not agent_session.title:
        question = " ".join(user_text.split())
        agent_session.title = question[:8] + ("…" if len(question) > 8 else "")
    parts: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
    for ref in refs:
        parts.append({"type": "reference", **ref})
    session.add(
        AgentMessage(
            session_id=agent_session.id,
            run_id=run.id,
            role="user",
            parts=parts,
        )
    )
    agent_session.updated_at = datetime.now(UTC)
    session.commit()
    session.refresh(run)
    return RunStart(run=run, created=True)


def get_run(session: Session, run_id: uuid.UUID) -> AgentRun:
    run = session.scalars(select(AgentRun).where(AgentRun.id == run_id)).first()
    if run is None:
        raise not_found("运行记录", run_id)
    return run


def authorization_of(run: AgentRun) -> RunAuthorization:
    """从 `agent_runs.authorization` 反序列化（判定工具权限时用）。"""
    if run.authorization is None:
        raise not_found("授权快照", run.id)
    return RunAuthorization.from_dict(run.authorization)


def set_run_status(session: Session, run_id: uuid.UUID, status: RunStatus, *, note: str | None = None) -> AgentRun:
    run = get_run(session, run_id)
    run.status = status.value
    if note is not None:
        run.note = note
    if status.value in TERMINAL_RUN_STATUSES:
        run.ended_at = datetime.now(UTC)
    session.commit()
    session.refresh(run)
    return run


def try_mark_running(session: Session, *, run_id: uuid.UUID, context_sources: dict[str, Any] | None = None) -> bool:
    """把 `pending` 原子地推进到 `running`；返回 False 表示这次运行已经不该再跑。

    为什么要条件更新而不是 `run.status = running`：停止请求可能比循环启动更早到达
    （线程调度、上下文组装都要时间）。无条件覆盖会把 `stopped` 写回 `running`，
    于是会话被这次运行一直占着——作者再点发送只会拿到 `SESSION_BUSY`，
    而界面又是"正在生成"：只有并发才复现的死锁。
    """
    from sqlalchemy import update

    values: dict[str, Any] = {"status": RunStatus.running.value}
    if context_sources is not None:
        values["context_sources"] = context_sources
    result = session.execute(
        update(AgentRun).where(AgentRun.id == run_id, AgentRun.status == RunStatus.pending.value).values(**values)
    )
    session.commit()
    return bool(getattr(result, "rowcount", 0))


def request_stop(session: Session, run_id: uuid.UUID) -> AgentRun:
    """请求停止：只把状态置 `stopped`，循环在下一轮/下一个工具前自行退出。

    已结束的 run 不受影响（幂等），这样"停止"按钮可以放心点第二次。
    """
    run = get_run(session, run_id)
    if run.status in TERMINAL_RUN_STATUSES:
        return run
    run.status = RunStatus.stopped.value
    session.commit()
    session.refresh(run)
    return run


def confirm_tool(session: Session, *, run_id: uuid.UUID, call_id: str) -> bool:
    """确认一个 `always_confirm` 工具（轮询方会读到这一行）。"""
    from sqlalchemy import update

    from wenmo.storage.models.agent import ToolCall

    result = session.execute(
        update(ToolCall).where(ToolCall.run_id == run_id, ToolCall.call_id == call_id).values(confirmed_by_user=True)
    )
    session.commit()
    # `Result.rowcount` 只在 CursorResult 上存在；拿不到就按 0 处理
    rowcount = getattr(result, "rowcount", 0)
    return bool(rowcount)


def reconcile_interrupted_runs(session: Session) -> int:
    """服务重启后的中断核对：把未结束的 run 标成 `interrupted`。

    这些 run 可能已经写了一半正文，所以状态用 `interrupted` 而不是 `failed`：
    界面提示"待核对"，作者可以在任务详情里看已提交的修订。
    """
    rows = list(session.scalars(select(AgentRun).where(AgentRun.status.notin_(TERMINAL_RUN_STATUSES))).all())
    now = datetime.now(UTC)
    for run in rows:
        run.status = RunStatus.interrupted.value
        run.ended_at = now
        run.note = "服务重启导致运行中断；已提交的修订会保留，请核对任务详情"
    if rows:
        session.commit()
    return len(rows)


def _freeze_target(
    session: Session,
    agent_session: AgentSession,
    *,
    explicit_chapter_id: uuid.UUID | None,
) -> tuple[uuid.UUID | None, int | None]:
    """冻结写入目标与它当时的修订号。

    优先级：请求显式指定 > 会话固定的写入目标。
    **不回退到"会话正在看的章"**：浏览另一章不该改变本次要写哪一章
    （这正是 NEXT-WORK §1 修掉的漂移；写类请求缺目标时由 `start_run` 直接 422）。
    """
    chapter_id = explicit_chapter_id or agent_session.write_target_chapter_id
    if chapter_id is None:
        return None, None
    chapter = _require_chapter(session, chapter_id, project_id=agent_session.project_id)
    return chapter.id, chapter.current_revision


def _fingerprint(
    *,
    user_text: str,
    target_chapter_id: uuid.UUID | None,
    base_revision: int | None,
    references: list[dict[str, Any]],
    model_name: str | None,
    credential_id: uuid.UUID | None,
    storyline_ids: list[str] | None = None,
) -> str:
    payload = {
        "text": user_text,
        "chapter": str(target_chapter_id) if target_chapter_id else None,
        "base_revision": base_revision,
        "references": references,
        "model": model_name,
        "credential": str(credential_id) if credential_id else None,
        # 换了故事线就是另一份输入：同 request_key 也只有内容相同才算重发
        "storylines": list(storyline_ids or []),
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _freeze_storylines(
    session: Session, agent_session: AgentSession, *, target_chapter_id: uuid.UUID | None
) -> tuple[list[str], int | None]:
    """冻结本次运行用哪几条故事线，以及剧情截点（目标章的 global_index）。

    冻结的是"用哪几条线"：运行期间作者改绑定不会影响这一次。
    快照版本在组装上下文时现读，并记进 `context_sources`。
    """
    storylines = storyline_context.resolve_storylines(
        session,
        project_id=agent_session.project_id,
        target_chapter_id=target_chapter_id,
        explicit_storyline_id=agent_session.storyline_id,
    )
    ids = [str(item.id) for item in storylines]
    cutoff = storyline_context.target_chapter_index(session, target_chapter_id)
    return ids, cutoff


def _require_project(session: Session, project_id: uuid.UUID) -> None:
    exists = session.scalars(select(Project.id).where(Project.id == project_id)).first()
    if exists is None:
        raise not_found("作品", project_id)


def _require_chapter(session: Session, chapter_id: uuid.UUID, *, project_id: uuid.UUID | None) -> Chapter:
    chapter = session.get(Chapter, chapter_id)
    if chapter is None:
        raise not_found("章节", chapter_id)
    if project_id is not None and chapter.project_id != project_id:
        raise ApiError(409, "CHAPTER_PROJECT_MISMATCH", "章节属于另一个作品")
    return chapter


def _require_storyline(session: Session, storyline_id: uuid.UUID, *, project_id: uuid.UUID | None) -> None:
    from wenmo.storage.models.storyline import Storyline

    row = session.scalars(select(Storyline).where(Storyline.id == storyline_id)).first()
    if row is None:
        raise ApiError(404, "STORYLINE_NOT_FOUND", "故事线不存在", context={"id": str(storyline_id)})
    if project_id is not None and row.project_id != project_id:
        raise ApiError(409, "STORYLINE_PROJECT_MISMATCH", "这条故事线属于另一个作品")


def _require_handoff(session: Session, handoff_id: uuid.UUID, *, project_id: uuid.UUID | None) -> None:
    from wenmo.memory import handoff as handoff_service

    handoff = handoff_service.get(session, handoff_id)
    if handoff.removed_at is not None:
        raise ApiError(409, "HANDOFF_REMOVED", "这份交接已被移除，不能再使用")
    if project_id is not None and handoff.project_id != project_id:
        raise ApiError(409, "HANDOFF_PROJECT_MISMATCH", "交接快照属于另一个作品")


__all__ = [
    "RunStart",
    "authorization_of",
    "confirm_tool",
    "create_session",
    "get_run",
    "get_session",
    "list_sessions",
    "reconcile_interrupted_runs",
    "request_stop",
    "set_run_status",
    "set_session_storyline",
    "start_run",
    "try_mark_running",
    "update_session_target",
]
