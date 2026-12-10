"""Language of the material, so quiz text follows the source, not a default.

The service never assumes Arabic: every question, option, explanation and label
is written in the language of the chunk it came from. Detection is a cheap
character/stop-word count, and ``quiz_language`` can force a language when
detection is wrong on a short or mixed passage.
"""

from __future__ import annotations

import re

ARABIC = "ar"
FRENCH = "fr"
ENGLISH = "en"
SUPPORTED = (ARABIC, FRENCH, ENGLISH)
AUTO = "auto"

_LATIN_WORD = re.compile(r"[a-zà-öø-ÿœæç]+", re.IGNORECASE)

_FRENCH_WORDS = frozenset(
    """le la les des une un du de est sont dans pour avec sur par qui que plus pas
    cette ces leur aux au et ou ne se il elle nous vous ils elles être avoir fait
    peut chaque entre deux aussi comme mais donc alors réseau données couche""".split()
)
_ENGLISH_WORDS = frozenset(
    """the of and to in is are that for with on as be this it from by not or an at
    which was were has have can each between two also such then than these those
    network layer data training model""".split()
)


def _is_arabic(char: str) -> bool:
    code = ord(char)
    return (
        0x0600 <= code <= 0x06FF
        or 0x0750 <= code <= 0x077F
        or 0xFB50 <= code <= 0xFDFF
        or 0xFE70 <= code <= 0xFEFF
    )


def detect_language(text: str) -> str:
    """Guess the language of ``text``: ``ar``, ``fr`` or ``en``."""
    arabic = sum(1 for char in text if _is_arabic(char))
    latin_letters = sum(1 for char in text if char.isalpha() and not _is_arabic(char))
    if arabic == 0 and latin_letters == 0:
        return ARABIC
    if arabic >= latin_letters:
        return ARABIC

    words = [word.lower() for word in _LATIN_WORD.findall(text)]
    french = sum(1 for word in words if word in _FRENCH_WORDS)
    english = sum(1 for word in words if word in _ENGLISH_WORDS)
    # Accented letters and elisions are strong French signals on short passages.
    french += sum(1 for char in text if char in "àâçéèêëîïôûùüÿœæ")
    french += sum(1 for word in words if word in {"l", "d", "qu", "c", "j", "n", "s"})
    return FRENCH if french > english else ENGLISH


def resolve_language(configured: str, text: str) -> str:
    """``configured`` wins unless it is empty or ``auto``."""
    forced = (configured or "").strip().lower()
    if forced and forced != AUTO:
        return forced
    return detect_language(text)


def true_false_labels(language: str) -> tuple[str, str]:
    """The two option labels for a true/false question, in the material language."""
    if language == FRENCH:
        return ("Vrai", "Faux")
    if language == ENGLISH:
        return ("True", "False")
    return ("صح", "خطأ")


def language_name(language: str) -> str:
    """The language as the prompt should name it."""
    return {ARABIC: "العربية", FRENCH: "الفرنسية", ENGLISH: "الإنجليزية"}.get(language, "العربية")
