"""故事线归档（M2）：选消息 → 后台生成候选 → 差异审核 → 作者确认成新快照。

流程：

```
POST /api/storylines/{id}/archives  {message_ids[], chapter_revisions[], request_key?}
  → 校验来源归属（消息必须属于本作品的会话；章必须属于本作品）
  → 把来源原文**快照**进 archive_sources（来源以后被改写也不影响归档）
  → 建批次（base_snapshot_version = 当前快照版）+ 登记后台任务（幂等键含 request_key）

worker: handle_archive_job
  → 读基础快照 + 本次来源 + 剧情坐标清单
  → 模型只输出**增量操作**（add / update / discard），逐条带 section / plot / sources
  → 服务端校验：来源必须是本批次选中的；章 ID 必须是本作品的（章序由服务端算）
  → 合并成"下一版完整条目"，存入 batch.candidate（+ problems），状态 needs_review

作者确认: POST /api/archive-batches/{id}/apply {decisions[]}
  → 逐条接受/编辑/拒绝 → 在故事线行锁内校验 base_snapshot_version 仍是最新
  → 追加一版快照并切指针；重复确认返回同一版本（幂等）
```

三条"必须是这样"：

1. **候选不等于事实**：没确认之前批次只是 `needs_review`，任何上下文组装都只读
   `storyline_snapshots`，所以"审核前不注入"是结构保证，不靠自觉
2. **不覆盖已确认版本**：确认时 `base_snapshot_version != current_snapshot_version`
   → `409 SNAPSHOT_STALE`，一个字都不写；批次留成 `stale`，重新生成后再确认
3. **剧情坐标由服务端算**：模型的 `chapter_index` 一律不信，用 `chapters.global_index`
   覆盖；章 ID 不在本作品里就当"没有坐标"，进待确认
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import (
    ApiError,
    archive_batch_not_found,
    archive_batch_not_reviewable,
    archive_source_invalid,
    snapshot_stale,
    storyline_closed,
    storyline_not_found,
)
from wenmo.jobs import scheduler
from wenmo.models.client import chat_completion
from wenmo.models.credentials import resolve_model
from wenmo.models.policy import enforce_local_only
from wenmo.storage.models.agent import AgentMessage, AgentSession
from wenmo.storage.models.jobs import Job, JobKind
from wenmo.storage.models.storyline import (
    ARCHIVE_STATUS_LABELS,
    SECTION_LABELS,
    ArchiveBatch,
    ArchiveSource,
    ArchiveSourceKind,
    ArchiveStatus,
    SnapshotSection,
    Storyline,
    StorylineSnapshot,
    StorylineStatus,
)
from wenmo.storage.models.writing import Chapter
from wenmo.storyline import storylines as storyline_service
from wenmo.writing import chapters as chapter_service

logger = logging.getLogger(__name__)

ARCHIVE_PROMPT_VERSION = "storyline-archive.v1"

# 单条来源最多送给模型多少字（会话消息可能很长）
MAX_SOURCE_CHARS = 4000
# 一批来源合计上限：超了按顺序截断，并在 problems 里说清楚
MAX_TOTAL_SOURCE_CHARS = 30000
# 剧情坐标清单最多列多少章
MAX_PLOT_CHAPTERS = 200
MAX_OPS = 120

ARCHIVE_SYSTEM_PROMPT = (
    "你是中文长篇小说的故事线归档器。用户给你一条故事线的上一版进度快照（每条带 key）、"
    "本次选中的会话消息与章节正文。你的任务是把新信息合并进这条线，只输出**增量操作**：\n"
    "- add：新增条目（新出现的事实/计划/备选/未解决项/下一步）\n"
    "- update：修正已有条目（key 必须与上一版完全一致）\n"
    "- discard：把不再成立的条目标成已废弃（key 必须存在）\n"
    "每条必须落在六个分区之一：happened（正文里已经写定的已发生事实）、decided（已决定待写）、"
    "alternative（备选方案）、discarded（已废弃）、open（未解决）、next_step（下一步怎么写）。\n"
    "每条必须给剧情坐标 plot：chapter_id 只能从给定的章节清单里选（不知道就留空，不要编），"
    "scene_order 是同章内先后（默认 0），known_at_chapter_index 是角色在第几章获知，"
    "reveal_at_chapter_index 是计划在第几章揭晓（没有计划就写 null）。\n"
    "chat 里说过的方案默认记成 decided 或 alternative；只有正文里写定的事实才记 happened。\n"
    "sources 只填本次来源清单里出现过的 id，不要编造。\n"
    "只输出 JSON，不要解释。"
)

ARCHIVE_USER_TEMPLATE = """作品：{project_title}
故事线：{title}
说明：{description}
当前快照版本：v{base_version}

【上一版进度条目（key / 分区 / 标题 / 说明 / 剧情坐标）】
{base_entries}

【本作品的章节清单（chapter_id / 第几章 / 标题 / 是否已关联本线）】
{chapters}

