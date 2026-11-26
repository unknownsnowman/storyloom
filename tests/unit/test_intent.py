"""B1 意图解析单测（纯规则，不需要数据库）。

原则是"保守"：拿不准就不给写授权。这些用例同时充当**规则文档**。
"""

from __future__ import annotations

import pytest

from wenmo.agent.intent import Intent, parse_intent


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        # 写正文
        ("帮我写第三章，主角走进雨夜", Intent.write_content),
        ("续写第二章", Intent.write_content),
        ("接着写下去，别停", Intent.write_content),
        ("起草一个开头", Intent.write_content),
        ("写第一章", Intent.write_content),
        # 改正文
        ("把第三段改成第一人称", Intent.edit_content),
        ("润色一下这段", Intent.edit_content),
        ("把第三章重写一遍", Intent.edit_content),
        ("这段太长了，精简一点", Intent.edit_content),
        # 改结构
        ("增加一卷，叫白昼", Intent.edit_structure),
        ("删掉这一章", Intent.edit_structure),
        ("把章节顺序调整一下", Intent.edit_structure),
        # 只要方案
        ("帮我写第三章，但先只给方案", Intent.plan_only),
        ("先别写，给我思路", Intent.plan_only),
        ("只要大纲", Intent.plan_only),
        # 只讨论 / 评价（无写授权）
        ("第三章写得怎么样？", Intent.discuss),
        ("你怎么看这个开头的氛围", Intent.discuss),
        ("这段描写很到位", Intent.discuss),
        ("为什么这里显得拖沓？", Intent.discuss),
        # 含糊输入：保守落到 discuss
        ("写", Intent.discuss),
        ("", Intent.discuss),
        ("嗯……随便看看", Intent.discuss),
    ],
)
def test_parse_intent(utterance: str, expected: Intent) -> None:
    assert parse_intent(utterance).intent == expected


def test_plan_marker_wins_over_write() -> None:
    """ "只给方案"优先于"帮我写"——用户明确不要正文。"""
    result = parse_intent("帮我写第三章，但先只给方案就行")
    assert result.intent == Intent.plan_only
    assert result.confirmed is True


def test_evaluation_question_is_not_a_write_request() -> None:
    """V-17 的原句：评价类提问绝不能算写授权。"""
    result = parse_intent("第三章写得怎么样？")
    assert result.intent == Intent.discuss
    assert "怎么样" in result.matched
    assert result.confirmed is True


def test_unconfirmed_fallback_is_conservative() -> None:
    result = parse_intent("今天天气不错")
    assert result.intent == Intent.discuss
    assert result.confirmed is False
    assert "保守" in result.reason


def test_chapter_hint_is_extracted() -> None:
    assert parse_intent("帮我写第三章，主角走进雨夜").chapter_hint == "第三章"
    assert parse_intent("第 12 章有点乱").chapter_hint is None
    assert parse_intent("第三章写得怎么样？").chapter_hint == "第三章"
    assert parse_intent("随便聊聊").chapter_hint is None
