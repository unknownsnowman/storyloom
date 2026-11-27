"""资料域的纯逻辑用例：解析、规范化、分块区间、向量端口。

这些不需要数据库，但都是"错了很难发现"的地方：

- DOCX 里 `<w:t>` 之外还有 `<w:tab>` / `<w:br>`，漏了会把段落粘成一坨
- 分块区间必须是 UTF-16；否则引用回跳会错位
- `fake` 向量后端要有真语义（相同词余弦更高），否则检索用例等于没测
"""

from __future__ import annotations

import io
import itertools
import zipfile

import pytest

from wenmo.core.text import utf16_len, utf16_slice
from wenmo.references import chunking, embedding, parsers

WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def build_docx(paragraphs: list[str]) -> bytes:
    body = "".join(f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>" for text in paragraphs)
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{WORD_NS}"><w:body>{body}</w:body></w:document>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


def test_parse_plain_text_and_normalize() -> None:
    raw = "第一段\r\n\r\n\r\n第二段   \n".encode()
    parsed = parsers.parse_document("note.txt", raw)
    assert parsed.parser == "text"
    assert parsed.text == "第一段\n\n第二段"


def test_parse_markdown_keeps_marks() -> None:
    parsed = parsers.parse_document("guide.md", "# 标题\n\n正文".encode())
    assert "# 标题" in parsed.text


def test_parse_gbk_encoded_text() -> None:
    parsed = parsers.parse_document("legacy.txt", "雨夜里他推门进来".encode("gb18030"))
    assert "雨夜里他推门进来" in parsed.text


def test_parse_docx_extracts_paragraphs() -> None:
    data = build_docx(["雨夜里，沈砚推门进来。", "他把断剑放在桌上。"])
    parsed = parsers.parse_document("note.docx", data)
    assert parsed.parser == "docx"
    assert "沈砚推门进来" in parsed.text
    assert "\n\n" in parsed.text  # 两段之间保留段落分隔


def test_parse_docx_rejects_broken_zip() -> None:
    with pytest.raises(parsers.UnsupportedFormat):
        parsers.parse_document("note.docx", b"not a zip")


def test_parse_pdf_without_dependency_is_actionable() -> None:
    with pytest.raises(parsers.UnsupportedFormat) as info:
        parsers.parse_document("note.pdf", b"%PDF-1.4 fake")
    message = str(info.value)
    assert "pypdf" in message or "OCR" in message  # 提示要能照着做


def test_parse_unknown_suffix_lists_supported() -> None:
    with pytest.raises(parsers.UnsupportedFormat) as info:
        parsers.parse_document("note.xyz", b"x")
    assert "txt" in str(info.value)


def test_split_chunks_offsets_are_utf16_and_reversible() -> None:
    text = ("雨夜里，沈砚推门进来。\n\n" * 40) + ("他把断剑放在桌上，没说话。🌧" * 20)
    specs = chunking.split_chunks(text)
    assert len(specs) >= 2
    for spec in specs:
        assert spec.text == utf16_slice(text, spec.start, spec.end)
        assert spec.end > spec.start
        assert utf16_len(spec.text) == spec.end - spec.start
    # 区间首尾相接、覆盖全文
    assert specs[0].start == 0
    assert specs[-1].end == utf16_len(text)
    for previous, current in itertools.pairwise(specs):
        assert previous.end == current.start


def test_split_chunks_prefers_paragraph_boundaries() -> None:
    # 段落比目标长度长一点：应当在段落边界处断开，而不是硬切在句子中间
    paragraph = "边界测试段落。" * 100  # 700 字，超过 CHUNK_TARGET（500）
    text = paragraph + "\n\n" + paragraph
    specs = chunking.split_chunks(text)
    assert len(specs) >= 2
    assert specs[0].text.endswith("\n\n")  # 在段落边界断开
    assert specs[0].text.rstrip("\n") == paragraph
    assert specs[-1].end == utf16_len(text)


def test_split_chunks_empty_text() -> None:
    assert chunking.split_chunks("   \n\n ") == []


def test_fake_embedding_is_deterministic_and_semantic() -> None:
    a = embedding.embed_query("雨夜里沈砚推门进来", backend="fake")
    b = embedding.embed_query("雨夜里沈砚推门进来", backend="fake")
    assert a == b
    assert len(a) == embedding.EMBEDDING_DIM

    def cosine(left: list[float], right: list[float]) -> float:
        return sum(x * y for x, y in zip(left, right, strict=True))

    related = embedding.embed_query("雨夜推门", backend="fake")
    unrelated = embedding.embed_query("股票基金收益率", backend="fake")
    assert cosine(a, related) > cosine(a, unrelated)


def test_openai_backend_without_endpoint_is_actionable(monkeypatch: pytest.MonkeyPatch) -> None:
    from wenmo.core.config import settings

    monkeypatch.setattr(settings, "embedding_base_url", "")
    with pytest.raises(embedding.EmbeddingUnavailable) as info:
        embedding.embed_query("雨夜", backend="openai")
    assert "EMBEDDING_BASE_URL" in str(info.value)


def test_local_backend_without_dependency_is_actionable(monkeypatch: pytest.MonkeyPatch) -> None:
    """依赖缺失时的提示要能照着做（这里显式模拟缺依赖，与开发机是否装好无关）。"""
    import sys

    from wenmo.references import embedding as embedding_module

    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    monkeypatch.setattr(embedding_module, "_LOCAL_MODEL", None)
    with pytest.raises(embedding.EmbeddingUnavailable) as info:
        embedding.embed_query("雨夜", backend="local")
    assert "sentence-transformers" in str(info.value)


def test_local_backend_without_model_dir_is_actionable(monkeypatch: pytest.MonkeyPatch) -> None:
    """装了依赖但没有模型目录：要给"设 EMBEDDING_MODEL_DIR"，而不是去联网抓模型。"""
    from wenmo.core.config import settings
    from wenmo.references import embedding as embedding_module

    monkeypatch.setattr(embedding_module, "_LOCAL_MODEL", None)
    monkeypatch.setattr(settings, "embedding_model_dir", "")
    monkeypatch.setattr(settings, "embedding_model", "不存在的模型目录")
    with pytest.raises(embedding.EmbeddingUnavailable) as info:
        embedding.embed_query("雨夜", backend="local")
    assert "EMBEDDING_MODEL_DIR" in str(info.value)


def test_embed_call_counter_tracks_batches() -> None:
    embedding.reset_call_stats()
    embedding.embed_texts(["a", "b"], backend="fake")
    assert embedding.call_stats()["texts"] == 2
