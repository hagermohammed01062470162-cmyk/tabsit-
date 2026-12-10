"""Answer keys and text grading for the non-choice question types.

Two rules drive this module:

* fill-in-the-blank is graded by normalized comparison: the same Arabic
  normalization the retriever uses (alef/hamza/taa-marbuta folding, diacritics,
  presentation forms), plus case, whitespace and punctuation tolerance, against
  the model's key term and its short list of accepted alternatives.
* a short answer is graded by the model against the source passage with a
  strict rubric; this module only normalizes and compares, so the choice is
  never made on style or length here.
"""

from __future__ import annotations

import unicodedata

from app.core.arabic import normalize_arabic

_PUNCTUATION = set(
    "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"
    "\u060c\u061b\u061f\u066b\u066c\u066d\u06d4\u2010\u2011\u2012\u2013\u2014"
    "\u2018\u2019\u201c\u201d\u2026\u00ab\u00bb\u00b7\u2022\u0640"
)


def answer_key(text: str, *, fold_hamza: bool = True, fold_taa_marbuta: bool = True) -> str:
    """The comparison form of an answer: normalized, case-folded, punctuation-free."""
    normalized = normalize_arabic(
        unicodedata.normalize("NFKC", text or ""),
        fold_hamza=fold_hamza,
        fold_taa_marbuta=fold_taa_marbuta,
    ).casefold()
    cleaned = [" " if (char in _PUNCTUATION or char.isspace()) else char for char in normalized]
    return " ".join("".join(cleaned).split())


def blank_is_correct(
    answer_text: str,
    *,
    reference: str,
    accepted: tuple[str, ...] = (),
    fold_hamza: bool = True,
    fold_taa_marbuta: bool = True,
) -> bool:
    """Compare a fill-in-the-blank answer against the key term and its alternatives."""
    key = answer_key(answer_text, fold_hamza=fold_hamza, fold_taa_marbuta=fold_taa_marbuta)
    if not key:
        return False
    candidates = {reference, *accepted}
    return any(
        key == answer_key(candidate, fold_hamza=fold_hamza, fold_taa_marbuta=fold_taa_marbuta)
        for candidate in candidates
        if candidate
    )


def term_appears(term: str, passage_text: str) -> bool:
    """True when ``term`` really occurs in the passage (blank keys must)."""
    key = answer_key(term)
    if not key:
        return False
    return key in answer_key(passage_text)


def has_blank_marker(question: str) -> bool:
    """A fill-in-the-blank question must actually contain a blank."""
    return "____" in question or "___" in question or "…" in question
