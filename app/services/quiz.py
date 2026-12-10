"""Grounded quiz generation, grading and mastery.

Generation is grounded the same way answering is: the model only sees chunks that
really exist in the subject, every question must name one of them, and the quote it
offers must occur in that chunk. Four question types are supported and each is
graded on its own terms:

* ``mcq``         four distinct options, one correct index.
* ``true_false``  two options in the material's language, one correct index.
* ``fill_blank``  normalized comparison against the key term and its accepted
                  alternatives (Arabic normalization, case, whitespace and
                  punctuation tolerance).
* ``short_answer`` graded by the model against the source passage with a strict
                  rubric, returning correct/not plus a one-line justification.

The model's JSON is validated strictly; on failure it is asked once more with the
exact problems listed, and if it fails again the student gets a clear error
instead of a broken quiz. Question text, options and explanations follow the
language of the source chunk (``TABSIT_QUIZ_LANGUAGE`` can force one).

The answer key never leaves the service before the student submits: the API's quiz
view is built from a separate schema that carries no answer and no explanation.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from app.core.arabic import locate_quote, normalize_arabic
from app.core.arabic_text import arabic_count
from app.core.errors import (
    ConflictError,
    InvalidRequestError,
    MaterialNotFoundError,
    QuestionNotFoundError,
    QuizGenerationError,
    QuizNotFoundError,
    SubjectNotFoundError,
)
from app.core.grading import blank_is_correct, has_blank_marker, term_appears
from app.core.index import SubjectIndex
from app.core.language import resolve_language, true_false_labels
from app.core.mastery import mastery_label, update_mastery
from app.core.prompts import (
    KINDS,
    build_quiz_retry_prompt,
    build_quiz_system_prompt,
    build_quiz_user_prompt,
)
from app.core.retrieval import RetrievedPassage
from app.services.llm import LLMClient
from app.settings import Settings
from app.storage.repository import (
    Mastery,
    Quiz,
    QuizQuestion,
    QuizQuestionInput,
    Repository,
)

TEXT_KINDS = ("fill_blank", "short_answer")
CHOICE_KINDS = ("mcq", "true_false")
_REQUIRED_KEYS = ("chunk_id", "question", "explanation", "quote")


class QuizValidationError(Exception):
    """The model's quiz payload did not satisfy the contract."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class AnswerOutcome:
    """The graded result of one submitted answer."""

    question_id: str
    correct: bool
    correct_index: int
    explanation: str
    quote: str
    material: str
    page: int
    chunk_id: str
    topic: str
    answered: int
    correct_count: int
    total: int
    mastery_previous: float
    mastery_current: float
    mastery_label: str
    kind: str = "mcq"
    correct_answer: str = ""
    justification: str | None = None
    page_kind: str = "page"


def requested_kinds(settings: Settings, types: Sequence[str] | None) -> tuple[str, ...]:
    """The question types this quiz should contain, in order, without duplicates."""
    raw = (
        list(types)
        if types
        else [part.strip() for part in (settings.quiz_types or "").split(",") if part.strip()]
    )
    kinds: list[str] = []
    for kind in raw:
        normalized = str(kind).strip().lower()
        if normalized not in KINDS:
            raise InvalidRequestError(
                f"نوع السؤال غير معروف: {kind}. الأنواع المتاحة: {', '.join(KINDS)}."
            )
        if normalized not in kinds:
            kinds.append(normalized)
    return tuple(kinds or KINDS)


