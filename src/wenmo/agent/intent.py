"""B1 意图解析：从用户原话推导"本次授权范围"。

原则（规格 §10 风险 1）：**保守**。
不确定时按"无写授权"处理，并在结果里标 `confirmed=False`，让界面能提示
"本次未写入"。

规则优先级（先命中先返回）：

1. 只要方案（`plan_only`）
2. 讨论 / 评价（`discuss`）
3. 改结构（`edit_structure`）
4. 改正文（`edit_content`）
5. 写正文（`write_content`）
6. 兜底 → `discuss`（保守）

只有 `write_content` / `edit_content` 授予正文写入（见 `wenmo/agent/authorization.py`）。
`chapter_write` 因此在一句"第三章写得怎么样？"下必然被拒（V-17）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class Intent(StrEnum):
    write_content = "write_content"  # 写正文
    edit_content = "edit_content"  # 改正文
    edit_structure = "edit_structure"  # 改结构（增删卷/章、调整顺序）
    plan_only = "plan_only"  # 只要方案，不下笔
    discuss = "discuss"  # 只讨论 / 评价


PLAN_MARKERS = (
    "只给方案",
    "只要方案",
    "先给方案",
    "只要大纲",
    "给个提纲",
    "列个大纲",
    "先别写",
    "先不写",
    "不要写正文",
    "别写正文",
    "给我思路",
    "先说说怎么写",
    "先聊思路",
)

DISCUSS_MARKERS = (
    "怎么样",
    "如何",
    "好不好",
    "为什么",
    "是否",
    "有没有",
    "评价",
    "点评",
    "分析",
    "建议",
    "讨论",
    "觉得",
    "怎么看",
    "什么意思",
    "够不够",
    "行不行",
)

STRUCTURE_MARKERS = (
    "增加一卷",
    "新增一卷",
    "加一卷",
    "新建卷",
    "增加一章",
    "新增一章",
    "加一章",
    "插入一章",
    "新建章节",
    "删掉这章",
    "删掉一章",
    "删除章节",
    "删章节",
    "移动章节",
    "调整顺序",
    "章节顺序",
    "卷序",
    "重排",
    "拆分章节",
    "合并章节",
)

# 结构类动作的组合很自由（删掉这一章 / 增加两卷 / 把第三章挪到第二章前面），
# 用正则兜住"动词 + 若干字 + 章/卷"的形态，避免逐个穷举措辞。
STRUCTURE_PATTERNS = (re.compile(r"(删掉|删除|删|增加|新增|加|插入|移动|挪到|拆分|合并)[^，。！？；\n]{0,8}(章|卷)"),)

EDIT_MARKERS = (
    # 候选场景的自然说法：作者看过候选之后说"就按这个写"（= 改正文，不是新写）
    "按这个写",
    "按这个改",
    "照这个写",
    "就这样写",
    "就按这个",
    "就用这个",
    "改成",
    "改为",
    "修改",
    "润色",
    "重写",
    "改写",
    "替换",
    "精简",
    "扩写",
    "调整这段",
    "调整一下",
    "修一下",
    "换成",
    "优化",
)

# 写正文用正则而不是裸 "写"：避免"这段描写很到位"被误判成写指令。
# 单字"写"太含糊，按保守原则落到 discuss（不下笔）。
# 注意：讨论类表述（"怎么样/为什么"）在前面已经先匹配掉了，
# 所以这里可以放心放宽"帮我……写""给这一章写"这类自然说法。
WRITE_PATTERNS = (
    re.compile(r"帮(我|忙)?写"),
    # "帮我给这一章写一个更冷的结尾"：助动词与"写"之间允许插入宾语
    re.compile(r"帮(我|忙)[^，。！？；\n]{0,12}写"),
    re.compile(r"给[^，。！？；\n]{0,10}(章|卷|这段|这一段|这一段话)[^，。！？；\n]{0,6}写"),
    re.compile(r"续写|接着写|继续写|往下写|写下去"),
    re.compile(r"写[^，。！？；\n]{0,6}章"),
    re.compile(r"写(点|一段|正文|开头|结尾|一个开头|一个结尾|一个开头段)"),
    re.compile(r"起草|补写|生成正文|产出正文"),
    re.compile(r"写一下|写成|来一段|来一段新"),
)

CHAPTER_HINT_RE = re.compile(r"第[一二三四五六七八九十百千零两\d]+章")


@dataclass(frozen=True)
class IntentResult:
    """`confirmed=False` 表示没命中任何规则（保守兜底），界面应提示"本次未写入"。"""

    intent: Intent
    confirmed: bool
    reason: str
    matched: tuple[str, ...] = ()
    chapter_hint: str | None = None


def _match_substrings(text: str, markers: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(marker for marker in markers if marker in text)


def parse_intent(text: str) -> IntentResult:
    normalized = (text or "").strip()
    hint_match = CHAPTER_HINT_RE.search(normalized)
    hint = hint_match.group(0) if hint_match else None

    if not normalized:
        return IntentResult(
            intent=Intent.discuss,
            confirmed=False,
            reason="空输入：按只讨论处理（保守）",
            chapter_hint=hint,
        )

    matched = _match_substrings(normalized, PLAN_MARKERS)
    if matched:
        return IntentResult(Intent.plan_only, True, "命中方案类表述（只给方案 / 先别写）", matched, hint)

    matched = _match_substrings(normalized, DISCUSS_MARKERS)
    if matched:
        return IntentResult(Intent.discuss, True, "命中讨论/评价类表述，视为无写授权", matched, hint)

    matched = _match_substrings(normalized, STRUCTURE_MARKERS)
    if matched:
        return IntentResult(Intent.edit_structure, True, "命中结构调整类表述", matched, hint)

    for pattern in STRUCTURE_PATTERNS:
        hit = pattern.search(normalized)
        if hit:
            return IntentResult(Intent.edit_structure, True, "命中结构调整类表述", (hit.group(0),), hint)

    matched = _match_substrings(normalized, EDIT_MARKERS)
    if matched:
        return IntentResult(Intent.edit_content, True, "命中改写/润色类表述", matched, hint)

    for pattern in WRITE_PATTERNS:
        hit = pattern.search(normalized)
        if hit:
            return IntentResult(Intent.write_content, True, "命中写作类表述", (hit.group(0),), hint)

    return IntentResult(
        intent=Intent.discuss,
        confirmed=False,
        reason="未命中任何写意图：按只讨论处理（保守，不写正文）",
        chapter_hint=hint,
    )


__all__ = ["Intent", "IntentResult", "parse_intent"]
