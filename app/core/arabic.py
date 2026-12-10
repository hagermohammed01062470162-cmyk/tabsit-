"""Arabic text normalization used for *matching only*.

The original text is never modified in storage or in any API response. The
normalized copy exists so that ``أ``/``إ``/``آ``, ``ة``/``ه``, tatweel,
diacritics and optional hamza spellings all match the same index entry.

:func:`normalize_with_map` also returns, for every normalized character, the
index of the source character it came from. That lets the service map a
model-supplied quote back onto the exact original characters, so the quote
returned to the student is verbatim from their own material.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

# Harakat and Quranic marks, superscript alef, and tatweel.
_DIACRITICS = set(
    [chr(c) for c in range(0x0610, 0x061B)]
    + [chr(c) for c in range(0x064B, 0x0660)]
    + [chr(0x0670)]
    + [chr(c) for c in range(0x06D6, 0x06EE)]
    + ["\u0640"]
)

_ALEF_FORMS = {"\u0623": "\u0627", "\u0625": "\u0627", "\u0622": "\u0627", "\u0671": "\u0627"}
_HAMZA_FORMS = {"\u0624": "\u0648", "\u0626": "\u064a", "\u0621": None}
_TAAS = {"\u0629": "\u0647"}
_ALEF_MAQSURA = {"\u0649": "\u064a"}
_DIGITS = {chr(0x0660 + i): str(i) for i in range(10)}
_DIGITS.update({chr(0x06F0 + i): str(i) for i in range(10)})

_SPACE = " "


@dataclass(frozen=True)
class Normalized:
    """A normalized string plus the source index of each of its characters."""

    text: str
    source_index: tuple[int, ...]


def normalize_with_map(
    text: str,
    *,
    fold_hamza: bool = True,
    fold_taa_marbuta: bool = True,
    fold_alef_maqsura: bool = True,
) -> Normalized:
    """Normalize ``text`` and remember where every output character came from.

    Handles harakat, tatweel, alef/hamza/taa-marbuta/alef-maqsura folding,
    Arabic-Indic digits and Unicode presentation forms.
    """
    out: list[str] = []
    index: list[int] = []
    previous_was_space = False

    for position, char in enumerate(text):
        if char.isspace() or char == "\u200f" or char == "\u200e":
            if previous_was_space:
                continue
            out.append(_SPACE)
            index.append(position)
            previous_was_space = True
            continue
        previous_was_space = False

        if char in _DIACRITICS:
            continue
        # Arabic PDFs often extract presentation forms (U+FE70-U+FEFF) instead of
        # base letters; NFKC folds them back. One source character can produce
        # several characters (the lam-alef ligature), so every produced
        # character points at the same source index.
        char = unicodedata.normalize("NFKC", char)
        replacement: str | None = char
        if char in _ALEF_FORMS:
            replacement = _ALEF_FORMS[char]
        elif char in _HAMZA_FORMS:
            replacement = _HAMZA_FORMS[char] if fold_hamza else char
        elif char in _TAAS and fold_taa_marbuta:
            replacement = _TAAS[char]
        elif char in _ALEF_MAQSURA and fold_alef_maqsura:
            replacement = _ALEF_MAQSURA[char]
        elif char in _DIGITS:
            replacement = _DIGITS[char]

        if replacement is None:
            continue
        for produced in replacement:
            out.append(produced)
            index.append(position)

    return Normalized(text="".join(out), source_index=tuple(index))


def normalize_arabic(
    text: str,
    *,
    fold_hamza: bool = True,
    fold_taa_marbuta: bool = True,
    fold_alef_maqsura: bool = True,
) -> str:
    """Return the matching-only normalized form of ``text``."""
    return normalize_with_map(
        text,
        fold_hamza=fold_hamza,
        fold_taa_marbuta=fold_taa_marbuta,
        fold_alef_maqsura=fold_alef_maqsura,
    ).text


def tokenize(normalized_text: str) -> list[str]:
    """Split a normalized string into word tokens."""
    tokens: list[str] = []
    current: list[str] = []
    for char in normalized_text:
        if char.isalnum() or char == "_":
            current.append(char)
        elif current:
            tokens.append("".join(current))
            current = []
    if current:
        tokens.append("".join(current))
    return tokens


def locate_quote(
    haystack: str,
    needle: str,
    *,
    fold_hamza: bool = True,
    fold_taa_marbuta: bool = True,
) -> str | None:
    """Return the span of ``haystack`` that matches ``needle``, verbatim.

    Matching ignores diacritics and Arabic letter variants; the returned text is
    sliced from ``haystack`` itself, so it is exactly what the student's PDF
    says.
    """
    normalized_needle = normalize_with_map(
        needle, fold_hamza=fold_hamza, fold_taa_marbuta=fold_taa_marbuta
    ).text.strip()
    if not normalized_needle:
        return None
    normalized_haystack = normalize_with_map(
        haystack, fold_hamza=fold_hamza, fold_taa_marbuta=fold_taa_marbuta
    )
    position = normalized_haystack.text.find(normalized_needle)
    if position < 0:
        return None
    start = normalized_haystack.source_index[position]
    end = normalized_haystack.source_index[position + len(normalized_needle) - 1]
    return haystack[start : end + 1]