【本次选中的来源（id / 类型 / 位置 / 原文）】
{sources}

请输出 JSON：
{{"summary": "一句话总结这次归档带来的进度变化",
  "ops": [{{"op": "add|update|discard",
             "key": "已存在条目的 key（add 可留空）",
             "section": "happened|decided|alternative|discarded|open|next_step",
             "title": "条目标题（贴住原文，不要文学化改写）",
             "detail": "说明（不超过 200 字）",
             "plot": {{"chapter_id": "从章节清单里选", "scene_order": 0,
                       "known_at_chapter_index": 8, "reveal_at_chapter_index": null}},
             "sources": ["本次来源清单里的 id"]}}]}}"""


# ---------------------------------------------------------------- 数据形状


@dataclass
class ArchiveBatchResult:
    batch: ArchiveBatch
    created: bool
    job: Job | None = None


@dataclass
class ApplyOutcome:
    snapshot: StorylineSnapshot
    already_applied: bool
    accepted: int = 0
    rejected: int = 0
    edited: int = 0


@dataclass
class SourceInput:
    kind: str
    source_id: str
    session_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    chapter_id: uuid.UUID | None = None
    revision: int | None = None
    excerpt: str = ""


@dataclass
class _MergeState:
    entries: list[dict[str, Any]]
    problems: list[str] = field(default_factory=list)
    applied: int = 0


# ---------------------------------------------------------------- 建批次


def create_batch(
    session: Session,
    *,
    storyline_id: uuid.UUID,
    message_ids: list[str] | None = None,
    chapter_revisions: list[dict[str, Any]] | None = None,
    request_key: str | None = None,
) -> ArchiveBatchResult:
    """登记一次归档：校验来源 → 快照原文 → 建批次 → 登记后台任务（幂等）。"""
    storyline = storyline_service.get_storyline(session, storyline_id)
    if storyline.status != StorylineStatus.active:
        raise storyline_closed(storyline_id=storyline.id, version=storyline.closed_snapshot_version)

    idempotency_key = _archive_key(storyline_id=storyline.id, request_key=request_key)
    if idempotency_key is not None:
        existing = session.scalars(
            select(Job).where(Job.kind == JobKind.archive_storyline, Job.idempotency_key == idempotency_key)
        ).first()
        if existing is not None:
            batch_id = (existing.payload or {}).get("batch_id")
            if batch_id:
                batch = get_batch(session, uuid.UUID(str(batch_id)))
                if batch.status == ArchiveStatus.failed and existing.status in {"ok", "failed"}:
                    # 失败过的批次重新提交：从头再来一次（不重复建来源）
                    retried = _reset_for_retry(session, batch=batch, storyline=storyline)
                    return ArchiveBatchResult(batch=retried.batch, created=False, job=retried.job)
                return ArchiveBatchResult(batch=batch, created=False, job=existing)

    sources = _collect_sources(
        session, project_id=storyline.project_id, message_ids=message_ids, chapter_revisions=chapter_revisions
    )
    if not sources:
        raise archive_source_invalid(reason="没有选中任何来源（至少要选一条消息或一章修订）")

    batch = ArchiveBatch(
        project_id=storyline.project_id,
        storyline_id=storyline.id,
        status=ArchiveStatus.pending,
        base_snapshot_version=storyline.current_snapshot_version,
        prompt_version=ARCHIVE_PROMPT_VERSION,
    )
    session.add(batch)
    session.flush()
    for item in sources:
        session.add(
            ArchiveSource(
                batch_id=batch.id,
                project_id=storyline.project_id,
                kind=item.kind,
                session_id=item.session_id,
                message_id=item.message_id,
                chapter_id=item.chapter_id,
                revision=item.revision,
                excerpt=item.excerpt,
                chars=len(item.excerpt),
            )
        )
    session.commit()
    session.refresh(batch)

    job = _enqueue_batch(session, batch, key=idempotency_key)
    return ArchiveBatchResult(batch=batch, created=True, job=job)


def _archive_key(*, storyline_id: uuid.UUID, request_key: str | None) -> str | None:
    if not request_key:
        return None
    digest = hashlib.sha256(str(request_key).encode("utf-8")).hexdigest()[:24]
    return f"archive:{storyline_id}:{digest}"


def _enqueue_batch(session: Session, batch: ArchiveBatch, *, key: str | None) -> Job:
    result = scheduler.enqueue(
        session,
        kind=JobKind.archive_storyline,
        idempotency_key=key or f"archive:batch:{batch.id}",
        project_id=batch.project_id,
        target_type="archive_batch",
        target_id=str(batch.id),
        payload={"batch_id": str(batch.id)},
    )
    return result.job


def _collect_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    message_ids: list[str] | None,
    chapter_revisions: list[dict[str, Any]] | None,
) -> list[SourceInput]:
    """读出选中的来源原文。任何一条不属于本作品都直接拒绝整批（不做"部分成功"）。"""
    sources: list[SourceInput] = []
    for raw in message_ids or []:
        message_id = _as_uuid(raw, kind="消息")
        row = session.execute(
            select(AgentMessage, AgentSession)
            .join(AgentSession, AgentSession.id == AgentMessage.session_id)
            .where(AgentMessage.id == message_id)
        ).first()
        if row is None:
            raise archive_source_invalid(reason="消息不存在", message_id=str(message_id))
        message, agent_session = row
        if agent_session.project_id != project_id:
            raise archive_source_invalid(
                reason="这条消息所属的会话不在本作品里", message_id=str(message_id), session_id=str(agent_session.id)
            )
        text = message_text(message)
        if not text.strip():
            raise archive_source_invalid(reason="这条消息没有可归档的文字", message_id=str(message_id))
        sources.append(
            SourceInput(
                kind=ArchiveSourceKind.message,
                source_id=str(message.id),
                session_id=agent_session.id,
                message_id=message.id,
                excerpt=text,
            )
        )

    for rev_raw in chapter_revisions or []:
        chapter_id = _as_uuid(rev_raw.get("chapter_id") or rev_raw.get("id"), kind="章节")
        chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
        if chapter is None:
            raise archive_source_invalid(reason="章节不存在", chapter_id=str(chapter_id))
        if chapter.project_id != project_id:
            raise archive_source_invalid(reason="这一章属于另一个作品", chapter_id=str(chapter_id))
        revision = rev_raw.get("revision")
        revision = int(revision) if revision is not None else (chapter.finalized_revision or chapter.current_revision)
        if revision <= 0:
            raise archive_source_invalid(reason="这一章还没有正文", chapter_id=str(chapter_id))
        content = chapter_service.revision_content(session, chapter_id=chapter.id, revision=revision)
        sources.append(
            SourceInput(
                kind=ArchiveSourceKind.chapter_revision,
                source_id=f"{chapter.id}:{revision}",
                chapter_id=chapter.id,
                revision=revision,
                excerpt=content,
            )
        )
    return sources


def message_text(message: AgentMessage) -> str:
    """取消息里的正文部分（引用/工具片段不算归档内容）。"""
    pieces: list[str] = []
    for part in message.parts or []:
        if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
            pieces.append(part["text"])
    return "\n".join(pieces)


# ---------------------------------------------------------------- 生成候选


def generate_candidate(
    session: Session,
    *,
    batch_id: uuid.UUID,
    chat_fn: Any | None = None,
) -> dict[str, Any]:
    """跑一次归档：读基础快照 + 来源 → 模型出操作 → 校验合并 → 存候选。"""
    batch = get_batch(session, batch_id)
    storyline = storyline_service.get_storyline(session, batch.storyline_id)
    sources = list(
        session.scalars(
            select(ArchiveSource).where(ArchiveSource.batch_id == batch.id).order_by(ArchiveSource.created_at)
        ).all()
    )
    base_entries = _base_entries(session, storyline=storyline, version=batch.base_snapshot_version)
    chapters = _plot_chapters(session, storyline=storyline)

    batch.status = ArchiveStatus.running
    batch.attempts += 1
    session.commit()

    model = resolve_model(session)
    enforce_local_only(session, project_id=storyline.project_id, model=model, tool="archive_storyline")
    batch.model_name = model.model_name
    session.commit()

    user_prompt = ARCHIVE_USER_TEMPLATE.format(
        project_title=_project_title(session, storyline.project_id),
        title=storyline.title,
        description=storyline.description or "（无）",
        base_version=batch.base_snapshot_version,
        base_entries=_render_base_entries(base_entries),
        chapters=_render_chapters(chapters),
        sources=_render_sources(sources),
    )
    runner = chat_fn or chat_completion
    reply = runner(
        model=model,
        messages=[
            {"role": "system", "content": ARCHIVE_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        tools=[],
    )
    summary, ops, parse_problems = parse_ops(reply.content)
    merged = merge_ops(
        base_entries=base_entries,
        ops=ops,
        known_source_ids={_source_ref_id(item) for item in sources},
        chapter_indexes={str(chapter["chapter_id"]): int(chapter["chapter_index"]) for chapter in chapters},
    )
    problems = [*parse_problems, *merged.problems]

    batch.candidate = {
        "summary": summary,
        "entries": merged.entries,
        "problems": problems,
        "ops_applied": merged.applied,
        "source_count": len(sources),
        "diff": diff_entries(base_entries, merged.entries),
    }
    batch.status = ArchiveStatus.needs_review
    batch.error = ""
    session.commit()
    session.refresh(batch)
    logger.info("归档批次 %s 生成候选：%s 条操作，%s 个问题", batch.id, merged.applied, len(problems))
    return dict(batch.candidate or {})


def handle_archive_job(session: Session, job: Job) -> dict[str, Any]:
    """`jobs` 里 `archive_storyline` 的 handler。

    失败必须把批次置成 `failed` 并留下原因：否则界面会一直显示"生成候选"，
    而任务早就死了（"静默失败"是本项目明确要避免的路径）。
    """
    payload = job.payload or {}
    batch_id = payload.get("batch_id") or job.target_id
    if not batch_id:
        raise ValueError("归档任务缺少 batch_id")
    try:
        candidate = generate_candidate(session, batch_id=uuid.UUID(str(batch_id)))
    except Exception as exc:
        code = getattr(exc, "code", None)
        message = getattr(exc, "message", None) or str(exc)
        detail = f"{code}: {message}" if code else f"{type(exc).__name__}: {message}"
        _mark_batch_failed(batch_id=uuid.UUID(str(batch_id)), error=detail)
        raise
    return {
        "stage": "needs_review",
        "batch_id": str(batch_id),
        "ops_applied": candidate.get("ops_applied", 0),
        "entries": len(candidate.get("entries") or []),
        "problems": (candidate.get("problems") or [])[:10],
    }


def _mark_batch_failed(*, batch_id: uuid.UUID, error: str) -> None:
    """用**独立会话**记录失败：handler 的会话此刻可能已经不可用。"""
    from wenmo.storage.session import SessionLocal

    with SessionLocal() as probe:
        batch = probe.scalars(select(ArchiveBatch).where(ArchiveBatch.id == batch_id)).first()
        if batch is None or batch.status == ArchiveStatus.applied:
            return
        batch.status = ArchiveStatus.failed
        batch.error = error[:2000]
        probe.commit()


def _base_entries(session: Session, *, storyline: Storyline, version: int) -> list[dict[str, Any]]:
    if version <= 0:
        return []
    try:
        snapshot = storyline_service.get_snapshot(session, storyline_id=storyline.id, version=version)
    except ApiError:
        return []
    return [dict(entry) for entry in (snapshot.entries or [])]


def _plot_chapters(session: Session, *, storyline: Storyline) -> list[dict[str, Any]]:
    rows = session.execute(
        select(Chapter).where(Chapter.project_id == storyline.project_id).order_by(Chapter.global_index)
    ).scalars()
    linked = {str(item.chapter.id) for item in storyline_service.chapters_of(session, storyline_id=storyline.id)}
    out: list[dict[str, Any]] = []
    for chapter in list(rows)[:MAX_PLOT_CHAPTERS]:
        out.append(
            {
                "chapter_id": chapter.id,
                "chapter_index": chapter.global_index,
                "title": chapter.title,
                "linked": str(chapter.id) in linked,
            }
        )
    return out


def _render_base_entries(entries: list[dict[str, Any]]) -> str:
    if not entries:
        return "（还没有任何条目，这是这条线的第一次归档）"
    lines: list[str] = []
    for entry in entries:
        plot = entry.get("plot") or {}
        lines.append(
            "- {key} / {section} / {title} / {detail} / 第 {index} 章（chapter_id={chapter_id}，场景 {scene}）".format(
                key=entry.get("key", ""),
                section=entry.get("section", ""),
                title=entry.get("title", ""),
                detail=(entry.get("detail") or "")[:160],
                index=plot.get("chapter_index") if plot.get("chapter_index") is not None else "?",
                chapter_id=plot.get("chapter_id") or "",
                scene=plot.get("scene_order", 0),
            )
        )
    return "\n".join(lines)


def _render_chapters(chapters: list[dict[str, Any]]) -> str:
    if not chapters:
        return "（这部作品还没有章节）"
    return "\n".join(
        "- {chapter_id} / 第 {index} 章 / {title}{linked}".format(
            chapter_id=item["chapter_id"],
            index=item["chapter_index"],
            title=item["title"],
            linked="（已关联本线）" if item["linked"] else "",
        )
        for item in chapters
    )


def _render_sources(sources: list[ArchiveSource]) -> str:
    if not sources:
        return "（没有来源）"
    total = 0
    blocks: list[str] = []
    for item in sources:
        excerpt = (item.excerpt or "").strip()
        remaining = MAX_TOTAL_SOURCE_CHARS - total
        if remaining <= 0:
            blocks.append(f"- {_source_ref_id(item)} / {item.kind} / （超出本轮总字数上限，已省略）")
            continue
        piece = excerpt[: min(MAX_SOURCE_CHARS, remaining)]
        total += len(piece)
        where = ""
        if item.kind == ArchiveSourceKind.chapter_revision and item.chapter_id is not None:
            where = f"章节 {item.chapter_id} 的 r{item.revision}"
        elif item.session_id is not None:
            where = f"会话 {item.session_id}"
        blocks.append(f"- {_source_ref_id(item)} / {item.kind} / {where}\n{piece}")
    return "\n\n".join(blocks)


def _source_ref_id(item: ArchiveSource) -> str:
    """给模型看的来源 id：消息就是消息 id；章修订用 `章ID:rN`（与 ArchiveSource.source_id 一致）。"""
    if item.kind == ArchiveSourceKind.message and item.message_id is not None:
        return str(item.message_id)
    if item.chapter_id is not None:
        return f"{item.chapter_id}:r{item.revision}"
    return str(item.id)


# ---------------------------------------------------------------- 模型输出解析


def parse_ops(raw: str) -> tuple[str, list[dict[str, Any]], list[str]]:
    """宽容解析 `{"summary": ..., "ops": [...]}`（模型偶尔包 ```json 或直接给数组）。"""
    problems: list[str] = []
    text = (raw or "").strip()
    if "```" in text:
        parts = [part for part in text.split("```") if "{" in part or "[" in part]
        text = parts[0] if parts else text
        text = text.removeprefix("json").strip()
    payload: Any
    try:
        payload = json.loads(text)
    except ValueError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return "", [], ["模型输出不是 JSON"]
        try:
            payload = json.loads(text[start : end + 1])
        except ValueError:
            return "", [], ["模型输出不是 JSON"]

    summary = ""
    ops_raw: list[Any] = []
    if isinstance(payload, dict):
        summary = str(payload.get("summary") or "")
        items = payload.get("ops")
        if isinstance(items, list):
            ops_raw = items
        else:
            entries = payload.get("entries")
            if isinstance(entries, list):
                ops_raw = entries  # 退路：模型直接给了完整条目
    elif isinstance(payload, list):
        ops_raw = payload
    ops = [item for item in ops_raw if isinstance(item, dict)]
    if len(ops) > MAX_OPS:
        problems.append(f"操作过多（{len(ops)} 条），只取前 {MAX_OPS} 条")
        ops = ops[:MAX_OPS]
    if not ops:
        problems.append("模型没有输出任何操作")
    return summary, ops, problems


