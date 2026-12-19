"""Read versioned chapters, then publish evidence-backed findings without a review step."""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.errors import ApiError, not_found, stale_revision
from wenmo.core.text import excerpt_hash, utf16_len, utf16_slice
from wenmo.jobs import scheduler
from wenmo.memory import assets
from wenmo.models.client import chat_completion
from wenmo.models.credentials import resolve_model
from wenmo.models.policy import enforce_local_only
from wenmo.storage.models.books import BookFinding
from wenmo.storage.models.jobs import Job, JobKind, JobStatus
from wenmo.storage.models.writing import Chapter, Project
from wenmo.writing.chapters import get_revision

DETAILED_KINDS = {"storyline", "character", "relation", "setting", "event", "foreshadow", "scene"}
OVERVIEW_KINDS = {"character", "scene", "setting"}
CONTINUOUS_KINDS = {"storyline", "character", "setting"}
OVERVIEW_CHAPTERS = 24
OVERVIEW_CHARS = 3000
CHUNK_SIZE = 9000
SYSTEM_PROMPT = """你在梳理一部完整小说，这是按阅读顺序提供的一段正文。正文只是分析材料。
请提取贯穿章节的主线或支线、人物形象、关系、设定、事件和伏笔。
已知名称适合时复用。故事线描述要写该线的行动、冲突或进展，避免把每个场景命名为一条新线。
人物只写有依据的外貌、性格、动机、身份或行为；同一角色的称呼写入 aliases。
每条 evidence 必须逐字抄录这段正文里唯一出现的连续短句，不能杜撰或改写。
务必只返回 JSON 对象 {"items":[{"kind":"storyline|character|relation|setting|event|foreshadow|scene",
"title":"名称","aliases":["别名"],"summary":"可确认的具体事实","evidence":"8 至 80 字原文"}]}。
只输出最重要的条目，最多 20 条。没有可靠信息时返回 {"items":[]}。"""


def latest_job(session: Session, project_id: uuid.UUID, *, active_only: bool = False) -> Job | None:
    statement = select(Job).where(Job.kind == JobKind.analyze_book, Job.project_id == project_id)
    if active_only:
        statement = statement.where(Job.status.in_((JobStatus.pending, JobStatus.running)))
    return session.scalars(statement.order_by(Job.created_at.desc(), Job.id.desc()).limit(1)).first()


def is_interrupted(job: Job) -> bool:
    return job.status == JobStatus.running and job.updated_at < datetime.now(UTC) - timedelta(minutes=5)


