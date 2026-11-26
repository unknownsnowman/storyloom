"""从定稿正文抽取资产候选（W3 抽取 → 人审核）。

流程（一次 job）：

```
定稿(章, 修订)  → ① 先重验这一章旧证据（正文可能被改过）
                → ② 让模型按 JSON 输出候选（实体/关系/事件/规则/伏笔 + ≤40 字锚点）
                → ③ 服务端逐条定位锚点（找不到就丢，并记原因）
                → ④ 落成候选/新版本，等作者审核
```

模型只负责"指认"，不负责算区间、也不负责判断"是不是新事实"——
后者交给 `assets.upsert_candidate` 的版本/冲突判定。
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.memory import anchors as anchor_service
from wenmo.memory import assets as asset_service
from wenmo.models.client import chat_completion
from wenmo.models.credentials import resolve_model
from wenmo.storage.models.jobs import Job
from wenmo.storage.models.memory import ASSET_KINDS, AssetKind
from wenmo.storage.models.writing import Chapter
from wenmo.writing import chapters as chapter_service

logger = logging.getLogger(__name__)

# 单章抽取最多接受多少条候选（防模型一次吐一堆）
MAX_CANDIDATES = 40
# 锚点必须落在这段正文里；章节太长时只取这一窗口（模型看太多反而编）
MAX_SOURCE_CHARS = 12000

EXTRACT_SYSTEM_PROMPT = (
    "你是中文长篇小说的设定抽取器。用户给你一章正文，你要找出可复用的设定："
    "人物/地点/物品（entity）、人物关系（relation）、关键事件（event）、世界规则或写作约束（rule）、"
    "需要回收的伏笔（foreshadow）。"
    "只输出 JSON，不要解释。每条都必须给出 anchor：从正文里**原样照抄**的一段连续原文，"
    "不超过 40 字，且不要跨段落。找不到原文依据就不要输出这一条。"
)

EXTRACT_USER_TEMPLATE = """作品：{title}
章节：{chapter_title}（第 {global_index} 章，修订 r{revision}）

【正文】
{content}

请输出 JSON：
{{"items": [{{"kind": "entity|relation|event|rule|foreshadow",
             "name": "名称",
             "aliases": ["别名"],
             "summary": "一句话说明（不超过 60 字）",
             "fields": {{"任意字段": "值"}},
             "anchor": "正文里的连续原文，≤40 字"}}]}}"""

KIND_ALIASES = {
    "人物": AssetKind.entity,
    "地点": AssetKind.entity,
    "物品": AssetKind.entity,
    "entity": AssetKind.entity,
    "角色": AssetKind.entity,
    "关系": AssetKind.relation,
    "relation": AssetKind.relation,
    "事件": AssetKind.event,
    "event": AssetKind.event,
    "规则": AssetKind.rule,
    "设定": AssetKind.rule,
    "rule": AssetKind.rule,
    "伏笔": AssetKind.foreshadow,
    "foreshadow": AssetKind.foreshadow,
}


@dataclass
class ExtractOutcome:
    chapter_id: uuid.UUID
    revision: int
    revalidated: dict[str, int] = field(default_factory=dict)
    created: int = 0
    versioned: int = 0
    conflicts: int = 0
    skipped: list[str] = field(default_factory=list)
    evidence_count: int = 0
    assets: list[str] = field(default_factory=list)


def parse_items(raw: str) -> list[dict[str, Any]]:
    """宽容地取出 `{"items": [...]}` 里的数组（模型偶尔会包一层 ```json）。"""
    text = (raw or "").strip()
    if "```" in text:
        parts = [part for part in text.split("```") if "{" in part]
        text = parts[0] if parts else text
        text = text.removeprefix("json").strip()
    try:
        payload = json.loads(text)
    except ValueError:
        # 退一步：从第一个 { 到最后一个 }
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return []
        try:
            payload = json.loads(text[start : end + 1])
        except ValueError:
            return []
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        items = payload.get("items")
        if isinstance(items, list):
            return [item for item in items if isinstance(item, dict)]
    return []


def normalize_item(item: dict[str, Any]) -> dict[str, Any] | None:
    """把一条模型输出整理成落库用的形状；不合法返回 None（写进 skipped）。"""
    raw_kind = str(item.get("kind") or "entity").strip().lower()
    kind = KIND_ALIASES.get(raw_kind, raw_kind if raw_kind in ASSET_KINDS else AssetKind.entity)
    name = str(item.get("name") or item.get("title") or "").strip()
    if not name:
        return None
    aliases = item.get("aliases") or []
    if isinstance(aliases, str):
        aliases = [aliases]
    fields = item.get("fields")
    if not isinstance(fields, dict):
        fields = {}
    summary = str(item.get("summary") or item.get("description") or "").strip()
    anchor = anchor_service.clean_anchor(str(item.get("anchor") or ""))
    return {
        "kind": kind,
        "name": name[:120],
        "aliases": [str(alias)[:60] for alias in aliases if str(alias).strip()][:8],
        "fields": {str(key)[:40]: value for key, value in list(fields.items())[:12]},
        "summary": summary[:300],
        "anchor": anchor,
    }