# ---------------------------------------------------------------- 校验与合并


def merge_ops(
    *,
    base_entries: list[dict[str, Any]],
    ops: list[dict[str, Any]],
    known_source_ids: set[str],
    chapter_indexes: dict[str, int],
) -> _MergeState:
    """把增量操作合并成"下一版完整条目"。

    服务端在这里做的事，模型做不了也不该做：
    - 章序一律按 `chapters.global_index` 现算（不信模型给的 chapter_index）
    - 章 ID 必须在本作品里，否则算"没有坐标"，进待确认
    - 来源 id 必须出现在本批次的来源清单里，否则丢掉并记问题
    """
    state = _MergeState(entries=[dict(entry) for entry in base_entries])
    by_key = {str(entry.get("key") or ""): entry for entry in state.entries}

    for raw in ops:
        op = str(raw.get("op") or raw.get("action") or "add").strip().lower()
        key = str(raw.get("key") or "").strip()
        title = str(raw.get("title") or raw.get("name") or "").strip()
        section = str(raw.get("section") or "").strip().lower()
        if op in {"discard", "废弃"}:
            if key and key in by_key:
                by_key[key]["section"] = SnapshotSection.discarded
                by_key[key]["section_label"] = SECTION_LABELS[SnapshotSection.discarded]
                by_key[key]["detail"] = str(raw.get("detail") or by_key[key].get("detail") or "")[:2000]
                state.applied += 1
            else:
                state.problems.append(f"要废弃的条目找不到（key={key or '空'}）")
            continue

        plot = _server_plot(raw.get("plot"), chapter_indexes=chapter_indexes)
        plot_complete = plot["chapter_id"] is not None and plot["chapter_index"] is not None
        sources = _verified_sources(raw.get("sources"), known_source_ids=known_source_ids, problems=state.problems)
        fields = {
            "section": section if section in SECTION_LABELS else SnapshotSection.happened,
            "section_label": SECTION_LABELS.get(section, SECTION_LABELS[SnapshotSection.happened]),
            "title": title[:200],
            "detail": str(raw.get("detail") or raw.get("summary") or "").strip()[:2000],
            "plot": plot,
            "plot_complete": plot_complete,
            "sources": sources,
        }
        if raw.get("confidence") in {"fact", "plan"}:
            fields["confidence"] = raw["confidence"]

        if op == "update" and key and key in by_key:
            by_key[key].update(fields)
            if not fields["title"]:
                by_key[key]["title"] = str(by_key[key].get("title") or key)[:200]
            state.applied += 1
        elif op == "update":
            state.problems.append(f"要修正的条目找不到（key={key or '空'}），按新增处理")
            state.applied += _add_entry(state, by_key, fields, key=key, title=title)
        else:
            state.applied += _add_entry(state, by_key, fields, key=key, title=title)

        if title and not plot_complete:
            state.problems.append(f"{title}：缺少剧情坐标（哪一章可以开始使用）")

    state.problems.extend(_detect_conflicts(state.entries))
    return state