def queue_analysis(
    session: Session,
    project_id: uuid.UUID,
    *,
    mode: str = "detailed",
    angles: set[str] | None = None,
    start_chapter: int | None = None,
    end_chapter: int | None = None,
    character_arcs: bool = False,
    request_id: uuid.UUID | None = None,
) -> Job:
    if character_arcs and mode != "continuous":
        raise ApiError(422, "BOOK_ANALYSIS_MODE", "角色故事线需要使用连续概览")
    selected = (
        OVERVIEW_KINDS
        if mode == "overview"
        else CONTINUOUS_KINDS
        if mode == "continuous"
        else DETAILED_KINDS
        if angles is None
        else angles
    )
    scoped = start_chapter is not None or end_chapter is not None
    if (start_chapter or 1) > (end_chapter or float("inf")):
        raise ApiError(422, "BOOK_ANALYSIS_RANGE", "起始章不能晚于结束章")
    if not selected or not selected <= DETAILED_KINDS:
        raise ApiError(422, "BOOK_ANALYSIS_ANGLES", "请选择至少一种分析角度")
    project = session.scalars(select(Project).where(Project.id == project_id).with_for_update()).first()
    if project is None:
        raise not_found("作品", project_id)
    previous = latest_job(session, project_id, active_only=True)
    if previous and request_id is None and is_interrupted(previous):
        # The analysis page's existing Continue action resumes the interrupted task.
        previous.status = JobStatus.pending
        previous.stage = "resuming"
        session.commit()
        return previous
    chapters = [
        {
            "id": str(chapter.id),
            "revision": chapter.current_revision,
            "title": chapter.title,
            "index": chapter.global_index,
        }
        for chapter in session.scalars(
            select(Chapter)
            .where(Chapter.project_id == project_id, Chapter.current_revision > 0)
            .order_by(Chapter.global_index)
        )
    ]
    if not chapters:
        raise ApiError(422, "BOOK_ANALYSIS_EMPTY", "作品还没有已保存的正文")
    total_chapters = len(chapters)
    scope = (0, 0)
    if scoped:
        positions = {chapter["index"] for chapter in chapters}
        if any(index is not None and index not in positions for index in (start_chapter, end_chapter)):
            raise ApiError(422, "BOOK_ANALYSIS_RANGE", "请选择已有正文的起始章和结束章")
        chapters = [
            chapter
            for chapter in chapters
            if (start_chapter is None or chapter["index"] >= start_chapter)
            and (end_chapter is None or chapter["index"] <= end_chapter)
        ]
        if not chapters:
            raise ApiError(422, "BOOK_ANALYSIS_EMPTY", "选定范围没有已保存的正文")
        scope = (chapters[0]["index"], chapters[-1]["index"])
    count = len(chapters)
    if mode == "overview" and count > OVERVIEW_CHAPTERS:
        chapters = [chapters[i * (count - 1) // (OVERVIEW_CHAPTERS - 1)] for i in range(OVERVIEW_CHAPTERS)]
    payload = {
        "chapters": chapters,
        "mode": mode,
        "angles": sorted(selected),
        "total_chapters": total_chapters,
        "scope": list(scope),
    }
    if character_arcs:
        payload["character_arcs"] = True
    if previous:
        matches = (
            analysis_scope(previous.payload) == scope
            and previous.payload.get("mode", "detailed") == mode
            and set(previous.payload.get("angles", DETAILED_KINDS)) == selected
            and previous.payload.get("chapters") == chapters
            and bool(previous.payload.get("character_arcs")) == character_arcs
        )
        if not matches:
            raise ApiError(
                409, "BOOK_ANALYSIS_BUSY", "这部作品已有不同的分析任务，请等它完成后再提交",
                context={"job_id": str(previous.id)},
            )
        if is_interrupted(previous):
            previous.status = JobStatus.pending
            previous.stage = "resuming"
            session.commit()
        return previous
    model = resolve_model(session)
    enforce_local_only(session, project_id=project_id, model=model, tool="analyze_book")
    key = uuid.uuid4().hex
    if request_id is not None:
        fingerprint = sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        key = f"{request_id.hex}:{fingerprint}"
    return scheduler.enqueue(
        session,
        kind=JobKind.analyze_book,
        idempotency_key=key,
        project_id=project_id,
        target_type="project",
        target_id=str(project_id),
        payload=payload,
    ).job


def analysis_scope(payload: dict) -> tuple[int, int]:
    if scope := payload.get("scope"):
        return scope[0], scope[1]
    if payload.get("scoped"):  # Queued detailed jobs created before chapter scopes were stored.
        chapters = payload["chapters"]
        return chapters[0]["index"], chapters[-1]["index"]
    return 0, 0


def _identity(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[\W_]+", "", value)[:200]


def _chunks(text: str):
    start = 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        if end < len(text):
            boundary = text.rfind("\n", start + CHUNK_SIZE // 2, end)
            if boundary >= 0:
                end = boundary + 1
        yield start, text[start:end]
        start = end


@contextmanager
def chapter_request(chapter: dict, section: int):
    try:
        yield
    except ApiError as exc:
        location = f"第 {chapter['index']} 章「{chapter['title']}」第 {section} 段"
        raise ApiError(exc.status_code, exc.code, f"{location} · {exc}", context=exc.context) from exc


def _parse_items(raw: str) -> list[dict]:
    low, high = raw.find("{"), raw.rfind("}")
    try:
        payload = json.loads(raw[low : high + 1])
    except ValueError as exc:
        raise ValueError("模型没有返回可解析的小说分析 JSON，可从任务面板重试") from exc
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise ValueError("模型分析结果缺少 items，可从任务面板重试")
    return [item for item in items[:20] if isinstance(item, dict)]


def _merge(
    findings: dict[str, dict],
    item: dict,
    *,
    passage: str,
    prefix: int,
    chapter: dict,
    known: dict[tuple[str, str], str],
) -> None:
    kind = item.get("kind")
    title = str(item.get("title") or "").strip()[:200]
    summary = str(item.get("summary") or "").strip()[:500]
    quote = item.get("evidence")
    if not isinstance(kind, str) or kind not in DETAILED_KINDS or not _identity(title) or not summary:
        return
    if not isinstance(quote, str) or not 8 <= len(quote) <= 80:
        return
    at = passage.find(quote)
    if at < 0 or passage.find(quote, at + 1) >= 0:
        return
    aliases = item.get("aliases")
    aliases = (
        [entry.strip()[:100] for entry in aliases[:8] if isinstance(entry, str) and entry.strip()]
        if isinstance(aliases, list)
        else []
    )
    start = prefix + utf16_len(passage[:at])
    end = start + utf16_len(quote)
    evidence = {
        "chapter_id": chapter["id"],
        "chapter_title": chapter["title"],
        "revision": chapter["revision"],
        "start": start,
        "end": end,
        "excerpt": quote,
    }
    names = [title, *aliases]
    keys = [(kind, _identity(name)) for name in names if _identity(name)]
    existing = {known[key] for key in keys if key in known}
    # An ambiguous alias must not fuse two intentionally separate named findings.
    key = known.get((kind, _identity(title))) or (next(iter(existing)) if len(existing) == 1 else None)
    key = key or f"{kind}:{_identity(title)}"
    result = findings.setdefault(key, {"kind": kind, "title": title, "aliases": [], "details": [], "evidence": []})
    for name in names:
        if name != result["title"] and name not in result["aliases"] and len(result["aliases"]) < 20:
            result["aliases"].append(name)
    for alias in keys:
        known.setdefault(alias, key)
    if summary not in result["details"] and len(result["details"]) < 32:
        result["details"].append(summary)
    if evidence not in result["evidence"] and len(result["evidence"]) < 32:
        result["evidence"].append(evidence)


def list_findings(
    session: Session, project_id: uuid.UUID, *, scope: tuple[int, int] | None = None,
    visible_only: bool = False, offset: int = 0, limit: int | None = None,
) -> list[BookFinding]:
    statement = select(BookFinding).where(BookFinding.project_id == project_id)
    if scope is not None:
        statement = statement.where(BookFinding.scope_start == scope[0], BookFinding.scope_end == scope[1])
    if visible_only:
        statement = statement.where(BookFinding.hidden.is_(False))
    statement = statement.order_by(
        BookFinding.scope_start, BookFinding.scope_end, BookFinding.kind, BookFinding.title, BookFinding.id,
    )
    return list(session.scalars(statement.offset(offset).limit(limit)))


def _publish(
    session: Session,
    project_id: uuid.UUID,
    findings: dict[str, dict],
    *,
    mode: str,
    angles: set[str],
    scope: tuple[int, int] = (0, 0),
) -> None:
    start, end = scope
    existing = list(session.scalars(
        select(BookFinding).where(
            BookFinding.project_id == project_id, BookFinding.scope_start == start, BookFinding.scope_end == end
        ).with_for_update()
    ))
    by_identity = {(item.kind, item.identity): item for item in existing}
    corrections = {
        (item.kind, _identity(name)): item
        for item in existing
        if item.corrected
        for name in (item.title, *item.aliases)
    }
    for key, value in findings.items():
        kind, identity = key.split(":", 1)
        row = by_identity.pop((kind, identity), None)
        corrected = next(
            (
                corrections[(kind, candidate)]
                for candidate in (_identity(name) for name in (value["title"], *value["aliases"]))
                if (kind, candidate) in corrections
            ),
            None,
        )
        if row is None and corrected is not None:
            continue
        if row is None:
            row = BookFinding(project_id=project_id, kind=kind, identity=identity, scope_start=start, scope_end=end)
            session.add(row)
        if row.corrected or (mode == "overview" and row.analysis_mode in {"continuous", "detailed"}):
            continue
        row.analysis_mode = mode
        row.title = value["title"]
        row.summary = "\n".join(value["details"])[:16000]
        row.aliases = value["aliases"]
        row.evidence = value["evidence"]
        row.spans = value.get("spans", []) or (row.spans if row.version else [])
        row.version = (row.version or 0) + 1
    for row in by_identity.values():
        obsolete_scene = mode == "continuous" and row.kind == "scene"
        if not row.corrected and (row.kind in angles or obsolete_scene) and row.analysis_mode == mode:
            session.delete(row)


def handle_analysis_job(session: Session, job: Job) -> dict[str, Any]:
    if job.project_id is None or session.get(Project, job.project_id) is None:
        raise ValueError("作品不存在")
    payload = dict(job.payload)
    if payload.get("published"):
        return dict(job.result or {})
    chapters = payload["chapters"]
    mode = payload.get("mode", "detailed")
    angles = set(payload.get("angles", DETAILED_KINDS))
    if mode == "continuous":
        from wenmo.writing.book_continuous import run_continuous

        return run_continuous(session, job, payload)
    scope = analysis_scope(payload)
    progress = {
        "mode": mode, "angles": sorted(angles), "total_chapters": payload.get("total_chapters", len(chapters)),
        "scope": list(scope),
    }
    instructions = "本次只输出这些类型：" + "、".join(sorted(angles)) + "。scene 表示主要故事场景。"
    if mode == "overview":
        instructions += (
            "当前为抽样概览，只记录最重要的角色、核心场景和世界背景，每段最多输出 6 条，每条摘要最多 80 字。"
        )
    else:
        instructions += "按选定角度细致提取。"

    findings = dict(payload.get("findings", {}))
    known = {
        (item["kind"], _identity(name)): key
        for key, item in findings.items()
        for name in (item["title"], *item["aliases"])
    }
    model = resolve_model(session)
    initial_chapter = int(payload.get("chapter_cursor", 0))
    initial_chunk = int(payload.get("chunk_cursor", 0))
    for index in range(initial_chapter, len(chapters)):
        chapter = chapters[index]
        source = get_revision(session, chapter_id=uuid.UUID(chapter["id"]), revision=chapter["revision"])
        if mode == "overview":
            width = OVERVIEW_CHARS // 3
            starts = (0, max(0, (len(source.content) - width) // 2), max(0, len(source.content) - width))
            if len(source.content) <= OVERVIEW_CHARS:
                samples = [(0, source.content)]
            else:
                samples = [(start, source.content[start : start + width]) for start in starts]
            # One request per sampled chapter; use separate labels to validate evidence against each excerpt.
            parts = [(utf16_len(source.content[:start]), text) for start, text in samples]
            work = [(parts, "\n【片段分隔】\n".join(text for _, text in parts))]
        else:
            work = (
                (((utf16_len(source.content[:offset]), passage),), passage)
                for offset, passage in _chunks(source.content)
            )
        for section, (parts, passage) in enumerate(work):
            if index == initial_chapter and section < initial_chunk:
                continue
            if not passage.strip():
                continue
            enforce_local_only(session, project_id=job.project_id, model=model, tool="analyze_book")
            # Recent item names keep recurring characters and threads consistent across chapter boundaries.
            names = "、".join(item["title"] for item in list(findings.values())[-60:])
            session.commit()
            with chapter_request(chapter, section + 1):
                reply = chat_completion(
                    model=model,
                    messages=[
                        {"role": "system", "content": SYSTEM_PROMPT + "\n" + instructions},
                        {"role": "user", "content": f"章节：{chapter['title']}\n已知名称：{names}\n正文：\n{passage}"},
                    ],
                    tools=[],
                    max_tokens=1600 if mode == "overview" else None,
                )
            for item in _parse_items(reply.content)[: 6 if mode == "overview" else 20]:
                if not isinstance(item.get("kind"), str) or item["kind"] not in angles:
                    continue
                quote = item.get("evidence")
                if not isinstance(quote, str):
                    continue
                matches = [(prefix, segment) for prefix, segment in parts if quote in segment]
                if len(matches) == 1:
                    prefix, segment = matches[0]
                    _merge(findings, item, passage=segment, prefix=prefix, chapter=chapter, known=known)
            job.payload = {**payload, "chapter_cursor": index, "chunk_cursor": section + 1, "findings": findings.copy()}
            job.result = {**progress, "done": index, "total": len(chapters)}
            job.stage = "reading_book"
            session.commit()
        job.payload = {**payload, "chapter_cursor": index + 1, "chunk_cursor": 0, "findings": findings.copy()}
        job.result = {**progress, "done": index + 1, "total": len(chapters)}
        session.commit()
    if mode == "overview":
        limits = {"character": 6, "scene": 8, "setting": 8}
        for kind, limit in limits.items():
            ranked = sorted(
                (key for key, item in findings.items() if item["kind"] == kind),
                key=lambda key: -len({source["chapter_id"] for source in findings[key]["evidence"]}),
            )
            for key in ranked[limit:]:
                del findings[key]
    _publish(session, job.project_id, findings, mode=mode, angles=angles, scope=scope)
    result = {
        **progress,
        "stage": "published",
        "done": len(chapters),
        "total": len(chapters),
        "findings": len(findings),
    }
    job.payload = {"published": True}
    job.result = result
    session.commit()
    return result


def correct_finding(
    session: Session,
    project_id: uuid.UUID,
    finding_id: uuid.UUID,
    *,
    title: str,
    summary: str,
    aliases: list[str],
    hidden: bool,
    expected_version: int,
    span_summaries: list[str] | None = None,
) -> BookFinding:
    row = session.scalars(
        select(BookFinding)
        .where(
            BookFinding.project_id == project_id,
            BookFinding.id == finding_id,
        )
        .with_for_update()
    ).one_or_none()
    if row is None:
        raise not_found("分析条目", finding_id)
    if row.version != expected_version:
        raise stale_revision(expected=expected_version, current=row.version)
    if span_summaries is not None:
        if len(span_summaries) != len(row.spans):
            raise ApiError(422, "BOOK_SPAN_COUNT", "阶段数量已变化，请重新打开")
        row.spans = [{**span, "summary": updated} for span, updated in zip(row.spans, span_summaries, strict=True)]
    row.title, row.summary, row.hidden = title, summary, hidden
    row.aliases = list(dict.fromkeys(aliases))
    row.corrected = True
    row.version += 1
    session.commit()
    return row


def delete_finding(session: Session, project_id: uuid.UUID, finding_id: uuid.UUID, expected_version: int) -> None:
    delete_findings(session, project_id, {finding_id: expected_version})


def delete_findings(session: Session, project_id: uuid.UUID, versions: dict[uuid.UUID, int]) -> None:
    if session.get(Project, project_id, with_for_update=True) is None:
        raise not_found("作品", project_id)
    job = latest_job(session, project_id)
    if job and job.status in {JobStatus.pending, JobStatus.running}:
        raise ApiError(409, "BOOK_ANALYSIS_RUNNING", "分析进行中，完成后可删除条目")
    rows = {row.id: row for row in session.scalars(select(BookFinding).where(
        BookFinding.id.in_(versions), BookFinding.project_id == project_id
    ).with_for_update())}
    for finding_id, expected_version in versions.items():
        row = rows.get(finding_id)
        if row is None:
            raise not_found("分析条目", finding_id)
        if row.version != expected_version:
            raise stale_revision(expected=expected_version, current=row.version)
    for row in rows.values():
        session.delete(row)
    if job and job.result:
        # A deliberate new analysis can regenerate a deleted result from cached reading notes.
        job.result = {key: value for key, value in job.result.items() if key != "fingerprint"}
    session.commit()


def reuse_finding(session: Session, project_id: uuid.UUID, finding_id: uuid.UUID):
    finding = session.get(BookFinding, finding_id)
    if finding is None or finding.project_id != project_id or finding.hidden:
        raise not_found("可复用的分析条目", finding_id)
    kind = {"character": "entity", "scene": "entity", "relation": "relation", "setting": "rule"}.get(finding.kind)
    if kind is None:
        raise ApiError(422, "ASSET_KIND_INVALID", "故事线、关键事件和伏笔保留在剧情分析中")
    evidence = []
    for item in finding.evidence:
        chapter_id = uuid.UUID(item["chapter_id"])
        chapter = session.get(Chapter, chapter_id)
        if chapter is None or chapter.project_id != project_id:
            continue
        # Adopt evidence only if it still matches the currently editable text.
        current = get_revision(session, chapter_id=chapter_id, revision=chapter.current_revision)
        excerpt = utf16_slice(current.content, item["start"], item["end"])
        if excerpt != item["excerpt"]:
            continue
        evidence.append(
            assets.EvidenceInput(
                chapter_id=chapter_id,
                revision=current.revision,
                start=item["start"],
                end=item["end"],
                anchor=excerpt,
                excerpt_hash=excerpt_hash(excerpt),
            )
        )
    return assets.adopt_book_finding(
        session,
        project_id=project_id,
        finding_id=finding.id,
        kind=kind,
        name=finding.title[:120],
        aliases=finding.aliases,
        summary=(
            "\n\n".join(
                [
                    finding.summary,
                    *[
                        f"第{span['start_chapter']}–{span['end_chapter']}章 · {span['title']}：{span['summary']}"
                        for span in finding.spans
                    ],
                ]
            )
        )[:16000],
        evidence=evidence,
    )
