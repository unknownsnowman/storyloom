"""分块：按段落切、按 UTF-16 记区间。

规则：

- 目标长度 ~500 字（`CHUNK_TARGET`），上下浮动到 800 就硬切
- 优先在段落（空行）处断开，其次在句末标点，最后才硬切
- 每块记录 `[start, end)` 的 **UTF-16** 区间与 `text_hash`
  —— 引用回跳、窗口化续读都靠这两个

为什么不是固定窗口重叠：中文小说按段落切出的块更完整，检索命中后读起来也通顺；
重叠窗口只会让"引用区间"变得暧昧。
"""

from __future__ import annotations

from dataclasses import dataclass

from wenmo.core.text import content_hash, utf16_len, utf16_slice

CHUNK_TARGET = 500
CHUNK_MAX = 800
CHUNK_MIN = 80
SENTENCE_ENDS = "。！？…；\n"


@dataclass(frozen=True)
class ChunkSpec:
    index: int
    start: int
    end: int
    text: str
    text_hash: str


def split_chunks(text: str, *, target: int = CHUNK_TARGET, maximum: int = CHUNK_MAX) -> list[ChunkSpec]:
    """把规范化正文切成若干块，返回 UTF-16 区间。"""
    if not text.strip():
        return []

    specs: list[ChunkSpec] = []
    index = 0
    cursor = 0  # Python 字符下标
    length = len(text)
    while cursor < length:
        end = _pick_end(text, cursor, target=target, maximum=maximum)
        piece = text[cursor:end]
        if piece.strip():
            specs.append(
                ChunkSpec(
                    index=index,
                    start=utf16_len(text[:cursor]),
                    end=utf16_len(text[:end]),
                    text=piece,
                    text_hash=content_hash(piece),
                )
            )
            index += 1
        cursor = end
    return specs


def _pick_end(text: str, start: int, *, target: int, maximum: int) -> int:
    proposed = min(len(text), start + target)
    hard = min(len(text), start + maximum)
    if proposed >= len(text):
        return len(text)

    # 1) 向后找段落边界
    paragraph = text.find("\n\n", proposed)
    if 0 <= paragraph <= hard:
        return paragraph + 2
    # 2) 向后找句末标点
    for offset in range(proposed, hard):
        if text[offset] in SENTENCE_ENDS:
            return offset + 1
    # 3) 向前找，实在没有就硬切
    for offset in range(proposed, max(start + CHUNK_MIN, start), -1):
        if text[offset - 1] in SENTENCE_ENDS:
            return offset
    return hard


def chunk_text_at(text: str, start: int, end: int) -> str:
    """按 UTF-16 区间取块内文本（引用高亮时用）。"""
    return utf16_slice(text, start, end)


__all__ = ["CHUNK_MAX", "CHUNK_MIN", "CHUNK_TARGET", "ChunkSpec", "chunk_text_at", "split_chunks"]