def _add_entry(
    state: _MergeState,
    by_key: dict[str, dict[str, Any]],
    fields: dict[str, Any],
    *,
    key: str,
    title: str,
) -> int:
    if not title:
        state.problems.append("有一条新增条目缺少标题，已丢弃")
        return 0
    entry_key = key or title
    if entry_key in by_key:
        entry_key = f"{entry_key}-{len(state.entries) + 1}"
        state.problems.append(f"{title}：与已有条目同名但 key 不同，已另建一条（请确认是否重复）")
    entry: dict[str, Any] = {
        "key": entry_key[:120],
        **fields,
        "title": title[:200],
        "section_label": SECTION_LABELS.get(fields["section"], fields["section"]),
    }
    state.entries.append(entry)
    by_key[entry_key] = entry
    return 1


def _server_plot(raw: Any, *, chapter_indexes: dict[str, int]) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    chapter_id = str(data.get("chapter_id") or "").strip()
    index = chapter_indexes.get(chapter_id)
    if chapter_id and index is None:
        # 模型编了一个不在本作品里的章：当没给坐标（而不是把假坐标写进快照）
        chapter_id = ""
    known_at = _as_int(data.get("known_at_chapter_index"))
    reveal_at = _as_int(data.get("reveal_at_chapter_index"))
    return {
        "chapter_id": chapter_id or None,
        "chapter_index": index,
        "scene_order": _as_int(data.get("scene_order")) or 0,
        "known_at_chapter_index": known_at if known_at is not None else index,
        "reveal_at_chapter_index": reveal_at,
    }


