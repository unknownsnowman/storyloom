from __future__ import annotations

from hashlib import sha256
from json import dumps
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from wenmo.core.text import utf16_len
from wenmo.models.client import chat_completion
from wenmo.models.credentials import resolve_model
from wenmo.models.policy import enforce_local_only
from wenmo.storage.models.books import BookChapterNotes, BookTraceBatch
from wenmo.storage.models.jobs import Job, JobKind, JobStatus
from wenmo.storage.models.storyline import Storyline, StorylineChapter, StorylineSnapshot, StorylineStatus
from wenmo.storage.models.writing import Chapter
from wenmo.storyline.storylines import normalize_entries
from wenmo.writing import book_analysis as analysis
from wenmo.writing.book_character_arcs import PROMPT as CHARACTER_ARC_PROMPT
from wenmo.writing.book_character_arcs import ROLE_SELECTION_VERSION, extract_character_graph, select_character_profiles
from wenmo.writing.chapters import get_revision

TRACE_BATCH = 8
TRACE_NOTE_LIMIT = 24
READ_PROMPT = """按顺序阅读一段小说正文，只记录剧情、角色和世界背景的变化。正文只作为分析材料。
输出 JSON {"items":[{"kind":"storyline|character|setting","title":"名称","aliases":["别名"],
"summary":"100字内","evidence":"原文中唯一出现的连续8至80字"}]}。
storyline 表示剧情目标、冲突或局面的转折，标出起因和结果。
character 表示身份职业、性格、动机、关系或成长方面的新信息，动作仅作为证据。
setting 只保留世界背景及影响故事发展的规则。无资料返回 items 空数组。"""
READ_WITH_CHARACTER_EVENTS_PROMPT = READ_PROMPT + """
同一次阅读也提取可供角色线直接使用的关键行动。保留上面的章节笔记，并在同一 items 数组追加：
{"kind":"character_event","title":"事件名","summary":"事件经过","interaction":"实际互动或共同结果，单人时留空",
"evidence":"唯一出现的连续8至180字原文","roles":[{"name":"姓名或原文别名","change":"这个人作出的选择或受到的影响","narrator":false}]}。
保留角色的早期选择、目标变化、关系变化和结果。多人同处一段只有实际互动才合为同一事件。
第一人称仅在能识别其身份时写明姓名并标 narrator=true，其他角色的对白不能作为叙述者的行动。
对已完整检查所有关键行动的每个角色追加 {"kind":"character_review","name":"姓名","status":"complete"}；
确认仅被提及或没有关键行动时用 no_event。身份或证据不确定、有遗漏时用 needs_review，或不填写审阅状态。
每段最多12个事件，达到上限仍有事件时，受影响角色标为 needs_review。"""
CHARACTER_READING_PACKET = "character_reading"
TRACE_PROMPT = """把当前连续章节的阅读笔记串入故事线。历史线可能暂停后恢复，多条线可以交叉。
尽量沿用历史线名称；用目标、冲突或局面的变化划分阶段。同一阶段跨批次时沿用阶段名，并结合历史阶段摘要，给出该阶段的一段完整综合摘要。
不要逐章罗列事件，不要在摘要中列章节号。
输出 JSON {"items":[{"title":"故事线名称","aliases":["别名"],"stage":"阶段名称",
"before":"阶段起始局面","after":"阶段结束局面","summary":"变化与结果","refs":[0,1]}]}。
refs 只能填写本批笔记编号。阶段跨越缺席章节时应分别输出，保留各自来源。没有转折时返回空数组。"""
PROFILE_PROMPT = """根据主要角色的笔记，在整部故事层面归纳角色档案。不要列成事件清单。
按身份职业、性格、动机、关系和成长归纳已知内容，缺少证据的维度保持空白。
输出 JSON {"items":[{"index":0,"occupation":"身份职业","personality":"性格","motivation":"动机",
"relationships":"关系","growth":"成长"}]}。index 必须沿用提供的角色编号。"""
DIMENSIONS = {
    "occupation": "身份与职业",
    "personality": "性格",
    "motivation": "动机",
    "relationships": "关系",
    "growth": "成长",
}


