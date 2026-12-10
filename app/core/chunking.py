"""Page-aware, sentence-aware chunking.

Rules enforced here:

* a chunk never spans two pages, and every chunk carries its page number;
* chunks are built from whole sentences whenever the sentence fits;
* consecutive chunks overlap by roughly ``overlap_tokens`` tokens;
* no chunk exceeds ``max_tokens`` (the embedding model's window is 512 tokens,
  and the default cap of 500 estimated tokens stays inside it);
* the nearest heading above the chunk is kept as chunk context;
* chunk ids are stable and readable: ``m1-p3-c2`` = material 1, page 3,
  second chunk of that page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from app.core.code import looks_like_code, split_code_blocks, split_oversized_block
from app.core.pdf import MaterialText, PageText
from app.core.tables import is_pipe_separator, split_page_segments
from app.core.tokens import estimate_tokens

_SENTENCE_BREAK = re.compile(r"(?<=[.!?\u061F\u06D4\u061B])\s+|\n+")


@dataclass(frozen=True)
class Chunk:
    """One retrievable unit of text.

    ``id`` is built from the material sequence passed in, so it is only final
    once the store has assigned that sequence; the repository re-derives it from
    the stored sequence to stay authoritative.
    """

    id: str
    material_seq: int
    page: int
    ordinal: int
    heading: str | None
    text: str
    token_estimate: int
    #: The extraction verdict of the page this chunk came from.
    text_quality: str = "ok"


def split_sentences(text: str) -> list[str]:
    """Split page text into sentences, keeping sentence-final punctuation."""
    sentences = []
    for part in _SENTENCE_BREAK.split(text):
        cleaned = " ".join(part.split())
        if cleaned:
            sentences.append(cleaned)
    return sentences


def chunk_material(
    material: MaterialText,
    *,
    material_seq: int,
    target_tokens: int = 300,
    overlap_tokens: int = 40,
    max_tokens: int = 500,
    chars_per_token: float = 3.0,
) -> list[Chunk]:
    """Turn a parsed PDF into ordered, page-tagged chunks."""
    if target_tokens <= 0 or max_tokens <= 0:
        raise ValueError("token limits must be positive")
    if overlap_tokens < 0 or overlap_tokens >= target_tokens:
        raise ValueError("overlap must be smaller than the chunk target")

    chunks: list[Chunk] = []
    carried_heading: str | None = material.title

    for page in material.pages:
        if looks_like_code(page.text):
            # A code page is chunked by structure, never by sentence: a sentence
            # split would cut a function in half and orphan its body.
            heading = _heading_at(page, carried_heading, 0)
            page_chunks = _chunk_code_page(
                page,
                material_seq=material_seq,
                heading=heading,
                target_tokens=target_tokens,
                overlap_tokens=overlap_tokens,
                max_tokens=max_tokens,
                chars_per_token=chars_per_token,
            )
            if page.headings:
                carried_heading = page.headings[-1].text
            chunks.extend(
                Chunk(
                    id=f"m{chunk.material_seq}-p{chunk.page}-c{chunk.ordinal}",
                    material_seq=chunk.material_seq,
                    page=chunk.page,
                    ordinal=chunk.ordinal,
                    heading=chunk.heading,
                    text=chunk.text,
                    token_estimate=chunk.token_estimate,
                )
                for chunk in page_chunks
            )
            continue

        page_chunks: list[Chunk] = []
        for kind, segment_text, segment_offset in split_page_segments(page.text):
            if kind == "table":
                # A table is chunked by rows so its header stays with its cells;
                # sentence splitting would cut a row from the header that names it.
                page_chunks.extend(
                    _chunk_table(
                        page,
                        segment_text,
                        material_seq=material_seq,
                        heading=_heading_at(page, carried_heading, segment_offset),
                        target_tokens=target_tokens,
                        chars_per_token=chars_per_token,
                    )
                )
                continue
            page_chunks.extend(
                _chunk_prose(
                    page,
                    segment_text,
                    offset_base=segment_offset,
                    material_seq=material_seq,
                    carried_heading=carried_heading,
                    target_tokens=target_tokens,
                    overlap_tokens=overlap_tokens,
                    max_tokens=max_tokens,
                    chars_per_token=chars_per_token,
                )
            )
        if page.headings:
            carried_heading = page.headings[-1].text
        chunks.extend(
            Chunk(
                id=f"m{chunk.material_seq}-p{chunk.page}-c{position}",
                material_seq=chunk.material_seq,
                page=chunk.page,
                ordinal=position,
                heading=chunk.heading,
                text=chunk.text,
                token_estimate=chunk.token_estimate,
                text_quality=chunk.text_quality,
            )
            for position, chunk in enumerate(page_chunks, start=1)
        )

    # Every chunk inherits the extraction verdict of the page it came from, so a
    # citation can warn that its quote may be unreadable in the source.
    quality_by_page = {page.number: page.quality for page in material.pages}
    chunks = [
        replace(chunk, text_quality=quality_by_page.get(chunk.page, "ok"))
        if chunk.text_quality == "ok"
        else chunk
        for chunk in chunks
    ]
    return chunks


def _chunk_prose(
    page: PageText,
    text: str,
    *,
    offset_base: int,
    material_seq: int,
    carried_heading: str | None,
    target_tokens: int,
    overlap_tokens: int,
    max_tokens: int,
    chars_per_token: float,
) -> list[Chunk]:
    """Chunk one run of prose sentences, keeping the nearest heading above it."""
    sentences = split_sentences(text)
    if not sentences:
        return []
    starts = _sentence_offsets(text, sentences)
    chunks: list[Chunk] = []
    index = 0
    while index < len(sentences):
        heading = _heading_at(page, carried_heading, offset_base + starts[index])
        selected, consumed_end = _collect(sentences, index, target_tokens, chars_per_token)
        chunk_text = " ".join(selected)
        for part in _split_oversized(chunk_text, max_tokens, chars_per_token):
            chunks.append(
                Chunk(
                    id="",
                    material_seq=material_seq,
                    page=page.number,
                    ordinal=len(chunks) + 1,
                    heading=heading,
                    text=part,
                    token_estimate=estimate_tokens(part, chars_per_token),
                )
            )
        if consumed_end >= len(sentences):
            break
        next_index = _overlap_start(sentences, index, consumed_end, overlap_tokens, chars_per_token)
        index = next_index if next_index > index else consumed_end
    return chunks


def _chunk_table(
    page: PageText,
    block: str,
    *,
    material_seq: int,
    heading: str | None,
    target_tokens: int,
    chars_per_token: float,
) -> list[Chunk]:
    """Chunk a pipe table by rows, repeating its header on every chunk.

    A row is never split, and a chunk that carries rows also carries the header
    that says what the columns mean, so a retrieved row still reads as a table.
    """
    lines = [line.strip() for line in block.split("\n") if line.strip()]
    if not lines:
        return []

    header_rows = 2 if len(lines) > 1 and is_pipe_separator(lines[1]) else 1
    header = lines[:header_rows]
    body = lines[header_rows:]

    budget = int(target_tokens * chars_per_token)
    groups: list[list[str]] = []
    current: list[str] = []
    length = 0
    for row in body:
        if current and length + len(row) + 1 > budget:
            groups.append(current)
            current, length = [], 0
        current.append(row)
        length += len(row) + 1
    if current:
        groups.append(current)
    if not groups:
        groups = [[]]

    chunks: list[Chunk] = []
    for group in groups:
        chunk_text = "\n".join(header + group)
        chunks.append(
            Chunk(
                id="",
                material_seq=material_seq,
                page=page.number,
                ordinal=len(chunks) + 1,
                heading=heading,
                text=chunk_text,
                token_estimate=estimate_tokens(chunk_text, chars_per_token),
            )
        )
    return chunks


def _chunk_code_page(
    page: PageText,
    *,
    material_seq: int,
    heading: str | None,
    target_tokens: int,
    overlap_tokens: int,
    max_tokens: int,
    chars_per_token: float,
) -> list[Chunk]:
    """Chunk one code page by structure, keeping every block whole."""
    budget = int(target_tokens * chars_per_token)
    hard_cap = int(max_tokens * chars_per_token)

    pieces: list[str] = []
    for block in split_code_blocks(page.text):
        pieces.extend(split_oversized_block(block, hard_cap))
    if not pieces:
        return []

    chunks: list[Chunk] = []
    index = 0
    while index < len(pieces):
        selected: list[str] = []
        length = 0
        while index < len(pieces):
            piece = pieces[index]
            if selected and length + len(piece) + 1 > budget:
                break
            selected.append(piece)
            length += len(piece) + 1
            index += 1
        text = "\n".join(selected).strip("\n")
        if text:
            chunks.append(
                Chunk(
                    id="",
                    material_seq=material_seq,
                    page=page.number,
                    ordinal=len(chunks) + 1,
                    heading=heading,
                    text=text,
                    token_estimate=estimate_tokens(text, chars_per_token),
                )
            )
        if index >= len(pieces):
            break
        # Structure-aware overlap: repeat the last whole block when it is small
        # enough, so a function at a chunk edge is still complete somewhere.
        overlap_chars = int(overlap_tokens * chars_per_token)
        if overlap_tokens > 0 and len(selected) > 1 and len(selected[-1]) <= overlap_chars:
            index -= 1
    return chunks


def _collect(
    sentences: list[str],
    start: int,
    target_tokens: int,
    chars_per_token: float,
) -> tuple[list[str], int]:
    """Gather sentences from ``start`` up to ``target_tokens``.

    Returns the chosen sentences and the index immediately past the last one taken, so
    the caller can tell whether the page has been fully covered.
    """
    selected: list[str] = []
    tokens = 0
    index = start
    while index < len(sentences):
        sentence_tokens = estimate_tokens(sentences[index], chars_per_token)
        if selected and tokens + sentence_tokens > target_tokens:
            break
        selected.append(sentences[index])
        tokens += sentence_tokens
        index += 1
        if tokens >= target_tokens:
            break

    return selected, index


def _overlap_start(
    sentences: list[str],
    start: int,
    end: int,
    overlap_tokens: int,
    chars_per_token: float,
) -> int:
    """Index of the first sentence of the overlap tail of ``sentences[start:end]``.

    Always advances at least one sentence so chunking terminates.
    """
    if overlap_tokens <= 0:
        return end
    position = end
    tokens = 0
    while position > start + 1 and tokens < overlap_tokens:
        position -= 1
        tokens += estimate_tokens(sentences[position], chars_per_token)
    return max(position, start + 1)


def _split_oversized(text: str, max_tokens: int, chars_per_token: float) -> list[str]:
    """Hard-split a chunk that a single long sentence pushed over the cap."""
    if estimate_tokens(text, chars_per_token) <= max_tokens:
        return [text]
    budget = int(max_tokens * chars_per_token)
    words = text.split()
    parts: list[str] = []
    current: list[str] = []
    length = 0
    for word in words:
        if current and length + len(word) + 1 > budget:
            parts.append(" ".join(current))
            current = []
            length = 0
        current.append(word)
        length += len(word) + 1
    if current:
        parts.append(" ".join(current))
    return parts or [text]


def _sentence_offsets(page_text: str, sentences: list[str]) -> list[int]:
    """Character offset of each sentence inside the page text."""
    offsets: list[int] = []
    cursor = 0
    for sentence in sentences:
        head = sentence.split()[0] if sentence.split() else sentence
        found = page_text.find(head, cursor)
        if found < 0:
            found = cursor
        offsets.append(found)
        cursor = found + 1
    return offsets


def _heading_at(page: PageText, carried: str | None, offset: int) -> str | None:
    """Nearest heading at or above ``offset`` on this page, else the carried one."""
    heading = carried
    for candidate in page.headings:
        if candidate.offset <= offset:
            heading = candidate.text
        else:
            break
    return heading
