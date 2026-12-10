"""Repair Arabic text that a PDF hands over in the wrong shape.

Two failures are common enough to be worth naming:

* **Shaped text.** Some PDFs store Arabic as presentation forms (U+FE70-U+FEFF:
  the joined glyphs a typesetter draws) instead of base letters.
* **Visual order.** Some PDFs store the glyphs in the order they are painted,
  which for a right-to-left line is the reverse of the order they are read.

The order is decided once per page, not per line. A heading or a table cell
carries too few words to judge on its own: "الأوزان" read backwards is still
three letters that look like a word. So every line on the page that carries
Arabic contributes its score read forwards and read backwards, and the page's
two totals decide, which makes a page of headings or mind-map labels decidable
where each label on its own would not be. Every line is then treated the way the
page's total says. A page whose totals are too close to call is reported as
``suspect``, never as ``repaired``: a line is only called repaired when it was
actually changed and the change is the one the page's evidence supports.

Two details decide whether a repaired line is right:

* **A ligature is one logical unit.** ``ﻷ`` is a single glyph that stands for
  two letters (``لأ``), so the reversal runs first, treating the ligature as one
  unit, and the fold runs after it. Folding first would turn one unit into two
  and the reversal would then separate them: ``الأوزان`` would come back as
  ``األوزان``.
* **Folding keeps combining marks.** NFKC on a presentation-form tanween returns
  a space plus the mark, so the space is dropped and the mark stays on its
  letter: ``كبيرًا`` does not lose its tanween.

What cannot be repaired is reported, never shown as if it were fine: a line that
carries Arabic letters but no readable Arabic word is marked ``suspect``, and the
citation that quotes it says so.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

#: The Arabic Presentation Forms blocks. NFKC turns these into base letters.
PRESENTATION_FORMS = ((0xFB50, 0xFDFF), (0xFE70, 0xFEFF))

#: Frequent Arabic words, used only to tell a line from its own reverse.
_COMMON_WORDS = frozenset(
    """
    من في على إلى عن أن إن هذا هذه ذلك تلك التي الذي ما لا مع بين كان كانت يكون
    تكون هو هي هم كل بعض بعد قبل عند حتى أو ثم لكن كما قد لم لن ولا وما وهو وهي
    إذا لأن حيث دون غير نفس أكثر أقل جدا أيضا كذلك لذلك عليه عليها فيه فيها منها
    منه له لها به بها نحو خلال ضمن عدة عدد شكل جدول مثال تعريف نستخدم يمكن
    عندما حيث يتم وهي هناك أي أيام ساعة دقيقة
    """.split()
)

_ARABIC_LETTER = re.compile(r"[\u0621-\u064A\u0660-\u0669\u0671-\u06D3]")
#: Arabic letters only: a digit is a number, not a letter, so it neither votes on
#: the page's order nor counts toward a line being unreadable.
_ARABIC_ALPHABETIC = re.compile(r"[\u0621-\u064A\u0671-\u06D3]")
_ARABIC_TOKEN = re.compile(r"[\u0621-\u064A\u0671-\u06D3]{3,}")
#: Something a reader would call a word: two Arabic letters or more.
_ARABIC_WORD = re.compile(r"[\u0621-\u064A\u0671-\u06D3]{2,}")
_WORD_SPLIT = re.compile(r"[^\w\u0621-\u064A\u0671-\u06D3]+")
_LTR_ONLY = re.compile(r"[0-9A-Za-z][0-9A-Za-z.,:;%/+-]*")
#: A run of digits or Latin letters inside a token, kept in its own order.
_LTR_RUN = re.compile(r"[0-9A-Za-z]+(?:[.,:;%/+-][0-9A-Za-z]+)*")
_LEADING_PUNCTUATION = re.compile(r"^([.،؛:!?\u061F\u06D4]+)(?=\s*\S)")
_MIRROR = str.maketrans(
    {
        "(": ")",
        ")": "(",
        "[": "]",
        "]": "[",
        "{": "}",
        "}": "{",
        "<": ">",
        ">": "<",
        "\u00ab": "\u00bb",
        "\u00bb": "\u00ab",
    }
)

#: How much better one reading of the page has to score before it is the answer.
_REVERSAL_MARGIN = 1.0
#: A page needs at least this many Arabic words before its order can be decided:
#: a single word reads as well backwards as forwards, so it decides nothing.
_MIN_WORDS = 2

#: Combining marks that belong to the letter before them.
_COMBINING = set("\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0653\u0654\u0655\u0670")


def _fold_table() -> dict[str, str]:
    """Presentation form -> base letters, one character at a time.

    The space NFKC inserts in front of a presentation-form tanween is dropped, so
    the mark stays attached to its letter instead of floating away from it.
    """
    table: dict[str, str] = {}
    for low, high in PRESENTATION_FORMS:
        for point in range(low, high + 1):
            char = chr(point)
            folded = unicodedata.normalize("NFKC", char).replace(" ", "")
            if folded and folded != char:
                table[char] = folded
    return table


_FOLD = _fold_table()


@dataclass(frozen=True)
class RepairedText:
    """Text after repair, how much of it was touched, and what is still wrong.

    ``quality`` is ``ok`` (nothing to do), ``repaired`` (presentation forms
    folded, lines put back in reading order, or both) or ``suspect`` (Arabic
    letters are there but do not read as Arabic words, or the page's order could
    not be decided and the text may be backwards).
    """

    text: str
    quality: str = "ok"
    notes: tuple[str, ...] = ()

    @property
    def suspect(self) -> bool:
        return self.quality == "suspect"


def has_presentation_forms(text: str) -> bool:
    """True when the text carries shaped glyphs instead of base letters."""
    for char in text:
        point = ord(char)
        for low, high in PRESENTATION_FORMS:
            if low <= point <= high:
                return True
    return False


def fold_presentation_forms(text: str) -> str:
    """Fold shaped glyphs back to base letters, keeping everything else as is."""
    if not has_presentation_forms(text):
        return text
    return "".join(_FOLD.get(char, char) for char in text)


def _is_mark(char: str) -> bool:
    """True for a mark that belongs to the letter before it (shaped or not)."""
    folded = _FOLD.get(char, char)
    return bool(folded) and all(
        unicodedata.combining(part) or part in _COMBINING for part in folded
    )


def _units(token: str) -> list[str]:
    """Split a word into the units a reversal must not break apart."""
    units: list[str] = []
    for char in token:
        folded = _FOLD.get(char, char)
        if _is_mark(char):
            if units:
                units[-1] += folded
            else:
                units.append(folded)
        elif len(folded) > 1:
            # A ligature stands for several letters: one unit, folded as a whole.
            units.append(folded)
        else:
            units.append(char)
    return units


def _score(line: str) -> float:
    """How much this line reads like Arabic, from its words alone."""
    score = 0.0
    for token in _WORD_SPLIT.split(line):
        if not token:
            continue
        if token in _COMMON_WORDS:
            score += 1.0
        elif token.startswith("\u0627\u0644") and len(token) >= 4:
            # The definite article is common enough to count for half a word.
            score += 0.5
        if len(token) >= 4 and token.endswith("\u0644\u0627"):
            # "لا" at the end is what the definite article looks like when the
            # word was painted backwards, so it argues against this reading.
            score -= 0.5
    return score


def _mirror_token(token: str) -> str:
    """One word of a visual-order line, mirrored with its numbers kept whole.

    Extraction often glues a number to the word beside it (``يواسي0.85``), so a
    token is not either Arabic or Latin: it can carry a run of digits or Latin
    letters inside it. Those runs read left to right even when the rest of the
    line was painted backwards, so they keep their own order while the runs
    around them are mirrored.
    """
    segments: list[tuple[str, str]] = []
    position = 0
    for match in _LTR_RUN.finditer(token):
        if match.start() > position:
            segments.append(("rtl", token[position : match.start()]))
        segments.append(("ltr", match.group()))
        position = match.end()
    if position < len(token):
        segments.append(("rtl", token[position:]))
    mirrored = []
    for kind, chunk in reversed(segments):
        if kind == "ltr":
            mirrored.append(chunk)
        else:
            mirrored.append("".join(reversed(_units(chunk))).translate(_MIRROR))
    return "".join(mirrored)


def _reverse_line(line: str) -> str:
    """The line as it would read if it had been stored in visual order.

    Reversal works in runs: the order of the runs is flipped and each Arabic run
    is mirrored, while a run of digits or Latin letters keeps its own order.
    Those read left to right even inside a right-to-left line, so reversing them
    character by character would turn 2026 into 6202. A run of Latin words is one
    run, not one per word, so an English sentence inside an Arabic page keeps its
    word order instead of coming back backwards. A ligature is mirrored as one
    unit, so it does not split into two letters.
    """
    blocks: list[tuple[str, list[str]]] = []
    for word in line.split(" "):
        kind = "ltr" if _LTR_ONLY.fullmatch(word) else "rtl"
        if kind == "ltr" and blocks and blocks[-1][0] == "ltr":
            blocks[-1][1].append(word)
        else:
            blocks.append((kind, [word]))
    flipped = []
    for kind, words in reversed(blocks):
        flipped.append(" ".join(words) if kind == "ltr" else _mirror_token(words[0]))
    return " ".join(flipped)


def _looks_broken(line: str) -> bool:
    """Arabic letters with no readable Arabic word: shaped junk or a bad map.

    Digits are not letters. A row of Arabic-Indic digits is a number, and a page
    of numbers is not a page that failed to read.
    """
    if len(_ARABIC_ALPHABETIC.findall(line)) < 4:
        return False
    return _ARABIC_TOKEN.search(line) is None


def page_order(text: str) -> str:
    """``visual``, ``logical`` or ``unknown``, decided from the whole page.

    Every line that carries Arabic votes, whatever its length: the page adds up
    its forward scores and its reverse scores and the larger total decides. A
    page of headings or mind-map labels is decidable this way, where each label
    alone would be a coin toss. A page whose totals are too close to call stays
    ``unknown``, and a shaped page that is ``unknown`` is reported as suspect
    rather than guessed at.
    """
    lines = [fold_presentation_forms(line) for line in text.split("\n")]
    voters = [line for line in lines if _ARABIC_ALPHABETIC.search(line)]
    if sum(len(_ARABIC_WORD.findall(line)) for line in voters) < _MIN_WORDS:
        return "unknown"
    forward = sum(_score(line) for line in voters)
    backward = sum(_score(_reverse_line(line)) for line in voters)
    if backward > 0 and backward >= forward + _REVERSAL_MARGIN:
        return "visual"
    if forward > 0 and forward >= backward + _REVERSAL_MARGIN:
        return "logical"
    return "unknown"


def _restore_line(line: str) -> str:
    """Put one line back into reading order, then fold what is left."""
    restored = fold_presentation_forms(_reverse_line(line))
    # A sentence-final mark painted at the far end of the line lands at the
    # start of it; move it back where it belongs.
    match = _LEADING_PUNCTUATION.match(restored)
    if match and _ARABIC_LETTER.search(restored[match.end() :]):
        restored = restored[match.end() :].rstrip() + match.group(1)
    return restored


def repair_extracted_text(text: str) -> RepairedText:
    """Repair a page of extracted text: one order decision, then every line.

    Line breaks are preserved, because a page's layout is part of what the
    student sees and the chunker works from those lines.
    """
    if not text:
        return RepairedText("")

    shaped = has_presentation_forms(text)
    order = page_order(text)
    lines = text.split("\n")

    if order == "visual":
        repaired_lines = [_restore_line(line) if line.strip() else line for line in lines]
    elif shaped:
        repaired_lines = [fold_presentation_forms(line) for line in lines]
    else:
        repaired_lines = lines

    notes: list[str] = []
    if shaped:
        notes.append("presentation_forms")
    if order == "visual":
        notes.append("visual_order")

    suspect = any(_looks_broken(line) for line in repaired_lines)
    if suspect:
        notes.append("unreadable_line")
    elif order == "unknown" and shaped:
        # Shaped text with nothing long enough to vote: the letters are right but
        # the order is a guess, so this is not reported as repaired.
        suspect = True
        notes.append("unknown_order")

    if suspect:
        quality = "suspect"
    elif order == "visual" or shaped:
        quality = "repaired"
    else:
        quality = "ok"
    return RepairedText("\n".join(repaired_lines), quality, tuple(notes))


def arabic_count(count: int, one: str, two: str, few: str, many: str) -> str:
    """The right Arabic form for a number: 1 جلسة, 2 جلستان, 5 جلسات, 11 جلسة.

    Arabic picks the form from the number itself, so a fixed noun after a count
    reads wrong at almost every value. ``one`` is the singular, ``two`` the dual,
    ``few`` the 3-10 plural and ``many`` the singular again for 11 and above.
    """
    if count == 1:
        return one
    if count == 2:
        return two
    remainder = count % 100
    if 3 <= remainder <= 10:
        return few
    return many
