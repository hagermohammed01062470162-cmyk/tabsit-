"""The explicit outside-your-material answer.

Two answers exist in this product and they never mix:

* the **grounded** answer, which comes only from the student's own files and
  refuses when they do not cover the question;
* this **external** answer, which runs only when the student presses a button
  after a refusal, searches the web, and says plainly that it is not from their
  material.

Everything here is shaped to keep them apart: no page numbers, no chunk ids, no
mastery change, no activity entry. A study-relevance gate runs first, because a
search button is not an invitation to answer "what's the weather".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.core.errors import (
    ExternalSearchDisabledError,
    ExternalSearchNotConfiguredError,
)
from app.services.search import SearchProvider, SearchResult
from app.settings import Settings

NOT_STUDY_MESSAGE = (
    "هذا ليس سؤال دراسة، ولن أبحث عنه خارج موادك. اسأل عن مفهوم أو معادلة أو "
    "مسألة في مادتك، أو عن موضوع دراسي محدد."
)
NO_RESULTS_MESSAGE = "لم أجد نتائج خارجية مفيدة عن هذا السؤال. جرّب صياغة أخرى أو كلمات مفتاحية أقل."

_CITATION = re.compile(r"\[(\d{1,2})\]")


@dataclass(frozen=True)
class ExternalAnswer:
    """One outside answer, with the sources it was written from."""

    answer: str
    sources: tuple[SearchResult, ...] = ()
    #: True when the gate refused to search at all.
    refused: bool = False
    #: ``not_study``, ``no_results`` or ``empty_answer``; None on a real answer.
    reason: str | None = None
    provider: str | None = None


class ExternalAnswerService:
    """Gate, search, answer. Nothing else."""

    def __init__(self, *, settings: Settings, llm, search: SearchProvider) -> None:
        self._settings = settings
        self._llm = llm
        self._search = search

    @property
    def provider(self) -> SearchProvider:
        return self._search

    def ask(self, *, question: str) -> ExternalAnswer:
        """Answer ``question`` from the web, or explain why not."""
        if not self._settings.external_search_enabled:
            raise ExternalSearchDisabledError()
        if not self._search.configured:
            raise ExternalSearchNotConfiguredError(self._missing_key_message())

        if not self._llm.classify_study(question=question):
            return ExternalAnswer(answer=NOT_STUDY_MESSAGE, refused=True, reason="not_study")

        results = self._search.search(question, limit=self._settings.external_search_results)
        if not results:
            return ExternalAnswer(
                answer=NO_RESULTS_MESSAGE, reason="no_results", provider=self._search.name
            )

        text = self._llm.external_answer(question=question, sources=results).strip()
        if not text:
            return ExternalAnswer(
                answer=NO_RESULTS_MESSAGE,
                sources=tuple(results),
                reason="empty_answer",
                provider=self._search.name,
            )
        return ExternalAnswer(
            answer=text,
            sources=_cited_sources(text, results),
            provider=self._search.name,
        )

    def _missing_key_message(self) -> str:
        missing = getattr(self._search, "missing_key_message", None)
        if callable(missing):
            return missing()
        return ExternalSearchNotConfiguredError.default_message


def _cited_sources(text: str, results: list[SearchResult]) -> tuple[SearchResult, ...]:
    """The results the answer actually cites, in the order it cites them.

    When the model writes no markers at all, every result it was given is
    returned: showing what it read is more honest than showing nothing.
    """
    numbers: list[int] = []
    for match in _CITATION.finditer(text):
        value = int(match.group(1))
        if 1 <= value <= len(results) and value not in numbers:
            numbers.append(value)
    if not numbers:
        return tuple(results)
    return tuple(results[number - 1] for number in numbers)


def external_status(settings: Settings, search: SearchProvider) -> dict[str, object]:
    """What /health reports about this mode: on, off, or on but keyless."""
    return {
        "enabled": bool(settings.external_search_enabled),
        "provider": search.name,
        "configured": bool(search.configured),
    }