def extract_from_chapter(
    session: Session,
    *,
    chapter_id: uuid.UUID,
    revision: int,
    use_model: bool = True,
) -> ExtractOutcome:
    """对（章, 修订）做一次抽取：先重验旧证据，再抽新候选。"""
    chapter = session.scalars(select(Chapter).where(Chapter.id == chapter_id)).first()
    if chapter is None:
        raise ValueError(f"章节不存在：{chapter_id}")

    revalidation = anchor_service.revalidate_chapter_evidence(
        session, chapter_id=chapter_id, revision=chapter.current_revision
    )
    outcome = ExtractOutcome(
        chapter_id=chapter_id,
        revision=revision,
        revalidated={
            "checked": revalidation.checked,
            "kept": revalidation.kept,
            "relocated": revalidation.relocated,
            "invalidated": revalidation.invalidated,
            "assets_to_review": len(revalidation.assets_to_review),
        },
    )

    if not use_model:
        return outcome

    content = chapter_service.revision_content(session, chapter_id=chapter_id, revision=revision)
    if not content.strip():
        outcome.skipped.append("正文为空")
        return outcome
    window = content[:MAX_SOURCE_CHARS]

    model = resolve_model(session)
    reply = chat_completion(
        model=model,
        messages=[
            {"role": "system", "content": EXTRACT_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": EXTRACT_USER_TEMPLATE.format(
                    title=_project_title(session, chapter.project_id),
                    chapter_title=chapter.title,
                    global_index=chapter.global_index,
                    revision=revision,
                    content=window,
                ),
            },
        ],
        tools=[],
    )
    items = [normalized for item in parse_items(reply.content) if (normalized := normalize_item(item))]
    if len(items) > MAX_CANDIDATES:
        outcome.skipped.append(f"候选过多（{len(items)} 条），只取前 {MAX_CANDIDATES} 条")
        items = items[:MAX_CANDIDATES]

    for item in items:
        hit = anchor_service.locate(content, item["anchor"]) if item["anchor"] else None
        if hit is None:
            outcome.skipped.append(f"{item['kind']}/{item['name']}：锚点未在正文中找到")
            continue
        result = asset_service.upsert_candidate(
            session,
            project_id=chapter.project_id,
            kind=item["kind"],
            name=item["name"],
            aliases=item["aliases"],
            fields=item["fields"],
            summary=item["summary"],
            evidence=[
                asset_service.EvidenceInput(
                    chapter_id=chapter_id,
                    revision=revision,
                    start=hit.start,
                    end=hit.end,
                    excerpt_hash=hit.excerpt_hash,
                    anchor=item["anchor"],
                )
            ],
            created_by="agent",
        )
        outcome.assets.append(str(result.asset.id))
        outcome.evidence_count += result.evidence_count
        if result.created:
            outcome.created += 1
        elif result.conflict_fields:
            outcome.conflicts += 1
            outcome.versioned += 1
        elif not result.extras.get("duplicate"):
            outcome.versioned += 1

    return outcome


def handle_extract_job(session: Session, job: Job) -> dict[str, Any]:
    """`jobs` 表里 `extract_assets` 的 handler（定稿时登记，按修订幂等）。"""
    payload = job.payload or {}
    chapter_id = payload.get("chapter_id") or job.target_id
    revision = int(payload.get("revision") or 0)
    if not chapter_id:
        raise ValueError("抽取任务缺少 chapter_id")
    outcome = extract_from_chapter(session, chapter_id=uuid.UUID(str(chapter_id)), revision=revision)
    return {
        "stage": "extracted",
        "chapter_id": str(outcome.chapter_id),
        "revision": outcome.revision,
        "created": outcome.created,
        "versioned": outcome.versioned,
        "conflicts": outcome.conflicts,
        "evidence": outcome.evidence_count,
        "skipped": outcome.skipped[:10],
        "revalidated": outcome.revalidated,
    }


def _project_title(session: Session, project_id: uuid.UUID) -> str:
    from wenmo.storage.models.writing import Project

    return str(session.scalars(select(Project.title).where(Project.id == project_id)).first() or "")


__all__ = [
    "EXTRACT_SYSTEM_PROMPT",
    "ExtractOutcome",
    "extract_from_chapter",
    "handle_extract_job",
    "normalize_item",
    "parse_items",
]