def _verified_sources(raw: Any, *, known_source_ids: set[str], problems: list[str]) -> list[dict[str, Any]]:
    items = raw if isinstance(raw, list) else []
    out: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            ref = str(item.get("id") or item.get("source_id") or "").strip()
            kind = str(item.get("kind") or "")[:24]
            chapter_id = str(item.get("chapter_id") or "")[:64] or None
            excerpt = str(item.get("excerpt") or "")[:400]
        else:
            ref = str(item).strip()
            kind, chapter_id, excerpt = "", None, ""
        if not ref:
            continue
        if ref not in known_source_ids:
            problems.append(f"来源 {ref} 不在本次选中的来源里，已忽略")
            continue
        out.append({"kind": kind, "id": ref, "chapter_id": chapter_id, "excerpt": excerpt})
    return out[:12]


def _detect_conflicts(entries: list[dict[str, Any]]) -> list[str]:
    """同名不同说法的条目要提交作者裁决（不是悄悄留两条）。"""
    problems: list[str] = []
    seen: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if entry.get("section") == SnapshotSection.discarded:
            continue
        title = str(entry.get("title") or "")
        if not title:
            continue
        previous = seen.get(title)
        if previous is None:
            seen[title] = entry
            continue
        if (previous.get("detail") or "") != (entry.get("detail") or ""):
            problems.append(f"{title}：同一件事有两种说法（{previous.get('key')} / {entry.get('key')}），请裁决")
    return problems


