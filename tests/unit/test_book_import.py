from io import BytesIO
from zipfile import ZipFile

import pytest

from wenmo.core.errors import ApiError
from wenmo.writing.book_import import parse_book


def test_txt_recognizes_chinese_volumes_and_gb18030():
    title, chapters = parse_book(
        "旧稿.TXT", "说明\n\n第一卷 北地\n第一章 风起\n正文第一段。\n第二段。\n第二章 夜归\n归来。".encode("gb18030")
    )
    assert title == "旧稿"
    assert [chapter["volume"] for chapter in chapters] == ["第一卷", "第一卷 北地", "第一卷 北地"]
    assert [chapter["title"] for chapter in chapters] == ["正文", "第一章 风起", "第二章 夜归"]
    assert chapters[1]["content"] == "正文第一段。\n第二段。"


def test_txt_adds_standalone_subtitle_and_preserves_opening_sentence():
    _, chapters = parse_book(
        "旧稿.txt", "第一章\n\n雾夜来客\n\n来客踏入大厅。\n第二章\n\n灯灭了。\n\n四周安静下来。".encode()
    )
    assert [item["title"] for item in chapters] == ["第一章 雾夜来客", "第二章"]
    assert [item["content"] for item in chapters] == ["来客踏入大厅。", "灯灭了。\n\n四周安静下来。"]


def test_markdown_reads_heading_subtitle_and_roman_chapter():
    _, chapters = parse_book(
        "旧稿.md", "### Chapter IV\n#### 夜归\n\n> 他回来了。\n\n### V.\n\n正文。".encode()
    )
    assert [item["title"] for item in chapters] == ["Chapter IV 夜归", "V."]
    assert chapters[0]["content"] == "> 他回来了。"


@pytest.mark.parametrize("suffix", [".md", ".MARKDOWN"])
def test_markdown_recognizes_headings_and_keeps_body_markup(suffix):
    text = (
        "# 第一卷 北地\n\n## 第一章 风起 ##\n\n"
        "**正文**\n\n```text\n## 第二章 示例\n```\n\n"
        "## 第二章 夜归\n\n> 归来。"
    )
    title, chapters = parse_book("旧稿" + suffix, text.encode())
    assert title == "旧稿"
    assert [item["title"] for item in chapters] == ["第一章 风起", "第二章 夜归"]
    assert chapters[0]["volume"] == "第一卷 北地"
    assert chapters[0]["content"] == "**正文**\n\n```text\n## 第二章 示例\n```"
    assert chapters[1]["content"] == "> 归来。"


def test_epub_uses_spine_not_zip_order_and_extracts_readable_text():
    data = BytesIO()
    with ZipFile(data, "w") as epub:
        epub.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>',
        )
        epub.writestr(
            "OPS/book.opf",
            """<package><metadata><title>旧稿书名</title></metadata>
          <manifest>
            <item id="a" href="Text/a.xhtml" media-type="application/xhtml+xml"/>
            <item id="b" href="Text/b%20chapter.xhtml" media-type="application/xhtml+xml"/>
            <item id="toc" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
          </manifest><spine><itemref idref="b"/><itemref idref="a"/></spine></package>""",
        )
        epub.writestr("OPS/nav.xhtml", '<html><nav><a href="Text/b%20chapter.xhtml">夜渡</a></nav></html>')
        epub.writestr(
            "OPS/Text/a.xhtml",
            "<html><head><title>忽略</title></head>"
            "<body><h4>第二章<br/><span>抵达城门</span></h4><p>他抵达城门。</p></body></html>",
        )
        epub.writestr(
            "OPS/Text/b chapter.xhtml", "<html><body><p>先过河 &amp; 登岸。</p><script>ignored()</script></body></html>"
        )
    title, chapters = parse_book("book.epub", data.getvalue())
    assert title == "旧稿书名"
    assert [chapter["title"] for chapter in chapters] == ["夜渡", "第二章 抵达城门"]
    assert chapters[0]["content"] == "先过河 & 登岸。"
    assert chapters[1]["content"] == "他抵达城门。"


def test_bad_epub_and_unsupported_files_fail_with_actionable_error():
    for file in ("bad.epub", "book.pdf"):
        with pytest.raises(ApiError) as caught:
            parse_book(file, b"invalid")
        assert caught.value.code == "BOOK_IMPORT_INVALID"