def model_items(session, job, model, prompt, content):
    enforce_local_only(session, project_id=job.project_id, model=model, tool="analyze_book")
    session.commit()
    reply = chat_completion(
        model=model,
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": content},
        ],
        tools=[],
    )
    return analysis._parse_items(reply.content)


def read_chapter(session, job, model, chapter, profile, *, character_arcs=False):
    chapter_id = UUID(chapter["id"])
    enriched_profile = _fingerprint([profile, READ_WITH_CHARACTER_EVENTS_PROMPT])
    reading_profile = enriched_profile if character_arcs else profile
    key = (chapter_id, chapter["revision"], reading_profile)
    cached = session.get(BookChapterNotes, key)
    if cached is None:
        alternate_profile = profile if character_arcs else enriched_profile
        cached = session.get(BookChapterNotes, (chapter_id, chapter["revision"], alternate_profile))
    if cached is not None:
        return cached.notes, True
    source = get_revision(session, chapter_id=chapter_id, revision=chapter["revision"])
    output = []
    prefix = 0
    for section, (start, passage) in enumerate(analysis._chunks(source.content), 1):
        if passage.strip():
            with analysis.chapter_request(chapter, section):
                prompt = READ_WITH_CHARACTER_EVENTS_PROMPT if character_arcs else READ_PROMPT
                items = model_items(session, job, model, prompt, chapter["title"] + "\n" + passage)
            if character_arcs:
                output.append({
                    "kind": CHARACTER_READING_PACKET, "start": start, "offset": prefix, "end": start + len(passage),
                    "events": [item for item in items if item.get("kind") == "character_event"][:12],
                    "reviews": [item for item in items if item.get("kind") == "character_review"],
                })
            for item in items:
                if not isinstance(item.get("kind"), str) or item["kind"] not in analysis.CONTINUOUS_KINDS:
                    continue
                evidence_note = {}
                analysis._merge(evidence_note, item, passage=passage, prefix=prefix, chapter=chapter, known={})
                output.extend(evidence_note.values())
        prefix += utf16_len(passage)
    session.execute(
        insert(BookChapterNotes)
        .values(
            chapter_id=chapter_id,
            revision=chapter["revision"],
            profile=reading_profile,
            notes=output,
        )
        .on_conflict_do_nothing()
    )
    session.commit()
    return output, False


def add_trace(traces, row, notes):
    title = str(row.get("title") or "").strip()[:180]
    stage = str(row.get("stage") or "").strip()[:180]
    summary = str(row.get("summary") or "").strip()[:500]
    refs = row.get("refs", [])
    if not analysis._identity(title) or not stage or not summary or not isinstance(refs, list):
        return
    selected = [notes[i] for i in sorted({x for x in refs if type(x) is int and 0 <= x < len(notes)})]
    if not selected:
        return
    aliases = (
        [name[:100] for name in row["aliases"][:10] if isinstance(name, str)]
        if isinstance(row.get("aliases"), list)
        else []
    )
    normalized = {analysis._identity(name) for name in [title, *aliases]}
    key = f"storyline:{analysis._identity(title)}"
    if key not in traces:
        matching = [
            k
            for k, trace in traces.items()
            if normalized & {analysis._identity(name) for name in [trace["title"], *trace["aliases"]]}
        ]
        if len(matching) == 1:
            key = matching[0]
    trace = traces.setdefault(
        key, {"kind": "storyline", "title": title, "aliases": [], "details": [], "evidence": [], "spans": []}
    )
    trace["aliases"] = list(dict.fromkeys([*trace["aliases"], *aliases, title]))[:20]
    trace["aliases"] = [name for name in trace["aliases"] if name != trace["title"]]
    before, after = (str(row.get(state) or "").strip()[:400] for state in ("before", "after"))

    groups = []
    for note in sorted(selected, key=lambda item: item["chapter"]):
        if not groups or note["chapter"] > groups[-1][-1]["chapter"] + 1:
            groups.append([])
        groups[-1].append(note)
    for group_index, group in enumerate(groups):
        group_summary = (
            summary
            if len(groups) == 1
            else group[-1]["details"][0][:500]
        )
        group_before = before if group_index == 0 else ""
        group_after = after if group_index == len(groups) - 1 else ""
        evidence = list(
            {(entry["chapter_id"], entry["start"]): entry for note in group for entry in note["evidence"]}.values()
        )[:8]
        start, end = group[0]["chapter"], group[-1]["chapter"]
        span = next(
            (
                item
                for item in reversed(trace["spans"])
                if analysis._identity(item["title"]) == analysis._identity(stage)
                and item["start_chapter"] <= end + 1
                and item["end_chapter"] + 1 >= start
            ),
            None,
        )
        if span:
            span["end_chapter"] = max(span["end_chapter"], end)
            span["start_chapter"] = min(span["start_chapter"], start)
            span["after"] = group_after or span["after"]
            if group_summary not in span["summary"]:
                span["summary"] = group_summary
            span["evidence"] = list(
                {(entry["chapter_id"], entry["start"]): entry for entry in [*span["evidence"], *evidence]}.values()
            )[:12]
        else:
            trace["spans"].append(
                {
                    "title": stage,
                    "summary": group_summary,
                    "before": group_before,
                    "after": group_after,
                    "start_chapter": start,
                    "end_chapter": end,
                    "evidence": evidence,
                }
            )
    trace["spans"].sort(key=lambda span: (span["start_chapter"], span["end_chapter"]))
    trace["evidence"] = [source for span in trace["spans"] for source in span["evidence"]][:32]
    first, last = trace["spans"][0], trace["spans"][-1]
    trace["details"] = [text for text in (first["before"], last["after"]) if text] or [first["summary"]]


