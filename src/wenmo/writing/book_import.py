"""Parse complete novels and import a confirmed preview as a new project."""

from __future__ import annotations

import io
import posixpath
import re
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from wenmo.core.errors import ApiError, not_found
from wenmo.core.text import content_hash, count_words
from wenmo.storage.models.books import BookImport
from wenmo.storage.models.writing import Chapter, ChapterRevision, Project, Volume

MAX_BOOK_MB = 100
MAX_BOOK_BYTES = MAX_BOOK_MB * 1024 * 1024
BOOK_UPLOAD_LIMIT_MESSAGE = f"小说文件上限为 {MAX_BOOK_MB} MB"
MAX_EPUB_EXPANDED_BYTES = 128 * 1024 * 1024
MAX_EPUB_ENTRY_BYTES = 16 * 1024 * 1024
MAX_CHAPTERS = 5000
DEFAULT_VOLUME = "第一卷"
NUMBER = r"[0-9０-９一二三四五六七八九十百千万两零〇壹贰叁肆伍陆柒捌玖拾]+"
VOLUME = re.compile(rf"^第\s*{NUMBER}\s*[卷部篇](?:\s*.*)?$")
CHAPTER_NUMBER = re.compile(rf"第\s*{NUMBER}\s*[章节回话]|chapter\s+[0-9ivxlcdm]+[.：:]?", re.IGNORECASE)
CHAPTER = re.compile(
    rf"^(?:第\s*{NUMBER}\s*[章节回话](?:\s*.*)?|(?:序章|序言|楔子|终章|尾声|后记|番外)(?:\s+.*)?"
    r"|chapter\s+[0-9ivxlcdm]+(?:[\s.:：-].*)?)$",
    re.IGNORECASE,
)
MARKDOWN_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
MARKDOWN_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
MARKDOWN_ROMAN_CHAPTER = re.compile(r"(?=[IVXLCDM])M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})"
                                   r"(?:IX|IV|V?I{0,3})(?:[.、:：](?:\s+.*)?)?")


def _book_error(message: str) -> ApiError:
    return ApiError(422, "BOOK_IMPORT_INVALID", message)


def _split_text(
    text: str,
    *,
    default_title: str = "正文",
    default_volume: str = DEFAULT_VOLUME,
    markdown: bool = False,
    html_subtitles: set[tuple[str, str]] | None = None,
    navigation_title: str = "",
) -> list[dict[str, str]]:
    chapters: list[dict[str, str]] = []
    body: list[str] = []
    volume = default_volume
    title = default_title
    numbered = False
    open_fence = ""

    def finish() -> None:
        chapter_title = title
        body_start = 0
        if numbered and CHAPTER_NUMBER.fullmatch(title):
            index = next((i for i, line in enumerate(body) if line.strip()), len(body))
            subtitle = body[index].strip() if index < len(body) else ""
            markdown_heading = MARKDOWN_HEADING.fullmatch(subtitle) if markdown else None
            if markdown_heading:
                subtitle = markdown_heading[1].strip()
            from_html = html_subtitles is not None and (title, subtitle) in html_subtitles
            separated = (
                html_subtitles is None and index > 0 and index + 2 < len(body) and not body[index + 1].strip()
                and 0 < len(subtitle) <= 40 and not re.search(r"[。！？!?；;，,]|`|^[:：“「>_*-]", subtitle)
            )
            # Directory entries are explicit evidence even when chapter headings
            # in the book body contain just the number.
            directory_title = navigation_title if not chapters and navigation_title.startswith(title + " ") else ""
            if (
                subtitle and (from_html or markdown_heading or separated or directory_title == f"{title} {subtitle}")
                and any(line.strip() for line in body[index + 1:])
            ):
                chapter_title = f"{title.rstrip('.:：')} {subtitle}"
                body_start = index + 1
            elif directory_title:
                chapter_title = directory_title
        content = "\n".join(body[body_start:] if body_start else body).strip("\n")
        if content.strip():
            chapters.append({"title": chapter_title, "volume": volume, "content": content})
        body.clear()

    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        heading = line.strip()
        atx_heading = None
        if markdown:
            fence = MARKDOWN_FENCE.match(line)
            if open_fence:
                body.append(line)
                if fence and fence[1].startswith(open_fence) and not fence[2].strip():
                    open_fence = ""
                continue
            if fence and (fence[1][0] == "~" or "`" not in fence[2]):
                open_fence = fence[1]
                body.append(line)
                continue
            atx_heading = MARKDOWN_HEADING.match(line)
            if atx_heading:
                heading = atx_heading[1].strip()
        if 0 < len(heading) <= 100 and VOLUME.fullmatch(heading):
            finish()
            volume, title = heading, default_title
            numbered = False
        elif 0 < len(heading) <= 100 and (
            CHAPTER.fullmatch(heading) or (atx_heading and MARKDOWN_ROMAN_CHAPTER.fullmatch(heading))
        ):
            finish()
            title = heading
            numbered = True
        else:
            body.append(line)
    finish()
    return chapters


