"""The explicit outside-your-material endpoint.

Deliberately a **separate** endpoint rather than a flag on ``/api/ask``: the two
answers have different shapes, different trust levels and different rules, and
nothing in the code should be able to turn one into the other by accident. This
one never returns a page number or a chunk id, never touches mastery, and never
appears in the activity feed as a grounded answer.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    ExternalAnswerResponse,
    ExternalAskRequest,
    ExternalSource,
)
from app.context import AppContext
from app.core.errors import SubjectNotFoundError
from app.storage.students import Student

router = APIRouter(tags=["ask"], responses=UNAUTHORIZED_RESPONSE)


@router.post(
    "/api/ask/external",
    response_model=ExternalAnswerResponse,
    summary="بحث خارج موادك (بطلب صريح)",
)
def ask_external(
    request: ExternalAskRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> ExternalAnswerResponse:
    """Answer from the web, after the student asked to look outside their material."""
    if context.repository.get_subject(student.id, request.subject_id) is None:
        raise SubjectNotFoundError()

    answer = context.external_service().ask(question=request.question)
    return ExternalAnswerResponse(
        outside_material=True,
        answer=answer.answer,
        sources=[ExternalSource(title=source.title, url=source.url) for source in answer.sources],
        refused=answer.refused,
        reason=answer.reason,
        provider=answer.provider,
    )
