"""The study planner, scoped to the signed-in student.

The planner is a service, not a file: a plan is a real proposal with an id, and
approval is a real state change. Every route below works on the student in the
session; there is no id in the path, so there is no id to guess.

The endpoints are the ones the product needs and no more: read the plan, add the
work that feeds it, propose, approve, reject, and record progress. Everything the
deterministic engine can also do for the agent (moving a session, labeling exam
preparation, recovering a missed session) is reachable through the agent's tool,
which is where those requests come from.
"""

from __future__ import annotations

from typing import Any, Mapping

from fastapi import APIRouter, Depends, status

from app.api.deps import current_student, get_context
from app.api.schemas import (
    UNAUTHORIZED_RESPONSE,
    ErrorResponse,
    PlannerApproveRequest,
    PlannerAvailabilityResponse,
    PlannerAvailabilityUpdate,
    PlannerCompleteRequest,
    PlannerCompleteResponse,
    PlannerDecisionResponse,
    PlannerExamCreate,
    PlannerExamView,
    PlannerPreferencesResponse,
    PlannerPreferencesUpdate,
    PlannerProposalResponse,
    PlannerProposalView,
    PlannerProposeRequest,
    PlannerRejectRequest,
    PlannerScheduleResponse,
    PlannerSessionView,
    PlannerStateView,
    PlannerTaskCreate,
    PlannerTaskView,
    PlannerUnscheduledView,
)
from app.context import AppContext
from app.storage.students import Student

router = APIRouter(prefix="/api/planner", tags=["planner"], responses=UNAUTHORIZED_RESPONSE)

ERROR_RESPONSES = {
    400: {"model": ErrorResponse, "description": "بيانات الخطة غير صحيحة"},
    409: {"model": ErrorResponse, "description": "لا يوجد اقتراح مطابق أو انتهت صلاحيته"},
}


# --- views -----------------------------------------------------------------


def _task_view(item: Mapping[str, Any]) -> PlannerTaskView:
    return PlannerTaskView(
        id=item["id"],
        title=item["title"],
        task_type=item.get("task_type", "assignment"),
        deadline=item["deadline"],
        duration_minutes=int(item["duration_minutes"]),
        completed_minutes=int(item.get("completed_minutes", 0)),
        priority=item["priority"],
        status=item["status"],
        notes=item.get("notes", ""),
    )


def _exam_view(item: Mapping[str, Any]) -> PlannerExamView:
    return PlannerExamView(
        id=item["id"],
        title=item["title"],
        exam_at=item["exam_at"],
        exam_duration_minutes=int(item.get("exam_duration_minutes", 60)),
        preparation_minutes=int(item["preparation_minutes"]),
        completed_preparation_minutes=int(item.get("completed_preparation_minutes", 0)),
        topics=list(item.get("topics") or []),
        priority=item["priority"],
        notes=item.get("notes", ""),
    )


def _session_view(item: Mapping[str, Any]) -> PlannerSessionView:
    return PlannerSessionView(
        id=item["id"],
        item_id=item["item_id"],
        title=item["title"],
        kind=item["kind"],
        start=item["start"],
        end=item["end"],
        date=item["date"],
        weekday=item["weekday"],
        start_time=item["start_time"],
        end_time=item["end_time"],
        duration_minutes=int(item["duration_minutes"]),
        status=item["status"],
        priority=item["priority"],
        topics=list(item.get("topics") or []),
        topic=item.get("topic"),
    )


def _proposal_view(proposal: Mapping[str, Any]) -> PlannerProposalView:
    return PlannerProposalView(
        id=proposal["id"],
        created_at=proposal["created_at"],
        feasible=bool(proposal.get("feasible", True)),
        sessions=[_session_view(session) for session in proposal.get("sessions") or []],
        unscheduled=[
            PlannerUnscheduledView(
                item_id=item["item_id"],
                title=item["title"],
                remaining_minutes=int(item["remaining_minutes"]),
                deadline=item["deadline"],
                priority=item["priority"],
            )
            for item in proposal.get("unscheduled") or []
        ],
    )


def _state_view(student_id: str, data: Mapping[str, Any]) -> PlannerStateView:
    pending = data.get("pending_proposal")
    return PlannerStateView(
        student_id=student_id,
        tasks=[_task_view(task) for task in data.get("tasks") or []],
        exams=[_exam_view(exam) for exam in data.get("exams") or []],
        availability={
            day: [dict(interval) for interval in intervals]
            for day, intervals in (data.get("availability") or {}).items()
        },
        preferences={key: int(value) for key, value in (data.get("preferences") or {}).items()},
        approved_schedule=[
            _session_view(session) for session in data.get("approved_schedule") or []
        ],
        pending_proposal=_proposal_view(pending) if pending else None,
    )


# --- the plan --------------------------------------------------------------


