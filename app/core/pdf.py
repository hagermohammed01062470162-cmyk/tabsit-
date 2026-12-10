"""PDF text extraction with page numbers preserved.

Page numbers are the product promise: a citation is only useful if page 7 in
the answer is page 7 in the student's PDF. So extraction never drops or merges
pages, including pages that carry no text (covers, full-page figures).

Headings are best effort. Two sources are used:

* the PDF outline (bookmarks), mapped to the page each destination points at;
* a line heuristic inside each page (short line, no sentence-final punctuation,
  followed by more text).

If a PDF exposes neither, chunks carry no heading.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.core.arabic_text import RepairedText, repair_extracted_text
from app.core.errors import UnreadableDocumentError
from app.core.tables import normalize_tables
from app.core.vision import page_image_ratio, to_jpeg

#: A line shorter than this is a label, not a line of prose.
SHORT_LINE_CHARS = 40

_HEADING_MAX_CHARS = 70
_HEADING_MAX_WORDS = 9
# Punctuation that ends a sentence or a block; a heading never ends with one.
_SENTENCE_FINAL = (".", "!", "?", "\u061f", "\u06d4", "\u060c", ":", "\u061b")
# Punctuation that ends a whole block, used to reject wrapped continuation lines.
_BLOCK_FINAL = (".", "!", "?", "\u061f", "\u06d4", ":")


@dataclass(frozen=True)
class Heading:
    """A heading candidate and its character offset inside the page text."""

    offset: int
    text: str


@dataclass(frozen=True)
class PageText:
    """Text of one page. ``number`` is 1-based and matches the PDF viewer.

    ``image_ratio`` and ``image_jpeg`` are only filled when extraction was
    asked to look for pictures (``want_images=True``); they let the ingest step
    decide whether the page needs the multimodal model, without reading the
    file a second time.
    """

    number: int
    text: str
    headings: tuple[Heading, ...] = ()
    image_ratio: float = 0.0
    image_jpeg: bytes | None = None
    #: "ok", "repaired" (shaped glyphs folded, or reversed lines restored) or
    #: "suspect" (Arabic letters that still do not read as words).
    quality: str = "ok"
    notes: tuple[str, ...] = ()
    #: Non-empty lines on the page, and the share of them shorter than
    #: :data:`SHORT_LINE_CHARS`. Many short lines and no prose is what the text
    #: layer of a diagram drawn as vector paths looks like: its labels.
    line_count: int = 0
    short_line_share: float = 0.0


@dataclass(frozen=True)
class MaterialText:
    """A parsed PDF: optional title plus every page in order."""

    title: str | None
    pages: tuple[PageText, ...]

    @property
    def char_count(self) -> int:
        return sum(len(page.text) for page in self.pages)


ARABIC_START, ARABIC_END = "\u0600", "\u06ff"


def _undo_latin1_mojibake(text: str) -> str:
    """Recover Arabic that arrived as UTF-8 bytes decoded as Latin-1.

    A PDF whose text layer carries raw UTF-8 without a ToUnicode map reaches us
    as one Latin-1 character per byte: the page then renders as isolated letters
    in the wrong order, which is not a shaping problem and cannot be repaired by
    the Arabic pass. Only a page with no Arabic letters at all is re-decoded, and
    only when the round trip really produces Arabic, so clean pages are untouched.
    """
    if any(ARABIC_START <= char <= ARABIC_END for char in text):
        return text
    raw = bytearray()
    for char in text:
        try:
            raw += char.encode("cp1252")
        except UnicodeEncodeError:
            try:
                raw += char.encode("latin-1")
            except UnicodeEncodeError:
                return text
    try:
        candidate = bytes(raw).decode("utf-8")
    except UnicodeDecodeError:
        return text
    letters = [char for char in candidate if not char.isspace()]
    if not letters:
        return text
    arabic = sum(ARABIC_START <= char <= ARABIC_END for char in letters)
    return candidate if arabic >= 0.5 * len(letters) else text


def clean_page_text(raw: str) -> RepairedText:
    """Normalize the line endings pypdf hands over, then repair the Arabic.

    A PDF may store Arabic as shaped glyphs, or in the order the glyphs were
    painted. Repairing it here means everything downstream (chunking, retrieval,
    the model's prompt, the quote shown to the student) reads base letters in
    reading order, and the returned verdict travels with the page so a citation
    can say when a page could not be repaired.
    """
    plain = _undo_latin1_mojibake(raw.replace("\r\n", "\n").replace("\r", "\n"))
    repaired = repair_extracted_text(plain)
    # A table is only words at coordinates until it is given its columns back.
    return RepairedText(normalize_tables(repaired.text), repaired.quality, repaired.notes)


def extract_pdf(
    path: Path,
    *,
    want_images: bool = False,
    image_max_side: int = 1600,
    image_quality: int = 85,
    allow_empty_text: bool = False,
) -> MaterialText:
    """Parse ``path`` into a :class:`MaterialText`.

    ``allow_empty_text`` is for a scan that carries no text layer at all: the
    caller expects the vision pass to supply the text, so an empty text layer is
    not an error by itself.

    With ``want_images`` each page also carries the share of the page covered by
    a raster and its largest raster as JPEG, which is what the vision pass needs
    to decide and to send. Without it nothing about images is touched, so the
    plain text path costs exactly what it did before.

    Raises :class:`UnreadableDocumentError` when the file cannot be opened or
    holds no extractable text at all.
    """
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:  # pragma: no cover - depends on the PDF
                raise UnreadableDocumentError(
                    "هذا الملف محمي بكلمة مرور. احفظ نسخة غير محمية ثم ارفعها."
                ) from exc
        outline_headings = _outline_headings(reader)
        pages: list[PageText] = []
        for page_index, page in enumerate(reader.pages):
            number = page_index + 1
            repaired = clean_page_text(page.extract_text() or "")
            text = repaired.text
            headings = _headings_for_page(page, text, outline_headings.get(number, ()))
            ratio, jpeg = (
                _page_raster(page, max_side=image_max_side, quality=image_quality)
                if want_images
                else (0.0, None)
            )
            line_count, short_share = line_shape(text)
            pages.append(
                PageText(
                    number=number,
                    text=text,
                    headings=headings,
                    image_ratio=ratio,
                    image_jpeg=jpeg,
                    quality=repaired.quality,
                    notes=repaired.notes,
                    line_count=line_count,
                    short_line_share=short_share,
                )
            )
        title = _title(reader)
    except UnreadableDocumentError:
        raise
    except (PdfReadError, OSError, ValueError) as exc:
        raise UnreadableDocumentError(
            "تعذّر فتح هذا الملف كملف PDF. تأكد أن الملف سليم وأنه PDF حقيقي."
        ) from exc

    if not any(page.text.strip() for page in pages) and not allow_empty_text:
        raise UnreadableDocumentError()

    return MaterialText(title=title, pages=tuple(pages))


def line_shape(text: str) -> tuple[int, float]:
    """``(non-empty lines, share of them shorter than SHORT_LINE_CHARS)``."""
    lines = [line.strip() for line in (text or "").split("\n") if line.strip()]
    if not lines:
        return 0, 0.0
    short = sum(1 for line in lines if len(line) < SHORT_LINE_CHARS)
    return len(lines), short / len(lines)


def render_page_jpeg(path: Path, number: int, *, max_side: int, quality: int) -> bytes | None:
    """One PDF page drawn as a JPEG, for a page whose content is vector paths.

    pypdf reads text and embedded pictures but cannot draw a page, so a diagram
    made of lines and boxes has nothing to send to the model. ``pypdfium2`` is
    imported here, only when such a page exists; without it, or on any failure,
    the page keeps its plain text exactly as a failed transcription does.
    """
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None
    document = None
    try:
        document = pdfium.PdfDocument(str(path))
        page = document[number - 1]
        width, height = page.get_size()
        scale = max_side / max(float(width), float(height), 1.0)
        image = page.render(scale=scale).to_pil().convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality, optimize=True)
        return buffer.getvalue()
    except Exception:  # pragma: no cover - depends on the PDF and the renderer
        return None
    finally:
        if document is not None:
            document.close()


def _page_raster(page, *, max_side: int, quality: int) -> tuple[float, bytes | None]:
    """Largest raster on ``page`` as JPEG, plus the share of the page it covers.

    A page whose pictures cannot be read (unusual encodings, broken streams)
    reports no raster: it is a missed opportunity for vision, never a
    reason to fail the upload.
    """
    try:
        images = list(page.images)
    except Exception:  # pragma: no cover - depends on the PDF
        return 0.0, None
    if not images:
        return 0.0, None

    total_pixels = 0
    largest: tuple[int, bytes] | None = None
    for item in images:
        try:
            data = item.data
            width, height = _image_size(item, data)
        except Exception:  # pragma: no cover - depends on the PDF
            continue
        pixels = width * height
        total_pixels += pixels
        if largest is None or pixels > largest[0]:
            largest = (pixels, data)
    if largest is None:
        return 0.0, None

    try:
        box = page.mediabox
        ratio = page_image_ratio(total_pixels, float(box.width), float(box.height))
    except Exception:  # pragma: no cover - malformed page box
        ratio = 0.0
    try:
        jpeg = to_jpeg(largest[1], max_side=max_side, quality=quality)
    except ValueError:
        return ratio, None
    return ratio, jpeg


def _image_size(item, data: bytes) -> tuple[int, int]:
    """Pixel size of an extracted PDF image, from Pillow or the file header."""
    image = getattr(item, "image", None)
    if image is not None:
        return int(image.width), int(image.height)
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as opened:
        return int(opened.width), int(opened.height)


def _title(reader: PdfReader) -> str | None:
    try:
        info = reader.metadata
    except Exception:  # pragma: no cover - malformed metadata
        return None
    if not info:
        return None
    raw = getattr(info, "title", None)
    if not raw:
        return None
    title = str(raw).strip()
    return title or None


def _outline_headings(reader: PdfReader) -> dict[int, tuple[str, ...]]:
    """Map 1-based page numbers to outline titles that point at them."""
    found: dict[int, list[str]] = {}

    def walk(items: list) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item)
                continue
            try:
                page_number = reader.get_destination_page_number(item)
            except Exception:  # pragma: no cover - broken destination
                continue
            title = getattr(item, "title", None)
            if page_number is None or page_number < 0 or not title:
                continue
            text = str(title).strip()
            if text:
                found.setdefault(page_number + 1, []).append(text)

    try:
        walk(list(reader.outline))
    except Exception:  # pragma: no cover - no usable outline
        return {}
    return {page: tuple(titles) for page, titles in found.items()}


def _headings_for_page(page, text: str, outline_titles: tuple[str, ...]) -> tuple[Heading, ...]:
    """Combine outline titles, font size and a line heuristic, sorted by offset."""
    headings: dict[int, str] = {}
    for title in outline_titles:
        offset = text.find(title)
        headings[offset if offset >= 0 else 0] = title

    for sized in _sized_headings(page, text):
        headings.setdefault(sized.offset, sized.text)
    if headings:
        return tuple(
            Heading(offset=offset, text=text_at) for offset, text_at in sorted(headings.items())
        )

    lines = text.split("\n")
    offset = 0
    for position, line in enumerate(lines):
        stripped = line.strip()
        previous = next(
            (candidate.strip() for candidate in reversed(lines[:position]) if candidate.strip()),
            None,
        )
        following = next(
            (candidate.strip() for candidate in lines[position + 1 :] if candidate.strip()),
            None,
        )
        if _looks_like_heading(stripped, previous, following):
            line_offset = offset + (len(line) - len(line.lstrip()))
            headings.setdefault(line_offset, stripped)
        offset += len(line) + 1

    return tuple(
        Heading(offset=offset, text=text_at) for offset, text_at in sorted(headings.items())
    )


def _sized_headings(page, text: str) -> list[Heading]:
    """Headings detected from font size, which PDFs expose when text does not."""
    fragments: list[tuple[str, float]] = []

    def visitor(fragment: str, _cm, _tm, _font, font_size) -> None:
        cleaned = " ".join((fragment or "").split())
        if cleaned:
            fragments.append((cleaned, float(font_size or 0)))

    try:
        page.extract_text(visitor_text=visitor)
    except Exception:  # pragma: no cover - unusual page content
        return []
    if not fragments:
        return []

    sizes = sorted(size for _, size in fragments if size > 0)
    if not sizes:
        return []
    body_size = sizes[len(sizes) // 2]
    if body_size <= 0:
        return []

    found: list[Heading] = []
    for fragment, size in fragments:
        if size < body_size * 1.15:
            continue
        if len(fragment) > _HEADING_MAX_CHARS or len(fragment.split()) > _HEADING_MAX_WORDS:
            continue
        offset = text.find(fragment)
        if offset >= 0:
            found.append(Heading(offset=offset, text=fragment))
    return found


def _looks_like_heading(line: str, previous: str | None, following: str | None) -> bool:
    """Short, unpunctuated line that starts a block rather than continuing one."""
    if not line or len(line) > _HEADING_MAX_CHARS:
        return False
    if len(line.split()) > _HEADING_MAX_WORDS:
        return False
    if line.endswith(_SENTENCE_FINAL):
        return False
    if following is None:
        return False
    # A wrapped continuation line follows text that does not end a sentence.
    if previous is not None and not previous.endswith(_BLOCK_FINAL):
        return False
    return True
