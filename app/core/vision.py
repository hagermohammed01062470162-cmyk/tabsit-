"""Deciding which pages need the multimodal model, and preparing its input.

Text extraction cannot see a diagram, a photographed table or a page of
handwriting: pypdf returns nothing for them. Those pages are the reason this
module exists.

The cost rule is deliberately measurable, so the price of an upload is
predictable before it runs:

* a page goes to vision only when its text layer is thin (fewer characters than
  ``vision_min_chars``) **and** a raster image covers a large share of the page
  (``vision_min_image_ratio``);
* ``always`` sends every page that carries a raster, ``off`` sends none;
* ``vision_max_pages`` caps how many pages one upload may send, so a 100-page
  scan cannot quietly become 100 model calls.

Every image is re-encoded to JPEG before it is sent. The Groq vision page
documents a base64 JPEG data URL in the message content; JPEG is therefore the
one format this client has to produce, whatever the upload was.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image

# HEIC/HEIF is what an iPhone camera writes. Pillow reads it only through the
# pillow-heif plugin, registered once here. A build without the plugin keeps
# refusing HEIC with the readable message, instead of failing to decode it.
try:
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIF_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on the installation
    HEIF_AVAILABLE = False

#: The ISO brands that make a file an image ``sniff_image_mime`` reports as HEIC.
_HEIC_IMAGE_BRANDS = (b"heic", b"heix", b"mif1")

#: Allowed values of ``TABSIT_VISION_MODE`` and of the per-upload override.
VISION_MODES = ("off", "auto", "always")

JPEG_MIME = "image/jpeg"


def preferred_mode(stored: str, default: str) -> str:
    """The read-images mode to use: the student's own choice when she made one.

    An empty ``stored`` value means she never touched the control, so the app
    default in ``TABSIT_VISION_MODE`` stands.
    """
    return stored if stored in VISION_MODES else default


#: Upload formats accepted as study material, keyed by file suffix.
IMAGE_SUFFIXES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

#: iPhone photos arrive as HEIC. Pillow decodes it only through pillow-heif;
#: without the plugin, or when the photo will not open, it is rejected with a
#: readable message instead of failing somewhere deep.
_HEIC_BRANDS = (
    b"heic",
    b"heix",
    b"hevc",
    b"hevx",
    b"heim",
    b"heis",
    b"hevm",
    b"hevs",
    b"mif1",
    b"msf1",
)


def resolve_mode(requested: str | None, default: str) -> str:
    """Return a valid vision mode, falling back to ``default`` when unset.

    Raises :class:`ValueError` for a value outside :data:`VISION_MODES`, so the
    API can turn a bad override into a clear 400 instead of ignoring it.
    """
    if requested is None or not str(requested).strip():
        return default
    mode = str(requested).strip().lower()
    if mode not in VISION_MODES:
        raise ValueError(mode)
    return mode


def is_heic(content: bytes) -> bool:
    """True for an ISO base media file carrying an HEIF/HEIC brand."""
    if len(content) < 12 or content[4:8] != b"ftyp":
        return False
    return content[8:12] in _HEIC_BRANDS


def sniff_image_mime(content: bytes) -> str | None:
    """Return the image MIME type from the bytes, or ``None`` if not an image."""
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(content) > 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if HEIF_AVAILABLE and len(content) >= 12 and content[4:8] == b"ftyp":
        if content[8:12] in _HEIC_IMAGE_BRANDS:
            return "image/heic"
    return None


def opens_as_image(content: bytes) -> bool:
    """True when Pillow (and its plugins) can open the bytes as an image."""
    try:
        with Image.open(io.BytesIO(content)) as image:
            image.size  # noqa: B018 - reading the header is the check
        return True
    except Exception:  # Pillow raises a wide range of types here
        return False


def page_image_ratio(pixel_area: int, page_width_pt: float, page_height_pt: float) -> float:
    """Share of the page a raster covers, as a 0..1 proxy.

    One pixel is treated as one point, which is exact at 72 dpi. A scan at
    300 dpi therefore lands above 1 and is clamped: the intent is "this page is
    a picture", not a measurement of resolution.
    """
    page_area = float(page_width_pt) * float(page_height_pt)
    if page_area <= 0 or pixel_area <= 0:
        return 0.0
    return min(1.0, float(pixel_area) / page_area)


def needs_vision(
    *,
    text_chars: int,
    image_ratio: float,
    mode: str,
    min_chars: int,
    min_image_ratio: float,
    line_count: int = 0,
    short_line_share: float = 0.0,
    min_label_lines: int = 0,
    min_label_share: float = 1.0,
) -> bool:
    """Decide whether one page should be transcribed by the multimodal model.

    Two rules qualify a page. The raster rule: thin text and a picture covering
    the page (a scan, a photographed slide). The label rule: at least
    ``min_label_lines`` non-empty lines, of which at least ``min_label_share``
    are short, which is what a diagram drawn as vector paths leaves in the text
    layer. The label rule is off unless both thresholds are given.
    """
    if mode == "off":
        return False
    labels = (
        min_label_lines > 0
        and line_count >= min_label_lines
        and short_line_share >= min_label_share
    )
    if mode == "always":
        return image_ratio > 0.0 or labels
    return (text_chars < min_chars and image_ratio >= min_image_ratio) or labels


#: What the transcription prompt writes where it cannot read a word. A page that
#: carries one is shown to the reader as an uncertain page, not as clean text.
UNREADABLE_MARKER = "[غير مقروء]"


def has_unreadable(text: str) -> bool:
    """Whether a transcription admitted a word it could not read."""
    return UNREADABLE_MARKER in (text or "")


def to_jpeg(content: bytes, *, max_side: int = 2048, quality: int = 90) -> bytes:
    """Re-encode any supported image to JPEG, capping its longest side.

    Raises :class:`ValueError` when Pillow cannot read the bytes, which the
    caller turns into a readable upload error.
    """
    try:
        with Image.open(io.BytesIO(content)) as image:
            frame = image.convert("RGB")
    except Exception as exc:  # Pillow raises a wide range of types here
        raise ValueError("unreadable image") from exc
    longest = max(frame.width, frame.height)
    if longest > max_side:
        scale = max_side / float(longest)
        frame = frame.resize(
            (max(1, int(frame.width * scale)), max(1, int(frame.height * scale))),
            Image.LANCZOS,
        )
    buffer = io.BytesIO()
    frame.save(buffer, format="JPEG", quality=quality, optimize=True)
    return buffer.getvalue()


@dataclass(frozen=True)
class PageRaster:
    """The largest raster on one page, plus how much of the page it covers."""

    number: int
    jpeg: bytes
    ratio: float
    width_px: int
    height_px: int
