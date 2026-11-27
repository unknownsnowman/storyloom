"""正文差异（W1 修订历史 + 改稿候选三方对比）。

只做**行级** diff：中文小说按段落换行，行粒度足够作者判断改了什么，
而且行级结果在 Qt 里渲染（等宽、红绿标记）比字符级更稳、更快。

返回结构是给界面直接吃的（不是 unified diff 文本）：

```
{
  "stats": {"added": 3, "removed": 1, "unchanged": 120},
  "hunks": [
     {"op": "equal", "old_start": 1, "old_lines": 12, "new_start": 1, "new_lines": 12, "lines": [...]},
     {"op": "replace", "old_start": 13, "old_lines": 2, "new_start": 13, "new_lines": 3,
      "old": [...], "new": [...]},
  ]
}
```

`op ∈ equal / insert / delete / replace`，`lines` 只给 `equal`，其余用 `old` / `new`。
"""

from __future__ import annotations

import difflib
from typing import Any

DiffOp = str

EQUAL = "equal"
INSERT = "insert"
DELETE = "delete"
REPLACE = "replace"


def _split(text: str) -> list[str]:
    """按行切，保留行尾的空行为空串（不保留换行符）。"""
    if not text:
        return []
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


# 超过这个行数就启用 autojunk：长章节里重复段落极多，
# 逐行精确匹配会退化（实测 1400 段、两版几乎相同要 380ms）。
# 短文本保持 autojunk=False，保证"改了一个词也要精确指出来"。
LONG_TEXT_LINES = 800


def diff_payload(old: str, new: str, *, context: int = 3) -> dict[str, Any]:
    """算行级差异，返回可直接渲染的 payload。"""
    old_lines = _split(old)
    new_lines = _split(new)
    long_text = max(len(old_lines), len(new_lines)) > LONG_TEXT_LINES
    matcher = difflib.SequenceMatcher(a=old_lines, b=new_lines, autojunk=long_text)

    added = 0
    removed = 0
    unchanged = 0
    hunks: list[dict[str, Any]] = []

    for tag, old_start, old_end, new_start, new_end in matcher.get_opcodes():
        old_chunk = old_lines[old_start:old_end]
        new_chunk = new_lines[new_start:new_end]
        if tag == "equal":
            unchanged += len(old_chunk)
            hunks.append(
                {
                    "op": EQUAL,
                    "old_start": old_start + 1,
                    "old_lines": len(old_chunk),
                    "new_start": new_start + 1,
                    "new_lines": len(new_chunk),
                    "lines": old_chunk,
                }
            )
            continue
        if tag == "insert":
            added += len(new_chunk)
            op = INSERT
        elif tag == "delete":
            removed += len(old_chunk)
            op = DELETE
        else:
            added += len(new_chunk)
            removed += len(old_chunk)
            op = REPLACE
        hunks.append(
            {
                "op": op,
                "old_start": old_start + 1,
                "old_lines": len(old_chunk),
                "new_start": new_start + 1,
                "new_lines": len(new_chunk),
                "old": old_chunk,
                "new": new_chunk,
            }
        )

    return {
        "stats": {"added": added, "removed": removed, "unchanged": unchanged},
        "hunks": _with_context(hunks, context=max(0, context)),
    }


def _with_context(hunks: list[dict[str, Any]], *, context: int) -> list[dict[str, Any]]:
    """把相邻 equal 段收窄到 `context` 行（差异卡里不需要整篇上下文）。"""
    result: list[dict[str, Any]] = []
    last = len(hunks) - 1
    for index, hunk in enumerate(hunks):
        if hunk["op"] != EQUAL or context <= 0:
            result.append(hunk)
            continue
        lines = hunk["lines"]
        head_trim = 0 if index == 0 else max(0, len(lines) - context)
        tail_trim = 0 if index == last else max(0, len(lines) - context)
        start = head_trim
        end = len(lines) - tail_trim
        if start >= end:
            if index == 0 or index == last:
                result.append({**hunk, "lines": lines[:context] if index == 0 else lines[-context:]})
            continue
        result.append({**hunk, "lines": lines[start:end], "trimmed": True})
    return result


def diff_stats(old: str, new: str) -> dict[str, int]:
    """只要统计（字数变化、增删行数），给状态栏和卡片用。"""
    payload = diff_payload(old, new)
    stats = payload["stats"]
    return {
        "added_lines": stats["added"],
        "removed_lines": stats["removed"],
        "unchanged_lines": stats["unchanged"],
    }


def three_way(base: str, current: str, candidate: str) -> dict[str, Any]:
    """过期候选的三方对比：生成时原文 / 当前正文 / AI 候选。

    - `base_to_current`：别人在你生成期间改了什么
    - `base_to_candidate`：AI 想改什么
    - `can_fast_forward`：当前正文与基础修订一致 → 候选仍可直接应用
    """
    return {
        "base_vs_current": diff_payload(base, current),
        "base_vs_candidate": diff_payload(base, candidate),
        "current_vs_candidate": diff_payload(current, candidate),
        "can_fast_forward": base == current,
    }


__all__ = [
    "DELETE",
    "EQUAL",
    "INSERT",
    "LONG_TEXT_LINES",
    "REPLACE",
    "diff_payload",
    "diff_stats",
    "three_way",
]
