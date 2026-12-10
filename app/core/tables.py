"""Table shape preserved through extraction.

A PDF has no tables, only words at coordinates: extraction hands a table back as
lines whose columns are separated by runs of spaces. Join those lines into prose
and the cells lose their columns, which is exactly the information a student
needs when the question is about a row of numbers.

So an aligned block is rewritten as a pipe table:

    | الطبقة | عدد الوحدات | دالة التنشيط |
    | --- | --- | --- |
    | الأولى | 64 | ريلو |

That form survives chunking, retrieval, the model's prompt and the answer view,
and it is what the frontend renders as a table. A pipe table that a vision
transcription already produced is kept, and given a separator row when it is
missing one.

Only blocks that really look like tables are rewritten: every row must have the
same number of cells, every column must start in the same place on every row
(within two characters), every cell must be a short label or a number rather than
a phrase, and a two-column block needs four rows. A table lines its columns up;
justified prose with a double space in it does not. A block that fails any of
those tests is left exactly as it was, because a wrong table is worse than a
plain line.
"""

from __future__ import annotations

import re

#: Two or more spaces separate the columns of a table a PDF drew as glyphs.
_COLUMN_GAP = re.compile(r"[ \t]{2,}")
_PIPE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_PIPE_SEPARATOR = re.compile(r"^\s*\|(?:\s*:?-{2,}:?\s*\|)+\s*$")
_SENTENCE_END = (".", "!", "?", "\u061f", "\u06d4")

#: A cell longer than this, or with more words than this, is a phrase: prose that
#: happens to sit in two columns, not a table cell.
MAX_CELL_CHARS = 40
MAX_CELL_WORDS = 4
MIN_TABLE_ROWS = 2
#: Two columns need more rows than that. A three-line paragraph whose lines each
#: carry one double space can line its columns up by accident and still pass every
#: other test, so a two-column block has to earn the table: prose kept as prose is
#: harmless, prose drawn as a table is visible damage.
MIN_TWO_COLUMN_ROWS = 4
#: How far a column's start may drift between rows and still be the same column.
#: Real tables line their columns up; justified prose does not.
ALIGN_TOLERANCE = 2


def is_pipe_row(line: str) -> bool:
    """True for a line that is already a pipe table row."""
    return bool(_PIPE_ROW.match(line))


def has_pipe_table(text: str) -> bool:
    """True when the text carries a pipe table (a header and at least one row)."""
    rows = [line for line in (text or "").split("\n") if is_pipe_row(line)]
    return len(rows) >= 2


def is_pipe_separator(line: str) -> bool:
    """True for the ``| --- | --- |`` line under a table's header."""
    return bool(_PIPE_SEPARATOR.match(line))


def pipe_cells(line: str) -> list[str]:
    """The cells of a pipe row, without the outer bars."""
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|"):
        inner = inner[:-1]
    return [cell.strip() for cell in inner.split("|")]


def aligned_cells(line: str) -> list[str] | None:
    """The cells of a column-aligned row, or None when the line is not one."""
    stripped = line.strip()
    if not stripped or is_pipe_row(stripped):
        return None
    cells = [cell.strip() for cell in _COLUMN_GAP.split(stripped)]
    if len(cells) < 2 or any(not cell for cell in cells):
        return None
    return cells


def _reads_like_prose(cell: str) -> bool:
    """A cell that is a sentence, not a value: the block is prose, not a table."""
    return (
        len(cell) > MAX_CELL_CHARS
        or len(cell.split()) > MAX_CELL_WORDS
        or cell.endswith(_SENTENCE_END)
    )


def column_starts(line: str) -> list[int]:
    """Where each column after the first begins, as character offsets."""
    starts: list[int] = []
    for match in _COLUMN_GAP.finditer(line.strip()):
        starts.append(match.end())
    return starts


def columns_line_up(rows: list[str]) -> bool:
    """True when every row puts its columns where the first row puts them.

    This is what separates a table from justified prose: a table's column starts
    are the same on every row, while a wrapped paragraph breaks at whatever word
    reaches the margin.
    """
    if len(rows) < MIN_TABLE_ROWS:
        return False
    first = column_starts(rows[0])
    if not first:
        return False
    for row in rows[1:]:
        starts = column_starts(row)
        if len(starts) != len(first):
            return False
        if any(abs(start - target) > ALIGN_TOLERANCE for start, target in zip(starts, first)):
            return False
    return True


def render_pipe_table(rows: list[list[str]]) -> list[str]:
    """Rows as pipe-table lines: header, separator, then the body."""
    width = len(rows[0])
    lines = ["| " + " | ".join(rows[0]) + " |"]
    lines.append("| " + " | ".join(["---"] * width) + " |")
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return lines


def _tidy_pipe_block(block: list[str]) -> list[str]:
    """A pipe block as given, with a separator row when it has none."""
    lines = [line.strip() for line in block]
    if len(lines) > 1 and is_pipe_separator(lines[1]):
        return lines
    width = len(pipe_cells(lines[0]))
    separator = "| " + " | ".join(["---"] * width) + " |"
    return [lines[0], separator, *lines[1:]]


def normalize_tables(text: str) -> str:
    """Rewrite the aligned tables in ``text`` as pipe tables, leaving the rest.

    Line breaks and every line that is not part of a table are preserved, so a
    page keeps its layout apart from the tables, which gain one.
    """
    if not text:
        return text

    lines = text.split("\n")
    out: list[str] = []
    index = 0
    while index < len(lines):
        if is_pipe_row(lines[index]):
            block: list[str] = []
            while index < len(lines) and is_pipe_row(lines[index]):
                block.append(lines[index])
                index += 1
            out.extend(_tidy_pipe_block(block))
            continue

        cells = aligned_cells(lines[index])
        if cells is not None:
            block_lines: list[str] = []
            block_rows: list[list[str]] = []
            while index < len(lines):
                row = aligned_cells(lines[index])
                if row is None or len(row) != len(cells):
                    break
                block_lines.append(lines[index])
                block_rows.append(row)
                index += 1
            required = MIN_TWO_COLUMN_ROWS if len(cells) == 2 else MIN_TABLE_ROWS
            if (
                len(block_rows) >= required
                and columns_line_up(block_lines)
                and not any(_reads_like_prose(cell) for row in block_rows for cell in row)
            ):
                out.extend(render_pipe_table(block_rows))
                continue
            out.extend(block_lines)
            continue

        out.append(lines[index])
        index += 1
    return "\n".join(out)


def split_page_segments(text: str) -> list[tuple[str, str, int]]:
    """Split a page into ``("prose" | "table", text, offset)`` segments.

    A table becomes its own segment so the chunker can keep its rows with its
    header instead of splitting it sentence by sentence. ``offset`` is where the
    segment starts in the page text, which is what heading detection needs.
    """
    lines = text.split("\n")
    starts: list[int] = []
    position = 0
    for line in lines:
        starts.append(position)
        position += len(line) + 1

    segments: list[tuple[str, str, int]] = []
    prose: list[str] = []
    prose_start = 0

    def flush_prose() -> None:
        block = "\n".join(prose).strip("\n")
        if block.strip():
            segments.append(("prose", block, starts[prose_start]))
        prose.clear()

    index = 0
    while index < len(lines):
        if is_pipe_row(lines[index]):
            flush_prose()
            table_start = index
            table: list[str] = []
            while index < len(lines) and is_pipe_row(lines[index]):
                table.append(lines[index].strip())
                index += 1
            segments.append(("table", "\n".join(table), starts[table_start]))
            prose_start = index
            continue
        prose.append(lines[index])
        index += 1
    flush_prose()
    return segments
