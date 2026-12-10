"""Text from every document format that is not a PDF or a photo.

Each function here returns :class:`app.core.pdf.MaterialText`, the same shape the
PDF extractor returns, so chunking, embedding and retrieval treat a slide deck,
a spreadsheet or a Word file exactly as they treat a PDF.

What a "page" is depends on the file, and the interface says which:

==========  ==============================  ==========  =====================
format      one ``PageText`` per            page_kind   badge
==========  ==============================  ==========  =====================
txt, md     the whole file                  file        file name only
docx        the whole document              file        file name only
csv         the whole table                 table       file name only
xlsx        worksheet (its tab position)    sheet       ورقة N
pptx        slide (its slide number)        slide       شريحة N
html        the whole page                  page        صفحة 1
==========  ==============================  ==========  =====================

A file with no numbered unit never gets one invented: a 40-page Word file is
stored as one unit, because writing "page 1" for its last paragraph would be a
claim the student can catch.

Tables are written as pipe tables, the shape the rest of the app already keeps
intact (chunking repeats a table's header, the answer view draws it as a table).
A ``|`` inside a cell would split the row, so it is replaced with ``¦`` and a
line break inside a cell becomes a space.

The three Office libraries are imported inside the function that needs them, so
importing the app stays fast and nothing loads until such a file arrives.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable

from app.core.errors import UnreadableDocumentError, UnsupportedFileError
from app.core.pdf import Heading, MaterialText, PageText
from app.core.vision import is_heic, opens_as_image, sniff_image_mime, to_jpeg

#: Rows kept from a CSV, or from one worksheet. The rest are counted, not kept.
MAX_TABLE_ROWS = 2000

#: What a citation calls one unit of each kind of material.
PAGE_KIND = {
    "pdf": "page",
    "image": "page",
    "web": "page",
    "pptx": "slide",
    "xlsx": "sheet",
    "csv": "table",
    "docx": "file",
    "text": "file",
}

#: Suffixes accepted on upload for each document family that is not a PDF or an image.
_TEXT_SUFFIXES = (".txt", ".md")
_OFFICE_MEMBER = {
    "docx": "word/document.xml",
    "xlsx": "xl/workbook.xml",
    "pptx": "ppt/presentation.xml",
}
_OFFICE_SUFFIX = {"docx": ".docx", "xlsx": ".xlsx", "pptx": ".pptx"}
_PDF_MAGIC = b"%PDF"
_ZIP_MAGIC = b"PK\x03\x04"
#: An OLE compound file: a legacy .doc/.xls/.ppt, or an Office file with a password.
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_IMAGE_SUFFIX = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/heic": ".heic",
}

HEIC_UNSUPPORTED_MESSAGE = (
    "صور iPhone بصيغة HEIC غير مدعومة. حوّل الصورة إلى JPG أو PNG من تطبيق الصور ثم ارفعها."
)
OLE_MESSAGE = (
    "هذا الملف بصيغة Office قديمة أو محمي بكلمة مرور. "
    "احفظه من البرنامج بصيغة docx أو xlsx أو pptx بدون كلمة مرور ثم ارفعه."
)


@dataclass(frozen=True)
class DocumentKind:
    """What an upload is, how it is stored, and what its unit is called."""

    #: pdf, image, docx, pptx, xlsx, csv or text.
    kind: str
    #: The suffix the stored copy is written with.
    suffix: str

    @property
    def page_kind(self) -> str:
        return PAGE_KIND[self.kind]


def classify_upload(content: bytes, filename: str) -> DocumentKind:
    """Decide what an uploaded file is, from its bytes first and its name second.

    The bytes decide every binary format: a PDF by its header, an image by its
    signature, an Office file by the part only that format carries. Plain text
    has no signature, so ``.txt``, ``.md`` and ``.csv`` are taken from the name,
    and only when the bytes really are text.

    Raises :class:`UnsupportedFileError` (415) with a sentence the student can act
    on when the file is none of these.
    """
    name = (filename or "").strip().lower()
    head = content[:1024]

    if is_heic(content) or name.endswith((".heic", ".heif")):
        # Accepted only when the plugin is installed and the photo really opens;
        # otherwise the student gets the sentence that says how to convert it.
        if sniff_image_mime(content) == "image/heic" and opens_as_image(content):
            return DocumentKind("image", ".heic")
        raise UnsupportedFileError(HEIC_UNSUPPORTED_MESSAGE)
    if head.startswith(_PDF_MAGIC) or head.lstrip().startswith(_PDF_MAGIC):
        return DocumentKind("pdf", ".pdf")
    mime = sniff_image_mime(content)
    if mime in _IMAGE_SUFFIX:
        return DocumentKind("image", _IMAGE_SUFFIX[mime])
    if content.startswith(_OLE_MAGIC):
        raise UnsupportedFileError(OLE_MESSAGE)
    if content.startswith(_ZIP_MAGIC):
        office = _office_kind(content)
        if office is not None:
            return DocumentKind(office, _OFFICE_SUFFIX[office])
        raise UnsupportedFileError()
    if _looks_like_text(content):
        if name.endswith(".csv"):
            return DocumentKind("csv", ".csv")
        for suffix in _TEXT_SUFFIXES:
            if name.endswith(suffix):
                return DocumentKind("text", suffix)
    raise UnsupportedFileError()


def _office_kind(content: bytes) -> str | None:
    """docx, xlsx or pptx from the part only that format has, else None."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, ValueError, OSError):
        return None
    for kind, member in _OFFICE_MEMBER.items():
        if member in names:
            return kind
    return None


