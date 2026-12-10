"""Number grounding: every value in an answer must come from its passages.

A study app that invents a number is worse than one that leaves it out: the
student writes it in an exam. The citation check already pins the quote to the
page, but the answer body was free text, so a model could answer with a made-up
learning rate and a made-up table and the student would never know.

This module reads the numbers out of an answer, normalizes Arabic-Indic digits
and separators, and returns the ones that appear nowhere in the passages the
model was given. The agent asks once for a rewrite when that list is not empty,
and marks the answer when it still is.
"""

from __future__ import annotations

import re
from typing import Iterable, Sequence

#: Arabic-Indic and Eastern Arabic-Indic digits, both mapped to ASCII, and the
#: Arabic separators mapped to the ones the pattern below understands (the
#: thousands separator is dropped, as it carries no value).
_DIGITS = str.maketrans(
    {
        **{digit: str(value) for value, digit in enumerate("٠١٢٣٤٥٦٧٨٩")},
        **{digit: str(value) for value, digit in enumerate("۰۱۲۳۴۵۶۷۸۹")},
        "\u066b": ".",
        "\u066c": None,
    }
)
#: A number, with its decimal and thousands separators attached.
_NUMBER = re.compile(r"\d+(?:[.,٫٬]\d+)*")
#: A step or list marker at the start of a line: "1.", "2)", or a branch number
#: such as "3.1". It numbers the answer, it does not claim anything about the
#: material. A plain number needs its punctuation to count as a marker, so a line
#: that opens with a value - "4096 وحدة في الطبقة الأولى" - is checked like any
#: other number instead of being deleted before the check.
_MARKER = re.compile(r"^\s*(?:\d+(?:\.\d+)+|\d+[.)])\s+", re.MULTILINE)
#: The "| --- | --- |" row of a pipe table is punctuation, not a value.
_SEPARATOR_ROW = re.compile(r"^\s*\|(?:\s*:?-{2,}:?\s*\|)+\s*$", re.MULTILINE)
_THOUSANDS = re.compile(r"^\d{1,3}(?:,\d{3})+$")
_DECIMAL_COMMA = re.compile(r"^\d+,\d{1,2}$")


def _canonical(number: str) -> str:
    """One spelling per value, so ٦٤ and 64 are the same number."""
    value = number.replace("\u066c", "").replace("\u066b", ".")
    if _THOUSANDS.match(value):
        return value.replace(",", "")
    if _DECIMAL_COMMA.match(value):
        return value.replace(",", ".")
    return value


def answer_body(text: str) -> str:
    """The answer without its step markers and table rules.

    A numbered flow is numbered with digits that mean "first, second"; they are
    structure, not a claim about the material, so they are not checked.
    """
    return _MARKER.sub("", _SEPARATOR_ROW.sub("", text or ""))


def numbers_in(text: str) -> list[str]:
    """The numbers in a text, with Arabic-Indic digits read as ASCII ones."""
    if not text:
        return []
    return [match.group(0) for match in _NUMBER.finditer(text.translate(_DIGITS))]


def unsourced_numbers(
    answer: str,
    passages: Sequence[str],
    *,
    also_allowed: Iterable[str] = (),
) -> list[str]:
    """The numbers in ``answer`` that appear in none of ``passages``.

    ``also_allowed`` carries the numbers the app itself gave the model - a
    passage's page number, for instance - so a citation like "(صفحة 3)" is not
    reported as an invention.
    """
    allowed = {_canonical(number) for passage in passages for number in numbers_in(passage)}
    allowed |= {_canonical(number) for number in also_allowed if number}
    missing: list[str] = []
    for number in numbers_in(answer_body(answer)):
        if _canonical(number) in allowed:
            continue
        if number not in missing:
            missing.append(number)
    return missing