def _as_uuid(raw: Any, *, kind: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError) as exc:
        raise archive_source_invalid(reason=f"{kind} id 不是合法 UUID", id=str(raw)) from exc


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _project_title(session: Session, project_id: uuid.UUID) -> str:
    from wenmo.storage.models.writing import Project

    return str(session.scalars(select(Project.title).where(Project.id == project_id)).first() or "")


# ---------------------------------------------------------------- 差异


def diff_entries(base_entries: list[dict[str, Any]], candidate_entries: list[dict[str, Any]]) -> dict[str, Any]:
    """对比两版条目：新增 / 修正 / 废弃 / 未变。界面左栏的"变更列表"直接用这个。"""
    base_by_key = {str(entry.get("key") or ""): entry for entry in base_entries}
    candidate_by_key = {str(entry.get("key") or ""): entry for entry in candidate_entries}

    added: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    discarded: list[dict[str, Any]] = []
    unchanged = 0

    for key, entry in candidate_by_key.items():
        previous = base_by_key.get(key)
        if previous is None:
            if entry.get("section") == SnapshotSection.discarded:
                continue
            added.append(_diff_item(entry))
            continue
        changed_fields = [
            field
            for field in ("section", "title", "detail", "plot")
            if (previous.get(field) or "") != (entry.get(field) or "")
        ]
        if entry.get("section") == SnapshotSection.discarded and previous.get("section") != SnapshotSection.discarded:
            discarded.append(_diff_item(entry, reason="新标为已废弃"))
        elif changed_fields:
            updated.append(_diff_item(entry, changed=changed_fields))
        else:
            unchanged += 1

    for key, entry in base_by_key.items():
        if key not in candidate_by_key:
            discarded.append(_diff_item(entry, reason="这一版不再包含"))

    return {
        "added": added,
        "updated": updated,
        "discarded": discarded,
        "unchanged": unchanged,
        "added_count": len(added),
        "updated_count": len(updated),
        "discarded_count": len(discarded),
    }


def _diff_item(entry: dict[str, Any], *, changed: list[str] | None = None, reason: str = "") -> dict[str, Any]:
    plot = entry.get("plot") or {}
    item = {
        "key": entry.get("key"),
        "section": entry.get("section"),
        "section_label": entry.get("section_label") or SECTION_LABELS.get(str(entry.get("section")), ""),
        "title": entry.get("title"),
        "detail": entry.get("detail"),
        "plot": plot,
        "plot_complete": bool(entry.get("plot_complete")),
        "sources": entry.get("sources") or [],
    }
    if changed:
        item["changed_fields"] = changed
    if reason:
        item["reason"] = reason
    return item