class _EpubText(HTMLParser):
    heading_tags = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
    block_tags = heading_tags | {"p", "div", "section", "article", "blockquote", "li", "pre", "hr"}
    skipped_tags = frozenset({"head", "script", "style", "nav"})

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.heading: str = ""
        self.chapter_subtitles: set[tuple[str, str]] = set()
        self._heading_parts: list[str] | None = None
        self._skipping: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skipping:
            return
        if tag in self.skipped_tags:
            self._skipping = tag
        if tag in self.block_tags or tag == "br":
            self.parts.append("\n")
        if tag in self.heading_tags:
            self._heading_parts = []
        elif tag == "br" and self._heading_parts is not None:
            self._heading_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self._skipping:
            if tag == self._skipping:
                self._skipping = None
            return
        if tag in self.block_tags:
            self.parts.append("\n")
        if tag in self.heading_tags and self._heading_parts is not None:
            lines = [line.strip() for line in "".join(self._heading_parts).splitlines() if line.strip()]
            if not self.heading and lines:
                self.heading = lines[0]
            if len(lines) == 2 and CHAPTER_NUMBER.fullmatch(lines[0]):
                self.chapter_subtitles.add((lines[0], lines[1]))
            self._heading_parts = None

    def handle_data(self, data: str) -> None:
        if self._skipping:
            return
        # Source indentation and line wrapping in HTML are not manuscript paragraphs.
        value = re.sub(r"[\r\n\t ]+", " ", data)
        if not value.strip() and (not self.parts or self.parts[-1].endswith("\n")):
            return
        self.parts.append(value)
        if self._heading_parts is not None:
            self._heading_parts.append(value)

    def document(self) -> str:
        return re.sub(r"\n(?:[ \t]*\n)+", "\n\n", "".join(self.parts)).strip()


def _resolve_epub(parent: str, href: str) -> str:
    url = urlsplit(href)
    if url.scheme or url.netloc:
        raise _book_error("EPUB 阅读顺序引用了外部文件")
    target = posixpath.normpath(posixpath.join(parent, unquote(url.path)))
    if target.startswith(("../", "/")) or target == ".." or "\\" in target:
        raise _book_error("EPUB 文件路径无效")
    return target


def _navigation_titles(base: str, package: ElementTree.Element, manifest: dict, read) -> dict[str, str]:
    titles: dict[str, str] = {}
    candidates = [item for item in manifest.values() if "nav" in item.get("properties", "").split()]
    spine = package.find("./{*}spine")
    if spine is not None:
        ncx = manifest.get(spine.get("toc"))
        if ncx is not None:
            candidates.append(ncx)
    for item in candidates:
        try:
            target = _resolve_epub(base, item.attrib["href"])
            navigation = ElementTree.fromstring(read(target))
        except (KeyError, ValueError, ElementTree.ParseError, ApiError):
            continue
        links = [(link.get("href"), "".join(link.itertext()).strip()) for link in navigation.findall(".//{*}nav//{*}a")]
        for point in navigation.findall(".//{*}navPoint"):
            content = point.find("./{*}content")
            if content is not None:
                links.append((content.get("src"), point.findtext("./{*}navLabel/{*}text", "").strip()))
        for href, label in links:
            if href and label:
                try:
                    titles.setdefault(_resolve_epub(posixpath.dirname(target), href), label)
                except (ValueError, ApiError):
                    continue
    return titles


