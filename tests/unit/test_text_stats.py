"""字数与正文哈希（M2 的口径单测，不需要数据库）。"""

from __future__ import annotations

import hashlib

from wenmo.core.text import content_hash, count_words


def test_count_words_ignores_whitespace() -> None:
    assert count_words("雨落\n 在 青石板上。") == 8


def test_count_words_empty_and_pure_whitespace() -> None:
    assert count_words("") == 0
    assert count_words(" \n\t\r\n") == 0


def test_count_words_counts_each_character() -> None:
    # 中文按字计；标点也计入（网文平台口径）
    assert count_words("你好，世界！") == 6
    # 英文按字符计，不按词计
    assert count_words("hello world") == 10


def test_content_hash_matches_sha256_of_utf8() -> None:
    text = "雨落在青石板上。"
    assert content_hash(text) == hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert len(content_hash(text)) == 64


def test_content_hash_is_sensitive_to_whitespace_and_emoji() -> None:
    assert content_hash("雨") != content_hash("雨 ")
    assert content_hash("🌧️") != content_hash("🌧")