@router.get(
    "",
    response_model=PlannerStateView,
    summary="اقرأ خطة الطالب كاملة",
    responses=ERROR_RESPONSES,
)
def read_planner(
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> PlannerStateView:
    """Tasks, exams, availability, preferences, the approved schedule and any pending proposal."""
    return _state_view(student.id, context.planner.state(student_id=student.id))


@router.post(
    "/propose",
    response_model=PlannerProposalResponse,
    summary="أنشئ اقتراح جدول",
    responses=ERROR_RESPONSES,
)
def propose_schedule(
    payload: PlannerProposeRequest | None = None,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> PlannerProposalResponse:
    """Build a proposal from saved availability and remaining work.

    The proposal is not the schedule. It carries its own id, every session, and
    the work the horizon could not hold.
    """
    request = payload or PlannerProposeRequest()
    result = context.planner.propose(
        student_id=student.id,
        start_date=request.start_date,
        horizon_days=request.horizon_days,
    )
    return PlannerProposalResponse(proposal=_proposal_view(result["proposal"]))


@router.post(
    "/approve",
    response_model=PlannerScheduleResponse,
    summary="اعتمد اقتراحًا فيصبح الجدول النشط",
    responses=ERROR_RESPONSES,
)
def approve_schedule(
    payload: PlannerApproveRequest | None = None,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> PlannerScheduleResponse:
    """Approve the pending proposal.

    Refused with 409 when no proposal matches, or when any of its sessions has
    already started: a plan whose first block is in the past is never committed
    in the student's name.
    """
    request = payload or PlannerApproveRequest()
    result = context.planner.approve(student_id=student.id, proposal_id=request.proposal_id)
    return PlannerScheduleResponse(
        proposal_id=result["proposal_id"],
        approved_at=result["approved_at"],
        sessions=[_session_view(session) for session in result["schedule"]],
    )


@router.post(
    "/reject",
    response_model=PlannerDecisionResponse,
    summary="ارفض اقتراحًا",
    responses=ERROR_RESPONSES,
)
def reject_schedule(
    payload: PlannerRejectRequest | None = None,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> PlannerDecisionResponse:
    """Drop the pending proposal. The approved schedule is untouched."""
    request = payload or PlannerRejectRequest()
    context.planner.reject(student_id=student.id, proposal_id=request.proposal_id)
    return PlannerDecisionResponse(
        message="تم رفض الاقتراح، والجدول المعتمد لم يتغيّر.", proposal_id=request.proposal_id
    )


# --- the inputs ------------------------------------------------------------


@router.post(
    "/tasks",
    response_model=PlannerTaskView,
    status_code=status.HTTP_201_CREATED,
    summary="أضف مهمة",
    responses=ERROR_RESPONSES,
)
def add_task(
    payload: PlannerTaskCreate,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> PlannerTaskView:
    """Save a task with its deadline and expected duration.

    The task is recorded immediately; it reaches the calendar only through an
    approved proposal.
    """
    result = context.planner.add_task(student_id=student.id, **payload.model_dump())
    return _task_view(result["item"])


@router.post(
    "/exams",
    response_model=PlannerExamView,
    status_code=status.HTTP_201_CREATED,
    summary="أضف امتحانًا",
    responses=ERROR_RESPONSES,
)
def add_exam(
    payload: PlannerExamCreate,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> PlannerExamView:
    """Save an exam as a fixed event with the preparation time it needs."""
    result = context.planner.add_exam(student_id=student.id, **payload.model_dump())
    return _exam_view(result["item"])


@router.put(
    "/availability",
    response_model=PlannerAvailabilityResponse,
    summary="حدّد أوقات الفراغ الأسبوعية",
    responses=ERROR_RESPONSES,
)
def set_availability(
    payload: PlannerAvailabilityUpdate,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> PlannerAvailabilityResponse:
    """Replace the weekly availability. Overlapping intervals are a 400, not a guess."""
    result = context.planner.set_availability(
        student_id=student.id,
        weekly={
            day: [interval.model_dump() for interval in intervals]
            for day, intervals in payload.weekly.items()
        },
    )
    return PlannerAvailabilityResponse(availability=result["availability"])


@router.put(
    "/preferences",
    response_model=PlannerPreferencesResponse,
    summary="حدّد تفضيلات الجلسات",
    responses=ERROR_RESPONSES,
)
def set_preferences(
    payload: PlannerPreferencesUpdate,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> PlannerPreferencesResponse:
    """Session length, break length and the daily study limit."""
    result = context.planner.set_preferences(student_id=student.id, **payload.model_dump())
    return PlannerPreferencesResponse(preferences=result["preferences"])


@router.post(
    "/completions",
    response_model=PlannerCompleteResponse,
    summary="سجّل إنجاز مهمة أو جلسة",
    responses=ERROR_RESPONSES,
)
def record_completion(
    payload: PlannerCompleteRequest,
    student: Student = Depends(current_student),
    context: AppContext = Depends(get_context),
) -> PlannerCompleteResponse:
    """Mark a task or a scheduled session as done and move its progress forward."""
    result = context.planner.complete(
        student_id=student.id,
        item_id=payload.item_id,
        completed_minutes=payload.completed_minutes,
    )
    session = result.get("session")
    task = result.get("item")
    return PlannerCompleteResponse(
        message=("تم تسجيل الجلسة كمكتملة وتحديث التقدم." if session else "تم تحديث تقدم المهمة."),
        session=_session_view(session) if session else None,
        task=_task_view(task) if task else None,
    )