def _read_epub(data: bytes, fallback: str) -> tuple[str, list[dict[str, str]]]:
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        entries = book.infolist()
        if len(entries) > 20000 or sum(entry.file_size for entry in entries) > MAX_EPUB_EXPANDED_BYTES:
            raise _book_error("EPUB 解包后的文件超过上限")

        def read(name: str) -> bytes:
            entry = book.getinfo(name)
            if entry.file_size > MAX_EPUB_ENTRY_BYTES:
                raise _book_error("EPUB 中有单个文件超过上限")
            return book.read(entry)

        container = ElementTree.fromstring(read("META-INF/container.xml"))
        package_entry = container.find(".//{*}rootfile")
        if package_entry is None or not package_entry.get("full-path"):
            raise _book_error("EPUB 缺少 OPF 目录")
        package_path = _resolve_epub("", package_entry.attrib["full-path"])
        package = ElementTree.fromstring(read(package_path))
        base = posixpath.dirname(package_path)
        title = package.findtext("./{*}metadata/{*}title", "").strip() or fallback
        manifest = {item.get("id"): item for item in package.findall("./{*}manifest/{*}item")}
        navigation = _navigation_titles(base, package, manifest, read)
        chapters: list[dict[str, str]] = []
        volume = DEFAULT_VOLUME
        for entry in package.findall("./{*}spine/{*}itemref"):
            item = manifest.get(entry.get("idref"))
            if item is None or not item.get("href") or entry.get("linear") == "no":
                continue
            if "nav" in item.get("properties", "").split() or item.get("media-type") not in {
                "application/xhtml+xml",
                "text/html",
            }:
                continue
            target = _resolve_epub(base, item.attrib["href"])
            parser = _EpubText()
            markup = read(target)
            encoding = "utf-16" if markup.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
            parser.feed(markup.decode(encoding))
            parser.close()
            body = parser.document()
            if not body:
                continue
            heading = parser.heading
            if VOLUME.fullmatch(heading) and body == heading:
                volume = heading
                continue
            if (
                heading
                and body.startswith(heading)
                and not CHAPTER.fullmatch(heading)
                and not VOLUME.fullmatch(heading)
            ):
                body = body[len(heading) :].lstrip("\n ")
                if not body:
                    continue
            parsed = _split_text(
                body,
                default_title=heading or navigation.get(target) or f"第 {len(chapters) + 1} 章",
                default_volume=volume,
                html_subtitles=parser.chapter_subtitles,
                navigation_title=navigation.get(target, ""),
            )
            chapters.extend(parsed)
            if parsed:
                volume = parsed[-1]["volume"]
        return title, chapters


