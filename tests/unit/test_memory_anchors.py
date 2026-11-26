"""锚点定位与证据重验的纯逻辑用例（不需要数据库）。

这是 W3 的地基：模型只给"≤40 字连续原文"，区间与哈希由服务端算；
正文改过之后要靠同一套定位逻辑判断"这条证据还成不成立"。
"""

from __future__ import annotations

import pytest

from wenmo.core.text import excerpt_hash, utf16_len, utf16_slice
from wenmo.memory.anchors import ANCHOR_MAX_CHARS, clean_anchor, locate

CONTENT = "雨夜里，沈砚推门进来。\n他把断剑放在桌上，没说话。\n\n顾青抬头看了他一眼。"


def test_locate_returns_utf16_range_and_hash() -> None:
    hit = locate(CONTENT, "他把断剑放在桌上")
    assert hit is not None
    assert hit.excerpt == "他把断剑放在桌上"
    assert hit.excerpt_hash == excerpt_hash(hit.excerpt)
    # 区间口径是 UTF-16：拿它切回去必须还是同一段
    assert utf16_slice(CONTENT, hit.start, hit.end) == hit.excerpt


def test_locate_survives_whitespace_changes() -> None:
    """作者把换行改成空格，证据不该失效。"""
    hit = locate("雨夜里，沈砚推门进来。 他把断剑放在桌上。", "推门进来。\n他把断剑")
    assert hit is not None
    assert "断剑" in hit.excerpt


def test_locate_prefers_nearest_occurrence() -> None:
    text = "沈砚笑了。" + "无关内容。" * 40 + "沈砚笑了。"
    near = utf16_len(text[: 10 + 40 * 5])
    hit = locate(text, "沈砚笑了", prefer_near=near)
    assert hit is not None
    assert hit.start > utf16_len(text) // 2


def test_locate_returns_none_when_not_found() -> None:
    assert locate(CONTENT, "他掏出一把手枪") is None
    assert locate("", "任意") is None


def test_clean_anchor_normalizes_and_truncates() -> None:
    assert clean_anchor("  他把断剑\n放在桌上  ") == "他把断剑 放在桌上"
    long = "很长" * 100
    assert len(clean_anchor(long)) == ANCHOR_MAX_CHARS


def test_emoji_offsets_are_utf16() -> None:
    """emoji 占 2 个 code unit：区间必须和前端 JS 的 String.length 对得上。"""
    text = "他推开门🌧，冷风灌进来。"
    hit = locate(text, "🌧，冷风")
    assert hit is not None
    assert text.encode("utf-16-le")[hit.start * 2 : hit.end * 2].decode("utf-16-le") == "🌧，冷风"


@pytest.mark.parametrize(
    ("anchor", "expected"),
    [
        ("沈砚推门进来", "沈砚推门进来"),
        ("顾青抬头", "顾青抬头"),
    ],
)
def test_locate_multiple_paragraphs(anchor: str, expected: str) -> None:
    hit = locate(CONTENT, anchor)
    assert hit is not None
    assert hit.excerpt == expected