def _looks_like_text(content: bytes) -> bool:
    """True when the bytes are text: no NUL byte in the first 8 KB."""
    return b"\x00" not in content[:8192]


def _read_text(path: Path) -> str:
    """UTF-8, a leading byte-order mark dropped, undecodable bytes replaced."""
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _require_text(material: MaterialText) -> MaterialText:
    if not any(page.text.strip() for page in material.pages):
        raise UnreadableDocumentError(
            "لم أجد نصًا في هذا الملف. تأكد أنه ليس فارغًا ثم ارفعه مرة أخرى."
        )
    return material


# --- tables -------------------------------------------------------------------


def _cell(value: object) -> str:
    """One cell as text that cannot break a pipe row."""
    if value is None:
        return ""
    if isinstance(value, bool):
        text = "TRUE" if value else "FALSE"
    elif isinstance(value, float) and value.is_integer():
        text = str(int(value))
    elif isinstance(value, datetime):
        text = (
            value.date().isoformat()
            if value.time() == time(0, 0)
            else value.isoformat(sep=" ", timespec="minutes")
        )
    elif isinstance(value, (date, time)):
        text = value.isoformat()
    else:
        text = str(value)
    return " ".join(text.replace("|", "¦").split())


def pipe_table(rows: Iterable[Iterable[object]]) -> list[str]:
    """Rows as pipe-table lines: the first row is the header.

    Empty rows are dropped, trailing empty cells are trimmed, and every row is
    padded to the widest one, so a ragged sheet still renders as one table.
    """
    cleaned: list[list[str]] = []
    for row in rows:
        cells = [_cell(value) for value in row]
        while cells and not cells[-1]:
            cells.pop()
        if any(cells):
            cleaned.append(cells)
    if not cleaned:
        return []
    width = max(len(row) for row in cleaned)
    padded = [row + [""] * (width - len(row)) for row in cleaned]
    lines = ["| " + " | ".join(padded[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in padded[1:])
    return lines


def _truncation_note(kept: int, total: int) -> str:
    return f"[عُرض أول {kept} صف من أصل {total} صف في هذا الجدول.]"


# --- text and markdown ----------------------------------------------------------

_MD_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")


def extract_text(path: Path) -> MaterialText:
    """A ``.txt`` or ``.md`` file as one unit, its text exactly as written.

    Markdown heading lines and pipe tables are already the shapes the app
    understands, so they are kept as they are. A heading also becomes the
    heading of the passages under it, which is what a quiz names its topic by.
    """
    text = _read_text(path)
    headings: list[Heading] = []
    offset = 0
    for line in text.split("\n"):
        match = _MD_HEADING.match(line)
        if match:
            headings.append(Heading(offset=offset, text=match.group(2).strip()))
        offset += len(line) + 1
    title = headings[0].text if headings else None
    return _require_text(
        MaterialText(title=title, pages=(PageText(number=1, text=text, headings=tuple(headings)),))
    )


def extract_csv(path: Path) -> MaterialText:
    """A CSV as one pipe table: the first row is the header, 2000 rows at most."""
    text = _read_text(path)
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.reader(io.StringIO(text), dialect)
    kept: list[list[str]] = []
    total = 0
    try:
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            total += 1
            # The header plus MAX_TABLE_ROWS data rows.
            if len(kept) <= MAX_TABLE_ROWS:
                kept.append(row)
    except csv.Error as exc:
        raise UnreadableDocumentError("تعذّرت قراءة ملف CSV هذا. تأكد أنه نص مفصول بفواصل.") from exc
    lines = pipe_table(kept)
    data_rows = max(0, total - 1)
    if data_rows > MAX_TABLE_ROWS:
        lines.append("")
        lines.append(_truncation_note(MAX_TABLE_ROWS, data_rows))
    return _require_text(
        MaterialText(title=None, pages=(PageText(number=1, text="\n".join(lines)),))
    )


# --- spreadsheets ------------------------------------------------------------


def extract_xlsx(path: Path) -> MaterialText:
    """One unit per non-empty worksheet, numbered by its tab position.

    The sheet's own name is the first line and the heading of its passages, and
    its cells follow as a pipe table. A sheet with no values is skipped, but the
    others keep the number of their tab, so ورقة 3 is the third tab in Excel.
    """
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    try:
        workbook = load_workbook(str(path), read_only=True, data_only=True)
    except (InvalidFileException, zipfile.BadZipFile, KeyError, OSError, ValueError) as exc:
        raise UnreadableDocumentError(
            "تعذّر فتح ملف Excel هذا. تأكد أنه ملف xlsx سليم وغير محمي بكلمة مرور."
        ) from exc
    pages: list[PageText] = []
    try:
        for position, name in enumerate(workbook.sheetnames, start=1):
            sheet = workbook[name]
            if not hasattr(sheet, "iter_rows"):
                continue  # a chart sheet: nothing to read
            kept: list[tuple] = []
            total = 0
            for row in sheet.iter_rows(values_only=True):
                if not any(value not in (None, "") for value in row):
                    continue
                total += 1
                if len(kept) <= MAX_TABLE_ROWS:
                    kept.append(row)
            lines = pipe_table(kept)
            if not lines:
                continue
            if total - 1 > MAX_TABLE_ROWS:
                lines += ["", _truncation_note(MAX_TABLE_ROWS, total - 1)]
            title = _cell(name) or f"Sheet{position}"
            pages.append(
                PageText(
                    number=position,
                    text=title + "\n" + "\n".join(lines),
                    headings=(Heading(offset=0, text=title),),
                )
            )
    finally:
        workbook.close()
    return _require_text(MaterialText(title=None, pages=tuple(pages)))


# --- Word ----------------------------------------------------------------------


def extract_docx(path: Path) -> MaterialText:
    """A Word file as one unit: paragraphs and tables in document order.

    A paragraph whose style is a Heading is its own line and the heading of the
    passages under it. A table is written where it stands, as a pipe table.
    """
    from docx import Document
    from docx.opc.exceptions import PackageNotFoundError
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = Document(str(path))
    except (PackageNotFoundError, zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise UnreadableDocumentError(
            "تعذّر فتح ملف Word هذا. تأكد أنه ملف docx سليم وغير محمي بكلمة مرور."
        ) from exc

    blocks: list[str] = []
    headings: list[Heading] = []
    offset = 0

    def add(text: str, *, heading: bool = False) -> None:
        nonlocal offset
        if heading:
            headings.append(Heading(offset=offset, text=text))
        blocks.append(text)
        offset += len(text) + 2  # blocks are joined with a blank line

    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            if not text:
                continue
            try:
                style = paragraph.style.name if paragraph.style is not None else ""
            except (KeyError, ValueError):
                style = ""
            add(text, heading=str(style).startswith("Heading"))
        elif tag == "tbl":
            table = Table(child, document)
            rows = [[cell.text for cell in row.cells] for row in table.rows]
            lines = pipe_table(rows)
            if lines:
                add("\n".join(lines))

    title = (document.core_properties.title or "").strip() or None
    text = "\n\n".join(blocks)
    return _require_text(
        MaterialText(title=title, pages=(PageText(number=1, text=text, headings=tuple(headings)),))
    )


# --- PowerPoint ------------------------------------------------------------------


def extract_pptx(
    path: Path,
    *,
    want_images: bool = False,
    image_max_side: int = 1600,
    image_quality: int = 85,
) -> MaterialText:
    """One unit per slide, numbered by slide position.

    A slide's title comes first, then its text frames in reading order, then its
    tables as pipe tables. Pictures are measured against the slide, so a slide
    whose content is a photo is picked up by the same vision rule a scanned PDF
    page is. A slide with a picture and no text at all counts as fully covered.
    """
    from pptx import Presentation
    from pptx.exc import PackageNotFoundError

    try:
        presentation = Presentation(str(path))
    except (PackageNotFoundError, zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise UnreadableDocumentError(
            "تعذّر فتح ملف PowerPoint هذا. تأكد أنه ملف pptx سليم وغير محمي بكلمة مرور."
        ) from exc

    slide_area = float(presentation.slide_width or 0) * float(presentation.slide_height or 0)
    pages: list[PageText] = []
    for number, slide in enumerate(presentation.slides, start=1):
        title_shape = slide.shapes.title
        title = (title_shape.text_frame.text.strip() if title_shape is not None else "") or ""
        texts: list[str] = []
        tables: list[str] = []
        pictures: list[tuple[float, bytes]] = []
        for shape in _reading_order(slide.shapes):
            if title_shape is not None and shape.shape_id == title_shape.shape_id:
                continue
            if getattr(shape, "has_table", False) and shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                lines = pipe_table(rows)
                if lines:
                    tables.append("\n".join(lines))
                continue
            image = _shape_image(shape)
            if image is not None:
                area = float(shape.width or 0) * float(shape.height or 0)
                pictures.append((area, image))
                continue
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                text = shape.text_frame.text.strip()
                if text:
                    texts.append(text)

        blocks = ([title] if title else []) + texts + tables
        text = "\n\n".join(blocks)
        headings = (Heading(offset=0, text=title),) if title else ()
        ratio = 0.0
        jpeg: bytes | None = None
        if pictures:
            covered = sum(area for area, _ in pictures)
            ratio = (
                1.0
                if not text.strip()
                else (min(1.0, covered / slide_area) if slide_area > 0 else 0.0)
            )
            if want_images:
                largest = max(pictures, key=lambda item: item[0])[1]
                try:
                    jpeg = to_jpeg(largest, max_side=image_max_side, quality=image_quality)
                except ValueError:
                    jpeg = None  # a vector picture (EMF, SVG) Pillow cannot read
        pages.append(
            PageText(
                number=number, text=text, headings=headings, image_ratio=ratio, image_jpeg=jpeg
            )
        )
    if not pages:
        raise UnreadableDocumentError("هذا العرض لا يحتوي على شرائح.")
    return MaterialText(title=None, pages=tuple(pages))


def _reading_order(shapes) -> list:
    """Every shape, groups opened, top to bottom then by horizontal position."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    flat: list = []

    def walk(items) -> None:
        for shape in items:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                walk(shape.shapes)
            else:
                flat.append(shape)

    walk(shapes)
    return sorted(flat, key=lambda shape: (int(shape.top or 0), int(shape.left or 0)))


def _shape_image(shape) -> bytes | None:
    """The picture inside a shape, or None when it carries none."""
    try:
        return shape.image.blob
    except (AttributeError, KeyError, ValueError):
        return None


# --- HTML -------------------------------------------------------------------------

_DROPPED = {"script", "style", "nav", "footer", "header", "noscript", "template", "svg"}
_BLOCKS = {
    "p",
    "div",
    "section",
    "article",
    "main",
    "aside",
    "li",
    "ul",
    "ol",
    "dl",
    "dt",
    "dd",
    "blockquote",
    "figure",
    "figcaption",
    "br",
    "hr",
    "pre",
    "address",
    "form",
    "fieldset",
    "details",
    "summary",
}
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_VOID = {
    "br",
    "hr",
    "img",
    "input",
    "meta",
    "link",
    "area",
    "base",
    "col",
    "embed",
    "source",
    "wbr",
}


class _ReadableText(HTMLParser):
    """The readable text of a page, using the standard library parser only."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.blocks: list[tuple[str, str]] = []  # ("p" | "h" | "table", text)
        self._skip = 0
        self._in_title = False
        self._buffer: list[str] = []
        self._heading = False
        self._table_depth = 0
        self._rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def _flush(self) -> None:
        text = " ".join("".join(self._buffer).split())
        self._buffer = []
        if text:
            self.blocks.append(("h" if self._heading else "p", text))

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _DROPPED:
            if tag not in _VOID:
                self._skip += 1
            return
        if self._skip:
            return
        if tag == "title":
            self._in_title = True
        elif tag == "table":
            self._flush()
            self._table_depth += 1
            if self._table_depth == 1:
                self._rows = []
        elif self._table_depth and tag == "tr":
            self._row = []
        elif self._table_depth and tag in ("td", "th"):
            self._cell = []
        elif tag in _HEADING_TAGS and not self._table_depth:
            self._flush()
            self._heading = True
        elif tag in _BLOCKS and not self._table_depth:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROPPED:
            if tag not in _VOID:
                self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag == "title":
            self._in_title = False
        elif self._table_depth and tag in ("td", "th"):
            if self._cell is not None and self._row is not None:
                self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif self._table_depth and tag == "tr":
            if self._row:
                self._rows.append(self._row)
            self._row = None
        elif tag == "table" and self._table_depth:
            self._table_depth -= 1
            if self._table_depth == 0:
                lines = pipe_table(self._rows)
                if lines:
                    self.blocks.append(("table", "\n".join(lines)))
                self._rows = []
        elif tag in _HEADING_TAGS and self._heading:
            self._flush()
            self._heading = False
        elif tag in _BLOCKS and not self._table_depth:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in_title:
            self.title += data
        elif self._cell is not None:
            self._cell.append(data)
        elif not self._table_depth:
            self._buffer.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def decode_html(content: bytes, charset: str | None = None) -> str:
    """The page as text: the declared charset, the meta charset, then UTF-8."""
    candidates = [charset]
    match = re.search(rb"<meta[^>]+charset=[\"']?([A-Za-z0-9_\-]+)", content[:4096], re.I)
    if match:
        candidates.append(match.group(1).decode("ascii", "ignore"))
    for name in candidates:
        if not name:
            continue
        try:
            return content.decode(name, errors="replace")
        except LookupError:
            continue
    return content.decode("utf-8", errors="replace")


def extract_html(content: bytes, *, charset: str | None = None) -> MaterialText:
    """A web page as one unit: its readable text, headings and tables.

    Scripts, styles, navigation, the header and the footer are dropped. The
    ``<title>`` is the material's title, ``<h1>``-``<h6>`` are heading lines,
    a ``<table>`` is a pipe table, and every other block is one paragraph.
    """
    parser = _ReadableText()
    parser.feed(decode_html(content, charset))
    parser.close()
    parts: list[str] = []
    headings: list[Heading] = []
    offset = 0
    for kind, text in parser.blocks:
        if kind == "h":
            headings.append(Heading(offset=offset, text=text))
        parts.append(text)
        offset += len(text) + 2
    title = " ".join(parser.title.split()) or None
    return _require_text(
        MaterialText(
            title=title,
            pages=(PageText(number=1, text="\n\n".join(parts), headings=tuple(headings)),),
        )
    )


# --- one entry point for every family ----------------------------------------------


def extract_document(
    path: Path,
    kind: str,
    *,
    want_images: bool = False,
    image_max_side: int = 1600,
    image_quality: int = 85,
    charset: str | None = None,
) -> MaterialText:
    """Run the extractor for ``kind`` on a stored file."""
    if kind == "text":
        return extract_text(path)
    if kind == "csv":
        return extract_csv(path)
    if kind == "xlsx":
        return extract_xlsx(path)
    if kind == "docx":
        return extract_docx(path)
    if kind == "pptx":
        return extract_pptx(
            path,
            want_images=want_images,
            image_max_side=image_max_side,
            image_quality=image_quality,
        )
    if kind == "web":
        return extract_html(path.read_bytes(), charset=charset)
    raise UnsupportedFileError()
