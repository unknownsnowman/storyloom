"""证据锚点：把模型给的"短锚点"定位成正文里的 UTF-16 区间。

为什么不让模型直接给区间或整句引文（决策 D29 / Spike S4 的结论）：

- 让模型数偏移几乎必错，而且改一个标点就全错
- 整句引文经常被"复述"而不是"照抄"（Spike 里引句命中率 93%）
- ≤40 字**连续原文**锚点既好照抄又好定位；定位与哈希都由服务端算，模型只负责指认

区间口径是 **UTF-16 code unit**（与前端 JS 一致），一律走 `core/text.py` 的实现。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from wenmo.core.text import excerpt_hash, normalize_newlines, utf16_len
from wenmo.storage.models.memory import Asset, AssetEvidence, AssetStatus
from wenmo.writing import chapters as chapter_service

ANCHOR_MAX_CHARS = 40


@dataclass(frozen=True)
class AnchorHit:
    start: int
    end: int
    excerpt: str
    excerpt_hash: str


def clean_anchor(raw: str) -> str:
    """锚点归一：去首尾空白、压掉换行、超过 40 字截断（超长就不再是"锚点"）。"""
    text = " ".join(normalize_newlines(raw or "").split())
    return text[:ANCHOR_MAX_CHARS]


def locate(content: str, anchor: str, *, prefer_near: int | None = None) -> AnchorHit | None:
    """在一段正文里定位锚点，返回 UTF-16 区间。

    先找精确子串；找不到时把正文的空白压成单个空格再找，
    并把位置映射回原串（作者改空格/换行不该让证据失效）。
    """
    needle = clean_anchor(anchor)
    if not needle:
        return None
    text = normalize_newlines(content)

    index = _find(text, needle, prefer_near=prefer_near)
    if index >= 0:
        excerpt = text[index : index + len(needle)]
        return AnchorHit(
            start=utf16_len(text[:index]),
            end=utf16_len(text[: index + len(needle)]),
            excerpt=excerpt,
            excerpt_hash=excerpt_hash(excerpt),
        )

    mapped = _locate_collapsed(text, needle)
    if mapped is None:
        return None
    start_char, end_char = mapped
    excerpt = text[start_char:end_char]
    return AnchorHit(
        start=utf16_len(text[:start_char]),
        end=utf16_len(text[:end_char]),
        excerpt=excerpt,
        excerpt_hash=excerpt_hash(excerpt),
    )


def _find(text: str, needle: str, *, prefer_near: int | None) -> int:
    if prefer_near is None:
        return text.find(needle)
    first = text.find(needle)
    if first < 0 or prefer_near <= 0:
        return first
    # 有多个命中时，取离上次位置最近的那个（同一实体反复出现时更稳）
    best = first
    best_distance = abs(first - prefer_near)
    cursor = first
    while True:
        cursor = text.find(needle, cursor + 1)
        if cursor < 0:
            break
        distance = abs(cursor - prefer_near)
        if distance < best_distance:
            best, best_distance = cursor, distance
    return best


def _locate_collapsed(text: str, needle: str) -> tuple[int, int] | None:
    """把正文压白之后再找，返回映射回原文的 [start, end)。"""
    collapsed_chars: list[str] = []
    index_map: list[int] = []
    previous_space = False
    for index, char in enumerate(text):
        if char.isspace():
            if previous_space:
                continue
            collapsed_chars.append(" ")
            index_map.append(index)
            previous_space = True
            continue
        previous_space = False
        collapsed_chars.append(char)
        index_map.append(index)
    collapsed = "".join(collapsed_chars)
    compact_needle = " ".join(needle.split())
    position = collapsed.find(compact_needle)
    if position < 0:
        return None
    start_char = index_map[position]
    last = position + len(compact_needle) - 1
    end_char = index_map[last] + 1 if last < len(index_map) else len(text)
    return start_char, end_char


# ---------------------------------------------------------------- 重验（W3-7）


@dataclass(frozen=True)
class RevalidationReport:
    checked: int = 0
    kept: int = 0
    relocated: int = 0
    invalidated: int = 0
    assets_to_review: tuple[str, ...] = ()


def revalidate_chapter_evidence(session: Session, *, chapter_id: uuid.UUID, revision: int) -> RevalidationReport:
    """章节重新定稿后重验它身上的全部证据。

    - 区间处的内容哈希没变 → 仍然有效（只是版本号前移）
    - 变了但锚点还能在新正文里找到 → 更新区间/哈希/修订号
    - 找不到 → `valid=false` + 原因；资产失去全部有效证据 → `needs_review`
    """
    content = chapter_service.revision_content(session, chapter_id=chapter_id, revision=revision)
    rows = list(
        session.scalars(
            select(AssetEvidence).where(AssetEvidence.chapter_id == chapter_id, AssetEvidence.valid.is_(True))
        ).all()
    )
    kept = relocated = invalidated = 0
    touched_assets: set[uuid.UUID] = set()

    for row in rows:
        current = _slice_utf16(content, row.start, row.end)
        if current and excerpt_hash(current) == row.excerpt_hash:
            row.revision = revision
            kept += 1
            continue
        hit = locate(content, row.anchor, prefer_near=row.start)
        if hit is not None:
            row.start, row.end = hit.start, hit.end
            row.excerpt_hash = hit.excerpt_hash
            row.revision = revision
            row.invalid_reason = ""
            relocated += 1
            continue
        row.valid = False
        row.revision = revision
        row.invalid_reason = "重新定稿后找不到这段锚点（正文可能已改写）"
        invalidated += 1
        touched_assets.add(row.asset_id)

    session.flush()
    to_review: list[str] = []
    for asset_id in touched_assets:
        asset = session.scalars(select(Asset).where(Asset.id == asset_id)).first()
        if asset is None:
            continue
        still_valid = session.scalars(
            select(AssetEvidence.id).where(AssetEvidence.asset_id == asset_id, AssetEvidence.valid.is_(True))
        ).first()
        if still_valid is None and asset.status == AssetStatus.confirmed:
            asset.status = AssetStatus.needs_review
            asset.note = "失去全部有效证据（正文被改写过），需要复核"
            to_review.append(str(asset_id))

    session.commit()
    return RevalidationReport(
        checked=len(rows),
        kept=kept,
        relocated=relocated,
        invalidated=invalidated,
        assets_to_review=tuple(to_review),
    )


def _slice_utf16(text: str, start: int, end: int) -> str:
    from wenmo.core.text import utf16_slice

    return utf16_slice(text, start, end)


__all__ = [
    "ANCHOR_MAX_CHARS",
    "AnchorHit",
    "RevalidationReport",
    "clean_anchor",
    "locate",
    "revalidate_chapter_evidence",
]
