"""Deterministic study planner: the constraints, and no I/O.

The language model reads the conversation; this module decides what is
schedulable. Given one student's document and a clock it produces exactly one
answer, so a plan can be reproduced and a test can pin it.

Three rules make it safe to expose as a service:

* a generated schedule is a proposal, and only an explicit approval turns it
  into the active schedule;
* an approval is refused when the proposal already has sessions that started,
  because committing a plan whose first block is in the past is never what the
  student agreed to;
* a mutation that invalidates a pending proposal says so in its result (the
  service adds ``discarded_proposal_id``), instead of dropping it silently.

Nothing here reads a file, a database or the network.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from inspect import signature
from itertools import pairwise
from typing import Any, Callable, Mapping
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.core import zones
from app.core.errors import PlannerValidationError

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
#: The zone the planner schedules in when the student has not picked another.
PLANNER_ZONE_NAME = zones.DEFAULT_ZONE
DEFAULT_PREFERENCES = {"session_minutes": 60, "break_minutes": 15, "max_daily_minutes": 240}
#: Shortest study block worth placing. Below this a slot is left empty.
MIN_SESSION_MINUTES = 15
#: The order work is placed in: a higher priority is placed first.
PRIORITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
#: Conflicts reported per proposal; any further ones stay plain unscheduled work.
MAX_CONFLICTS = 5
#: Why one item took the time another needed. The screen says it in Arabic.
CONFLICT_REASONS = ("priority", "deadline", "weak_topic", "exam_fixed")


def planner_timezone() -> ZoneInfo:
    """The default zone, resolved on demand so importing this module needs no data."""
    return zones.resolve(PLANNER_ZONE_NAME)


def empty_state() -> dict[str, Any]:
    """One student's planner state before anything has been saved."""
    return {
        "tasks": [],
        "exams": [],
        "availability": {},
        "preferences": {},
        "approved_schedule": [],
        "pending_proposal": None,
    }


