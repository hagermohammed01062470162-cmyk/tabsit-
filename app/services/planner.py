"""The study planner as a service.

This module is the seam between the deterministic engine
(:mod:`app.core.scheduler`) and the rest of the product:

* it loads one student's planner state, applies exactly one action and saves it;
* it refuses an action for a student that does not exist;
* it reports a discarded proposal instead of dropping it silently;
* it turns the engine's refusals into the app's Arabic errors, so the API answers
  400 or 409 and never a 500.

The engine keeps the rules. Nothing here decides what is schedulable.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping

from app.core import zones
from app.core.arabic_text import arabic_count
from app.core.errors import (
    InvalidRequestError,
    PlannerConflictError,
    PlannerItemNotFoundError,
    PlannerMoveRefusedError,
    PlannerNeedsInformationError,
    PlannerProposalExpiredError,
    PlannerProposalNotFoundError,
    StudentNotFoundError,
)
from app.core.scheduler import StudyPlanner
from app.storage.planner import PlannerStore
from app.storage.students import StudentRepository

#: Actions whose result is the proposal being consumed or replaced on purpose,
#: so an emptied pending slot is not reported as a discarded proposal.
_INTENTIONAL_PROPOSAL_ACTIONS = frozenset(
    {"approve_schedule", "reject_schedule", "list_schedule", "assign_exam_topics"}
)

#: What the student is asked when the planner cannot build a proposal yet.
_CLARIFICATION_MESSAGES = {
    "weekly_availability": (
        "محتاج أعرف أيام وأوقات فراغك قبل ما أبني الجدول. "
        "ابعتلي مثلًا: من 6 لـ10 مساءً كل يوم، أو الأحد والثلاثاء من 4 لـ8."
    ),
    "tasks_or_exam_preparation": (
        "ضيف مهمة لها موعد ووقت متوقع، أو امتحان بوقت تحضير، وبعدها أبني الجدول."
    ),
    "title": "محتاج عنوان المهمة أو الامتحان.",
    "exam_at": "محتاج تاريخ ووقت بداية الامتحان.",
}


#: Why a session cannot move to the time the student picked, one sentence each.
_MOVE_REFUSALS = {
    "outside_availability": "الوقت الجديد برّه أوقات فراغك المحفوظة.",
    "overlaps_session": "الوقت الجديد بيتقاطع مع جلسة تانية في جدولك.",
    "after_deadline": "الوقت الجديد بعد ميعاد تسليم المهمة.",
    "after_exam": "تحضير الامتحان لازم يخلص قبل ميعاد الامتحان.",
    "overlaps_exam": "الوقت الجديد بيتقاطع مع امتحان ميعاده ثابت.",
}


class _Refused(Exception):
    """Internal: the engine said no. Carries its answer out of the transaction."""

    def __init__(self, result: dict[str, Any]) -> None:
        super().__init__("refused")
        self.result = result


class PlannerService:
    """Applies planner actions for one student at a time."""

    def __init__(
        self,
        *,
        store: PlannerStore,
        planner: StudyPlanner | None = None,
        students: StudentRepository | None = None,
        activity: Callable[[str, str, str], None] | None = None,
        weak_topics: Callable[[str], list[str]] | None = None,
    ) -> None:
        self._store = store
        self._planner = planner or StudyPlanner()
        self._students = students
        self._activity = activity
        self._weak_topics = weak_topics

    # --- the one entry point ----------------------------------------------
    def manage_schedule(self, *, student_id: str, action: str, **payload: Any) -> dict[str, Any]:
        """Run one action for one student and persist the result.

        The returned dictionary is the engine's own result, with two additions:
        ``discarded_proposal_id`` when a mutation invalidated a pending proposal,
        and ``replaced_proposal_id`` when a new proposal replaced the previous
        one. Both are reported so the caller can tell the student.
        """
        self._require_student(student_id)
        result: dict[str, Any] = {}
        try:
            # One transaction for the read, the change and the write. Two requests
            # for the same student queue on the write lock instead of both
            # starting from the same state and losing one of the changes.
            planner = self._planner_for(student_id)
            with self._store.transaction(student_id) as data:
                pending_before = data.get("pending_proposal")
                outcome = planner.dispatch(data, action, payload)
                if not outcome.get("ok", True):
                    # Leaving the block with an exception rolls the write back.
                    raise _Refused(outcome)

                pending_after = data.get("pending_proposal")
                if pending_before and action not in _INTENTIONAL_PROPOSAL_ACTIONS:
                    if pending_after is None:
                        outcome["discarded_proposal_id"] = pending_before["id"]
                        outcome["discarded_proposal_note"] = (
                            "A pending schedule proposal was discarded because the plan changed. "
                            "Generate a new proposal before asking for approval."
                        )
                    elif pending_after.get("id") != pending_before.get("id"):
                        outcome["replaced_proposal_id"] = pending_before["id"]
                result = outcome
        except _Refused as refused:
            return refused.result

        self._record(student_id, action, result)
        return result

    # --- the operations the API exposes -----------------------------------
    def propose(
        self, *, student_id: str, start_date: str | None = None, horizon_days: int = 30
    ) -> dict[str, Any]:
        """Build a proposal, or raise the question that blocks it."""
        result = self.manage_schedule(
            student_id=student_id,
            action="propose_schedule",
            start_date=start_date,
            horizon_days=horizon_days,
            weak_topics=self._weak_topics(student_id) if self._weak_topics else None,
        )
        if result.get("needs_clarification"):
            missing = (result.get("missing_fields") or [""])[0]
            raise PlannerNeedsInformationError(
                _CLARIFICATION_MESSAGES.get(missing, "محتاج تفاصيل إضافية قبل ما أبني الجدول.")
            )
        return result

    def approve(self, *, student_id: str, proposal_id: str | None = None) -> dict[str, Any]:
        """Make a proposal the active schedule, or explain why it cannot be."""
        result = self.manage_schedule(
            student_id=student_id, action="approve_schedule", proposal_id=proposal_id
        )
        if not result.get("ok"):
            raise _proposal_error(result)
        return result

    def resolve(
        self, *, student_id: str, proposal_id: str, conflict_id: str, keep_item_id: str
    ) -> dict[str, Any]:
        """Keep one side of a time conflict and rebuild the proposal without the other.

        Keeping the item that lost defers every item that took its time; keeping
        one that won defers the item that lost. Deferred work is left out of this
        proposal only: the saved tasks are untouched, and the rebuild runs
        through the one scheduling path, ``propose_schedule``, with the same
        horizon the proposal was built for.
        """
        proposal = self.state(student_id=student_id).get("pending_proposal")
        if not proposal or proposal["id"] != proposal_id:
            raise PlannerProposalNotFoundError()
        conflict = next(
            (item for item in proposal.get("conflicts") or [] if item["id"] == conflict_id), None
        )
        if conflict is None:
            raise PlannerItemNotFoundError(
                "التعارض ده مش موجود في الاقتراح الحالي. ابنِ الخطة من جديد."
            )
        losing_id = conflict["losing_item"]["id"]
        winning_ids = [item["id"] for item in conflict["winning_items"]]
        if keep_item_id == losing_id:
            newly_deferred = winning_ids
        elif keep_item_id in winning_ids:
            newly_deferred = [losing_id]
        else:
            raise InvalidRequestError("اختار واحدة من المهام اللي في التعارض ده.")
        deferred = sorted(set(proposal.get("deferred_item_ids") or []) | set(newly_deferred))
        return self.manage_schedule(
            student_id=student_id,
            action="propose_schedule",
            start_date=proposal.get("start_date"),
            horizon_days=int(proposal.get("horizon_days") or 30),
            weak_topics=self._weak_topics(student_id) if self._weak_topics else None,
            defer_item_ids=deferred,
        )

    def move_session(self, *, student_id: str, session_id: str, start: str) -> dict[str, Any]:
        """Move one approved session, or say in Arabic why that time cannot hold it."""
        result = self.manage_schedule(
            student_id=student_id, action="move_session", session_id=session_id, new_start=start
        )
        if result.get("ok"):
            return result
        code = str(result.get("code") or "")
        if code == "session_not_found":
            raise PlannerItemNotFoundError("الجلسة دي مش موجودة في جدولك المعتمد.")
        raise PlannerMoveRefusedError(
            code or "planner_move_refused",
            _MOVE_REFUSALS.get(code, PlannerMoveRefusedError.default_message),
        )

    def reject(self, *, student_id: str, proposal_id: str | None = None) -> dict[str, Any]:
        """Drop a proposal; the active schedule is untouched."""
        result = self.manage_schedule(
            student_id=student_id, action="reject_schedule", proposal_id=proposal_id
        )
        if not result.get("ok"):
            raise _proposal_error(result)
        return result

    def state(self, *, student_id: str) -> dict[str, Any]:
        """The whole planner state for one student."""
        self._require_student(student_id)
        return self._store.load(student_id)

    def add_task(self, *, student_id: str, **fields: Any) -> dict[str, Any]:
        """Record a task. ``needs_title`` becomes a 400, not a quiet no-op."""
        result = self.manage_schedule(student_id=student_id, action="add_task", **fields)
        if result.get("needs_clarification"):
            raise InvalidRequestError("عنوان المهمة مطلوب.")
        return result

    def add_exam(self, *, student_id: str, **fields: Any) -> dict[str, Any]:
        """Record an exam as a fixed event with its preparation time."""
        result = self.manage_schedule(student_id=student_id, action="add_exam", **fields)
        if result.get("needs_clarification"):
            raise InvalidRequestError("تاريخ ووقت بداية الامتحان مطلوبان.")
        return result

    def set_availability(self, *, student_id: str, weekly: Mapping[str, Any]) -> dict[str, Any]:
        return self.manage_schedule(student_id=student_id, action="set_availability", weekly=weekly)

    def set_preferences(
        self,
        *,
        student_id: str,
        session_minutes: int,
        break_minutes: int,
        max_daily_minutes: int,
    ) -> dict[str, Any]:
        return self.manage_schedule(
            student_id=student_id,
            action="set_preferences",
            session_minutes=session_minutes,
            break_minutes=break_minutes,
            max_daily_minutes=max_daily_minutes,
        )

    def complete(self, *, student_id: str, item_id: str, completed_minutes: int | None = None):
        """Mark a task or a scheduled session as done."""
        result = self.manage_schedule(
            student_id=student_id,
            action="complete_item",
            item_id=item_id,
            completed_minutes=completed_minutes,
        )
        if not result.get("ok"):
            raise PlannerItemNotFoundError()
        return result

    # --- helpers -----------------------------------------------------------
    def _planner_for(self, student_id: str) -> StudyPlanner:
        """The engine, in this student's own timezone.

        A student whose account carries another zone gets its own engine; the
        injected one (tests, and the Cairo default) is reused as it stands.
        """
        if self._students is None:
            return self._planner
        student = self._students.get(student_id)
        zone_name = (student.timezone if student else "") or zones.DEFAULT_ZONE
        if zone_name == str(self._planner.timezone):
            return self._planner
        try:
            zone = zones.resolve(zone_name)
        except InvalidRequestError:  # an unknown name keeps the default
            return self._planner
        return StudyPlanner(clock=None, timezone=zone)

    def _require_student(self, student_id: str) -> None:
        if not student_id:
            raise StudentNotFoundError()
        if self._students is not None and self._students.get(student_id) is None:
            raise StudentNotFoundError()

    def _record(self, student_id: str, action: str, result: dict[str, Any]) -> None:
        """Add one line to the student's activity feed, when there is one."""
        if self._activity is None:
            return
        if action == "propose_schedule" and result.get("proposal"):
            count = len(result["proposal"].get("sessions") or [])
            self._activity(
                student_id,
                "planner",
                f"اقتراح جدول من {count} {arabic_count(count, 'جلسة', 'جلستان', 'جلسات', 'جلسة')}، "
                "في انتظار الموافقة.",
            )
        elif action == "approve_schedule" and result.get("ok"):
            self._activity(student_id, "planner", "تم اعتماد جدول المذاكرة.")
        elif action in {"add_task", "add_exam"} and result.get("item"):
            if result.get("duplicate"):
                return
            noun = "مهمة جديدة" if action == "add_task" else "امتحان جديد"
            self._activity(student_id, "planner", f"{noun}: {result['item']['title']}.")


def _proposal_error(result: Mapping[str, Any]) -> Exception:
    """Map an engine refusal on a proposal to the app error it deserves."""
    code = result.get("code")
    if code == "proposal_expired":
        return PlannerProposalExpiredError()
    if code == "proposal_not_found":
        return PlannerProposalNotFoundError()
    return PlannerConflictError()
