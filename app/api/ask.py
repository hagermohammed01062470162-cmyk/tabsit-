"""Question answering endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    AnswerNotice,
    AskRequest,
    AskResponse,
    CitationResponse,
    ErrorResponse,
)
from app.context import AppContext
from app.core.prompts import UNVERIFIED_ANSWER_MESSAGE
from app.services.qa import UNVERIFIED_CODE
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
        citations=[
            CitationResponse(
                material=citation.material,
                page=citation.page,
                chunk_id=citation.chunk_id,
                quote=citation.quote,
                score=citation.score,
                text_quality=citation.text_quality,
            )
            for citation in result.citations
        ],
        latency_ms=result.latency_ms,
        llm_called=result.llm_called,
        model=result.model,
        verified=result.verified,
        notice=(
            None
            if result.verified
            else AnswerNotice(
                code=UNVERIFIED_CODE,
                message=UNVERIFIED_ANSWER_MESSAGE,
                numbers=list(result.unsourced),
            )
        ),
    )
