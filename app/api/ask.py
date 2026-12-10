"""Question answering endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    AnswerNotice,
    AskAllAnswer,
    AskAllRequest,
    AskAllResponse,
    AskRequest,
    AskResponse,
    CitationResponse,
    ErrorResponse,
)
from app.context import AppContext
from app.core.errors import SubjectNotFoundError
from app.core.prompts import UNVERIFIED_ANSWER_MESSAGE
from app.services.qa import UNVERIFIED_CODE, Answer, answer_detail
from app.storage.students import Student

router = APIRouter(prefix="/api", tags=["ask"], responses=UNAUTHORIZED_RESPONSE)


ERROR_RESPONSES = {
    404: {"model": ErrorResponse, "description": "المادة غير موجودة"},
    429: {"model": ErrorResponse, "description": "تجاوز حد الطلبات على خدمة الإجابة"},
    502: {"model": ErrorResponse, "description": "خطأ من خدمة الإجابة"},
    503: {"model": ErrorResponse, "description": "مفتاح GROQ_API_KEY غير مهيأ"},
}


@router.post(
    "/ask",
    response_model=AskResponse,
    summary="اسأل عن مواد مادة معيّنة",
    responses=ERROR_RESPONSES,
)
def ask(
    payload: AskRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> AskResponse:
    """Answer from the subject's own material, with page-level citations."""
    subject = context.repository.get_subject(student.id, payload.subject_id)
    if subject is None:
        raise SubjectNotFoundError()
    result = context.qa_service().ask(
        student_id=student.id,
        subject_id=payload.subject_id,
        question=payload.question,
        top_k=payload.top_k,
    )
    return AskResponse(
        external_available=context.external_search_available,
        answer=result.answer,
        found=result.found,
        citations=_citations(result),
        latency_ms=result.latency_ms,
        llm_called=result.llm_called,
        model=result.model,
        verified=result.verified,
        notice=_notice(result),
        subject_name=subject.name,
    )


#: How many subjects one question is asked in. They run one after another,
#: because the model's free tier limits requests per minute.
MAX_SUBJECTS_PER_QUESTION = 12


@router.post(
    "/ask/all",
    response_model=AskAllResponse,
    summary="اسأل في كل موادك مرة واحدة",
    responses={key: value for key, value in ERROR_RESPONSES.items() if key != 404},
)
def ask_all(
    payload: AskAllRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> AskAllResponse:
    """Ask one question in every subject the student owns, one subject at a time.

    Each subject answers exactly as ``/api/ask`` would, refusal included, so the
    student sees where the answer is and where it is not. The first 12 subjects
    are searched; the names of the rest are returned. One history line is
    written for the whole question.
    """
    subjects = context.repository.list_subjects(student.id)
    searched = subjects[:MAX_SUBJECTS_PER_QUESTION]
    service = context.qa_service()
    answers: list[AskAllAnswer] = []
    kept: list[dict] = []
    for subject in searched:
        result = service.ask(
            student_id=student.id,
            subject_id=subject.id,
            question=payload.question,
            record_activity=False,
        )
        answers.append(
            AskAllAnswer(
                subject_id=subject.id,
                subject_name=subject.name,
                found=result.found,
                answer=result.answer,
                citations=_citations(result),
                notice=_notice(result),
            )
        )
        kept.append({"subject_name": subject.name, **answer_detail(result)})
    found_any = any(item.found for item in answers)
    context.repository.record_activity(
        student.id,
        subject_id=None,
        kind="ask",
        text=payload.question,
        detail={"found": found_any, "answers": kept},
    )
    return AskAllResponse(
        question=payload.question,
        answers=answers,
        found_any=found_any,
        external_available=(not found_any) and context.external_search_available,
        omitted_subjects=[subject.name for subject in subjects[MAX_SUBJECTS_PER_QUESTION:]],
    )


def _citations(result: Answer) -> list[CitationResponse]:
    return [
        CitationResponse(
            material=citation.material,
            page=citation.page,
            chunk_id=citation.chunk_id,
            quote=citation.quote,
            score=citation.score,
            text_quality=citation.text_quality,
            page_kind=citation.page_kind,
        )
        for citation in result.citations
    ]


def _notice(result: Answer) -> AnswerNotice | None:
    if result.verified:
        return None
    return AnswerNotice(
        code=UNVERIFIED_CODE,
        message=UNVERIFIED_ANSWER_MESSAGE,
        numbers=list(result.unsourced),
    )
