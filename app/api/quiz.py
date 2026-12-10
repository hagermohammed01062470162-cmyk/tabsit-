"""Quiz endpoints: generate, read, answer, and read mastery."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    ErrorResponse,
    MasteryDeltaView,
    MasteryHistoryPoint,
    MasteryHistoryResponse,
    MasteryResetRequest,
    MasteryView,
    QuizAnswerRequest,
    QuizAnswerResponse,
    QuizGenerateRequest,
    QuizQuestionView,
    QuizScoreView,
    QuizView,
)
from app.context import AppContext
from app.core import zones
from app.core.errors import SubjectNotFoundError
from app.core.mastery import mastery_label
from app.services.quiz import public_question
from app.storage.students import Student

router = APIRouter(tags=["quiz"], responses=UNAUTHORIZED_RESPONSE)

ERROR_RESPONSES = {
    404: {"model": ErrorResponse, "description": "المادة أو الاختبار أو السؤال غير موجود"},
    409: {"model": ErrorResponse, "description": "تمت الإجابة على هذا السؤال بالفعل"},
    502: {"model": ErrorResponse, "description": "تعذّر إنشاء اختبار صالح"},
    503: {"model": ErrorResponse, "description": "مفتاح GROQ_API_KEY غير مهيأ"},
}


def _view(quiz, answered: int) -> QuizView:
    return QuizView(
        id=quiz.id,
        subject_id=quiz.subject_id,
        created_at=quiz.created_at,
        question_count=len(quiz.questions),
        answered_count=answered,
        questions=[QuizQuestionView(**public_question(item)) for item in quiz.questions],
    )


@router.post(
    "/api/subjects/{subject_id}/quiz",
    response_model=QuizView,
    status_code=status.HTTP_201_CREATED,
    summary="أنشئ اختبارًا من مواد مادة",
    responses=ERROR_RESPONSES,
)
def generate_quiz(
    subject_id: str,
    payload: QuizGenerateRequest | None = None,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> QuizView:
    """Generate a quiz from this subject's own material only."""
    request = payload or QuizGenerateRequest()
    service = context.quiz_service()
    quiz = service.generate(
        student_id=student.id,
        subject_id=subject_id,
        count=request.count,
        material_id=request.material_id,
        types=request.types,
        focus=request.focus,
    )
    return _view(quiz, answered=0)


