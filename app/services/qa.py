"""Grounded question answering.

The order of operations is the product promise:

1. retrieve from the one subject only;
2. refuse, without touching the model, when the best fused score is below the
   configured threshold;
3. otherwise ask the model for JSON;
4. keep only citations that point at a retrieved chunk, on that chunk's page,
   with a quote that really occurs in it, and return the quote exactly as the
   student's PDF has it;
5. if the model claims an answer but no citation survives, refuse;
6. if a number in the answer appears in none of the pages it cites, ask once for
   a rewrite inside that evidence, and if the rewrite still carries the number,
   serve the answer marked unverified instead of dropping it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from app.core.arabic import locate_quote
from app.core.errors import SubjectNotFoundError
from app.core.grounding import unsourced_numbers
from app.core.prompts import NOT_FOUND_MESSAGE, SYSTEM_PROMPT, build_user_prompt
from app.core.retrieval import RetrievalResult, RetrievedPassage
from app.services.llm import LLMClient
from app.settings import Settings
from app.storage.repository import Repository


@dataclass(frozen=True)
class Citation:
    """One verified citation."""

    material: str
    page: int
    chunk_id: str
    quote: str
    score: float
    #: What extraction made of the page this quote came from.
    text_quality: str = "ok"
    #: page, slide, sheet, table or file: how the interface names ``page``.
    page_kind: str = "page"


#: The code a client can branch on: the answer is served, but a number in it
#: does not appear in the page it cites.
UNVERIFIED_CODE = "answer_unverified"


@dataclass(frozen=True)
class Answer:
    """The result of one question."""

    answer: str
    found: bool
    citations: tuple[Citation, ...]
    latency_ms: int
    llm_called: bool
    model: str | None
    #: False when a number in the answer is in none of the pages it cites.
    verified: bool = True
    #: The numbers that could not be found, for the notice shown beside it.
    unsourced: tuple[str, ...] = ()


class QAService:
    """Answers questions from a subject's own material."""

    def __init__(
        self,
        *,
        settings: Settings,
        llm: LLMClient,
        retriever: Any,
        index_for: Any,
        repository: Repository,
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._retriever = retriever
        self._index_for = index_for
        self._repository = repository

    def ask(
        self,
        *,
        student_id: str,
        subject_id: str,
        question: str,
        top_k: int | None = None,
        record_activity: bool = True,
    ) -> Answer:
        """Answer ``question`` from one subject the student owns.

        ``record_activity`` is off only when the caller records the question
        itself: one question searched across every subject is one history line,
        not one per subject.
        """
        started = time.perf_counter()
        record = record_activity
        if self._repository.get_subject(student_id, subject_id) is None:
            raise SubjectNotFoundError()

        index = self._index_for(student_id, subject_id)
        if index is None:
            return self._record(self._refuse(started), student_id, subject_id, question, record)

        retrieval: RetrievalResult = self._retriever.retrieve(index, question, top_k)
        if retrieval.is_empty or retrieval.best_score < self._settings.relevance_threshold:
            return self._record(self._refuse(started), student_id, subject_id, question, record)

        payload = self._llm.answer(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=build_user_prompt(question, retrieval.passages),
            passages=retrieval.passages,
        )
        citations = _validate_citations(payload, retrieval.passages, self._settings)
        answer_text = str(payload.get("answer") or "").strip()
        if not bool(payload.get("found")) or not answer_text or not citations:
            return self._record(
                Answer(
                    answer=NOT_FOUND_MESSAGE,
                    found=False,
                    citations=(),
                    latency_ms=_elapsed_ms(started),
                    llm_called=True,
                    model=self._llm.name,
                ),
                student_id,
                subject_id,
                question,
                record,
            )

        answer_text, citations, unsourced = self._verified(
            question=question,
            passages=retrieval.passages,
            answer=answer_text,
            citations=citations,
        )
        return self._record(
            Answer(
                answer=answer_text,
                found=True,
                citations=citations,
                latency_ms=_elapsed_ms(started),
                llm_called=True,
                model=self._llm.name,
                verified=not unsourced,
                unsourced=unsourced,
            ),
            student_id,
            subject_id,
            question,
            record,
        )

    def _verified(
        self,
        *,
        question: str,
        passages: Sequence[RetrievedPassage],
        answer: str,
        citations: tuple[Citation, ...],
    ) -> tuple[str, tuple[Citation, ...], tuple[str, ...]]:
        """The answer, its citations, and the numbers nothing in it supports.

        The check is the one the tutor path uses: a number in the answer has to
        appear in the page the answer cites. One rewrite at most, with the same
        evidence, and then the answer is served with its notice rather than
        dropped, because a student can still read it and open the page.
        """
        invented = _unsourced(answer, citations, passages)
        if not invented:
            return answer, citations, ()

        retry_prompt = (
            build_user_prompt(question, passages)
            + "\n\nYour previous answer has these problems:\n- These numbers do not appear in "
            "the passages: "
            + "، ".join(invented)
            + ". Remove them or use only numbers that appear in the passages."
            + "\n\nPrevious answer:\n"
            + answer
            + "\n\nRewrite it, keeping the same facts and the same citations. "
            "Return the same JSON keys."
        )
        retry = self._llm.answer(
            system_prompt=SYSTEM_PROMPT,
            user_prompt=retry_prompt,
            passages=passages,
        )
        retry_citations = _validate_citations(retry, passages, self._settings)
        retry_text = str(retry.get("answer") or "").strip()
        if (
            bool(retry.get("found"))
            and retry_text
            and retry_citations
            and not _unsourced(retry_text, retry_citations, passages)
        ):
            return retry_text, retry_citations, ()
        return answer, citations, tuple(invented)

    def _record(
        self,
        answer: Answer,
        student_id: str,
        subject_id: str,
        question: str,
        record: bool = True,
    ) -> Answer:
        """Add the question to the student's activity feed, then return the answer.

        The line keeps the answer and its quotes exactly as they were shown, so
        opening it in History shows what the student read then.
        """
        if record:
            self._repository.record_activity(
                student_id,
                subject_id=subject_id,
                kind="ask",
                text=question,
                detail=answer_detail(answer),
            )
        return answer

    def _refuse(self, started: float) -> Answer:
        return Answer(
            answer=NOT_FOUND_MESSAGE,
            found=False,
            citations=(),
            latency_ms=_elapsed_ms(started),
            llm_called=False,
            model=None,
        )


def answer_detail(answer: Answer) -> dict[str, Any]:
    """What History keeps of one answer: the text, whether it was found, the quotes."""
    return {
        "answer": answer.answer,
        "found": answer.found,
        "citations": [
            {
                "material": citation.material,
                "page": citation.page,
                "quote": citation.quote,
                "page_kind": citation.page_kind,
            }
            for citation in answer.citations
        ],
    }


def _validate_citations(
    payload: Mapping[str, Any],
    passages: Sequence[RetrievedPassage],
    settings: Settings,
) -> tuple[Citation, ...]:
    """Keep only citations that match a retrieved chunk, page and quote."""
    by_id = {passage.chunk_id: passage for passage in passages}
    raw_citations = payload.get("citations")
    if not isinstance(raw_citations, list):
        return ()

    verified: list[Citation] = []
    seen: set[tuple[str, str]] = set()
    for raw in raw_citations:
        if not isinstance(raw, Mapping):
            continue
        chunk_id = str(raw.get("chunk_id", "")).strip()
        passage = by_id.get(chunk_id)
        if passage is None:
            continue
        try:
            page = int(raw.get("page"))
        except (TypeError, ValueError):
            continue
        if page != passage.page:
            continue
        quote = locate_quote(
            passage.text,
            str(raw.get("quote", "")),
            fold_hamza=settings.normalize_hamza,
            fold_taa_marbuta=settings.normalize_taa_marbuta,
        )
        if quote is None:
            continue
        key = (chunk_id, quote)
        if key in seen:
            continue
        seen.add(key)
        verified.append(
            Citation(
                material=passage.material,
                page=passage.page,
                chunk_id=passage.chunk_id,
                quote=quote,
                score=round(passage.score, 4),
                text_quality=passage.text_quality,
                page_kind=passage.page_kind,
            )
        )
    return tuple(verified)


def _unsourced(
    answer: str,
    citations: Sequence[Citation],
    passages: Sequence[RetrievedPassage],
) -> list[str]:
    """The numbers in ``answer`` that are in none of the pages it cites.

    The whole cited passage counts, not the fragment quoted under the answer: a
    figure written elsewhere on the same page is still on that page, and calling
    it an invention would mark a correct answer unverified.
    """
    text_of = {passage.chunk_id: passage.text for passage in passages}
    cited_text = [text_of.get(citation.chunk_id, citation.quote) for citation in citations]
    return unsourced_numbers(
        answer,
        cited_text,
        also_allowed=[str(citation.page) for citation in citations],
    )


def _elapsed_ms(started: float) -> int:
    return int(round((time.perf_counter() - started) * 1000))