class StudyPlanner:
    """Applies one planner action to one student's state."""

    def __init__(
        self,
        *,
        clock: Callable[[], datetime] | None = None,
        timezone: ZoneInfo | None = None,
    ) -> None:
        self._timezone = timezone or planner_timezone()
        self._clock = clock or (lambda: datetime.now(self._timezone))

    @property
    def timezone(self) -> ZoneInfo:
        return self._timezone

    # --- entry point -------------------------------------------------------
    def dispatch(
        self, data: dict[str, Any], action: str, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Run ``action`` against ``data`` and return its result.

        ``data`` is mutated in place on success; the caller decides whether to
        persist it. Arguments the action does not accept are reported back as
        ``ignored_fields`` instead of raising, so one stray key from a model turn
        cannot fail an otherwise valid operation.
        """
        handlers = {
            "add_task": self._add_task,
            "add_exam": self._add_exam,
            "set_availability": self._set_availability,
            "set_preferences": self._set_preferences,
            "propose_schedule": self._propose_schedule,
            "assign_exam_topics": self._assign_exam_topics,
            "approve_schedule": self._approve_schedule,
            "reject_schedule": self._reject_schedule,
            "list_schedule": self._list_schedule,
            "complete_item": self._complete_item,
            "update_item": self._update_item,
            "move_session": self._move_session,
            "delete_item": self._delete_item,
            "recover_schedule": self._recover_schedule,
        }
        handler = handlers.get(action)
        if handler is None:
            return {
                "ok": False,
                "code": "unknown_action",
                "error": f"Unknown action: {action}",
                "available_actions": sorted(handlers),
            }
        accepted = set(signature(handler).parameters) - {"data"}
        ignored_fields = sorted(set(payload) - accepted)
        clean_payload = {
            key: value for key, value in payload.items() if key in accepted and value is not None
        }
        result = handler(data, **clean_payload)
        if ignored_fields:
            result["ignored_fields"] = ignored_fields
        return result

    # --- clock and parsing -------------------------------------------------
    def now(self) -> datetime:
        """The current local time, truncated to the minute."""
        return self._clock().replace(second=0, microsecond=0)

    def parse_datetime(self, value: str, *, end_of_day: bool = False) -> datetime:
        """Parse an ISO date or datetime into this planner's timezone."""
        if not value:
            raise PlannerValidationError("missing_datetime", "التاريخ أو الوقت مطلوب.")
        try:
            if len(value) == 10:
                parsed = datetime.combine(
                    date.fromisoformat(value), time.max if end_of_day else time.min
                )
                return parsed.replace(tzinfo=self._timezone)
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return (
                parsed.astimezone(self._timezone)
                if parsed.tzinfo
                else parsed.replace(tzinfo=self._timezone)
            )
        except ValueError as exc:
            raise PlannerValidationError(
                "invalid_datetime",
                f"صيغة التاريخ أو الوقت غير صحيحة: {value}. استخدم صيغة ISO مثل 2026-12-09T18:00.",
            ) from exc

    @staticmethod
    def _priority(value: str) -> str:
        normalized = (value or "").lower().strip()
        if normalized not in {"low", "medium", "high", "critical"}:
            raise PlannerValidationError(
                "invalid_priority",
                "الأولوية يجب أن تكون low أو medium أو high أو critical.",
            )
        return normalized

    # --- tasks and exams ---------------------------------------------------
    def _add_task(
        self,
        data: dict[str, Any],
        *,
        title: str,
        deadline: str,
        duration_minutes: int,
        priority: str = "medium",
        task_type: str = "assignment",
        notes: str = "",
    ) -> dict[str, Any]:
        if not title.strip():
            return {
                "ok": False,
                "code": "needs_title",
                "needs_clarification": True,
                "missing_fields": ["title"],
            }
        if not 1 <= duration_minutes <= 100000:
            raise PlannerValidationError(
                "invalid_duration",
                "مدة المهمة يجب أن تكون بين دقيقة واحدة و100000 دقيقة.",
            )
        due = self.parse_datetime(deadline, end_of_day=True)
        normalized_title = " ".join(title.split()).casefold()
        existing = next(
            (
                task
                for task in data["tasks"]
                if " ".join(task.get("title", "").split()).casefold() == normalized_title
                and task.get("deadline") == due.isoformat()
                and task.get("duration_minutes") == int(duration_minutes)
            ),
            None,
        )
        if existing:
            return {
                "ok": True,
                "duplicate": True,
                "message": "An identical task already exists; the existing record was kept.",
                "item": existing,
            }
        item = {
            "id": str(uuid4()),
            "title": title.strip(),
            "kind": "task",
            "task_type": task_type,
            "deadline": due.isoformat(),
            "duration_minutes": int(duration_minutes),
            "completed_minutes": 0,
            "priority": self._priority(priority),
            "status": "not_started",
            "notes": notes,
        }
        data["tasks"].append(item)
        data["pending_proposal"] = None
        return {
            "ok": True,
            "message": "Task saved; it is not active on the schedule until a proposal is approved.",
            "item": item,
        }

    def _add_exam(
        self,
        data: dict[str, Any],
        *,
        title: str,
        exam_at: str | None = None,
        preparation_minutes: int,
        exam_duration_minutes: int = 60,
        topics: list[str] | None = None,
        priority: str = "high",
        notes: str = "",
    ) -> dict[str, Any]:
        if not title.strip():
            return {
                "ok": False,
                "code": "needs_title",
                "needs_clarification": True,
                "missing_fields": ["title"],
            }
        if not exam_at:
            return {
                "ok": True,
                "code": "needs_exam_start",
                "needs_clarification": True,
                "missing_fields": ["exam_at"],
                "question": "What date and start time does the exam have?",
            }
        if not 0 <= preparation_minutes <= 100000:
            raise PlannerValidationError(
                "invalid_preparation",
                "وقت تحضير الامتحان يجب أن يكون بين صفر و100000 دقيقة.",
            )
        if not 1 <= exam_duration_minutes <= 1440:
            raise PlannerValidationError(
                "invalid_exam_duration",
                "مدة الامتحان يجب أن تكون بين دقيقة و1440 دقيقة.",
            )
        starts = self.parse_datetime(exam_at)
        normalized_title = " ".join(title.split()).casefold()
        existing = next(
            (
                exam
                for exam in data["exams"]
                if " ".join(exam.get("title", "").split()).casefold() == normalized_title
                and exam.get("exam_at") == starts.isoformat()
                and exam.get("preparation_minutes") == int(preparation_minutes)
                and exam.get("exam_duration_minutes", 60) == int(exam_duration_minutes)
                and exam.get("topics", []) == (topics or [])
            ),
            None,
        )
        if existing:
            return {
                "ok": True,
                "duplicate": True,
                "message": "An identical exam already exists; the existing record was kept.",
                "item": existing,
            }
        item = {
            "id": str(uuid4()),
            "title": title.strip(),
            "kind": "exam",
            "exam_at": starts.isoformat(),
            "exam_duration_minutes": int(exam_duration_minutes),
            "preparation_minutes": int(preparation_minutes),
            "completed_preparation_minutes": 0,
            "topics": topics or [],
            "priority": self._priority(priority),
            "notes": notes,
        }
        data["exams"].append(item)
        data["pending_proposal"] = None
        return {
            "ok": True,
            "message": "Exam saved as a fixed event; preparation is schedulable before it.",
            "item": item,
        }

    # --- planning inputs ---------------------------------------------------
    def _set_availability(
        self, data: dict[str, Any], *, weekly: dict[str, list[dict[str, str]]]
    ) -> dict[str, Any]:
        normalized = {}
        for day, intervals in weekly.items():
            key = day.lower()
            if key not in WEEKDAYS:
                raise PlannerValidationError(
                    "unknown_weekday", f"اسم اليوم غير معروف: {day}. الأيام بالإنجليزية."
                )
            clean = []
            for interval in intervals:
                start, end = (
                    time.fromisoformat(interval["start"]),
                    time.fromisoformat(interval["end"]),
                )
                if start >= end:
                    raise PlannerValidationError(
                        "invalid_availability_interval",
                        f"فترة التوفر يوم {key} يجب أن تنتهي بعد بدايتها.",
                    )
                clean.append({"start": start.strftime("%H:%M"), "end": end.strftime("%H:%M")})
            clean.sort(key=lambda x: x["start"])
            if any(a["end"] > b["start"] for a, b in pairwise(clean)):
                raise PlannerValidationError(
                    "availability_overlap", f"فترات التوفر يوم {key} متداخلة."
                )
            merged = []
            for interval in clean:
                if merged and merged[-1]["end"] == interval["start"]:
                    merged[-1]["end"] = interval["end"]
                else:
                    merged.append(dict(interval))
            normalized[key] = merged
        data["availability"] = normalized
        data["pending_proposal"] = None
        return {"ok": True, "message": "Weekly availability saved.", "availability": normalized}

    def _set_preferences(
        self,
        data: dict[str, Any],
        *,
        session_minutes: int = 60,
        break_minutes: int = 15,
        max_daily_minutes: int = 240,
    ) -> dict[str, Any]:
        if not 15 <= session_minutes <= 180:
            raise PlannerValidationError(
                "invalid_preferences", "طول الجلسة يجب أن يكون بين 15 و180 دقيقة."
            )
        if not 0 <= break_minutes <= 60 or not 30 <= max_daily_minutes <= 720:
            raise PlannerValidationError(
                "invalid_preferences",
                "الاستراحة يجب أن تكون بين 0 و60 دقيقة، والحد اليومي بين 30 و720 دقيقة.",
            )
        data["preferences"] = {
            "session_minutes": session_minutes,
            "break_minutes": break_minutes,
            "max_daily_minutes": max_daily_minutes,
        }
        data["pending_proposal"] = None
        return {"ok": True, "preferences": data["preferences"]}

    # --- the plan ----------------------------------------------------------
    def _propose_schedule(
        self,
        data: dict[str, Any],
        *,
        start_date: str | None = None,
        horizon_days: int = 30,
        weak_topics: list[str] | None = None,
        defer_item_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Build a proposal from the saved availability and the remaining work.

        ``defer_item_ids`` leaves those tasks or exams out of this proposal only:
        they are listed under ``deferred`` and the saved task is untouched, so
        the work comes back in the next proposal built without them.
        """
        if not data.get("availability"):
            return {
                "ok": True,
                "code": "needs_availability",
                "needs_clarification": True,
                "missing_fields": ["weekly_availability"],
                "question": "What days and time ranges are you usually free to study?",
            }
        if not data.get("tasks") and not any(
            exam.get("preparation_minutes", 0) for exam in data.get("exams", [])
        ):
            return {
                "ok": True,
                "code": "needs_work",
                "needs_clarification": True,
                "missing_fields": ["tasks_or_exam_preparation"],
                "question": "Add a task or an exam with preparation time before building a schedule.",
            }
        if not 1 <= horizon_days <= 120:
            raise PlannerValidationError(
                "invalid_horizon", "أفق الجدولة يجب أن يكون بين يوم و120 يومًا."
            )
        now = self.now()
        begin = max(self.parse_datetime(start_date), now) if start_date else now
        prefs = dict(DEFAULT_PREFERENCES)
        prefs.update(data.get("preferences", {}))
        deferring = set(defer_item_ids or [])
        deferred: list[dict[str, Any]] = []
        work = []
        for task in data["tasks"]:
            remaining = max(0, task["duration_minutes"] - task["completed_minutes"])
            if remaining and task["status"] != "completed" and task["id"] in deferring:
                deferred.append(
                    {"item_id": task["id"], "title": task["title"], "remaining_minutes": remaining}
                )
                continue
            if remaining and task["status"] != "completed":
                work.append(
                    {
                        "id": task["id"],
                        "title": task["title"],
                        "kind": "task",
                        "remaining": remaining,
                        "deadline": self.parse_datetime(task["deadline"]),
                        "priority": task["priority"],
                    }
                )
        for exam in data["exams"]:
            exam_remaining = max(
                0, exam["preparation_minutes"] - exam.get("completed_preparation_minutes", 0)
            )
            if exam_remaining and exam["id"] in deferring:
                deferred.append(
                    {
                        "item_id": exam["id"],
                        "title": exam["title"] + " — تحضير للامتحان",
                        "remaining_minutes": exam_remaining,
                    }
                )
                continue
            if exam_remaining:
                work.append(
                    {
                        "id": exam["id"],
                        "title": exam["title"] + " — تحضير للامتحان",
                        "kind": "exam_prep",
                        "remaining": exam_remaining,
                        "deadline": self.parse_datetime(exam["exam_at"]),
                        "priority": exam["priority"],
                        "topics": exam["topics"],
                    }
                )
        # A weak topic outranks a stronger one of the same priority, so the work
        # she is worst at is placed first and, because placement is in order, gets
        # the widest spread of days before its deadline. The minutes she asked for
        # are never changed: only the order and the spacing.
        weakness = {topic.casefold(): position for position, topic in enumerate(weak_topics or [])}

        def _weakness_rank(item: dict[str, Any]) -> int:
            if not weakness:
                return 0
            text = " ".join([item["title"], *(item.get("topics") or [])]).casefold()
            ranks = [rank for topic, rank in weakness.items() if topic in text]
            return min(ranks) if ranks else len(weakness)

        def _order(item: dict[str, Any]) -> tuple:
            return (PRIORITY_RANK[item["priority"]], _weakness_rank(item), item["deadline"])

        work.sort(key=_order)
        # Availability is only a student's free-time window. Fixed exams are
        # occupied calendar events and must be removed from candidate slots.
        exam_blocks = [
            (
                self.parse_datetime(exam["exam_at"]),
                self.parse_datetime(exam["exam_at"])
                + timedelta(minutes=int(exam.get("exam_duration_minutes", 60))),
            )
            for exam in data.get("exams", [])
        ]
        slots = []
        for offset in range(horizon_days + 1):
            day = (begin + timedelta(days=offset)).date()
            for interval in data["availability"].get(WEEKDAYS[day.weekday()], []):
                start = max(
                    datetime.combine(
                        day, time.fromisoformat(interval["start"]), tzinfo=self._timezone
                    ),
                    begin,
                )
                end = datetime.combine(
                    day, time.fromisoformat(interval["end"]), tzinfo=self._timezone
                )
                segments = [(start, end)] if end > start else []
                for blocked_start, blocked_end in exam_blocks:
                    remaining_segments = []
                    for segment_start, segment_end in segments:
                        if blocked_start >= segment_end or blocked_end <= segment_start:
                            remaining_segments.append((segment_start, segment_end))
                            continue
                        if segment_start < blocked_start:
                            remaining_segments.append((segment_start, blocked_start))
                        if blocked_end < segment_end:
                            remaining_segments.append((blocked_end, segment_end))
                    segments = remaining_segments
                slots.extend(segments)
        sessions, daily_used, daily_last_session_end = [], {}, {}
        for item in work:
            remaining = item["remaining"]
            placed_any = False
            # Spread one session per day while the days before the deadline can
            # still hold them all, and stack only when they cannot. A term's work
            # then reaches the days near its deadline instead of filling the
            # first free evening, and spreading never turns a feasible plan into
            # an unscheduled remainder.
            session_minutes = int(prefs["session_minutes"])
            days_before_deadline = len(
                {slot[0].date() for slot in slots if slot[0] < item["deadline"]}
            )
            days_needed = max(1, -(-item["remaining"] // max(1, session_minutes)))
            spread = days_before_deadline >= days_needed
            item_days: set[str] = set()
            for slot_index in range(len(slots)):
                slot_start, slot_end = slots[slot_index]
                if remaining <= 0:
                    break
                if slot_start >= item["deadline"]:
                    continue
                day_key = slot_start.date().isoformat()
                if spread and day_key in item_days:
                    continue
                previous_end = daily_last_session_end.get(day_key)
                cursor = (
                    max(slot_start, previous_end + timedelta(minutes=int(prefs["break_minutes"])))
                    if previous_end is not None
                    else slot_start
                )
                limit = min(slot_end, item["deadline"])
                used = daily_used.get(day_key, 0)
                daily_left = max(0, int(prefs["max_daily_minutes"]) - used)
                while cursor < limit and remaining > 0 and daily_left > 0:
                    if spread and day_key in item_days:
                        break  # one session for this item today; the next day takes the rest
                    free = int((limit - cursor).total_seconds() // 60)
                    length = min(int(prefs["session_minutes"]), remaining, free, daily_left)
                    if length < MIN_SESSION_MINUTES:
                        break
                    finish = cursor + timedelta(minutes=length)
                    sessions.append(
                        {
                            "id": str(uuid4()),
                            "item_id": item["id"],
                            "title": item["title"],
                            "kind": item["kind"],
                            "start": cursor.isoformat(),
                            "end": finish.isoformat(),
                            "date": cursor.date().isoformat(),
                            "weekday": cursor.strftime("%A"),
                            "start_time": cursor.strftime("%H:%M"),
                            "end_time": finish.strftime("%H:%M"),
                            "duration_minutes": length,
                            "status": "planned",
                            "priority": item["priority"],
                            "topics": item.get("topics", []),
                        }
                    )
                    item_days.add(day_key)
                    placed_any = True
                    remaining -= length
                    daily_left -= length
                    used += length
                    daily_used[day_key] = used
                    daily_last_session_end[day_key] = finish
                    cursor = finish + timedelta(minutes=int(prefs["break_minutes"]))
                slots[slot_index] = (cursor, slot_end)
            # A remainder shorter than the shortest session can never become a
            # block of its own, so adding hours would not place it. Once the item
            # has sessions, that remainder is finished work left over, reported
            # as trimmed, not work the plan failed to fit. Session lengths are
            # left exactly as placed: nothing is stretched to absorb it.
            if placed_any and 0 < remaining < MIN_SESSION_MINUTES:
                item["trimmed_minutes"] = remaining
                remaining = 0
            item["unscheduled_minutes"] = remaining
        trimmed = [
            {"item_id": item["id"], "title": item["title"], "minutes": item["trimmed_minutes"]}
            for item in work
            if item.get("trimmed_minutes")
        ]
        unscheduled = [
            {
                "item_id": item["id"],
                "title": item["title"],
                "remaining_minutes": item["unscheduled_minutes"],
                "deadline": item["deadline"].isoformat(),
                "priority": item["priority"],
            }
            for item in work
            if item["unscheduled_minutes"]
        ]
        sessions.sort(key=lambda session: session["start"])
        conflicts = self._conflicts(work, sessions, _order)
        proposal = {
            "id": str(uuid4()),
            "created_at": now.isoformat(),
            "sessions": sessions,
            "unscheduled": unscheduled,
            "trimmed": trimmed,
            "conflicts": conflicts,
            "deferred": deferred,
            "deferred_item_ids": sorted(deferring),
            "horizon_days": horizon_days,
            "start_date": start_date,
            "feasible": not unscheduled,
        }
        data["pending_proposal"] = proposal
        return {
            "ok": True,
            "status": "proposal_pending_approval",
            "proposal": proposal,
            "message": (
                "Present this proposal to the student. It is not the active schedule until approved."
            ),
        }

    def _conflicts(
        self,
        work: list[dict[str, Any]],
        sessions: list[dict[str, Any]],
        order: Callable[[dict[str, Any]], tuple],
    ) -> list[dict[str, Any]]:
        """Name the items that took the time an unscheduled item needed.

        Placement is greedy in priority order, so when two items want the same
        hours the first one takes them and the second is simply not placed.
        For each item left with unscheduled minutes, the sessions of *other*
        items that start before its deadline are the ones that stood in its way;
        taken earliest first until their minutes would have covered it, they are
        the conflict. At most :data:`MAX_CONFLICTS` are reported; the rest stay
        ordinary unscheduled work. The losing item stays in ``unscheduled`` too,
        so a client that ignores conflicts still sees every minute not placed.
        """
        by_id = {item["id"]: item for item in work}
        placed_before: set[str] = set()
        conflicts: list[dict[str, Any]] = []
        for item in work:
            earlier = set(placed_before)
            placed_before.add(item["id"])
            if not item["unscheduled_minutes"] or len(conflicts) >= MAX_CONFLICTS:
                continue
            # Only an item placed before this one can have taken its time: work
            # placed later used hours this item had already been unable to use.
            standing = [
                session
                for session in sessions
                if session["item_id"] in earlier
                and self.parse_datetime(session["start"]) < item["deadline"]
            ]
            if not standing:
                continue
            chosen: list[dict[str, Any]] = []
            freed = 0
            for session in standing:
                chosen.append(session)
                freed += int(session["duration_minutes"])
                if freed >= item["unscheduled_minutes"]:
                    break
            winners: dict[str, int] = {}
            for session in chosen:
                winners[session["item_id"]] = winners.get(session["item_id"], 0) + int(
                    session["duration_minutes"]
                )
            top = by_id[max(winners, key=lambda winner_id: winners[winner_id])]
            conflicts.append(
                {
                    "id": f"c{len(conflicts) + 1}",
                    "window": {
                        "start": min(session["start"] for session in chosen),
                        "end": max(session["end"] for session in chosen),
                    },
                    "losing_item": {
                        "id": item["id"],
                        "title": item["title"],
                        "remaining_minutes": item["unscheduled_minutes"],
                        "deadline": item["deadline"].isoformat(),
                    },
                    "winning_items": [
                        {
                            "id": winner_id,
                            "title": by_id[winner_id]["title"],
                            "minutes": minutes,
                            "remaining_minutes": by_id[winner_id]["remaining"],
                            "deadline": by_id[winner_id]["deadline"].isoformat(),
                        }
                        for winner_id, minutes in winners.items()
                    ],
                    "reason": _conflict_reason(top, item, order),
                }
            )
        return conflicts

    def _assign_exam_topics(
        self,
        data: dict[str, Any],
        *,
        item_id: str,
        session_topics: list[str],
    ) -> dict[str, Any]:
        """Label exam-prep sessions, grouping contiguous blocks only when requested."""
        exam = next((item for item in data.get("exams", []) if item["id"] == item_id), None)
        if exam is None:
            return {"ok": False, "code": "item_not_found", "error": "Exam not found."}
        proposal = data.get("pending_proposal")
        if proposal is None:
            return {
                "ok": False,
                "code": "proposal_not_found",
                "error": "There is no pending schedule proposal to label.",
            }
        all_sessions = proposal.get("sessions", [])
        original_exam_session_ids = {
            session["id"]
            for session in all_sessions
            if session.get("kind") == "exam_prep" and session.get("item_id") == item_id
        }
        sessions = sorted(
            [
                dict(session)
                for session in all_sessions
                if session.get("kind") == "exam_prep" and session.get("item_id") == item_id
            ],
            key=lambda session: session["start"],
        )
        labels = [label.strip() for label in session_topics]
        if any(not label for label in labels):
            return {
                "ok": False,
                "code": "empty_topic_label",
                "error": "Topic labels must not be empty.",
            }

        # If the student explicitly requests fewer topics/sessions, combine
        # only adjacent exam-prep blocks. This changes grouping, never clock time.
        while len(sessions) > len(labels):
            merged = False
            for index in range(len(sessions) - 2, -1, -1):
                first, second = sessions[index], sessions[index + 1]
                contiguous = self.parse_datetime(first["end"]) == self.parse_datetime(
                    second["start"]
                )
                combined_minutes = int(first["duration_minutes"]) + int(second["duration_minutes"])
                if (
                    contiguous
                    and combined_minutes <= 180
                    and first.get("item_id") == second.get("item_id")
                ):
                    first["end"] = second["end"]
                    first["end_time"] = second["end_time"]
                    first["duration_minutes"] = combined_minutes
                    sessions.pop(index + 1)
                    merged = True
                    break
            if not merged:
                break

        if len(labels) != len(sessions):
            return {
                "ok": False,
                "code": "topic_count_mismatch",
                "error": (
                    f"Cannot map {len(labels)} topics to the current {len(sessions)} "
                    "exam-preparation sessions without changing their scheduled times. "
                    "Only directly adjacent blocks can be combined."
                ),
                "expected_labels": len(sessions),
                "received_labels": len(labels),
            }
        for session, label in zip(sessions, labels, strict=True):
            session["topic"] = label
        proposal["sessions"] = [
            session
            for session in proposal.get("sessions", [])
            if session.get("id") not in original_exam_session_ids
        ] + sessions
        proposal["sessions"].sort(key=lambda session: session["start"])
        return {
            "ok": True,
            "message": (
                "Exam-preparation sessions labeled; all dates, times and durations were preserved."
            ),
            "exam_id": item_id,
            "labeled_sessions": len(sessions),
            "sessions": sessions,
        }

    # --- approval ----------------------------------------------------------
    def _approve_schedule(
        self, data: dict[str, Any], *, proposal_id: str | None = None
    ) -> dict[str, Any]:
        proposal = data.get("pending_proposal")
        if not proposal or (proposal_id and proposal["id"] != proposal_id):
            return {
                "ok": False,
                "code": "proposal_not_found",
                "error": "No matching pending proposal.",
            }
        now = self.now()
        expired = [
            session
            for session in proposal["sessions"]
            if self.parse_datetime(session["start"]) < now
        ]
        if expired:
            return {
                "ok": False,
                "code": "proposal_expired",
                "error": (
                    "This proposal has sessions that already started, so it cannot be approved. "
                    "Generate a new proposal from the student's current free time."
                ),
                "expired_sessions": len(expired),
                "first_expired_start": expired[0]["start"],
            }
        for session in proposal["sessions"]:
            start = self.parse_datetime(session["start"])
            end = self.parse_datetime(session["end"])
            session.setdefault("date", start.date().isoformat())
            session.setdefault("weekday", start.strftime("%A"))
            session.setdefault("start_time", start.strftime("%H:%M"))
            session.setdefault("end_time", end.strftime("%H:%M"))
        data["approved_schedule"] = proposal["sessions"]
        data["pending_proposal"] = None
        return {
            "ok": True,
            "message": "Schedule approved and saved.",
            "proposal_id": proposal["id"],
            "approved_at": now.isoformat(),
            "schedule": data["approved_schedule"],
        }

    def _reject_schedule(
        self, data: dict[str, Any], *, proposal_id: str | None = None
    ) -> dict[str, Any]:
        proposal = data.get("pending_proposal")
        if not proposal or (proposal_id and proposal["id"] != proposal_id):
            return {
                "ok": False,
                "code": "proposal_not_found",
                "error": "No matching pending proposal.",
            }
        data["pending_proposal"] = None
        return {
            "ok": True,
            "message": "Proposal rejected; the approved schedule remains unchanged.",
        }

    def _list_schedule(self, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "tasks": data["tasks"],
            "exams": data["exams"],
            "availability": data["availability"],
            "preferences": data["preferences"],
            "approved_schedule": data["approved_schedule"],
            "pending_proposal": data["pending_proposal"],
        }

    # --- progress and manual edits -----------------------------------------
    def _complete_item(
        self, data: dict[str, Any], *, item_id: str, completed_minutes: int | None = None
    ) -> dict[str, Any]:
        for task in data["tasks"]:
            if task["id"] == item_id:
                task["completed_minutes"] = min(
                    task["duration_minutes"],
                    task["completed_minutes"] + (completed_minutes or task["duration_minutes"]),
                )
                task["status"] = (
                    "completed"
                    if task["completed_minutes"] >= task["duration_minutes"]
                    else "in_progress"
                )
                return {"ok": True, "message": "Task progress updated.", "item": task}
        for block in data["approved_schedule"]:
            if block["id"] == item_id:
                if block["status"] == "completed":
                    return {
                        "ok": False,
                        "code": "already_completed",
                        "error": "This session is already marked completed.",
                    }
                block["status"] = "completed"
                if block["kind"] == "task":
                    task = next((x for x in data["tasks"] if x["id"] == block["item_id"]), None)
                    if task:
                        task["completed_minutes"] = min(
                            task["duration_minutes"],
                            task["completed_minutes"] + block["duration_minutes"],
                        )
                        task["status"] = (
                            "completed"
                            if task["completed_minutes"] >= task["duration_minutes"]
                            else "in_progress"
                        )
                elif block["kind"] == "exam_prep":
                    exam = next((x for x in data["exams"] if x["id"] == block["item_id"]), None)
                    if exam:
                        exam["completed_preparation_minutes"] = min(
                            exam["preparation_minutes"],
                            exam.get("completed_preparation_minutes", 0)
                            + block["duration_minutes"],
                        )
                return {
                    "ok": True,
                    "message": "Study session marked completed and progress updated.",
                    "session": block,
                }
        return {
            "ok": False,
            "code": "item_not_found",
            "error": "Task or schedule session not found.",
        }

    def _update_item(
        self, data: dict[str, Any], *, item_id: str, changes: dict[str, Any]
    ) -> dict[str, Any]:
        allowed = {"title", "deadline", "duration_minutes", "priority", "notes"}
        for task in data["tasks"]:
            if task["id"] == item_id:
                for key, value in changes.items():
                    if key not in allowed:
                        raise PlannerValidationError(
                            "invalid_update_field", f"هذا الحقل لا يمكن تعديله: {key}."
                        )
                    if key == "deadline":
                        value = self.parse_datetime(value, end_of_day=True).isoformat()
                    if key == "priority":
                        value = self._priority(value)
                    task[key] = value
                data["pending_proposal"] = None
                return {
                    "ok": True,
                    "message": "Task updated; generate a new proposal to apply changes.",
                    "item": task,
                }
        return {"ok": False, "code": "item_not_found", "error": "Task not found."}

    def _move_session(
        self, data: dict[str, Any], *, session_id: str, new_start: str
    ) -> dict[str, Any]:
        session = next((x for x in data["approved_schedule"] if x["id"] == session_id), None)
        if session is None:
            return {
                "ok": False,
                "code": "session_not_found",
                "error": "Scheduled session not found.",
            }
        start = self.parse_datetime(new_start)
        end = start + timedelta(minutes=session["duration_minutes"])
        day = WEEKDAYS[start.weekday()]
        start_time, end_time = start.strftime("%H:%M"), end.strftime("%H:%M")
        allowed = any(
            interval["start"] <= start_time and end_time <= interval["end"]
            for interval in data["availability"].get(day, [])
        )
        if not allowed:
            return {
                "ok": False,
                "code": "outside_availability",
                "error": "The new session time is outside the student's saved availability.",
            }
        for other in data["approved_schedule"]:
            if other["id"] == session_id:
                continue
            other_start, other_end = (
                self.parse_datetime(other["start"]),
                self.parse_datetime(other["end"]),
            )
            if start < other_end and end > other_start:
                return {
                    "ok": False,
                    "code": "overlaps_session",
                    "error": "The new time overlaps another scheduled session.",
                }
        if session["kind"] == "task":
            parent = next((x for x in data["tasks"] if x["id"] == session["item_id"]), None)
            if parent and end > self.parse_datetime(parent["deadline"]):
                return {
                    "ok": False,
                    "code": "after_deadline",
                    "error": "The new session would be after the task deadline.",
                }
        elif session["kind"] == "exam_prep":
            parent = next((x for x in data["exams"] if x["id"] == session["item_id"]), None)
            if parent and end > self.parse_datetime(parent["exam_at"]):
                return {
                    "ok": False,
                    "code": "after_exam",
                    "error": "Exam preparation must finish before the fixed exam time.",
                }
        for exam in data.get("exams", []):
            exam_start = self.parse_datetime(exam["exam_at"])
            exam_end = exam_start + timedelta(minutes=int(exam.get("exam_duration_minutes", 60)))
            if start < exam_end and end > exam_start:
                return {
                    "ok": False,
                    "code": "overlaps_exam",
                    "error": "The new session overlaps a fixed exam.",
                }
        session.update(
            {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "date": start.date().isoformat(),
                "weekday": start.strftime("%A"),
                "start_time": start_time,
                "end_time": end_time,
            }
        )
        data["approved_schedule"].sort(key=lambda x: x["start"])
        return {"ok": True, "message": "Scheduled session moved.", "session": session}

    def _delete_item(self, data: dict[str, Any], *, item_id: str) -> dict[str, Any]:
        for collection_name in ("tasks", "exams"):
            collection = data[collection_name]
            match = next((x for x in collection if x["id"] == item_id), None)
            if match:
                collection.remove(match)
                data["approved_schedule"] = [
                    x for x in data["approved_schedule"] if x["item_id"] != item_id
                ]
                data["pending_proposal"] = None
                return {
                    "ok": True,
                    "message": (
                        f"{collection_name[:-1].capitalize()} deleted and its sessions removed."
                    ),
                    "item_id": item_id,
                }
        return {"ok": False, "code": "item_not_found", "error": "Task or exam not found."}

    def _recover_schedule(self, data: dict[str, Any], *, missed_session_id: str) -> dict[str, Any]:
        found = next((x for x in data["approved_schedule"] if x["id"] == missed_session_id), None)
        if found is None:
            return {
                "ok": False,
                "code": "session_not_found",
                "error": "Scheduled session not found.",
            }
        found["status"] = "missed"
        if found["kind"] == "task":
            task = next((x for x in data["tasks"] if x["id"] == found["item_id"]), None)
            if task:
                task["status"] = "in_progress"
        data["pending_proposal"] = None
        return self._propose_schedule(data, horizon_days=30)


def _conflict_reason(
    winner: Mapping[str, Any],
    loser: Mapping[str, Any],
    order: Callable[[Mapping[str, Any]], tuple],
) -> str:
    """Why ``winner`` was placed first: the first key of the order that differs."""
    winner_key, loser_key = order(winner), order(loser)
    if winner_key[0] != loser_key[0]:
        return "priority"
    if winner_key[1] != loser_key[1]:
        return "weak_topic"
    if winner.get("kind") == "exam_prep":
        return "exam_fixed"
    return "deadline"
