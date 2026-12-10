"""Code-aware page detection and block splitting.

Sentence splitting destroys source code: it cuts a function in half at a `.` or
a `;`, and a chunk that starts in the middle of an indented block is useless to
retrieve from. So a page that reads like code is chunked by structure instead:

* a fenced block (``` ... ```) is one block and is never split while it fits;
* otherwise a block starts at a top-level statement (``def``, ``class``,
  ``function``, ``import``, ``const`` ...) or after a blank line;
* a block is never broken inside an indented region, so a function body stays
  with its header.

Ordinary prose pages never reach this module: :func:`looks_like_code` has to say
yes first, and it asks for a real density of code markers, not one stray brace.
"""

from __future__ import annotations

import re

#: A line that starts a new top-level unit in the languages students meet most.
_TOP_LEVEL = re.compile(
    r"^\s{0,3}(?:"
    r"async\s+def|def|class|function|func|fn|sub|public|private|protected|internal|static|"
    r"import|from|package|#include|using|namespace|module|"
    r"const|let|var|val|final|@\w+|struct|interface|type\s+\w+\s*=|enum|trait|impl|"
    r"if|elif|else|for|while|switch|case|try|catch|except|finally|with|return|yield|"
    r"print|console\.log|echo|SELECT|INSERT|UPDATE|DELETE|CREATE|ALTER"
    r")\b"
)

#: Markers that make a line look like code rather than prose.
_CODE_MARKERS = re.compile(
    r"(;\s*$)|([{}]\s*$)|(^\s*#\s*include)|(^\s*//)|(^\s*/\*)|(\*/$)|"
    r"(^\s*(?:def|class|function|func|fn|import|from|package|const|let|var|return|"
    r"if|for|while|elif|else|try|except|catch|public|private|static)\b)"
)

_INDENTED = re.compile(r"^(?:\t| {2,})\S")


def looks_like_code(text: str) -> bool:
    """True when a page is code-heavy enough to chunk by structure.

    Three signals, all cheap: how many lines carry a code marker, how many are
    indented, and whether the page has braces or a fence. Prose with a bullet
    list does not qualify; a page of Python, JavaScript, Java or SQL does.
    """
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 4:
        return False

    marked = sum(1 for line in lines if _CODE_MARKERS.search(line))
    indented = sum(1 for line in lines if _INDENTED.match(line))
    braces = text.count("{") + text.count("}")
    fences = text.count("```")

    if fences >= 2:
        return True
    if marked / len(lines) >= 0.35:
        return True
    return indented / len(lines) >= 0.4 and braces >= 2


def split_code_blocks(text: str) -> list[str]:
    """Split page text into blocks that are safe to keep whole."""
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False

    def flush() -> None:
        nonlocal current
        block = "\n".join(current).strip("\n")
        if block.strip():
            blocks.append(block)
        current = []

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_fence:
                current.append(line)
                flush()
                in_fence = False
                continue
            flush()
            in_fence = True
            current.append(line)
            continue

        if in_fence:
            current.append(line)
            continue

        if not stripped:
            flush()
            continue

        if current and not _INDENTED.match(line) and _TOP_LEVEL.match(line):
            flush()
        current.append(line)

    flush()
    return blocks


def split_oversized_block(block: str, budget_chars: int) -> list[str]:
    """Break a block that is too big for one chunk, on blank lines first.

    A block that has no blank line inside it is split by lines, which keeps
    indentation intact; a single line longer than the budget is cut on spaces as
    the last resort.
    """
    if len(block) <= budget_chars:
        return [block]

    groups: list[list[str]] = []
    current: list[str] = []
    for line in block.splitlines():
        if not line.strip() and current:
            groups.append(current)
            current = []
            continue
        current.append(line)
    if current:
        groups.append(current)

    parts: list[str] = []
    buffer: list[str] = []
    length = 0
    for group in groups:
        group_text = "\n".join(group)
        if buffer and length + len(group_text) + 1 > budget_chars:
            parts.append("\n".join(buffer))
            buffer, length = [], 0
        if len(group_text) > budget_chars and not buffer:
            for line in group:
                if length + len(line) + 1 > budget_chars and buffer:
                    parts.append("\n".join(buffer))
                    buffer, length = [], 0
                buffer.append(line)
                length += len(line) + 1
            continue
        buffer.extend(group)
        length += len(group_text) + 1
    if buffer:
        parts.append("\n".join(buffer))
    return parts or [block]