@router.get(
    "/api/quiz/{quiz_id}",
    response_model=QuizView,
    summary="اقرأ اختبارًا بدون الإجابات",
    responses=ERROR_RESPONSES,
)
def get_quiz(
    quiz_id: str,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> QuizView:
    """Return the quiz as the student sees it: no correct answers, no explanations."""
    service = context.quiz_service()
    quiz = service.get(student.id, quiz_id)
    answered, _, _ = service.score(student.id, quiz_id)
    return _view(quiz, answered=answered)


@router.post(
    "/api/quiz/{quiz_id}/answer",
    response_model=QuizAnswerResponse,
    summary="أجب عن سؤال واحصل على التصحيح",
    responses=ERROR_RESPONSES,
)
def answer_question(
    quiz_id: str,
    payload: QuizAnswerRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> QuizAnswerResponse:
    """Grade one answer, then return the right answer, the explanation and the quote."""
    outcome = context.quiz_service().answer(
        student_id=student.id,
        quiz_id=quiz_id,
        question_id=payload.question_id,
        chosen_index=payload.chosen_index,
        answer_text=payload.answer_text,
    )
    return QuizAnswerResponse(
        question_id=outcome.question_id,
        kind=outcome.kind,
        correct=outcome.correct,
        correct_index=outcome.correct_index,
        correct_answer=outcome.correct_answer,
        justification=outcome.justification,
        explanation=outcome.explanation,
        quote=outcome.quote,
        material=outcome.material,
        page=outcome.page,
        chunk_id=outcome.chunk_id,
        topic=outcome.topic,
        page_kind=outcome.page_kind,
        score=QuizScoreView(
            answered=outcome.answered, correct=outcome.correct_count, total=outcome.total
        ),
        mastery=MasteryDeltaView(
            topic=outcome.topic,
            previous=outcome.mastery_previous,
            current=outcome.mastery_current,
            label=outcome.mastery_label,
        ),
    )


@router.get(
    "/api/subjects/{subject_id}/mastery",
    response_model=list[MasteryView],
    summary="اقرأ مستوى الإتقان لكل موضوع",
    responses={404: {"model": ErrorResponse, "description": "المادة غير موجودة"}},
)
def list_mastery(
    subject_id: str,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> list[MasteryView]:
    """Stored mastery per topic, strongest first. A simplified estimate, not a grade."""
    return [
        MasteryView(
            topic=row.topic,
            value=round(row.value, 4),
            label=mastery_label(row.value),
            attempts=row.attempts,
            correct=row.correct,
            updated_at=row.updated_at,
        )
        for row in context.quiz_service().mastery(student.id, subject_id)
    ]


#: The longest stretch the progress chart reads, in days.
MAX_HISTORY_DAYS = 365


@router.get(
    "/api/subjects/{subject_id}/mastery/history",
    response_model=MasteryHistoryResponse,
    summary="ما أجبت عنه يومًا بيوم",
    responses={404: {"model": ErrorResponse, "description": "المادة غير موجودة"}},
)
def mastery_history(
    subject_id: str,
    days: int = Query(default=90, ge=1, description="كم يومًا إلى الوراء (حتى 365)"),
    topic: str | None = Query(default=None, max_length=200),
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> MasteryHistoryResponse:
    """Per day: how many answers were graded and how many were right.

    Read from the graded answers themselves, which are the record; days are the
    student's own days. ``days`` is capped at 365.
    """
    if context.repository.get_subject(student.id, subject_id) is None:
        raise SubjectNotFoundError()
    span = min(days, MAX_HISTORY_DAYS)
    zone = zones.resolve(student.timezone or zones.DEFAULT_ZONE)
    offset = datetime.now(zone).utcoffset() or timedelta(0)
    since = (datetime.now(timezone.utc) - timedelta(days=span)).isoformat(timespec="seconds")
    rows = context.repository.mastery_history(
        student.id,
        subject_id,
        since=since,
        offset_minutes=int(offset.total_seconds() // 60),
        topic=topic,
    )
    return MasteryHistoryResponse(
        subject_id=subject_id,
        points=[
            MasteryHistoryPoint(
                date=row.date,
                answered=row.answered,
                correct=row.correct,
                accuracy=round(row.correct / row.answered, 4) if row.answered else 0.0,
            )
            for row in rows
        ],
    )


@router.post(
    "/api/subjects/{subject_id}/mastery/reset",
    response_model=list[MasteryView],
    summary="صفّر الإتقان لموضوع أو لمادة كاملة",
    responses={404: {"model": ErrorResponse, "description": "المادة غير موجودة"}},
)
def reset_mastery(
    payload: MasteryResetRequest,
    subject_id: str,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> list[MasteryView]:
    """Forget the mastery estimate for one topic, or for the whole subject.

    The graded answers stay (they are the history the progress chart draws), and
    so does the learning profile (which explanation worked is a different claim).
    Returns the subject's mastery as it now stands.
    """
    if context.repository.get_subject(student.id, subject_id) is None:
        raise SubjectNotFoundError()
    context.repository.delete_mastery(student.id, subject_id, payload.topic)
    return list_mastery(subject_id, student=student, context=context)


# --- Which explanation works: the strategy comparison -------------------------


@router.get(
    "/api/learning-profile/strategies",
    summary="مقارنة طرق الشرح: أي طريقة نجحت فعلاً",
)
def strategy_comparison(
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> dict:
    """Per subject, every strategy with the accuracy the selector would read.

    A subject's own answers decide a strategy once the subject has measured it
    enough; until then the whole account's figure is used, and the row says so.
    """
    from app.core.teaching import get_strategy, primary_strategy
    from app.storage.profiles import MIN_SUBJECT_ATTEMPTS

    def describe(strategy_id: str) -> tuple[str, str, str]:
        """Name, family and purpose for a strategy id, tolerating a retired one."""
        try:
            strategy = get_strategy(strategy_id)
        except KeyError:
            return strategy_id, "", ""
        return strategy.name, strategy.family, strategy.purpose

    subjects = []
    for subject in context.repository.list_subjects(student.id):
        own = context.profiles.strategy_performance(
            student_id=student.id, subject_id=subject.id
        )
        merged = context.profiles.performance_for(
            student_id=student.id, subject_id=subject.id
        )
        if not merged:
            continue
        # A subject that has measured anything is described by its own numbers
        # only; the student-wide figure is shown only until it has any.
        measured_here = any(
            bucket["attempts"] >= MIN_SUBJECT_ATTEMPTS for bucket in own.values()
        )
        shown = own if measured_here else merged
        rows = []
        for strategy_id, bucket in shown.items():
            name, family, purpose = describe(strategy_id)
            rows.append(
                {
                    "strategy_id": strategy_id,
                    "name": name,
                    "family": family,
                    "purpose": purpose,
                    "exposures": bucket["exposures"],
                    "attempts": bucket["attempts"],
                    "correct": bucket["correct"],
                    "accuracy": bucket["accuracy"],
                    # "subject" means these are this subject's own answers;
                    # "account" means the subject has not measured it yet and the
                    # student-wide figure is standing in.
                    "scope": "subject" if measured_here else "account",
                }
            )
        rows.sort(key=lambda row: (row["attempts"] == 0, -row["accuracy"], -row["attempts"]))
        strategy, reason = primary_strategy(performance=merged)
        subjects.append(
            {
                "subject_id": subject.id,
                "name": subject.name,
                "strategies": rows,
                "chosen": {"strategy_id": strategy.id, "name": strategy.name, "reason": reason},
            }
        )

    return {"subjects": subjects}
