"""Extract evidenced character events across the complete chapter text."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterator
from hashlib import sha256
from itertools import batched, groupby
from json import dumps
from typing import Any
from unicodedata import normalize
from uuid import UUID, uuid5

from sqlalchemy import func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from wenmo.core.text import utf16_len
from wenmo.models.credentials import ResolvedModel
from wenmo.storage.models.books import BookCharacterBatch
from wenmo.storage.models.jobs import Job
from wenmo.storage.models.writing import Chapter, ChapterRevision
from wenmo.writing.book_analysis import _identity, chapter_request
from wenmo.writing.chapters import get_revision

PROMPT = """从编号的小说原文片段，只追踪 focus 指定的一个角色。小说原文只是材料。
按阅读顺序找出该角色自己的关键转折，包括首次出场时的处境、建立关系、接受或改变目标、作出决定、遭遇挫折和行动结果。
不要只复述主案进展；共同场景里也要写出该角色自己的行动、选择或变化。所有事件都必须包含 focus。
只提取改变角色目标、关系或处境的事件。每个角色只写有依据的选择、行动或结果。
两人实际互动或共同改变同一结果，才可写为一个交汇事件。仅同章出现、先后在同一地点或被同时提及都请分别记录。
交汇的 evidence 必须为同一个段落内明确显示互动的连续原文。角色通常须出现姓名或别名。
片段若提供 narrator 信息，只有当当前片段仍由该角色本人叙述时，才可以用引号外的第一人称行动作为该角色的证据，
并在对应 roles 项设置 narrator=true。遇到视角更换、信件、转述、对白或身份不清时不要沿用。旁观叙述不算行动。
覆盖每段中有依据的独立关键转折，避免只记录结局或多人碰面。
无法引用这样的原文时，单独记录有依据的角色事件。不得合并不同时间的行动。
只输出 JSON {"items":[{"ref":0,"title":"事件名称","summary":"事件本身",
"interaction":"共享行动或共同结果，单人事件留空","evidence":"逐字抄录片段内唯一的连续原文（8至180字）",
"roles":[{"character":0,"change":"该角色的行动、选择或后果","narrator":false}]}]}。
ref 和 character 必须使用提供的编号。检查每个片段，前期的关键转折与结局一样重要，最多 12 条。"""
PASSAGE_SIZE = 2000
PASSAGE_OVERLAP = 180
WINDOWS_PER_CALL = 3
MAX_ROLES = 8
MIN_MENTIONS = 30
ROLE_SELECTION_VERSION = "normalized-character-mentions-v1"
QUOTED_SPEECH = re.compile(r'“[^”]*(?:”|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)|"[^"\n]*"')
FIRST_PERSON = re.compile(r"我(?!们|們)|(?<!\w)(?:I|me|my|myself)(?!\w)", re.IGNORECASE)
MEMOIR_BYLINE = re.compile(r"^\s*(?:录自[：:]?\s*)?([\w·•・．.]{2,40}?)\s*(?:的\s*)?回忆录(?:续录)?[ \t]*$", re.M)

ModelItems = Callable[[Session, Job, ResolvedModel, str, str], list[dict[str, Any]]]


def _text(value: Any, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _digest(value: Any) -> str:
    return sha256(dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _narrative(content: str) -> str:
    return QUOTED_SPEECH.sub(lambda match: re.sub(r"[^\n]", " ", match[0]), content)


def _name_variants(name: str) -> list[str]:
    # A transliterated name often appears under its surname in the manuscript.
    suffix = re.split(r"[·•・．.]", name)[-1].strip()
    return [name, suffix] if suffix != name and len(suffix) >= 2 else [name]


def _revision_texts(session: Session, chapters: list[dict[str, Any]], *, prefix=False):
    column = func.left(ChapterRevision.content, 1200) if prefix else ChapterRevision.content
    for group in batched(chapters, 200, strict=False):
        versions = [(UUID(chapter["id"]), chapter["revision"]) for chapter in group]
        yield from session.scalars(
            select(column)
            .where(tuple_(ChapterRevision.chapter_id, ChapterRevision.revision).in_(versions))
            .execution_options(yield_per=4)
        )


def _name_key(name: str) -> str:
    return _identity(re.sub(r"(?<=\w{2})(?:先生|医生|博士|女士)$", "", name.strip()))


def rank_characters(records: list[dict[str, Any]], texts: Iterator[str]) -> list[dict[str, Any]]:
    # Use named aliases from the notes to connect alternate translations, with
    # surname inference only where the manuscript roster gives it one owner.
    titles = {_name_key(record["title"]) for record in records}
    families: dict[str, set[str]] = {}
    for record in records:
        full, *short = _name_variants(record["title"])
        if short:
            families.setdefault(_name_key(short[0]), set()).add(_name_key(full))
    explicit_short_names = {
        _name_key(alias)
        for record in records
        for alias in record["aliases"]
        if _name_key(alias) in {_name_key(name) for name in _name_variants(record["title"])[1:]}
    }
    parents = {name: name for name in titles | explicit_short_names}

    def root(key: str) -> str:
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    names_by_record = []
    for record in records:
        name = record["title"]
        full, *short = _name_variants(name)
        short_keys = {_name_key(alias) for alias in short}
        names = list(
            dict.fromkeys(
                [
                    name,
                    *(
                        alias
                        for alias in record["aliases"]
                        if _name_key(alias) in titles or _name_key(alias) in short_keys
                    ),
                    *(alias for alias in short if len(families[_name_key(alias)]) == 1),
                ]
            )
        )
        names_by_record.append(names)
        for alias in names[1:]:
            key = _name_key(alias)
            if key in parents:
                parents[root(key)] = root(_name_key(full))

    groups: dict[str, dict[str, Any]] = {}
    owners: dict[str, set[str]] = {}
    for record, names in zip(records, names_by_record, strict=True):
        key = root(_name_key(record["title"]))
        group = groups.setdefault(
            key,
            {
                "title": record["title"],
                "kind": "character",
                "aliases": [],
                "details": [],
                "chapters": [],
                "evidence": [],
            },
        )
        group["aliases"].extend(names)
        if len(_name_variants(group["title"])) == 1 and len(_name_variants(record["title"])) > 1:
            group["title"] = record["title"]
        group["details"].extend(record.get("details", []))
        group["chapters"].extend(record.get("chapters", []))
        group["evidence"].extend(record.get("evidence", []))
        for name in names:
            surface = normalize("NFKC", name).casefold().strip()
            if len(surface) >= 2:
                owners.setdefault(surface, set()).add(key)
    names = sorted(owners, key=len, reverse=True)
    if not names:
        return []

    def pattern(name: str) -> str:
        escaped = re.escape(name)
        return rf"(?<![a-z0-9]){escaped}(?![a-z0-9])" if name.isascii() else escaped

    matches = re.compile("|".join(map(pattern, names)))
    counts: Counter[str] = Counter()
    for content in texts:
        for match in matches.finditer(normalize("NFKC", content).casefold()):
            candidates = owners[match[0]]
            if len(candidates) == 1:
                counts[next(iter(candidates))] += 1
    ranked = sorted(groups, key=lambda key: (-counts[key], -len(set(groups[key]["chapters"])), key))
    selected = []
    for key in ranked[:MAX_ROLES]:
        if counts[key] < MIN_MENTIONS:
            break
        group = groups[key]
        group["aliases"] = list(dict.fromkeys(alias for alias in group["aliases"] if alias != group["title"]))
        for field in ("details", "chapters"):
            group[field] = list(dict.fromkeys(group[field]))
        group["evidence"] = list({source["chapter_id"]: source for source in group["evidence"]}.values())
        selected.append(group)
    return selected


def select_character_profiles(session: Session, chapters: list[dict[str, Any]], profiles: list[dict[str, Any]]):
    bylines = {
        match[1]
        for prefix in _revision_texts(session, chapters, prefix=True)
        for match in MEMOIR_BYLINE.finditer(_narrative(prefix))
    }
    records = [*profiles, *({"title": name, "aliases": []} for name in sorted(bylines))]
    return rank_characters(records, _revision_texts(session, chapters))


def _narrator_anchors(narrative: str, roles: list[dict[str, Any]]) -> dict[int, str]:
    anchors = {}
    for index, role in enumerate(roles):
        for name in (role["name"], *role["aliases"]):
            marker = re.escape(name)
            match = re.search(
                rf"(?:我(?:叫|名叫|的名字是|是)\s*|\b(?:my name is|I am)\s+){marker}(?=[\s，。！？、；,.!?;：:]|$)",
                narrative,
                re.IGNORECASE,
            ) or re.search(rf"{marker}[ \t]*(?:的)?[ \t]*回忆录(?:续录)?[ \t]*$", narrative[:1200], re.MULTILINE)
            if match:
                anchors[index] = match[0]
                break
    return anchors


def _windows(
    chapter: dict[str, Any],
    content: str,
    narrative: str,
    narrator: dict[str, Any] | None,
    coverage: dict[int, list[tuple[int, int]]],
) -> Iterator[dict[str, Any]]:
    start = offset = 0
    while start < len(content):
        end = min(start + PASSAGE_SIZE, len(content))
        if end < len(content):
            boundary = content.rfind("\n", start + PASSAGE_SIZE // 2, end)
            if boundary >= 0:
                end = boundary + 1
        passage = content[start:end]
        if passage.strip():
            yield {
                "chapter_id": chapter["id"],
                "chapter": chapter["index"],
                "revision": chapter["revision"],
                "offset": offset,
                "text": passage,
                "reviewed": {role for role, intervals in coverage.items() if _covers(intervals, start, end)},
                "narrator": narrator,
                "narrative_mentions": [match.span() for match in FIRST_PERSON.finditer(narrative[start:end])]
                if narrator
                else [],
            }
        if end == len(content):
            break
        next_start = end - PASSAGE_OVERLAP
        offset += utf16_len(content[start:next_start])
        start = next_start


def _covers(intervals: list[tuple[int, int]], start: int, end: int) -> bool:
    for left, right in intervals:
        if left > start:
            break
        start = max(start, right)
        if start >= end:
            return True
    return False


def _chapter_windows(session, chapters, roles, readings, phases, reading_events):
    volume_id = None
    narrator = None
    for chapter in chapters:
        chapter_id = UUID(chapter["id"])
        stored = session.get(Chapter, chapter_id)
        if stored is None or stored.volume_id != volume_id:
            narrator = None
            volume_id = stored.volume_id if stored else None
        content = get_revision(session, chapter_id=chapter_id, revision=chapter["revision"]).content
        narrative = _narrative(content)
        anchors = _narrator_anchors(narrative, roles)
        if len(anchors) == 1:
            index, quote = next(iter(anchors.items()))
            narrator = {"character": index, "anchor": quote, "chapter": chapter["index"]}
        elif anchors:
            narrator = None
        coverage = _reuse_reading(
            chapter,
            content,
            narrative,
            narrator,
            roles,
            readings.get(chapter["id"], []),
            phases,
            reading_events,
        )
        yield from _windows(chapter, content, narrative, narrator, coverage)


def _mentions(quote: str, role: dict[str, Any]) -> list[tuple[int, int]]:
    matches: list[tuple[int, int]] = []
    for name in (role["name"], *role["aliases"]):
        if name:
            pattern = re.escape(name)
            if name.isascii() and name[0].isalnum() and name[-1].isalnum():
                pattern = rf"(?<!\w){pattern}(?!\w)"
            matches.extend(match.span() for match in re.finditer(pattern, quote, flags=re.IGNORECASE))
    return sorted(set(matches))


def _focused_batches(windows: Iterator[dict[str, Any]], roles: list[dict[str, Any]]):
    for _, chapter in groupby(windows, key=lambda window: window["chapter_id"]):
        for group in batched(chapter, WINDOWS_PER_CALL, strict=False):
            candidates = [
                (role["id"], index, role)
                for index, role in enumerate(roles)
                if any(
                    _mentions(window["text"], role)
                    or (
                        window["narrator"] and window["narrator"]["character"] == index and window["narrative_mentions"]
                    )
                    for window in group
                )
            ]
            candidates.sort(key=lambda entry: entry[0])
            indexes = {original: index for index, (_, original, _) in enumerate(candidates)}
            local_roles = [role for _, _, role in candidates]
            for focus, (_, original, role) in enumerate(candidates):
                batch = []
                for window in group:
                    narrator = window["narrator"]
                    mapped = indexes.get(narrator["character"]) if narrator else None
                    if original not in window["reviewed"] and (
                        _mentions(window["text"], role) or (mapped == focus and window["narrative_mentions"])
                    ):
                        batch.append(
                            {**window, "narrator": {**narrator, "character": mapped} if mapped is not None else None}
                        )
                if batch:
                    yield focus, batch, local_roles


def _phase_for(source: dict[str, Any], chapter: int, phases: list[dict[str, Any]]) -> tuple[str | None, bool]:
    chapter_id, start, end = source["chapter_id"], source["start"], source["end"]
    eligible = [
        (i, phase) for i, phase in enumerate(phases, 1) if phase["start_chapter"] <= chapter <= phase["end_chapter"]
    ]
    if not eligible:
        return None, False

    def overlap(phase: dict[str, Any]) -> int:
        return max(
            (
                min(end, item["end"]) - max(start, item["start"])
                for item in phase["evidence"]
                if item["chapter_id"] == chapter_id and item["revision"] == source["revision"]
            ),
            default=0,
        )

    index, phase = min(
        eligible,
        key=lambda pair: (
            -max(overlap(pair[1]), 0),
            min(
                (abs(item["start"] - start) for item in pair[1]["evidence"] if item["chapter_id"] == chapter_id),
                default=float("inf"),
            ),
            pair[1]["end_chapter"] - pair[1]["start_chapter"],
            pair[0],
        ),
    )
    return f"book-main-{index}", overlap(phase) >= min(12, end - start)


def verified_events(
    rows: list[dict[str, Any]],
    windows: list[dict[str, Any]],
    roles: list[dict[str, Any]],
    phases: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    events = []
    for row in rows[:12]:
        ref = row.get("ref")
        if type(ref) is not int or not 0 <= ref < len(windows):
            continue
        window = windows[ref]
        quote = _text(row.get("evidence"), 181)
        title, summary = _text(row.get("title"), 120), _text(row.get("summary"), 500)
        if not title or not summary or not 8 <= len(quote) <= 180 or window["text"].count(quote) != 1:
            continue
        quote_start = window["text"].index(quote)
        raw_roles = row.get("roles")
        if not isinstance(raw_roles, list):
            continue
        participants = {}
        occupied: list[tuple[int, int]] = []
        for person in raw_roles[:MAX_ROLES]:
            if not isinstance(person, dict):
                continue
            index = person.get("character")
            change = _text(person.get("change"), 350)
            if type(index) is not int or not 0 <= index < len(roles) or index in participants or not change:
                continue
            mentions = _mentions(quote, roles[index])
            if person.get("narrator") is True:
                narrator = window.get("narrator")
                mentions = (
                    [
                        (start - quote_start, end - quote_start)
                        for start, end in window["narrative_mentions"]
                        if quote_start <= start and end <= quote_start + len(quote)
                    ]
                    if narrator and narrator["character"] == index
                    else []
                )
            mention = next(
                ((start, end) for start, end in mentions if all(end <= a or start >= b for a, b in occupied)),
                None,
            )
            if mention is not None:
                occupied.append(mention)
                participants[index] = {"character_id": roles[index]["id"], "change": change}
        interaction = _text(row.get("interaction"), 350)
        if not participants or (len(participants) > 1 and not interaction):
            continue
        # A proposed meeting needs named evidence for every participant. Avoid
        # silently publishing a partial or unrelated event when that check fails.
        if len(raw_roles) > 1 and (len(participants) != len(raw_roles) or re.search(r"\n\s*\n", quote)):
            continue
        start = window["offset"] + utf16_len(window["text"][:quote_start])
        source = {
            "chapter_id": window["chapter_id"],
            "revision": window["revision"],
            "start": start,
            "end": start + utf16_len(quote),
            "excerpt": quote,
        }
        event_id = _digest([source, sorted(item["character_id"] for item in participants.values())])[:32]
        phase_key, shares_main_evidence = _phase_for(source, window["chapter"], phases)
        events.append(
            {
                "id": event_id,
                "title": title,
                "summary": summary,
                "interaction": interaction if len(participants) > 1 else "",
                "chapter_start": window["chapter"],
                "chapter_end": window["chapter"],
                "phase_key": phase_key,
                "shares_main_evidence": shares_main_evidence,
                "participants": list(participants.values()),
                "evidence": [source],
            }
        )
    return events


def _reuse_reading(chapter, content, narrative, narrator, roles, readings, phases, collected):
    names: dict[str, set[int]] = {}
    for index, role in enumerate(roles):
        for name in (role["name"], *role["aliases"]):
            names.setdefault(_name_key(name), set()).add(index)

    def role_index(name):
        matches = names.get(_name_key(name), set()) if isinstance(name, str) else set()
        return next(iter(matches)) if len(matches) == 1 else None

    coverage: dict[int, list[tuple[int, int]]] = {}
    for packet in readings:
        start, end = packet["start"], packet["end"]
        window = {
            "chapter_id": chapter["id"],
            "chapter": chapter["index"],
            "revision": chapter["revision"],
            "offset": packet["offset"],
            "text": content[start:end],
            "narrator": narrator,
            "narrative_mentions": [match.span() for match in FIRST_PERSON.finditer(narrative[start:end])],
        }
        accepted, rejected = set(), set()
        for event in packet["events"]:
            people = event.get("roles")
            if not isinstance(people, list):
                continue
            mapped = [
                {**person, "character": role_index(person.get("name"))} for person in people if isinstance(person, dict)
            ]
            indices = {person["character"] for person in mapped} - {None}
            if len(mapped) != len(people) or not mapped or any(person["character"] is None for person in mapped):
                rejected.update(indices)
                continue
            verified = verified_events([{**event, "ref": 0, "roles": mapped}], [window], roles, phases)
            if verified:
                collected.setdefault(verified[0]["id"], verified[0])
                accepted.update(indices)
            else:
                rejected.update(indices)
        for review in packet["reviews"]:
            index = role_index(review.get("name"))
            status = review.get("status")
            if index is not None and status not in ("complete", "no_event"):
                rejected.add(index)
        for review in packet["reviews"]:
            index = role_index(review.get("name"))
            status = review.get("status")
            if index is None or index in rejected:
                continue
            if (status == "complete" and index in accepted) or (
                status == "no_event"
                and index not in accepted
                and not (narrator and narrator["character"] == index and window["narrative_mentions"])
            ):
                coverage.setdefault(index, []).append((start, end))
    return coverage


def extract_character_graph(
    session: Session,
    job: Job,
    model: ResolvedModel,
    *,
    chapters: list[dict[str, Any]],
    characters: list[dict[str, Any]],
    phases: list[dict[str, Any]],
    profile: str,
    model_items: ModelItems,
    readings: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    if job.project_id is None:
        return {"characters": [], "events": []}
    roles: list[dict[str, Any]] = [
        {
            "id": str(uuid5(job.project_id, "character:" + _identity(record["title"]))),
            "name": record["title"],
            "aliases": record["aliases"],
        }
        for record in characters
    ]
    if not roles:
        return {"characters": [], "events": []}
    owners: dict[str, set[str]] = {}
    for role in roles:
        for name in (role["name"], *role["aliases"]):
            owners.setdefault(_identity(name), set()).add(role["id"])
    for role in roles:
        role["aliases"] = [alias for alias in role["aliases"] if len(owners[_identity(alias)]) == 1]
    reading_events: dict[str, dict[str, Any]] = {}
    windows = _chapter_windows(session, chapters, roles, readings, phases, reading_events)
    chapters_by_index = {chapter["index"]: chapter for chapter in chapters}
    events: dict[str, dict[str, Any]] = {}
    reused = rereads = batch_index = 0
    for batch_index, (focus, batch, local_roles) in enumerate(_focused_batches(windows, roles), 1):
        inputs = [
            {"character": index, "name": role["name"], "aliases": sorted(role["aliases"])}
            for index, role in enumerate(local_roles)
        ]
        content = {
            "characters": inputs,
            "focus": focus,
            "passages": [
                {"ref": i, "chapter": window["chapter"], "text": window["text"], "narrator": window["narrator"]}
                for i, window in enumerate(batch)
            ],
        }
        fingerprint = _digest([profile, PROMPT, content, [window["offset"] for window in batch]])
        chapter_id, revision = UUID(batch[0]["chapter_id"]), batch[0]["revision"]
        saved = session.get(BookCharacterBatch, (chapter_id, revision, fingerprint))
        if saved is not None:
            rows = saved.rows
            reused += 1
        else:
            rereads += 1
            with chapter_request(chapters_by_index[batch[0]["chapter"]], batch_index):
                rows = model_items(session, job, model, PROMPT, dumps(content, ensure_ascii=False))
            statement = insert(BookCharacterBatch).values(
                chapter_id=chapter_id,
                revision=revision,
                fingerprint=fingerprint,
                rows=rows,
            )
            session.execute(statement.on_conflict_do_nothing())
        for event in verified_events(rows, batch, local_roles, phases):
            if any(person["character_id"] == local_roles[focus]["id"] for person in event["participants"]):
                events.setdefault(event["id"], event)
        job.result = {
            **(job.result or {}),
            "character_batches_reused": reused,
            "character_batches_done": batch_index,
            "character_reread_calls": rereads,
            "character_reading_events": len(reading_events),
        }
        session.commit()
    job.result = {
        **(job.result or {}),
        "character_batches_reused": reused,
        "character_batches_done": batch_index,
        "character_reread_calls": rereads,
        "character_reading_events": len(reading_events),
    }
    events.update(reading_events)
    participants = {item["character_id"] for event in events.values() for item in event["participants"]}
    return {
        "characters": [{"id": role["id"], "name": role["name"]} for role in roles if role["id"] in participants],
        "events": sorted(events.values(), key=lambda event: (event["chapter_start"], event["evidence"][0]["start"])),
    }
