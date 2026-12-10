"""Quiz endpoints: generate, read, answer, and read mastery."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    ErrorResponse,
    MasteryDeltaView,
    MasteryView,
    QuizAnswerRequest,
    QuizAnswerResponse,
    QuizGenerateRequest,
    QuizQuestionView,
    QuizScoreView,
    QuizView,
)
from app.context import AppContext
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
