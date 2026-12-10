"""Recent activity feed, built from real asks and generated quizzes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.api.deps import current_student, get_context
from app.api.schemas import UNAUTHORIZED_RESPONSE, ActivityView
from app.context import AppContext
from app.storage.students import Student

router = APIRouter(prefix="/api", tags=["activity"], responses=UNAUTHORIZED_RESPONSE)


@router.get("/activity", response_model=list[ActivityView], summary="آخر النشاط")
def list_activity(
    limit: int = Query(default=20, ge=1, le=100),
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> list[ActivityView]:
    """Newest first: this student's questions, quizzes and planner changes."""
    return [
        ActivityView(
            id=event.id,
            type=event.type,
            text=event.text,
            at=event.at,
            subject=event.subject,
            action=event.action,
        )
        for event in context.repository.list_activity(student.id, limit)
    ]