# ---------------------------------------------------------------- 确认成新快照


def apply_batch(
    session: Session,
    *,
    batch_id: uuid.UUID,
    decisions: list[dict[str, Any]] | None = None,
    note: str = "",
    summary: str | None = None,
) -> ApplyOutcome:
    """作者确认：按逐条决定合成条目，校验基础版本仍最新，然后追加一版快照。

    并发保护：`base_snapshot_version != storyline.current_snapshot_version` 时
    `409 SNAPSHOT_STALE`，一个字都不写（批次留成 `stale`，可重新生成后确认）。
    """
    batch = get_batch(session, batch_id)
    if batch.status == ArchiveStatus.applied and batch.applied_snapshot_version is not None:
        snapshot = storyline_service.get_snapshot(
            session, storyline_id=batch.storyline_id, version=batch.applied_snapshot_version
        )
        return ApplyOutcome(snapshot=snapshot, already_applied=True)
    if batch.status not in {ArchiveStatus.needs_review, ArchiveStatus.stale, ArchiveStatus.failed}:
        raise archive_batch_not_reviewable(status=batch.status)

    candidate = batch.candidate or {}
    entries = list(candidate.get("entries") or [])
    if batch.status == ArchiveStatus.stale:
        raise snapshot_stale(
            base_version=batch.base_snapshot_version,
            current_version=_current_version(session, batch.storyline_id),
        )

    applied_entries, counts = apply_decisions(entries, decisions or [])
    if not applied_entries:
        raise ApiError(
            409,
            "ARCHIVE_NOTHING_TO_APPLY",
            "这次归档没有剩下任何条目（全部被拒绝或编辑清空），没有生成新快照",
            context={"batch_id": str(batch.id)},
        )

    storyline = (
        session.execute(select(Storyline).where(Storyline.id == batch.storyline_id).with_for_update()).scalars().first()
    )
    if storyline is None:
        raise storyline_not_found(batch.storyline_id)
    if storyline.current_snapshot_version != batch.base_snapshot_version:
        batch.status = ArchiveStatus.stale
        session.commit()
        raise snapshot_stale(
            base_version=batch.base_snapshot_version, current_version=storyline.current_snapshot_version
        )

    snapshot = storyline_service.create_snapshot(
        session,
        storyline_id=storyline.id,
        entries=applied_entries,
        base_version=batch.base_snapshot_version,
        created_by="author",
        prompt_version=batch.prompt_version,
        model_name=batch.model_name,
        source_batch_id=batch.id,
        note=note,
        summary=summary if summary is not None else str(candidate.get("summary") or ""),
    )
    batch.status = ArchiveStatus.applied
    batch.applied_snapshot_version = snapshot.version
    batch.applied_at = datetime.now(UTC)
    batch.reviewed_at = datetime.now(UTC)
    batch.review = {
        "decisions": decisions or [],
        "accepted": counts["accepted"],
        "rejected": counts["rejected"],
        "edited": counts["edited"],
        "note": note,
        "problems": candidate.get("problems") or [],
        "applied_snapshot_version": snapshot.version,
        "at": datetime.now(UTC).isoformat(),
    }
    session.commit()
    session.refresh(snapshot)
    return ApplyOutcome(
        snapshot=snapshot,
        already_applied=False,
        accepted=counts["accepted"],
        rejected=counts["rejected"],
        edited=counts["edited"],
    )


