"""The explanation layer over HTTP: one question, one grounded answer.

The answer carries its sources, so a client can show the page and the quoted
sentence instead of asking the student to trust a paragraph of prose.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    AgentAnswerView,
    AgentChatRequest,
    AgentPartView,
    AgentSourceView,
    ErrorResponse,
    StrategyStepView,
)
from app.context import AppContext
from app.core.errors import InvalidRequestError, SubjectNotFoundError
from app.core.teaching import STRATEGY_IDS
from app.storage.students import Student

router = APIRouter(prefix="/api", tags=["agent"], responses=UNAUTHORIZED_RESPONSE)

ERROR_RESPONSES = {
    404: {"model": ErrorResponse, "description": "المادة غير موجودة"},
    429: {"model": ErrorResponse, "description": "تجاوز حد الطلبات على خدمة الإجابة"},
    502: {"model": ErrorResponse, "description": "خطأ من خدمة الإجابة"},
    503: {"model": ErrorResponse, "description": "مفتاح GROQ_API_KEY غير مهيأ"},
}


@router.post(
    "/agent/chat",
    response_model=AgentAnswerView,
    summary="اسأل المدرّس الذكي عن مادتك",
    responses=ERROR_RESPONSES,
)
def chat(
    payload: AgentChatRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> AgentAnswerView:
    """Explain from this student's own material, following a teaching strategy.

    The subject must be one the student owns: a subject id from another account
    is a 404, exactly as if it did not exist.
    """
    if context.repository.get_subject(student.id, payload.subject_id) is None:
        raise SubjectNotFoundError()
    if payload.strategy_id is not None and payload.strategy_id not in STRATEGY_IDS:
        raise InvalidRequestError("طريقة الشرح دي مش موجودة.")

    agent = context.teaching_agent(student_id=student.id, subject_id=payload.subject_id)
    answer = agent.respond(
        message=payload.message,
        history=[message.model_dump() for message in payload.history],
        strategy_id=payload.strategy_id,
    )
    return AgentAnswerView(
        answer=answer.answer,
        sources=[
            AgentSourceView(
                source_id=source.source_id,
                material=source.material,
                page=source.page,
                text_quality=source.text_quality,
                page_kind=source.page_kind,
                start=source.span[0],
                end=source.span[1],
                quote=source.quote,
            )
            for source in answer.sources
        ],
        strategy_id=answer.strategy_id,
        strategy_name=answer.strategy_name,
        strategy_family=answer.strategy_family,
        strategy_family_label=answer.strategy_family_label,
        strategy_reason=answer.strategy_reason,
        plan=[StrategyStepView(**step) for step in answer.plan],
        structure=answer.structure,
        structure_missing=answer.structure_missing,
        unsourced_numbers=answer.unsourced_numbers,
        steps=answer.steps,
        language=answer.language,
        parts=[AgentPartView(**part) for part in answer.parts],
        alternative_strategy_id=answer.alternative_strategy_id,
    )
