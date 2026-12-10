"""Material ingestion: extract, transcribe, chunk, embed, store.

Two shapes of material go through here.

* **PDF** - text is extracted page by page. Pages whose text layer is thin and
  whose picture covers the page (a scanned page, a photographed slide, a page of
  handwriting) are also sent to the multimodal model, and its transcription is
  appended to that page's text. The page number never moves: a transcribed page
  keeps the number it had in the file, so citations still point at the real
  page. The original text is kept alongside the transcription, never replaced.
* **Image** - a whiteboard photo or a photographed table becomes a one-page
  material whose text is the model's transcription, page number 1.
* **Document** - md, txt, csv, xlsx, docx, pptx and fetched web pages arrive
  already extracted (:mod:`app.services.extract`) and are chunked and embedded
  the same way; a slide whose content is a picture goes through the same vision
  pass a scanned PDF page does.

A model failure on one page is never fatal: that page keeps its plain text, the
failure is recorded, and the upload succeeds.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from app.core.chunking import Chunk, chunk_material
from app.core.embeddings import Embedder
from app.core.errors import StorageUnavailableError, UnreadableDocumentError
from app.core.pdf import MaterialText, PageText, extract_pdf, render_page_jpeg
from app.core.prompts import VISION_SYSTEM_PROMPT, build_vision_user_prompt
from app.core.tables import normalize_tables
from app.core.vision import has_unreadable, needs_vision, to_jpeg
from app.settings import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProcessedMaterial:
    """A parsed, chunked and embedded material ready for storage."""

    page_count: int
    char_count: int
    chunks: tuple[Chunk, ...]
    vectors: np.ndarray
    kind: str = "pdf"
    #: Pages whose text came (at least partly) from the multimodal model.
    vision_pages: tuple[int, ...] = ()
    #: Pages where the model call failed; they kept their plain text.
    vision_failed: tuple[int, ...] = ()
    #: Pages that would have qualified but were over `vision_max_pages`.
    vision_skipped: tuple[int, ...] = ()
    #: What a citation calls one unit: page, slide, sheet, table or file.
    page_kind: str = "page"


def store_file(data_dir: Path, material_id: str, content: bytes, suffix: str) -> str:
    """Write uploaded bytes to ``data/materials`` and return the relative path.

    The path is stored with forward slashes and rebuilt with :class:`Path`, so
    the same row opens on Windows and on POSIX.
    """
    directory = data_dir / "materials"
    relative = Path("materials") / f"{material_id}{suffix}"
    try:
        directory.mkdir(parents=True, exist_ok=True)
        (data_dir / relative).write_bytes(content)
    except OSError as exc:
        # A full disk, a read-only folder, a data directory owned by another
        # account: the upload cannot be stored, and the student needs to be told
        # which folder to fix rather than that something unexpected happened.
        raise StorageUnavailableError() from exc
    return relative.as_posix()


def store_pdf(data_dir: Path, material_id: str, content: bytes) -> str:
    """Backwards-compatible alias used by older call sites."""
    return store_file(data_dir, material_id, content, ".pdf")


def remove_files(data_dir: Path, relative_paths: list[str]) -> None:
    """Best-effort removal of stored files (database rows are already gone)."""
    for relative in relative_paths:
        try:
            (data_dir / relative).unlink()
        except OSError:
            # Missing, or held open by another process: the row is already
            # gone, so there is nothing left for the caller to do.
            continue


def process_pdf(
    path: Path,
    *,
    material_seq: int,
    settings: Settings,
    embedder: Embedder,
    vision=None,
    vision_mode: str | None = None,
) -> ProcessedMaterial:
    """Extract text, transcribe picture pages, chunk page by page, embed."""
    mode = vision_mode or settings.vision_mode
    material = extract_pdf(
        path,
        want_images=mode != "off" and vision is not None,
        image_max_side=settings.vision_max_image_side,
        image_quality=settings.vision_jpeg_quality,
        allow_empty_text=mode != "off" and vision is not None,
    )

    def render(number: int) -> bytes | None:
        return render_page_jpeg(
            path,
            number,
            max_side=settings.vision_max_image_side,
            quality=settings.vision_jpeg_quality,
        )

    material, vision_pages, vision_failed, vision_skipped = _apply_vision(
        material, mode=mode, settings=settings, vision=vision, render=render
    )
    if not any(page.text.strip() for page in material.pages):
        raise UnreadableDocumentError(
            "لم أجد نصًا في هذا الملف، ولم أتمكن من قراءة صفحاته المصوّرة. "
            "تأكد أن الملف سليم، أو ارفع صور الصفحات مباشرة."
        )
    chunks = chunk_material(
        material,
        material_seq=material_seq,
        target_tokens=settings.chunk_target_tokens,
        overlap_tokens=settings.chunk_overlap_tokens,
        max_tokens=settings.chunk_max_tokens,
        chars_per_token=settings.chars_per_token,
    )
    vectors = embedder.embed_passages([_embedding_text(chunk) for chunk in chunks])
    return ProcessedMaterial(
        page_count=len(material.pages),
        char_count=material.char_count,
        chunks=tuple(chunks),
        vectors=vectors,
        kind="pdf",
        vision_pages=vision_pages,
        vision_failed=vision_failed,
        vision_skipped=vision_skipped,
    )


def process_image(
    content: bytes,
    *,
    material_seq: int,
    settings: Settings,
    embedder: Embedder,
    vision,
) -> ProcessedMaterial:
    """Transcribe one uploaded image and index it as a one-page material."""
    try:
        jpeg = to_jpeg(
            content,
            max_side=settings.vision_max_image_side,
            quality=settings.vision_jpeg_quality,
        )
    except ValueError as exc:
        raise UnreadableDocumentError(
            "تعذّرت قراءة هذه الصورة. تأكد أنها صورة JPG أو PNG أو WEBP سليمة."
        ) from exc

    text = vision.transcribe_image(
        image_jpeg=jpeg,
        system_prompt=VISION_SYSTEM_PROMPT,
        user_prompt=build_vision_user_prompt(page_number=None, has_text=False),
    )
    if not text.strip():
        raise UnreadableDocumentError(
            "لم أتمكن من قراءة نص من هذه الصورة. جرّب صورة أوضح أو إضاءة أفضل."
        )

    quality = "suspect" if has_unreadable(text) else "ok"
    material = MaterialText(
        title=None, pages=(PageText(number=1, text=normalize_tables(text), quality=quality),)
    )
    if not any(page.text.strip() for page in material.pages):
        raise UnreadableDocumentError(
            "لم أجد نصًا في هذا الملف، ولم أتمكن من قراءة صفحاته المصوّرة. "
            "تأكد أن الملف سليم، أو ارفع صور الصفحات مباشرة."
        )
    chunks = chunk_material(
        material,
        material_seq=material_seq,
        target_tokens=settings.chunk_target_tokens,
        overlap_tokens=settings.chunk_overlap_tokens,
        max_tokens=settings.chunk_max_tokens,
        chars_per_token=settings.chars_per_token,
    )
    vectors = embedder.embed_passages([_embedding_text(chunk) for chunk in chunks])
    return ProcessedMaterial(
        page_count=1,
        char_count=len(text),
        chunks=tuple(chunks),
        vectors=vectors,
        kind="image",
        vision_pages=(1,),
    )


def process_document(
    material: MaterialText,
    *,
    kind: str,
    page_kind: str,
    material_seq: int,
    settings: Settings,
    embedder: Embedder,
    vision=None,
    vision_mode: str | None = None,
) -> ProcessedMaterial:
    """Chunk and embed a document that is already extracted.

    Chunking uses the same call and the same settings as :func:`process_pdf`, so a
    slide, a sheet or a Word file is cut and ranked exactly like a PDF page. A
    slide carrying a picture goes through the same vision rule a scanned page
    does; nothing else in a document has a picture to read.
    """
    mode = vision_mode or settings.vision_mode
    material, vision_pages, vision_failed, vision_skipped = _apply_vision(
        material, mode=mode, settings=settings, vision=vision
    )
    if not any(page.text.strip() for page in material.pages):
        raise UnreadableDocumentError(
            "لم أجد نصًا في هذا الملف. تأكد أنه ليس فارغًا ثم ارفعه مرة أخرى."
        )
    chunks = chunk_material(
        material,
        material_seq=material_seq,
        target_tokens=settings.chunk_target_tokens,
        overlap_tokens=settings.chunk_overlap_tokens,
        max_tokens=settings.chunk_max_tokens,
        chars_per_token=settings.chars_per_token,
    )
    vectors = embedder.embed_passages([_embedding_text(chunk) for chunk in chunks])
    return ProcessedMaterial(
        page_count=len(material.pages),
        char_count=material.char_count,
        chunks=tuple(chunks),
        vectors=vectors,
        kind=kind,
        vision_pages=vision_pages,
        vision_failed=vision_failed,
        vision_skipped=vision_skipped,
        page_kind=page_kind,
    )


def _apply_vision(
    material: MaterialText, *, mode: str, settings: Settings, vision, render=None
) -> tuple[MaterialText, tuple[int, ...], tuple[int, ...], tuple[int, ...]]:
    """Run the vision pass over the pages the rule selects.

    ``render`` draws one page as a JPEG. It is given for a PDF, so a page that
    qualifies by its labels (a diagram drawn as vector paths, no picture in it)
    can still be sent: the page is drawn only when it qualified and carries no
    picture of its own, so a page of prose never costs a render.
    """
    if mode == "off" or vision is None:
        return material, (), (), ()

    pages: list[PageText] = []
    transcribed: list[int] = []
    failed: list[int] = []
    skipped: list[int] = []
    sent = 0

    for page in material.pages:
        text_chars = len(page.text.strip())
        qualifies = needs_vision(
            text_chars=text_chars,
            image_ratio=page.image_ratio,
            mode=mode,
            min_chars=settings.vision_min_chars,
            min_image_ratio=settings.vision_min_image_ratio,
            line_count=page.line_count,
            short_line_share=page.short_line_share,
            min_label_lines=settings.vision_min_label_lines,
            min_label_share=settings.vision_min_label_share,
        )
        if not qualifies or (page.image_jpeg is None and render is None):
            pages.append(replace(page, image_jpeg=None))
            continue
        if sent >= settings.vision_max_pages:
            skipped.append(page.number)
            pages.append(replace(page, image_jpeg=None))
            continue
        if page.image_jpeg is None and render is not None:
            page = replace(page, image_jpeg=render(page.number))
        if page.image_jpeg is None:
            pages.append(page)
            continue

        sent += 1
        try:
            transcription = vision.transcribe_image(
                image_jpeg=page.image_jpeg,
                system_prompt=VISION_SYSTEM_PROMPT,
                user_prompt=build_vision_user_prompt(
                    page_number=page.number,
                    has_text=bool(page.text.strip()),
                    language=None,
                ),
            )
        except Exception as exc:  # any model failure keeps the plain text
            logger.warning("vision failed on page %s: %s", page.number, exc)
            failed.append(page.number)
            pages.append(replace(page, image_jpeg=None))
            continue

        if not transcription.strip():
            pages.append(replace(page, image_jpeg=None))
            continue

        transcribed.append(page.number)
        pages.append(
            replace(
                page,
                text=_merge_text(page.text, transcription),
                # The model said it could not read a word: the reader is told
                # the page is uncertain instead of being handed it as fact.
                quality="suspect" if has_unreadable(transcription) else page.quality,
                image_jpeg=None,
            )
        )

    updated = replace(material, pages=tuple(pages))
    return updated, tuple(transcribed), tuple(failed), tuple(skipped)


def _merge_text(plain: str, transcription: str) -> str:
    """Keep the extracted text and append what the model read, in that order.

    A table the model read is kept as a table: its transcription is normalized
    the same way extracted text is, so its columns survive into the chunks.
    """
    plain = plain.strip()
    transcription = normalize_tables(transcription.strip())
    if not plain:
        return transcription
    return f"{plain}\n\n{transcription}"


def _embedding_text(chunk: Chunk) -> str:
    """Chunk text with its heading in front, which helps short chunks match."""
    if chunk.heading:
        return f"{chunk.heading}\n{chunk.text}"
    return chunk.text
