"""正文统计与偏移口径。

全链路统一口径，避免 API / 工具 / 桌面端各算一套：

- `word_count`：**非空白字符数**（中文按字计，英文按字符计；不含空格、换行、制表符）。
- `content_hash`：正文 UTF-8 字节的 SHA-256（判断"正文是否真的变了"）。
- `excerpt_hash`：按 **UTF-16 区间**切片后的 SHA-256（证据锚点用，W3）。
- `utf16_len` / `utf16_slice`：字符偏移一律按 **UTF-16 code unit** 计
  （与 JS `String.length` 一致；Python 的 `len()` 数 code point，emoji 会差 2）。

选区的起点终点、证据区间、正则命中区间全部走这两个函数，否则跨端会漂移。
"""

from __future__ import annotations

import hashlib


def count_words(text: str) -> int:
    """字数：非空白字符数。"""
    return sum(1 for char in text if not char.isspace())


def content_hash(text: str) -> str:
    """正文哈希：SHA-256 hex（UTF-8 口径）。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def utf16_len(text: str) -> int:
    """UTF-16 code unit 长度（BMP 字符算 1，扩展区字符算 2）。"""
    return sum(2 if ord(char) > 0xFFFF else 1 for char in text)


def utf16_slice(text: str, start: int, end: int) -> str:
    """按 UTF-16 区间切片；区间越界会被夹到合法范围，不会切开代理对。"""
    if start < 0:
        start = 0
    if end <= start:
        return ""
    offset = 0
    begin_index = -1
    end_index = len(text)
    for index, char in enumerate(text):
        width = 2 if ord(char) > 0xFFFF else 1
        if begin_index < 0 and offset + width > start:
            # 起点落在代理对中间时向外取整（宁可多一个字，也不产生半个字符）
            begin_index = index
        if offset + width >= end and begin_index >= 0:
            end_index = index + 1
            break
        offset += width
    if begin_index < 0:
        return ""
    return text[begin_index:end_index]


def excerpt_hash(text: str) -> str:
    """摘录哈希：对切片后的文本做 SHA-256（UTF-8）。"""
    return content_hash(text)


def normalize_newlines(text: str) -> str:
    """把 CRLF / CR 统一成 LF（比较与哈希之前先归一）。"""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def estimate_tokens(text: str) -> int:
    """粗略 token 估算：中日韩字符按 1 token，其余非空白按 4 字符 1 token。

    只用于"上下文预算"这种量级判断，不追求精确对齐具体分词器。
    """
    cjk = 0
    other = 0
    for char in text:
        if char.isspace():
            continue
        if "\u4e00" <= char <= "\u9fff" or "\u3000" <= char <= "\u303f" or "\uff00" <= char <= "\uffef":
            cjk += 1
        else:
            other += 1
    return cjk + (other + 3) // 4


__all__ = [
    "content_hash",
    "count_words",
    "estimate_tokens",
    "excerpt_hash",
    "normalize_newlines",
    "utf16_len",
    "utf16_slice",
]