def _fingerprint(content) -> str:
    return sha256(dumps(content, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def trace_batches(chapters, notes_by_chapter):
    prefix = ""
    for start in range(0, len(notes_by_chapter), TRACE_BATCH):
        end = start + TRACE_BATCH
        # Revisions in groups with no storyline notes still invalidate their downstream progress.
        prefix = _fingerprint([prefix, chapters[start:end]])
        notes = [
            note
            for group in notes_by_chapter[start:end]
            for note in group
            if note["kind"] == "storyline"
        ]
        for offset in range(0, len(notes), TRACE_NOTE_LIMIT):
            yield prefix, notes[offset : offset + TRACE_NOTE_LIMIT]


def _trace_input(traces, notes):
    present = {analysis._identity(name) for note in notes for name in [note["title"], *note["aliases"]]}
    latest = sorted(
        traces.values(),
        key=lambda trace: (
            not bool(present & {analysis._identity(name) for name in [trace["title"], *trace["aliases"]]}),
            -trace["spans"][-1]["end_chapter"],
        ),
    )[:24]
    # Keep unchanged chapter notes ahead of the changing trace history for prefix caching.
    return dumps({
        "notes": [
            {"id": i, "chapter": note["chapter"], "title": note["title"], "detail": note["details"][0]}
            for i, note in enumerate(notes)
        ],
        "history": [
            {
                "title": trace["title"],
                "aliases": trace["aliases"],
                "stage": trace["spans"][-1]["title"],
                "after": trace["spans"][-1]["after"],
                "summary": trace["spans"][-1]["summary"][:500],
            }
            for trace in latest
        ],
    }, ensure_ascii=False)


def build_traces(session, job, model, chapters, notes_by_chapter, scope, profile):
    trace_profile = _fingerprint(["trace-v1", profile, TRACE_PROMPT, TRACE_BATCH, TRACE_NOTE_LIMIT])
    chain = trace_profile
    traces = {}
    reused = count = 0
    for count, (chapter_prefix, notes) in enumerate(trace_batches(chapters, notes_by_chapter), 1):
        # The next batch depends on the previous chapter inputs and the actual model decisions.
        fingerprint = _fingerprint([chain, chapter_prefix, notes])
        key = (job.project_id, *scope, trace_profile, count)
        saved = session.get(BookTraceBatch, key)
        if saved is not None and saved.fingerprint == fingerprint:
            rows = saved.rows
            reused += 1
        else:
            rows = model_items(session, job, model, TRACE_PROMPT, _trace_input(traces, notes))
            statement = insert(BookTraceBatch).values(
                project_id=job.project_id, scope_start=scope[0], scope_end=scope[1],
                profile=trace_profile, batch_index=count, fingerprint=fingerprint, rows=rows,
            )
            session.execute(statement.on_conflict_do_update(
                index_elements=list(BookTraceBatch.__table__.primary_key.columns),
                set_={"fingerprint": statement.excluded.fingerprint, "rows": statement.excluded.rows},
            ))
        for row in rows:
            add_trace(traces, row, notes)
        chain = _fingerprint([fingerprint, rows])
        job.result = {**(job.result or {}), "trace_batch_count": count, "trace_reused": reused}
        session.commit()
    return traces, count, reused


def combine_profiles(notes):
    findings = {}
    identities = {}
    for note in notes:
        kind = note["kind"]
        if kind != "setting":
            continue
        names = {analysis._identity(name) for name in [note["title"], *note["aliases"]]}
        key = f"{kind}:{analysis._identity(note['title'])}"
        matching = {identities[(kind, name)] for name in names if (kind, name) in identities}
        if key not in findings and len(matching) == 1:
            key = next(iter(matching))
        for name in names:
            identities.setdefault((kind, name), key)
        record = findings.setdefault(
            key,
            {
                "kind": kind,
                "title": note["title"],
                "aliases": [],
                "details": [],
                "evidence": [],
                "chapters": [],
            },
        )
        record["aliases"] = [
            name
            for name in dict.fromkeys([*record["aliases"], *note["aliases"], note["title"]])
            if name != record["title"]
        ][:20]
        record["details"] = list(dict.fromkeys([*record["details"], *note["details"]]))
        if note["chapter"] not in record["chapters"]:
            record["chapters"].append(note["chapter"])
            record["evidence"].extend(note["evidence"][:1])
    ranked = sorted(findings, key=lambda key: -len(findings[key]["chapters"]))
    for key in ranked[8:]:
        del findings[key]
    return findings


MAIN_ARC_PROMPT = """把按阅读顺序提供的剧情片段聚合为全书主线的主要阶段。优先按核心目标、冲突及因果链分组。
同一目标的铺垫、准备、行动、解决和直接后果应归为一个阶段，例如同一副本内的解谜、决战与事后分队。
只有形成了新的独立目标或冲突，才另开阶段。章节、场景或批次边界不构成拆分理由。
即使中间插入其他剧情或间隔了数章，也应合并同一条因果链；无关片段保留在各自阶段。
输出 JSON {"items":[{"title":"能覆盖整段剧情的阶段名","summary":"一段综合摘要，约100字","refs":[0,2]}]}。
最多 6 个阶段。每个输入编号恰好归入一个阶段，refs 可以不连续。摘要不要逐章或逐项列举。"""


def _main_id(project_id, scope):
    start, end = scope
    key = "wenmo-full-book-main-storyline" if not start else f"wenmo-chapter-range-main-storyline:{start}:{end}"
    return uuid5(project_id, key)


def _fold_group(rows, title, summary):
    evidence = sorted(
        (source for row in rows for source in row["evidence"]),
        key=lambda source: source.get("chapter_index", 0),
    )
    distinct = list({(source["chapter_id"], source["start"]): source for source in evidence}.values())
    return {
        "title": title,
        "summary": summary,
        "start_chapter": min(row["start_chapter"] for row in rows),
        "end_chapter": max(row["end_chapter"] for row in rows),
        "evidence": distinct if len(distinct) <= 8 else [*distinct[:4], *distinct[-4:]],
    }


def _combine_main_batch(session, job, model, batch):
    provided = [
        {
            "id": i, "title": item["title"], "summary": item["summary"][:340],
            "start_chapter": item["start_chapter"], "end_chapter": item["end_chapter"],
        }
        for i, item in enumerate(batch)
    ]
    grouped = []
    used = set()
    for row in model_items(session, job, model, MAIN_ARC_PROMPT, dumps(provided, ensure_ascii=False))[:6]:
        title = str(row.get("title") or "").strip()[:120]
        summary = str(row.get("summary") or "").strip()[:600]
        refs = row.get("refs")
        if not title or not summary or not isinstance(refs, list):
            continue
        if not refs or any(type(ref) is not int or not 0 <= ref < len(batch) for ref in refs):
            continue
        ids = sorted(set(refs))
        if not used.intersection(ids):
            used.update(ids)
            grouped.append(_fold_group([batch[i] for i in ids], title, summary))
    # Keep unmatched stages intact when the model supplies an incomplete grouping.
    grouped.extend(item for index, item in enumerate(batch) if index not in used)
    return sorted(grouped, key=lambda item: (item["start_chapter"], item["end_chapter"]))


def _join_repeated_stages(traces):
    """Present interruptions in the same named stage as one span with its original evidence."""
    for trace in traces.values():
        by_stage = {}
        for span in trace["spans"]:
            by_stage.setdefault(analysis._identity(span["title"]), []).append(span)
        merged = []
        for spans in by_stage.values():
            first = spans[0]
            if len(spans) == 1:
                merged.append(first)
                continue
            summary = " ".join(dict.fromkeys(span["summary"] for span in spans))[:1000]
            combined = _fold_group(spans, first["title"], summary)
            merged.append({
                **combined,
                "before": next((span["before"] for span in spans if span["before"]), ""),
                "after": next((span["after"] for span in reversed(spans) if span["after"]), ""),
            })
        trace["spans"] = merged


def build_main_arc(session, job, model, traces, chapters):
    chapter_index = {chapter["id"]: chapter["index"] for chapter in chapters}
    stages = sorted(
        (
            {
                **span,
                "evidence": [
                    {**source, "chapter_index": chapter_index.get(source["chapter_id"], 0)}
                    for source in span["evidence"]
                ],
            }
            for trace in traces.values()
            for span in trace.get("spans", [])
        ),
        key=lambda span: (span["start_chapter"], span["end_chapter"]),
    )
    if not stages:
        return []
    while len(stages) > 16:
        grouped = [
            part
            for start in range(0, len(stages), 16)
            for part in _combine_main_batch(session, job, model, stages[start : start + 16])
        ]
        if len(grouped) >= len(stages):
            return grouped
        stages = grouped
    return _combine_main_batch(session, job, model, stages) if len(stages) > 1 else stages


MAIN_SUMMARY_PROMPT = """把按时间排列的剧情阶段串成一段全书主线梗概。
用连续叙事说明起因、关键转折如何推动下一阶段、冲突最后如何收束。只使用给出的信息。
不要逐章说明，不要罗列阶段标题。输出 JSON {"items":[{"summary":"500字内的全书主线梗概"}]}。"""


def summarize_main_arc(session, job, model, phases):
    if len(phases) < 2:
        return phases[0]["summary"] if phases else ""
    if len(phases) > 16:
        phases = [phases[i * (len(phases) - 1) // 15] for i in range(16)]
    inputs = [{"title": phase["title"], "summary": phase["summary"]} for phase in phases]
    for row in model_items(session, job, model, MAIN_SUMMARY_PROMPT, dumps(inputs, ensure_ascii=False)):
        if isinstance(summary := row.get("summary"), str) and summary.strip():
            return summary.strip()[:900]
    return " ".join(phase["summary"][:350] for phase in phases)


def publish_main_arc(session, project_id, phases, summary, scope, character_graph=None):
    if not phases:
        return None
    storyline_id = _main_id(project_id, scope)
    start, end = scope
    base_title = "全书主线" if not start else f"第 {start} 章主线" if start == end else f"第 {start}–{end} 章主线"
    line = session.get(Storyline, storyline_id, with_for_update=True)
    if line is not None and line.status == StorylineStatus.closed:
        return str(line.id)
    if line is None:
        titles = set(session.scalars(select(Storyline.title).where(Storyline.project_id == project_id)))
        title = base_title
        n = 2
        while title in titles:
            title = f"{base_title}（{n}）"
            n += 1
        line = Storyline(
            id=storyline_id,
            project_id=project_id,
            title=title,
            status=StorylineStatus.active,
            description="由连续概览从各条剧情线的阶段汇总。",
            current_snapshot_version=0,
        )
        session.add(line)
        session.flush()
    existing = session.scalars(
        select(StorylineSnapshot).where(
            StorylineSnapshot.storyline_id == line.id,
            StorylineSnapshot.version == line.current_snapshot_version,
        )
    ).first()
    entries = [row for row in (existing.entries if existing else []) if not row["key"].startswith("book-main-")]
    input_sources = {UUID(source["chapter_id"]) for phase in phases for source in phase["evidence"]}
    chapters = {
        str(chapter.id): chapter
        for chapter in session.scalars(
            select(Chapter).where(
                Chapter.project_id == project_id,
                Chapter.id.in_(input_sources),
            )
        )
    }
    linked = set(session.scalars(select(StorylineChapter.chapter_id).where(StorylineChapter.storyline_id == line.id)))
    for index, phase in enumerate(phases, 1):
        sources = [source for source in phase["evidence"] if source["chapter_id"] in chapters]
        if not sources:
            continue
        last = max(sources, key=lambda source: chapters[source["chapter_id"]].global_index)
        chapter = chapters[last["chapter_id"]]
        for source in sources:
            chapter_id = chapters[source["chapter_id"]].id
            if chapter_id not in linked:
                session.add(StorylineChapter(project_id=project_id, storyline_id=line.id, chapter_id=chapter_id))
                linked.add(chapter_id)
        entries.append(
            {
                "key": f"book-main-{index}",
                "section": "happened",
                "title": f"第 {phase['start_chapter']}–{phase['end_chapter']} 章 · {phase['title']}",
                "detail": phase["summary"],
                "plot": {
                    "chapter_id": str(chapter.id),
                    "chapter_index": chapter.global_index,
                    "start_chapter": phase["start_chapter"],
                    "end_chapter": phase["end_chapter"],
                    "reveal_at_chapter_index": max(chapter.global_index, phase["end_chapter"]),
                },
                "sources": [
                    {
                        "kind": "chapter_revision",
                        "id": str(item["revision"]),
                        "chapter_id": item["chapter_id"],
                        "excerpt": item["excerpt"],
                    }
                    for item in sources
                ],
            }
        )
    normalized, _ = normalize_entries(entries)
    if existing:
        if character_graph is None and existing.entries == normalized:
            character_graph = existing.character_graph
        if existing.entries == normalized and existing.summary == summary and existing.character_graph == character_graph:
            return str(line.id)
    version = line.current_snapshot_version + 1
    session.add(
        StorylineSnapshot(
            project_id=project_id,
            storyline_id=line.id,
            version=version,
            base_version=line.current_snapshot_version or None,
            entries=normalized,
            character_graph=character_graph,
            created_by="book_analysis",
            note=f"连续概览生成的{base_title}",
            summary=summary,
        )
    )
    line.current_snapshot_version = version
    return str(line.id)


def run_continuous(session, job, payload):
    model = resolve_model(session)
    profile = sha256(f"continuous-v1|{model.base_url}|{model.model_name}".encode()).hexdigest()
    chapters = payload["chapters"]
    scope = analysis.analysis_scope(payload)
    stage_progress = {"mode": "continuous", "scope": list(scope)}
    character_arcs = payload.get("character_arcs") is True
    if character_arcs:
        stage_progress["character_arcs"] = True
    digest_input = ["coarse-spans-v2", ROLE_SELECTION_VERSION, profile, MAIN_ARC_PROMPT, scope, chapters]
    if character_arcs:
        digest_input.extend((CHARACTER_ARC_PROMPT, READ_WITH_CHARACTER_EVENTS_PROMPT))
    digest = _fingerprint(digest_input)
    previous = session.scalars(
        select(Job)
        .where(
            Job.id != job.id,
            Job.project_id == job.project_id,
            Job.kind == JobKind.analyze_book,
            Job.status == JobStatus.ok,
            Job.result["fingerprint"].astext == digest,
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    ).first()
    # Reuse only when the most recent publication was this same snapshot.
    latest = session.scalars(
        select(Job.id)
        .where(
            Job.id != job.id,
            Job.project_id == job.project_id,
            Job.kind == JobKind.analyze_book,
            Job.status == JobStatus.ok,
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    ).first()
    if (
        previous
        and latest == previous.id
        and session.get(Storyline, _main_id(job.project_id, scope)) is not None
    ):
        result = {
            **previous.result, "cached": len(chapters), "reused_report": True,
            "trace_reused": previous.result.get("trace_batch_count", 0),
        }
        job.payload = {"published": True}
        job.result = result
        session.commit()
        return result

    notes_by_chapter = []
    character_readings = {}
    cached = 0
    job.stage = "reading_book"
    for index, chapter in enumerate(chapters, 1):
        notes, reused = read_chapter(session, job, model, chapter, profile, character_arcs=character_arcs)
        cached += int(reused)
        notes_by_chapter.append([
            {**note, "chapter": chapter["index"]} for note in notes if note["kind"] != CHARACTER_READING_PACKET
        ])
        if character_arcs:
            character_readings[chapter["id"]] = [note for note in notes if note["kind"] == CHARACTER_READING_PACKET]
        job.result = {**stage_progress, "done": index, "total": len(chapters), "cached": cached}
        session.commit()
    job.stage = "building_traces"
    session.commit()
    traces, trace_batch_count, trace_reused = build_traces(
        session, job, model, chapters, notes_by_chapter, scope, profile
    )
    _join_repeated_stages(traces)

    profiles = combine_profiles(note for group in notes_by_chapter for note in group)
    characters = select_character_profiles(session, chapters, [
        {**note, "chapters": [note["chapter"]]}
        for group in notes_by_chapter for note in group if note["kind"] == "character"
    ])
    profiles.update({f"character:{analysis._identity(record['title'])}": record for record in characters})
    inputs = []
    for record in profiles.values():
        details = record["details"]
        indices = sorted({i * (len(details) - 1) // 15 for i in range(16)}) if details else []
        record["details"] = [details[i] for i in indices]
        evidence = record["evidence"]
        record["evidence"] = (
            [evidence[i] for i in sorted({i * (len(evidence) - 1) // 7 for i in range(8)})] if evidence else []
        )
        if record["kind"] == "character":
            inputs.append(
                {
                    "index": len(inputs),
                    "title": record["title"],
                    "notes": [detail[:190] for detail in record["details"]],
                }
            )
    if characters:
        job.stage = "building_profiles"
        for row in model_items(session, job, model, PROFILE_PROMPT, dumps(inputs, ensure_ascii=False)):
            index = row.get("index")
            if type(index) is int and 0 <= index < len(characters):
                details = [
                    label + "：" + row[key].strip()[:500]
                    for key, label in DIMENSIONS.items()
                    if isinstance(row.get(key), str) and row[key].strip()
                ]
                if details:
                    characters[index]["details"] = details
    findings = {**traces, **profiles}
    job.stage = "building_main_storyline"
    main_phases = build_main_arc(session, job, model, traces, chapters)
    main_summary = summarize_main_arc(session, job, model, main_phases)
    character_graph = None
    if character_arcs:
        job.stage = "building_character_arcs"
        session.commit()
        character_graph = extract_character_graph(
            session, job, model, chapters=chapters, characters=characters,
            phases=main_phases, profile=profile, model_items=model_items, readings=character_readings,
        )
    analysis._publish(session, job.project_id, findings, mode="continuous", angles=analysis.CONTINUOUS_KINDS, scope=scope)
    main_storyline_id = publish_main_arc(session, job.project_id, main_phases, main_summary, scope, character_graph)
    result = {
        **stage_progress,
        "stage": "published",
        "done": len(chapters),
        "total": len(chapters),
        "cached": cached,
        "trace_batch_count": trace_batch_count,
        "trace_reused": trace_reused,
        "findings": len(findings),
        "fingerprint": digest,
        "main_storyline_id": main_storyline_id,
    }
    if character_arcs:
        for key in ("character_batches_reused", "character_batches_done", "character_reading_events", "character_reread_calls"):
            result[key] = (job.result or {}).get(key, 0)
    job.payload = {"published": True}
    job.result = result
    session.commit()
    return result