def parse_book(filename: str, data: bytes) -> tuple[str, list[dict[str, str]]]:
    name = PurePosixPath(filename.replace("\\", "/"))
    if not data:
        raise _book_error("文件是空的")
    if len(data) > MAX_BOOK_BYTES:
        raise ApiError(413, "UPLOAD_TOO_LARGE", BOOK_UPLOAD_LIMIT_MESSAGE)
    suffix = name.suffix.lower()
    if suffix in {".txt", ".md", ".markdown"}:
        encodings = ("utf-16",) if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "gb18030")
        for encoding in encodings:
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise _book_error("无法识别文本编码，请转为 UTF-8 后重试")
        title, chapters = name.stem, _split_text(text, markdown=suffix != ".txt")
    elif suffix == ".epub":
        try:
            title, chapters = _read_epub(data, name.stem)
        except (zipfile.BadZipFile, KeyError, ElementTree.ParseError, RuntimeError, ValueError, OSError) as exc:
            raise _book_error("无法读取 EPUB，请检查文件结构或是否加密") from exc
    else:
        raise _book_error("请选择 TXT、Markdown 或 EPUB 小说")
    if not chapters:
        raise _book_error("没有找到可导入的正文")
    if any("\0" in item["content"] or "\0" in item["title"] or "\0" in item["volume"] for item in chapters):
        raise _book_error("小说包含无效的空字符")
    if len(chapters) > MAX_CHAPTERS:
        raise _book_error(f"一次最多导入 {MAX_CHAPTERS} 章")
    if sum(len(item["content"].encode("utf-8")) for item in chapters) > MAX_BOOK_BYTES:
        raise ApiError(413, "UPLOAD_TOO_LARGE", f"解析后的正文超过 {MAX_BOOK_MB} MB")
    for item in chapters:
        item["title"] = item["title"][:200]
        item["volume"] = item["volume"][:200]
    return (title or "导入小说").replace("\0", "")[:200], chapters


def stage_import(session: Session, filename: str, data: bytes) -> BookImport:
    title, chapters = parse_book(filename, data)
    now = datetime.now(UTC)
    session.execute(delete(BookImport).where(BookImport.expires_at < now))
    preview = BookImport(title=title, chapters=chapters, expires_at=now + timedelta(hours=2))
    session.add(preview)
    session.commit()
    return preview


def commit_import(
    session: Session,
    import_id: uuid.UUID,
    *,
    title: str,
    changes: list[dict],
    local_only: bool,
) -> Project:
    preview = session.scalars(select(BookImport).where(BookImport.id == import_id).with_for_update()).one_or_none()
    if preview is None or preview.expires_at < datetime.now(UTC):
        raise not_found("导入预览（已过期时请重新选择文件）", import_id)
    if preview.project_id:
        project = session.get(Project, preview.project_id)
        if project is None:
            raise not_found("已导入作品", preview.project_id)
        return project
    if len(changes) != len(preview.chapters):
        raise _book_error("预览的章节数量有变化，请重新选择文件")

    manuscript: list[dict] = []
    for original, edit in zip(preview.chapters, changes, strict=True):
        if edit.get("merge_with_previous"):
            if not manuscript:
                raise _book_error("第一章没有可合并的上一章")
            manuscript[-1]["content"] += "\n\n" + original["title"] + "\n" + original["content"]
        else:
            manuscript.append({**edit, "content": original["content"]})

    project = Project(id=uuid.uuid4(), title=title, local_only=local_only)
    volumes: list[Volume] = []
    chapters: list[Chapter] = []
    revisions: list[ChapterRevision] = []
    previous_volume = None
    volume_id = uuid.uuid4()
    volume_order = 0
    chapter_order = 0
    for index, edit in enumerate(manuscript, 1):
        if edit["volume"] != previous_volume:
            volume_id = uuid.uuid4()
            volume_order += 1
            chapter_order = 0
            previous_volume = edit["volume"]
            volumes.append(Volume(id=volume_id, project_id=project.id, title=previous_volume, order_index=volume_order))
        chapter_order += 1
        content = edit["content"]
        chapter = Chapter(
            id=uuid.uuid4(),
            project_id=project.id,
            volume_id=volume_id,
            title=edit["title"],
            global_index=index,
            order_index=chapter_order,
            current_revision=1,
        )
        chapters.append(chapter)
        revisions.append(
            ChapterRevision(
                chapter_id=chapter.id,
                revision=1,
                content=content,
                content_hash=content_hash(content),
                word_count=count_words(content),
                created_by="import",
            )
        )
    session.add(project)
    session.flush()
    session.add_all(volumes)
    session.flush()
    session.add_all(chapters)
    session.flush()
    session.add_all(revisions)
    preview.project_id = project.id
    preview.chapters = []
    session.commit()
    return project