class QuizService:
    """Generates quizzes, grades answers and keeps mastery per topic."""

    def __init__(
        self,
        *,
        settings: Settings,
        llm: LLMClient,
        repository: Repository,
        index_for: Any,
        profiles: Any | None = None,
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._repository = repository
        self._index_for = index_for
        #: Optional: the adaptive profile that grading writes back to.
        self._profiles = profiles

    # --- generation --------------------------------------------------------
    def generate(
        self,
        *,
        student_id: str,
        subject_id: str,
        count: int | None = None,
        material_id: str | None = None,
        types: Sequence[str] | None = None,
        focus: str | None = None,
    ) -> Quiz:
        """Generate and store a quiz for one subject the student owns.

        ``focus`` narrows what the questions are about, not how they are made:
        the same candidate chunks, the same validation and the same retry, with
        one more line in the prompt, and every question's topic set to the focus
        so answering moves mastery for that part.
        """
        focus = " ".join((focus or "").split())[:200] or None
        if self._repository.get_subject(student_id, subject_id) is None:
            raise SubjectNotFoundError()

        kinds = requested_kinds(self._settings, types)
        requested = self._settings.quiz_default_count if count is None else count
        if not 1 <= requested <= self._settings.quiz_max_count:
            raise InvalidRequestError(
                f"عدد الأسئلة يجب أن يكون بين 1 و{self._settings.quiz_max_count}."
            )

        index = self._index_for(student_id, subject_id)
        if index is None:
            raise InvalidRequestError(
                "لا توجد مواد مفهرسة في هذه المادة. ارفع ملف PDF أولًا ثم اطلب الاختبار."
            )

        candidates = self._candidates(index, material_id)
        if not candidates:
            # The file exists (an unknown id already failed above); it is simply
            # too thin to write a question from, which is a bad request, not a
            # missing file.
            raise InvalidRequestError(
                "لا توجد مقاطع كافية في هذا الملف لبناء اختبار. ارفع ملفًا يحتوي نصًا أطول."
            )

        questions = self._ask_for_questions(requested, candidates, kinds, focus)
        quiz = self._repository.create_quiz(student_id, subject_id=subject_id, questions=questions)
        self._repository.record_activity(
            student_id,
            subject_id=subject_id,
            kind="quiz",
            ref_id=quiz.id,
            text=(
                f"تم إنشاء اختبار من {len(questions)} "
                f"{arabic_count(len(questions), 'سؤال', 'سؤالان', 'أسئلة', 'سؤال')}."
            ),
        )
        return quiz

    def _language_for(self, passage: RetrievedPassage) -> str:
        return resolve_language(self._settings.quiz_language, passage.text)

    def _candidates(self, index: SubjectIndex, material_id: str | None) -> list[RetrievedPassage]:
        """Pick the chunks offered to the model as question sources."""
        settings = self._settings
        if material_id is not None:
            known = {chunk.material_id for chunk in index.chunks}
            if material_id not in known:
                raise MaterialNotFoundError()
        usable = [
            chunk
            for chunk in index.chunks
            if (material_id is None or chunk.material_id == material_id)
            and len(chunk.tokens) >= settings.quiz_min_chunk_words
        ]
        if not usable:
            return []
        limit = settings.quiz_candidate_chunks
        if len(usable) > limit:
            step = (len(usable) - 1) / (limit - 1)
            picked = {round(position * step) for position in range(limit)}
            usable = [usable[position] for position in sorted(picked)]
        # The quiz does not rank, so the retrieval scores are zero here.
        return [
            RetrievedPassage(
                chunk_id=chunk.chunk_id,
                material=chunk.material,
                page=chunk.page,
                heading=chunk.heading,
                text=chunk.text,
                dense_score=0.0,
                lexical_score=0.0,
                score=0.0,
                page_kind=chunk.page_kind,
            )
            for chunk in usable
        ]

    def _ask_for_questions(
        self,
        count: int,
        candidates: Sequence[RetrievedPassage],
        kinds: Sequence[str],
        focus: str | None = None,
    ) -> list[QuizQuestionInput]:
        """Ask the model for questions, validating and retrying once."""
        system_prompt = build_quiz_system_prompt(kinds)
        focus_line = (
            f"\n\nاكتب كل الأسئلة عن هذا الجزء فقط: «{focus}»، وموضوع كل سؤال هو هذا الجزء."
            if focus
            else ""
        )
        prompt = (
            build_quiz_user_prompt(count, candidates, kinds=kinds, language_for=self._language_for)
            + focus_line
        )
        problems: list[str] = []
        attempts = max(1, self._settings.quiz_max_attempts)
        for attempt in range(attempts):
            payload = self._llm.quiz(
                system_prompt=system_prompt,
                user_prompt=prompt,
                passages=candidates,
                count=count,
                kinds=kinds,
            )
            try:
                questions = validate_quiz_payload(payload, candidates, count, self._settings, kinds)
            except QuizValidationError as error:
                problems = error.problems
                if attempt + 1 < attempts:
                    prompt = (
                        build_quiz_retry_prompt(
                            count,
                            candidates,
                            problems,
                            kinds=kinds,
                            language_for=self._language_for,
                        )
                        + focus_line
                    )
                continue
            if focus:
                questions = [replace(question, topic=focus) for question in questions]
            return questions
        raise QuizGenerationError(
            "تعذّر إنشاء اختبار صالح من مواد هذه المادة الآن. "
            f"أسباب الرفض: {'; '.join(problems[:3])}"
        )

    # --- reading -----------------------------------------------------------
    def get(self, student_id: str, quiz_id: str) -> Quiz:
        """Load a stored quiz, answer key included (callers must not serialize it)."""
        quiz = self._repository.get_quiz(student_id, quiz_id)
        if quiz is None:
            raise QuizNotFoundError()
        return quiz

    def score(self, student_id: str, quiz_id: str) -> tuple[int, int, int]:
        """``(answered, correct, total)`` for a quiz."""
        return self._repository.quiz_score(student_id, quiz_id)

    def mastery(self, student_id: str, subject_id: str) -> list[Mastery]:
        """Stored mastery for every topic of a subject."""
        if self._repository.get_subject(student_id, subject_id) is None:
            raise SubjectNotFoundError()
        return self._repository.list_mastery(student_id, subject_id)

    # --- grading -----------------------------------------------------------
    def answer(
        self,
        *,
        student_id: str,
        quiz_id: str,
        question_id: str,
        chosen_index: int | None = None,
        answer_text: str | None = None,
    ) -> AnswerOutcome:
        """Grade one answer of any type, store it and move mastery for that topic."""
        quiz = self._repository.get_quiz(student_id, quiz_id)
        if quiz is None:
            raise QuizNotFoundError()
        question = next((item for item in quiz.questions if item.id == question_id), None)
        if question is None:
            raise QuestionNotFoundError()

        correct, correct_answer, justification = self._grade(
            student_id=student_id,
            question=question,
            chosen_index=chosen_index,
            answer_text=answer_text,
        )

        if not self._repository.record_answer(
            student_id,
            quiz_id=quiz_id,
            question_id=question_id,
            correct=correct,
            chosen_index=chosen_index,
            answer_text=(answer_text or "").strip(),
            kind=question.kind,
        ):
            raise ConflictError("تمت الإجابة على هذا السؤال بالفعل.")

        previous_row = self._repository.get_mastery(student_id, quiz.subject_id, question.topic)
        previous = previous_row.value if previous_row else self._settings.mastery_initial
        current = update_mastery(previous, correct=correct, alpha=self._settings.mastery_alpha)
        self._repository.upsert_mastery(
            student_id,
            subject_id=quiz.subject_id,
            topic=question.topic,
            value=current,
            correct=correct,
        )

        if self._profiles is not None:
            # The adaptive half of the profile: which explanation was used on this
            # topic, and whether the answer that followed was right. Only recorded
            # when a strategy was actually used, so the table never invents one.
            strategy_id = self._profiles.strategy_for(
                student_id=student_id, subject_id=quiz.subject_id, topic=question.topic
            )
            if strategy_id:
                self._profiles.record_answer(
                    student_id=student_id,
                    subject_id=quiz.subject_id,
                    topic=question.topic,
                    strategy_id=strategy_id,
                    correct=correct,
                )

        answered, correct_count, total = self._repository.quiz_score(student_id, quiz_id)
        return AnswerOutcome(
            question_id=question.id,
            correct=correct,
            correct_index=question.correct_index,
            explanation=question.explanation,
            quote=question.quote,
            material=question.material,
            page=question.page,
            chunk_id=question.chunk_id,
            topic=question.topic,
            answered=answered,
            correct_count=correct_count,
            total=total,
            mastery_previous=round(previous, 4),
            mastery_current=round(current, 4),
            mastery_label=mastery_label(current),
            kind=question.kind,
            correct_answer=correct_answer,
            justification=justification,
            page_kind=question.page_kind,
        )

    def _grade(
        self,
        *,
        student_id: str,
        question: QuizQuestion,
        chosen_index: int | None,
        answer_text: str | None,
    ) -> tuple[bool, str, str | None]:
        """Return ``(correct, correct_answer, justification)`` for one answer."""
        settings = self._settings

        if question.kind in CHOICE_KINDS:
            if chosen_index is None:
                raise InvalidRequestError("هذا السؤال يحتاج رقم الخيار المختار.")
            if not 0 <= chosen_index < len(question.options):
                raise InvalidRequestError("رقم الخيار خارج نطاق خيارات السؤال.")
            return (
                chosen_index == question.correct_index,
                question.options[question.correct_index],
                None,
            )

        text = (answer_text or "").strip()
        if not text:
            raise InvalidRequestError("هذا السؤال يحتاج إجابة مكتوبة.")

        if question.kind == "fill_blank":
            correct = blank_is_correct(
                text,
                reference=question.reference,
                accepted=question.accepted,
                fold_hamza=settings.normalize_hamza,
                fold_taa_marbuta=settings.normalize_taa_marbuta,
            )
            return correct, question.reference, None

        # short_answer: the model grades against the passage with the rubric.
        passage_text = self._passage_text(student_id, question)
        verdict = self._llm.grade_answer(
            question=question.question,
            answer=text,
            passage=passage_text,
            rubric=question.rubric or question.explanation,
            reference=question.reference,
            language=question.language,
        )
        return (
            bool(verdict.get("correct")),
            question.reference,
            str(verdict.get("justification") or ""),
        )

    def _passage_text(self, student_id: str, question: QuizQuestion) -> str:
        """The source chunk's text, or the verbatim quote as a fallback."""
        try:
            index = self._index_for(student_id, self._subject_of(student_id, question))
        except Exception:  # pragma: no cover - defensive
            index = None
        if index is not None:
            for chunk in index.chunks:
                if chunk.chunk_id == question.chunk_id:
                    return chunk.text
        return question.quote

    def _subject_of(self, student_id: str, question: QuizQuestion) -> str:
        quiz = self._repository.get_quiz(student_id, question.quiz_id)
        return quiz.subject_id if quiz else ""


def validate_quiz_payload(
    payload: Mapping[str, Any],
    candidates: Sequence[RetrievedPassage],
    count: int,
    settings: Settings,
    kinds: Sequence[str] | None = None,
) -> list[QuizQuestionInput]:
    """Validate the model's quiz and map every question onto its source chunk."""
    problems: list[str] = []
    if not isinstance(payload, Mapping):
        raise QuizValidationError(["الرد ليس كائن JSON"])
    raw_questions = payload.get("questions")
    if not isinstance(raw_questions, list):
        raise QuizValidationError(["لا يوجد حقل questions كقائمة"])
    if len(raw_questions) != count:
        problems.append(f"عدد الأسئلة {len(raw_questions)} والمطلوب {count}")

    allowed = tuple(kinds) if kinds else KINDS
    by_id = {candidate.chunk_id: candidate for candidate in candidates}
    seen_questions: set[str] = set()
    validated: list[QuizQuestionInput] = []

    for position, raw in enumerate(raw_questions, start=1):
        label = f"السؤال {position}"
        if not isinstance(raw, Mapping):
            problems.append(f"{label}: ليس كائن JSON")
            continue
        missing = [key for key in _REQUIRED_KEYS if key not in raw]
        if missing:
            problems.append(f"{label}: حقول ناقصة {', '.join(missing)}")
            continue

        kind = str(raw.get("type") or raw.get("kind") or "mcq").strip().lower()
        if kind not in KINDS:
            problems.append(f"{label}: نوع غير معروف {kind}")
            continue
        if kind not in allowed:
            problems.append(f"{label}: النوع {kind} غير مطلوب في هذا الاختبار")
            continue

        chunk_id = str(raw["chunk_id"]).strip()
        passage = by_id.get(chunk_id)
        if passage is None:
            problems.append(f"{label}: chunk_id غير موجود في المقاطع المعطاة")
            continue

        question_text = str(raw["question"]).strip()
        if not question_text:
            problems.append(f"{label}: نص السؤال فارغ")
            continue
        question_key = normalize_arabic(question_text)
        if question_key in seen_questions:
            problems.append(f"{label}: السؤال مكرر")
            continue

        explanation = str(raw["explanation"]).strip()
        if not explanation:
            problems.append(f"{label}: الشرح فارغ")
            continue

        quote = locate_quote(
            passage.text,
            str(raw["quote"]),
            fold_hamza=settings.normalize_hamza,
            fold_taa_marbuta=settings.normalize_taa_marbuta,
        )
        if quote is None:
            problems.append(f"{label}: الاقتباس غير موجود حرفيًا في المقطع")
            continue

        language = resolve_language(settings.quiz_language, passage.text)
        common = dict(
            question=question_text,
            explanation=explanation,
            quote=quote,
            material=passage.material,
            page=passage.page,
            chunk_id=passage.chunk_id,
            topic=(passage.heading or passage.material).strip(),
            kind=kind,
            language=language,
            page_kind=passage.page_kind,
        )

        if kind == "mcq":
            options_raw = raw.get("options")
            if not isinstance(options_raw, list) or len(options_raw) != 4:
                problems.append(f"{label}: يجب أن يكون هناك أربعة خيارات")
                continue
            options = [str(option).strip() for option in options_raw]
            if any(not option for option in options):
                problems.append(f"{label}: يوجد خيار فارغ")
                continue
            if len({normalize_arabic(option) for option in options}) != 4:
                problems.append(f"{label}: الخيارات غير مختلفة")
                continue
            correct_index = raw.get("correct_index")
            if isinstance(correct_index, bool) or not isinstance(correct_index, int):
                problems.append(f"{label}: correct_index يجب أن يكون عددًا صحيحًا")
                continue
            if not 0 <= correct_index < 4:
                problems.append(f"{label}: correct_index خارج النطاق")
                continue
            validated.append(
                QuizQuestionInput(options=tuple(options), correct_index=correct_index, **common)
            )

        elif kind == "true_false":
            answer = raw.get("answer")
            if not isinstance(answer, bool):
                problems.append(f"{label}: true_false يحتاج answer بقيمة true أو false")
                continue
            labels = true_false_labels(language)
            validated.append(
                QuizQuestionInput(
                    options=labels,
                    correct_index=0 if answer else 1,
                    correct_bool=answer,
                    **common,
                )
            )

        elif kind == "fill_blank":
            if not has_blank_marker(question_text):
                problems.append(f"{label}: fill_blank يحتاج فراغًا (____) في نص السؤال")
                continue
            term = str(raw.get("answer") or raw.get("reference") or "").strip()
            if not term:
                problems.append(f"{label}: fill_blank يحتاج answer هو المصطلح المحذوف")
                continue
            if not term_appears(term, passage.text):
                problems.append(f"{label}: المصطلح المحذوف غير موجود في المقطع")
                continue
            raw_accepted = raw.get("accepted") or []
            if not isinstance(raw_accepted, list):
                problems.append(f"{label}: accepted يجب أن تكون قائمة")
                continue
            # Alternatives are kept only when they really occur in the passage.
            accepted = tuple(
                str(item).strip()
                for item in raw_accepted[:4]
                if str(item).strip() and term_appears(str(item), passage.text)
            )
            validated.append(
                QuizQuestionInput(
                    options=(),
                    correct_index=-1,
                    accepted=accepted,
                    reference=term,
                    **common,
                )
            )

        else:  # short_answer
            reference = str(raw.get("answer") or raw.get("reference") or "").strip()
            if not reference:
                problems.append(f"{label}: short_answer يحتاج answer مرجعية")
                continue
            rubric = str(raw.get("rubric") or "").strip()
            if not rubric:
                problems.append(f"{label}: short_answer يحتاج rubric تحدد الإجابة الصحيحة")
                continue
            validated.append(
                QuizQuestionInput(
                    options=(),
                    correct_index=-1,
                    reference=reference,
                    rubric=rubric,
                    **common,
                )
            )

        seen_questions.add(question_key)

    if problems:
        raise QuizValidationError(problems)

    if len(allowed) > 1 and count >= len(allowed):
        produced = {item.kind for item in validated}
        missing_kinds = [kind for kind in allowed if kind not in produced]
        if missing_kinds:
            raise QuizValidationError([f"لم يظهر نوع مطلوب: {', '.join(missing_kinds)}"])

    return validated


def public_question(question: QuizQuestion) -> dict[str, Any]:
    """The student-facing view of a question: no answer, no explanation."""
    return {
        "id": question.id,
        "ordinal": question.ordinal,
        "type": question.kind,
        "question": question.question,
        "options": list(question.options),
        "topic": question.topic,
        "material": question.material,
        "page": question.page,
        "chunk_id": question.chunk_id,
        "language": question.language,
        "page_kind": question.page_kind,
    }
