"""文档解析：TXT / MD 原生，DOCX 用标准库解 zip+XML，PDF 需要可选依赖。

为什么这样切：

- **TXT/MD**：直接按编码解码，零依赖
- **DOCX**：本质是 zip 里的 `word/document.xml`，用 `zipfile` + `xml.etree` 就能取出段落，
  不需要第三方库（本机离线也装不了 `python-docx`）
- **PDF**：没有标准库能可靠抽文本（压缩流 + 字体编码），必须 `pypdf`。
  没装时抛 `UnsupportedFormat`，把可执行的提示给作者，而不是"解析成功但正文是空的"

所有解析结果都做**规范化**（CRLF→LF、去掉零宽字符、行尾空白），
因为分块区间与引用哈希都建立在这个规范化文本上。
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from wenmo.core.text import normalize_newlines

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".text"}
DOCX_SUFFIXES = {".docx"}
PDF_SUFFIXES = {".pdf"}

ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u2060"), None)


class UnsupportedFormat(Exception):
    """这个格式需要额外依赖：把原因与安装提示一起抛出去。"""

    def __init__(self, filename: str, reason: str, hint: str = "") -> None:
        super().__init__(f"{filename}：{reason}" + (f"（{hint}）" if hint else ""))
        self.filename = filename
        self.reason = reason
        self.hint = hint


@dataclass(frozen=True)
class ParsedDocument:
    text: str
    mime: str
    parser: str


def decode_text(raw: bytes) -> str:
    """按 UTF-8 → GB18030 的顺序试解码（中文 txt 常见这两种）。"""
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def normalize_text(text: str) -> str:
    """规范化：换行统一、去零宽字符、行尾空白、连续空行压成一个空行。"""
    cleaned = normalize_newlines(text).translate(ZERO_WIDTH)
    cleaned = "\n".join(line.rstrip() for line in cleaned.split("\n"))
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def parse_document(filename: str, data: bytes) -> ParsedDocument:
    suffix = Path(filename).suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return ParsedDocument(text=normalize_text(decode_text(data)), mime="text/plain", parser="text")
    if suffix in DOCX_SUFFIXES:
        return ParsedDocument(
            text=normalize_text(_parse_docx(data)),
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            parser="docx",
        )
    if suffix in PDF_SUFFIXES:
        return ParsedDocument(text=normalize_text(_parse_pdf(data, filename)), mime="application/pdf", parser="pdf")
    raise UnsupportedFormat(
        filename,
        f"暂不支持 {suffix or '无扩展名'} 格式",
        "支持 txt / md / docx / pdf",
    )


def _parse_docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise UnsupportedFormat("docx", "文件不是有效的 docx（解不开 document.xml）") from exc

    import xml.etree.ElementTree as ET

    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise UnsupportedFormat("docx", "document.xml 解析失败") from exc

    paragraphs: list[str] = []
    for paragraph in root.iter(f"{namespace}p"):
        pieces: list[str] = []
        for node in paragraph.iter():
            if node.tag == f"{namespace}t" and node.text:
                pieces.append(node.text)
            elif node.tag == f"{namespace}tab":
                pieces.append("\t")
            elif node.tag == f"{namespace}br":
                pieces.append("\n")
        line = "".join(pieces).strip()
        if line:
            paragraphs.append(line)
    if not paragraphs:
        raise UnsupportedFormat("docx", "文档里没有可读文本（可能全是图片）")
    return "\n\n".join(paragraphs)


def _parse_pdf(data: bytes, filename: str) -> str:
    try:
        import pypdf  # type: ignore[import-not-found]
    except ModuleNotFoundError as exc:
        raise UnsupportedFormat(
            filename,
            "PDF 解析需要可选依赖 pypdf（本机未安装）",
            "在有网络的机器上 uv add pypdf，或先把 PDF 转成 txt/docx 再上传",
        ) from exc
    reader = pypdf.PdfReader(io.BytesIO(data))
    pages = [page.extract_text() or "" for page in reader.pages]
    text = "\n\n".join(page for page in pages if page.strip())
    if not text.strip():
        raise UnsupportedFormat(filename, "这份 PDF 抽不出文本（可能是扫描件）", "先做 OCR 再上传")
    return text


__all__ = [
    "DOCX_SUFFIXES",
    "PDF_SUFFIXES",
    "TEXT_SUFFIXES",
    "ParsedDocument",
    "UnsupportedFormat",
    "decode_text",
    "normalize_text",
    "parse_document",
]
