"""The activity feed: every question asked, quiz generated and planner change.

The list can be searched and filtered, one line can be opened to show what it
showed then, and one line can be deleted. Deleting a line removes the line only:
the quiz or the material behind it stays.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import current_student, get_context
from app.api.schemas import UNAUTHORIZED_RESPONSE, ActivityDetailView, ActivityView, ErrorResponse
from app.context import AppContext
from app.core import zones
from app.core.errors import ActivityNotFoundError
from app.storage.students import Student

router = APIRouter(prefix="/api", tags=["activity"], responses=UNAUTHORIZED_RESPONSE)


NOT_FOUND = {404: {"model": ErrorResponse, "description": "السطر غير موجود"}}


def _utc_start_of(day: date, zone_name: str) -> str:
    """Midnight of ``day`` in the student's zone, as the UTC instant rows store."""
    local = datetime.combine(day, time.min, tzinfo=zones.resolve(zone_name))
    return local.astimezone(timezone.utc).isoformat(timespec="seconds")


def _view(event) -> ActivityView:
    return ActivityView(
        id=event.id,
        type=event.type,
        text=event.text,
        at=event.at,
        subject=event.subject,
        action=event.action,
        subject_id=event.subject_id,
    )


@router.get("/activity", response_model=list[ActivityView], summary="آخر النشاط")
def list_activity(
    limit: int = Query(default=50, ge=1, le=200),
    q: str | None = Query(default=None, max_length=200, description="بحث في نص السطر"),
    kind: Literal["ask", "quiz", "planner"] | None = Query(default=None),
    subject_id: str | None = Query(default=None, max_length=64),
    since: date | None = Query(default=None, description="من هذا اليوم (شاملًا)"),
    until: date | None = Query(default=None, description="حتى هذا اليوم (شاملًا)"),
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> list[ActivityView]:
    """Newest first: this student's questions, quizzes and planner changes.

    Every filter is optional and they combine. ``q`` is matched after the same
    Arabic normalization retrieval uses. ``since`` and ``until`` are days in the
    student's own time zone, both included. With no parameter the list is what
    it always was, newest first.
    """
    zone = student.timezone or zones.DEFAULT_ZONE
    events = context.repository.list_activity(
        student.id,
        limit,
        q=q,
        kind=kind,
        subject_id=subject_id,
        since=_utc_start_of(since, zone) if since else None,
        until=_utc_start_of(until + timedelta(days=1), zone) if until else None,
    )
    return [_view(event) for event in events]


@router.get(
    "/activity/{event_id}",
    response_model=ActivityDetailView,
    summary="افتح سطرًا من السجل",
    responses=NOT_FOUND,
)
def read_activity(
    event_id: str,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> ActivityDetailView:
    """One line with what it showed: a question's answer and quotes as they were,
    or a quiz's score and topics as they are now."""
    event = context.repository.get_activity(student.id, event_id)
    if event is None:
        raise ActivityNotFoundError()
    detail = dict(event.detail)
    if event.type == "quiz" and event.ref_id:
        quiz = context.repository.get_quiz(student.id, event.ref_id)
        detail = {"quiz_id": event.ref_id, "quiz_exists": quiz is not None}
        if quiz is not None:
            answered, correct, total = context.repository.quiz_score(student.id, quiz.id)
            detail.update(
                question_count=total,
                answered=answered,
                correct=correct,
                topics=list(dict.fromkeys(question.topic for question in quiz.questions)),
            )
    return ActivityDetailView(**_view(event).model_dump(), detail=detail)


@router.delete(
    "/activity/{event_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="احذف سطرًا من السجل",
    responses=NOT_FOUND,
)
def delete_activity(
    event_id: str,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> Response:
    """Remove one history line. The quiz or material behind it is not touched."""
    if not context.repository.delete_activity(student.id, event_id):
        raise ActivityNotFoundError()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
