"""Language model access.

Groq exposes an OpenAI-compatible chat completions endpoint. This module keeps
that detail in one place: payload shape, retries with backoff for 429/5xx and
transport errors, JSON extraction, and Arabic error messages for every failure
mode. Nothing here raises a bare exception at the API boundary.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import random
import re
import time
from typing import Any, Protocol, Sequence
from urllib.parse import urlparse

import httpx

from app.core.arabic import normalize_arabic
from app.core.errors import (
    LLMNotConfiguredError,
    LLMRateLimitedError,
    LLMUpstreamError,
    VisionUnavailableError,
)
from app.core.grading import answer_key
from app.core.language import detect_language
from app.core.models import ModelTurn, ToolCall
from app.core.prompts import (
    EXTERNAL_SYSTEM_PROMPT,
    GRADER_SYSTEM_PROMPT,
    STUDY_GATE_SYSTEM_PROMPT,
    build_external_user_prompt,
    build_grader_user_prompt,
    build_study_gate_user_prompt,
)
from app.core.retrieval import RetrievedPassage
from app.services.search import SearchResult
from app.settings import Settings

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}


def _retry_after_seconds(value: str | None) -> float | None:
    """The wait the service asked for, when it named one in seconds."""
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _rate_limited_message(seconds: float | None) -> str:
    """The Arabic message for a 429, naming the wait the service asked for.

    A demo runs on a free tier with a tokens-per-minute ceiling, so the student
    is told how long to wait instead of a vague "try again later".
    """
    if seconds is None:
        return "خدمة الإجابة مشغولة الآن: تم تجاوز حد الطلبات. أعد المحاولة بعد قليل."
    wait = max(1, math.ceil(seconds))
    return f"خدمة الإجابة مشغولة الآن: تم تجاوز حد الطلبات. أعد المحاولة بعد {wait} ثانية."


#: How much of the provider's own explanation is kept in an error message.
_PROVIDER_DETAIL_LIMIT = 300

#: A Groq key as it is written; scrubbed from any provider text before it is shown.
_KEY_PATTERN = re.compile(r"gsk_[A-Za-z0-9]{8,}")


def _provider_label(base_url: str) -> str:
    """The name to put in front of the provider's own words: Groq, or its host."""
    host = urlparse((base_url or "").strip()).hostname or ""
    if not host or "groq" in host:
        return "Groq"
    return host


def _provider_detail(response: httpx.Response, secret: str) -> str:
    """The provider's own reason for refusing, in one line, or ``""``.

    The body is already in memory, so reading it costs no extra call. A JSON
    error keeps its ``code`` and ``message``; any other body is reduced to its
    text. The configured key, and anything shaped like a key, is replaced with
    ``***`` before the text is cut, so a truncation can never leave half a key.
    """
    try:
        raw = response.text or ""
    except Exception:  # an undecodable body has nothing a person can read
        return ""
    code = ""
    message = ""
    try:
        body = json.loads(raw)
    except ValueError:
        body = None
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            code = str(error.get("code") or error.get("type") or "").strip()
            message = str(error.get("message") or "").strip()
        elif isinstance(error, str):
            message = error.strip()
        elif isinstance(body.get("message"), str):
            message = body["message"].strip()
    elif body is None:
        message = re.sub(r"<[^>]+>", " ", raw)
    detail = " — ".join(part for part in (code, message) if part)
    detail = " ".join(detail.split())
    if secret:
        detail = detail.replace(secret, "***")
    detail = _KEY_PATTERN.sub("***", detail)
    if len(detail) > _PROVIDER_DETAIL_LIMIT:
        detail = detail[: _PROVIDER_DETAIL_LIMIT - 1].rstrip() + "…"
    return detail


def _with_detail(message: str, label: str, detail: str) -> str:
    """The Arabic sentence first, then the provider's words on a second line."""
    if not detail:
        return message
    return f"{message}\n({label}: {detail})"