def apply_decisions(
    entries: list[dict[str, Any]], decisions: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """逐条接受 / 编辑 / 拒绝。没被点名的条目按"接受"处理（作者默认全收）。"""
    by_key = {str(entry.get("key") or ""): dict(entry) for entry in entries}
    order = [str(entry.get("key") or "") for entry in entries]
    counts = {"accepted": 0, "rejected": 0, "edited": 0}
    decided: set[str] = set()

    for decision in decisions:
        key = str(decision.get("key") or "")
        if not key or key not in by_key:
            continue
        decided.add(key)
        action = str(decision.get("action") or "accept").strip().lower()
        if action == "reject":
            by_key.pop(key, None)
            counts["rejected"] += 1
        elif action == "edit":
            patch = decision.get("entry")
            if isinstance(patch, dict):
                target = by_key[key]
                for field in ("title", "detail", "section", "plot", "sources"):
                    if field in patch:
                        target[field] = patch[field]
                if "section" in patch:
                    target["section_label"] = SECTION_LABELS.get(str(patch["section"]), str(patch["section"]))
                normalized, _ = storyline_service.normalize_entries([target])
                if normalized:
                    by_key[key] = normalized[0]
            counts["edited"] += 1
        else:
            counts["accepted"] += 1

    remaining = [by_key[key] for key in order if key in by_key]
    # 作者没点名的条目按"接受"算：默认全收，减少一次性操作
    counts["accepted"] += sum(1 for item in remaining if str(item.get("key") or "") not in decided)
    return remaining, counts


# ---------------------------------------------------------------- 重试 / 重新生成


def retry_batch(session: Session, *, batch_id: uuid.UUID) -> ArchiveBatchResult:
    """失败/过期的批次重新生成候选（基于**当前**快照，覆盖过期的基础版本）。"""
    batch = get_batch(session, batch_id)
    if batch.status == ArchiveStatus.applied:
        raise archive_batch_not_reviewable(status=batch.status)
    storyline = storyline_service.get_storyline(session, batch.storyline_id)
    if storyline.status != StorylineStatus.active:
        raise storyline_closed(storyline_id=storyline.id, version=storyline.closed_snapshot_version)
    return _reset_for_retry(session, batch=batch, storyline=storyline)


def _reset_for_retry(session: Session, *, batch: ArchiveBatch, storyline: Storyline) -> ArchiveBatchResult:
    batch.status = ArchiveStatus.pending
    batch.base_snapshot_version = storyline.current_snapshot_version
    batch.candidate = None
    batch.review = None
    batch.error = ""
    batch.applied_snapshot_version = None
    batch.applied_at = None
    session.commit()
    session.refresh(batch)
    job = _enqueue_batch(session, batch, key=f"archive:batch:{batch.id}:retry{datetime.now(UTC).timestamp():.0f}")
    return ArchiveBatchResult(batch=batch, created=False, job=job)


# ---------------------------------------------------------------- 查询


def get_batch(session: Session, batch_id: uuid.UUID) -> ArchiveBatch:
    batch = session.scalars(select(ArchiveBatch).where(ArchiveBatch.id == batch_id)).first()
    if batch is None:
        raise archive_batch_not_found(batch_id)
    return batch


def sources_of(session: Session, *, batch_id: uuid.UUID) -> list[ArchiveSource]:
    return list(
        session.scalars(
            select(ArchiveSource).where(ArchiveSource.batch_id == batch_id).order_by(ArchiveSource.created_at)
        ).all()
    )


def list_batches(
    session: Session, *, storyline_id: uuid.UUID, status: str | None = None, limit: int = 50
) -> list[ArchiveBatch]:
    query = select(ArchiveBatch).where(ArchiveBatch.storyline_id == storyline_id)
    if status:
        query = query.where(ArchiveBatch.status == status)
    return list(session.scalars(query.order_by(ArchiveBatch.created_at.desc()).limit(limit)).all())


def batch_detail(session: Session, batch: ArchiveBatch) -> dict[str, Any]:
    """审核页需要的一切：候选条目、差异、问题、来源清单、审核记录。"""
    candidate = batch.candidate or {}
    sources = sources_of(session, batch_id=batch.id)
    return {
        "id": str(batch.id),
        "project_id": str(batch.project_id),
        "storyline_id": str(batch.storyline_id),
        "status": batch.status,
        "status_label": ARCHIVE_STATUS_LABELS.get(batch.status, batch.status),
        "base_snapshot_version": batch.base_snapshot_version,
        "applied_snapshot_version": batch.applied_snapshot_version,
        "prompt_version": batch.prompt_version,
        "model_name": batch.model_name,
        "error": batch.error,
        "attempts": batch.attempts,
        "created_at": batch.created_at.isoformat(),
        "applied_at": batch.applied_at.isoformat() if batch.applied_at else None,
        "summary": candidate.get("summary", ""),
        "entries": candidate.get("entries") or [],
        "problems": candidate.get("problems") or [],
        "diff": candidate.get("diff") or {"added": [], "updated": [], "discarded": [], "unchanged": 0},
        "ops_applied": candidate.get("ops_applied", 0),
        "review": batch.review,
        "sources": [
            {
                "id": str(item.id),
                "ref": _source_ref_id(item),
                "kind": item.kind,
                "session_id": str(item.session_id) if item.session_id else None,
                "message_id": str(item.message_id) if item.message_id else None,
                "chapter_id": str(item.chapter_id) if item.chapter_id else None,
                "revision": item.revision,
                "chars": item.chars,
                "excerpt": (item.excerpt or "")[:400],
            }
            for item in sources
        ],
    }


def _current_version(session: Session, storyline_id: uuid.UUID) -> int:
    value = session.scalars(select(Storyline.current_snapshot_version).where(Storyline.id == storyline_id)).first()
    return int(value or 0)


__all__ = [
    "ARCHIVE_PROMPT_VERSION",
    "ARCHIVE_SYSTEM_PROMPT",
    "ARCHIVE_USER_TEMPLATE",
    "ApplyOutcome",
    "ArchiveBatchResult",
    "apply_batch",
    "apply_decisions",
    "batch_detail",
    "create_batch",
    "diff_entries",
    "generate_candidate",
    "get_batch",
    "handle_archive_job",
    "list_batches",
    "merge_ops",
    "message_text",
    "parse_ops",
    "retry_batch",
]