class LLMClient(Protocol):
    """Anything that can turn a prompt plus passages into the JSON answer."""

    name: str
    configured: bool

    def answer(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        passages: Sequence[RetrievedPassage],
        max_tokens: int | None = None,
    ) -> dict[str, Any]: ...

    def quiz(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        passages: Sequence[RetrievedPassage],
        count: int,
        kinds: Sequence[str] = (),
    ) -> dict[str, Any]: ...

    def grade_answer(
        self,
        *,
        question: str,
        answer: str,
        passage: str,
        rubric: str,
        reference: str,
        language: str,
    ) -> dict[str, Any]: ...

    def transcribe_image(
        self,
        *,
        image_jpeg: bytes,
        system_prompt: str,
        user_prompt: str,
    ) -> str: ...

    def classify_study(self, *, question: str) -> bool: ...

    def external_answer(self, *, question: str, sources: Sequence[SearchResult]) -> str: ...

    def complete(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: Sequence[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float | None = None,
    ) -> ModelTurn: ...


class GroqClient:
    """Groq chat completions client for grounded JSON answers."""

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._transport = transport
        self.name = settings.llm_model

    @property
    def configured(self) -> bool:
        return bool(self._settings.groq_api_key)

    def answer(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        passages: Sequence[RetrievedPassage],
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        if not self.configured:
            raise LLMNotConfiguredError()
        payload = self._payload(system_prompt, user_prompt, max_tokens=max_tokens)
        response = self._post(payload)
        return _extract_json(response)

    def quiz(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        passages: Sequence[RetrievedPassage],
        count: int,
        kinds: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Same JSON completion path as :meth:`answer`, different prompt.

        ``kinds`` is already spelled out in the prompt; the client does not
        rewrite the model's answer, the service validates it.
        """
        return self.answer(system_prompt=system_prompt, user_prompt=user_prompt, passages=passages)

    def grade_answer(
        self,
        *,
        question: str,
        answer: str,
        passage: str,
        rubric: str,
        reference: str,
        language: str,
    ) -> dict[str, Any]:
        """Grade one short answer against its passage with the strict rubric."""
        user_prompt = build_grader_user_prompt(
            question=question,
            answer=answer,
            passage=passage,
            rubric=rubric,
            reference=reference,
            language=language,
        )
        payload = self._payload(GRADER_SYSTEM_PROMPT, user_prompt)
        parsed = _extract_json(self._post(payload))
        return {
            "correct": bool(parsed.get("correct")),
            "justification": str(parsed.get("justification") or "").strip(),
        }

    def classify_study(self, *, question: str) -> bool:
        """Ask the model whether this is a study question or not."""
        payload = self._payload(STUDY_GATE_SYSTEM_PROMPT, build_study_gate_user_prompt(question))
        parsed = _extract_json(self._post(payload))
        return bool(parsed.get("study"))

    def external_answer(self, *, question: str, sources: Sequence[SearchResult]) -> str:
        """Answer from numbered web results. Prose out, not JSON."""
        payload = self._text_payload(
            EXTERNAL_SYSTEM_PROMPT, build_external_user_prompt(question, sources)
        )
        return _message_text(self._post(payload))

    def complete(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: Sequence[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float | None = None,
    ) -> ModelTurn:
        """One raw chat turn: text, tool calls, or both.

        This is the one call the explanation layer uses. It shares this client's
        key, endpoint, timeout, retry policy and error translation, so a tool
        turn and an answer turn cannot fail in two different ways.
        """
        if not self.configured:
            raise LLMNotConfiguredError()
        settings = self._settings
        payload: dict[str, Any] = {
            "model": settings.llm_model,
            "messages": list(messages),
            "temperature": settings.llm_temperature if temperature is None else temperature,
            "max_completion_tokens": settings.llm_max_completion_tokens,
        }
        if tools:
            payload["tools"] = list(tools)
            payload["tool_choice"] = "auto"
        if response_format:
            payload["response_format"] = response_format
            if settings.llm_reasoning_format:
                payload["reasoning_format"] = settings.llm_reasoning_format
        if settings.llm_reasoning_effort:
            payload["reasoning_effort"] = settings.llm_reasoning_effort
        response = self._post(payload)
        return _turn_from_response(response)

    def _text_payload(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        """Same request as :meth:`_payload` but without JSON mode."""
        settings = self._settings
        payload: dict[str, Any] = {
            "model": settings.llm_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": settings.llm_temperature,
            "max_completion_tokens": settings.llm_max_completion_tokens,
        }
        if settings.llm_reasoning_effort:
            payload["reasoning_effort"] = settings.llm_reasoning_effort
        return payload

    def transcribe_image(
        self,
        *,
        image_jpeg: bytes,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        """Transcribe one page image with the multimodal model.

        The request shape follows Groq's vision page: the user message content is
        a list with a text part and an ``image_url`` part carrying a base64 data
        URL, and the model id needs no vision suffix. JSON mode is off here on
        purpose: the answer is prose, not a schema.
        """
        if not self.configured:
            raise LLMNotConfiguredError()
        settings = self._settings
        payload: dict[str, Any] = {
            "model": settings.vision_model or settings.llm_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_prompt},
                        {"type": "image_url", "image_url": {"url": _data_url(image_jpeg)}},
                    ],
                },
            ],
            "temperature": 0.0,
            "max_completion_tokens": settings.vision_max_tokens,
        }
        if settings.llm_reasoning_effort:
            payload["reasoning_effort"] = settings.llm_reasoning_effort
        return _message_text(self._post(payload))

    def _payload(
        self, system_prompt: str, user_prompt: str, *, max_tokens: int | None = None
    ) -> dict[str, Any]:
        settings = self._settings
        payload: dict[str, Any] = {
            "model": settings.llm_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": settings.llm_temperature,
            "max_completion_tokens": max_tokens or settings.llm_max_completion_tokens,
        }
        if settings.llm_json_mode:
            payload["response_format"] = {"type": "json_object"}
            # Groq requires an explicit reasoning format when JSON mode is on.
            payload["reasoning_format"] = settings.llm_reasoning_format
        if settings.llm_reasoning_effort:
            payload["reasoning_effort"] = settings.llm_reasoning_effort
        return payload

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        settings = self._settings
        url = _chat_completions_url(settings.llm_base_url)
        headers = {
            "Authorization": f"Bearer {settings.groq_api_key}",
            "Content-Type": "application/json",
        }
        attempts = max(1, settings.llm_max_retries)
        rate_limited = False
        wait_seconds: float | None = None
        transport_failed = False
        label = _provider_label(settings.llm_base_url)
        detail = ""

        for attempt in range(attempts):
            try:
                with httpx.Client(
                    timeout=settings.llm_timeout_s, transport=self._transport
                ) as client:
                    response = client.post(url, headers=headers, json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                transport_failed = True
                logger.warning(
                    "Groq request failed (attempt %s/%s): %s", attempt + 1, attempts, exc
                )
                self._sleep(attempt)
                continue

            if response.status_code >= 400:
                detail = _provider_detail(response, settings.groq_api_key)
                logger.warning(
                    "%s returned %s for model %s (attempt %s/%s): %s",
                    label,
                    response.status_code,
                    settings.llm_model,
                    attempt + 1,
                    attempts,
                    detail or "no reason given",
                )

            if response.status_code in _RETRYABLE_STATUS:
                rate_limited = response.status_code == 429
                if rate_limited:
                    wait_seconds = _retry_after_seconds(response.headers.get("retry-after"))
                self._sleep(attempt, response.headers.get("retry-after"))
                continue

            if response.status_code in (401, 403):
                raise LLMNotConfiguredError(
                    _with_detail(
                        "مفتاح Groq مرفوض. تأكد أن GROQ_API_KEY صحيح وأن الحساب مفعّل.",
                        label,
                        detail,
                    )
                )
            if response.status_code == 404:
                raise LLMUpstreamError(
                    _with_detail(
                        "النموذج المطلوب غير متاح على Groq الآن. راجع قيمة TABSIT_LLM_MODEL في .env.",
                        label,
                        detail,
                    )
                )
            if response.status_code >= 400:
                raise LLMUpstreamError(
                    _with_detail(
                        "رفض Groq الطلب. جرّب مرة أخرى، وإن تكرر الخطأ راجع إعدادات النموذج.",
                        label,
                        detail,
                    )
                )
            try:
                return response.json()
            except ValueError as exc:
                raise LLMUpstreamError("وصل رد غير مفهوم من خدمة الإجابة.") from exc

        if rate_limited:
            raise LLMRateLimitedError(
                _with_detail(_rate_limited_message(wait_seconds), label, detail)
            )
        if transport_failed:
            raise LLMUpstreamError(
                "انتهت مهلة الاتصال بخدمة الإجابة. تحقق من الإنترنت ثم جرّب مرة أخرى."
            )
        raise LLMUpstreamError(_with_detail(LLMUpstreamError.default_message, label, detail))

    def _sleep(self, attempt: int, retry_after: str | None = None) -> None:
        settings = self._settings
        if attempt + 1 >= max(1, settings.llm_max_retries):
            return
        delay = settings.llm_backoff_base_s * (2**attempt)
        if retry_after:
            try:
                delay = max(delay, float(retry_after))
            except ValueError:
                pass
        time.sleep(delay + random.uniform(0, 0.2))


class EchoClient:
    """Offline stand-in that answers with the best retrieved passage.

    It makes no network call and never invents text: the answer is the first
    sentence of the top passage plus its page. Used for demos without a key and
    by the end-to-end verification run.
    """

    name = "echo"
    configured = True

    def complete(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: Sequence[dict[str, Any]] | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float | None = None,
    ) -> ModelTurn:
        """No tool calling without a model.

        The offline mode answers from the best retrieved passage, which is
        enough for a demonstration but cannot run a conversation with tools. The
        explanation layer catches this and answers extractively instead of
        pretending it had a model turn.
        """
        raise LLMNotConfiguredError(
            "الوضع بدون مفتاح لا يشغّل المحادثة بالأدوات. أضِف GROQ_API_KEY لتشغيل المدرّس الذكي."
        )

    def answer(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        passages: Sequence[RetrievedPassage],
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        if not passages:
            return {"found": False, "answer": "", "citations": []}
        passage = passages[0]
        # The closest passage by score is not necessarily a passage the question
        # is about: the hash fallback puts an unrelated paragraph within a few
        # hundredths of a relevant one. Without a model there is nothing to read
        # the question with, so the fallback checks that the question shares a
        # word with the passage and refuses instead of answering from it. This
        # is the offline path only; a real model reads the question.
        asked = _echo_terms(_echo_question(user_prompt))
        if asked and not asked & _echo_terms(passage.text):
            return {"found": False, "answer": "", "citations": []}
        quote = _first_sentence(passage.text)
        return {
            "found": True,
            "answer": f"{quote} (صفحة {passage.page})",
            "citations": [{"chunk_id": passage.chunk_id, "page": passage.page, "quote": quote}],
        }

    def quiz(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        passages: Sequence[RetrievedPassage],
        count: int,
        kinds: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Deterministic questions built from the passages themselves.

        Cycles through the requested types so an offline run exercises every
        grading path: multiple choice, true/false, fill in the blank and short
        answer. Text follows the language of each passage.
        """
        if not passages:
            return {"questions": []}
        wanted = [kind for kind in kinds if kind in _ECHO_KINDS] or ["mcq"]
        quotes = [_first_sentence(passage.text) for passage in passages]
        questions: list[dict[str, Any]] = []
        for index in range(min(count, len(passages))):
            passage = passages[index]
            quote = quotes[index]
            kind = wanted[index % len(wanted)]
            language = detect_language(passage.text)
            topic = (passage.heading or passage.material).strip()

            if kind == "true_false":
                questions.append(
                    {
                        "type": "true_false",
                        "chunk_id": passage.chunk_id,
                        "question": _TF_QUESTION[language].format(page=passage.page, quote=quote),
                        "answer": True,
                        "explanation": _EXPLANATION[language].format(page=passage.page),
                        "quote": quote,
                    }
                )
                continue

            if kind == "fill_blank":
                term = _key_term(quote)
                questions.append(
                    {
                        "type": "fill_blank",
                        "chunk_id": passage.chunk_id,
                        "question": _BLANK_QUESTION[language].format(
                            page=passage.page, text=_blank_out(quote, term)
                        ),
                        "answer": term,
                        "accepted": [],
                        "explanation": _EXPLANATION[language].format(page=passage.page),
                        "quote": quote,
                    }
                )
                continue

            if kind == "short_answer":
                questions.append(
                    {
                        "type": "short_answer",
                        "chunk_id": passage.chunk_id,
                        "question": _SHORT_QUESTION[language].format(
                            page=passage.page, topic=topic
                        ),
                        "answer": quote,
                        "rubric": _RUBRIC[language].format(topic=topic),
                        "explanation": _EXPLANATION[language].format(page=passage.page),
                        "quote": quote,
                    }
                )
                continue

            distractors = [text for text in quotes if text != quote][:3]
            while len(distractors) < 3:
                distractors.append(f"{_DISTRACTOR[language]} {len(distractors) + 1}")
            questions.append(
                {
                    "type": "mcq",
                    "chunk_id": passage.chunk_id,
                    "question": _MCQ_QUESTION[language].format(
                        page=passage.page, material=passage.material
                    ),
                    "options": [quote, *distractors],
                    "correct_index": 0,
                    "explanation": _EXPLANATION[language].format(page=passage.page),
                    "quote": quote,
                }
            )
        return {"questions": questions}

    def grade_answer(
        self,
        *,
        question: str,
        answer: str,
        passage: str,
        rubric: str,
        reference: str,
        language: str,
    ) -> dict[str, Any]:
        """Offline stand-in for the rubric grader.

        It counts how much of the student's answer really occurs in the source
        passage: an answer that mostly repeats the passage is correct, one that
        does not is wrong. No style, no length, no language judgment. This is a
        stand-in for the model's rubric grading, not a substitute for it.
        """
        key = answer_key(answer)
        words = [word for word in key.split() if len(word) > 3]
        if not key or not words:
            return {"correct": False, "justification": _GRADE_WRONG[language]}
        passage_key = answer_key(passage)
        hits = sum(1 for word in words if word in passage_key)
        ratio = hits / len(words)
        correct = ratio >= 0.6 and len(words) >= 3
        return {
            "correct": correct,
            "justification": (_GRADE_RIGHT[language] if correct else _GRADE_WRONG[language]),
        }

    def classify_study(self, *, question: str) -> bool:
        """Offline stand-in for the gate: study wording in, chit-chat out."""
        return _looks_like_study_question(question)

    def external_answer(self, *, question: str, sources: Sequence[SearchResult]) -> str:
        """Offline stand-in: quote the first result and mark it as source 1."""
        if not sources:
            return ""
        first = sources[0]
        body = first.snippet or first.title
        return f"{body} [1]"

    def transcribe_image(
        self,
        *,
        image_jpeg: bytes,
        system_prompt: str,
        user_prompt: str,
    ) -> str:
        """Offline mode has no vision: say so instead of pretending to read.

        Raising (rather than returning an empty string) lets the ingest step
        record the page as failed and keep its plain text, which is exactly what
        a real model failure does.
        """
        raise VisionUnavailableError()


_ECHO_KINDS = ("mcq", "true_false", "fill_blank", "short_answer")

_MCQ_QUESTION = {
    "ar": "أي العبارات التالية وردت في الصفحة {page} من الملف {material}؟",
    "fr": "Laquelle de ces phrases figure à la page {page} du fichier {material} ?",
    "en": "Which of these sentences appears on page {page} of {material}?",
}
_TF_QUESTION = {
    "ar": "هل هذه العبارة صحيحة حسب الصفحة {page}؟ «{quote}»",
    "fr": "Cette phrase est-elle exacte d'après la page {page} ? « {quote} »",
    "en": "Is this statement correct according to page {page}? « {quote} »",
}
_BLANK_QUESTION = {
    "ar": "أكمل الفراغ من الصفحة {page}: {text}",
    "fr": "Complétez la phrase de la page {page} : {text}",
    "en": "Complete the sentence from page {page}: {text}",
}
_SHORT_QUESTION = {
    "ar": "اشرح في جملة أو جملتين ما تقوله الصفحة {page} عن {topic}.",
    "fr": "Expliquez en une ou deux phrases ce que dit la page {page} à propos de {topic}.",
    "en": "Explain in one or two sentences what page {page} says about {topic}.",
}
_EXPLANATION = {
    "ar": "العبارة الصحيحة منقولة من الصفحة {page}.",
    "fr": "La phrase correcte est reprise de la page {page}.",
    "en": "The correct statement is taken from page {page}.",
}
_RUBRIC = {
    "ar": "يجب أن تذكر الفكرة الأساسية التي وردت في المقطع عن {topic}.",
    "fr": "La réponse doit reprendre l'idée principale du passage sur {topic}.",
    "en": "The answer must state the main idea of the passage about {topic}.",
}
_DISTRACTOR = {
    "ar": "خيار غير صحيح رقم",
    "fr": "Option incorrecte numéro",
    "en": "Incorrect option",
}
_GRADE_RIGHT = {
    "ar": "الإجابة تتفق مع المقطع وتذكر فكرته الأساسية.",
    "fr": "La réponse est conforme au passage et reprend son idée principale.",
    "en": "The answer agrees with the passage and states its main idea.",
}
_GRADE_WRONG = {
    "ar": "الإجابة لا تتفق مع المقطع أو لا تذكر فكرته الأساسية.",
    "fr": "La réponse n'est pas conforme au passage ou n'en reprend pas l'idée principale.",
    "en": "The answer does not agree with the passage or misses its main idea.",
}


def _key_term(quote: str) -> str:
    """The longest word of the quote, used as the blank's key term."""
    words = [word for word in quote.split() if len(word.strip(".,،:؛؟!?")) >= 4]
    if not words:
        words = quote.split()
    term = max(words, key=len).strip(".,،:؛؟!?")
    return term or quote.split()[0]


def _blank_out(quote: str, term: str) -> str:
    return quote.replace(term, "____", 1)


def _echo_question(user_prompt: str) -> str:
    """The student's question out of the prompt the QA service builds."""
    marker = "سؤال الطالب:"
    if marker not in user_prompt:
        return ""
    return user_prompt.split(marker, 1)[1].split("\n", 1)[0].strip()


#: Words that say nothing about what a question is about.
_ECHO_COMMON = frozenset(
    """ما ماذا من هي هو هل في على عن الى إلى مع هذا هذه ذلك تلك التي الذي كم عدد بين
    كان كانت يكون تكون أن ان لا ثم او أو و يا اي أي
    the of and for with that this these those are was were is be been being in on at
    to a an it its as by or from not but if then than there here what which who whom
    does do did done has have had can could should would will shall may might must
    about into over under more most some any all each such""".split()
)


def _echo_terms(text: str) -> set[str]:
    """The words of ``text`` that could tie a question to a passage."""
    terms: set[str] = set()
    for raw in normalize_arabic(text.lower()).split():
        word = "".join(character for character in raw if character.isalnum())
        if len(word) >= 3 and word not in _ECHO_COMMON:
            terms.add(word)
    return terms


def _first_sentence(text: str) -> str:
    compact = " ".join(text.split())
    for delimiter in (". ", "\u061f ", "! "):
        position = compact.find(delimiter)
        if position > 20:
            return compact[: position + 1].strip()
    return compact[:400].strip()


def _extract_json(response: dict[str, Any]) -> dict[str, Any]:
    """Pull the JSON object out of a chat completion response."""
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMUpstreamError("رد خدمة الإجابة لا يحتوي نصًا. جرّب مرة أخرى.") from exc
    if not isinstance(content, str) or not content.strip():
        raise LLMUpstreamError("رد خدمة الإجابة فارغ. جرّب مرة أخرى.")

    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
        text = text.strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise LLMUpstreamError("تعذّر فهم صيغة رد النموذج. جرّب إعادة السؤال.") from None
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LLMUpstreamError("تعذّر فهم صيغة رد النموذج. جرّب إعادة السؤال.") from exc
    if not isinstance(parsed, dict):
        raise LLMUpstreamError("صيغة رد النموذج غير متوقعة. جرّب إعادة السؤال.")
    return parsed


_STUDY_WORDS = (
    "اشرح",
    "اشرحي",
    "عرّف",
    "تعريف",
    "معادلة",
    "قانون",
    "خوارزمية",
    "لماذا",
    "كيف",
    "ما هو",
    "ما هي",
    "ما معنى",
    "الفرق بين",
    "مثال",
    "تمرين",
    "محاضرة",
    "فصل",
    "برمجة",
    "دالة",
    "خوارزمية",
    "نظرية",
    "explain",
    "define",
    "definition",
    "what is",
    "what are",
    "how does",
    "how do",
    "why does",
    "formula",
    "theorem",
    "algorithm",
    "derive",
    "difference between",
    "example",
    "exercise",
    "function",
    "code",
    "chapter",
)
_CHAT_WORDS = (
    "رأيك",
    "تحب",
    "أخبار",
    "مباراة",
    "طقس",
    "نكتة",
    "من أنت",
    "أسعار",
    "opinion",
    "weather",
    "news",
    "joke",
    "who are you",
    "football",
    "match",
    "price of",
    "recommend a restaurant",
    "how are you",
)


def _looks_like_study_question(question: str) -> bool:
    """A small keyword gate, only used by the offline echo backend.

    The real gate is the model's JSON verdict (``classify_study``); this exists
    so the offline demo can still show both branches.
    """
    text = " ".join(question.lower().split())
    if any(word in text for word in _CHAT_WORDS):
        return False
    return any(word in text for word in _STUDY_WORDS)


def _data_url(image_jpeg: bytes) -> str:
    """Base64 data URL for one JPEG, the shape Groq's vision docs show."""
    return "data:image/jpeg;base64," + base64.b64encode(image_jpeg).decode("ascii")


def _message_text(response: dict[str, Any]) -> str:
    """Plain text content of a chat completion response."""
    try:
        content = response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMUpstreamError("رد خدمة الإجابة لا يحتوي نصًا. جرّب مرة أخرى.") from exc
    if content is None:
        return ""
    if not isinstance(content, str):
        raise LLMUpstreamError("رد خدمة الإجابة بصيغة غير مفهومة. جرّب مرة أخرى.")
    return content.strip()


def _chat_completions_url(base_url: str) -> str:
    """The endpoint to post to, from whatever form the setting was written in.

    People paste an OpenAI-style base URL, and some paste the full
    ``.../chat/completions`` path. Appending blindly produced
    ``/openai/v1/openai/v1/chat/completions``; this accepts both forms and
    appends the path exactly once.
    """
    base = (base_url or "").strip().rstrip("/")
    if not base:
        base = "https://api.groq.com/openai/v1"
    if base.endswith("/chat/completions"):
        return base
    return f"{base}/chat/completions"


def _turn_from_response(response: dict[str, Any]) -> ModelTurn:
    """Read one assistant turn, refusing a tool call whose arguments are not JSON."""
    choices = response.get("choices") or []
    message = (choices[0] or {}).get("message") if choices else None
    if not isinstance(message, dict):
        raise LLMUpstreamError("رد خدمة الإجابة بصيغة غير مفهومة. جرّب مرة أخرى.")
    calls: list[ToolCall] = []
    for call in message.get("tool_calls") or []:
        function = call.get("function") or {}
        raw = function.get("arguments")
        if isinstance(raw, str):
            try:
                arguments = json.loads(raw or "{}")
            except json.JSONDecodeError as exc:
                raise LLMUpstreamError(
                    "وصل نداء أداة بصيغة غير مفهومة من خدمة الإجابة. جرّب مرة أخرى."
                ) from exc
        elif raw is None:
            arguments = {}
        else:
            arguments = raw
        if not isinstance(arguments, dict):
            raise LLMUpstreamError("وصلت معاملات أداة بصيغة غير صحيحة من خدمة الإجابة.")
        calls.append(
            ToolCall(
                id=str(call.get("id") or f"call-{len(calls)}"),
                name=str(function.get("name") or ""),
                arguments=arguments,
            )
        )
    content = message.get("content")
    return ModelTurn(content=content if isinstance(content, str) else None, tool_calls=calls)


def build_llm(settings: Settings) -> LLMClient:
    """Construct the client named by the configuration."""
    if settings.llm_backend == "echo":
        return EchoClient()
    return GroqClient(settings)
