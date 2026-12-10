"""Persistence for the study planner state.

The planner owns one state per student: tasks, exams, weekly availability,
preferences, the approved schedule and the pending proposal. It is stored in
normalized tables so the rows can be read and joined, and it is written whole:
every save replaces the student's rows inside a single transaction.

That trade is deliberate. The planner is the only writer, the rows number in the
tens, and a half-written plan is the one state the product must never show. A
save either lands completely or not at all.

One store exists: :class:`SqlitePlannerStore`. It is the store that serves
requests, so it is the one the tests exercise. A read, a change and a write
happen inside one ``BEGIN IMMEDIATE`` transaction, which is what stops two
requests for the same student from overwriting each other.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Protocol, Sequence

from app.core.scheduler import empty_state
from app.storage import db

APPROVED = "approved"
PENDING = "pending"

_TASK_COLUMNS = (
    "student_id, id, seq, title, task_type, deadline, duration_minutes, "
    "completed_minutes, priority, status, notes"
)
_EXAM_COLUMNS = (
    "student_id, id, seq, title, exam_at, exam_duration_minutes, preparation_minutes, "
    "completed_preparation_minutes, topics, priority, notes"
)
_SESSION_COLUMNS = (
    "student_id, id, scope, proposal_id, seq, item_id, title, kind, start, end, "
    "duration_minutes, status, priority, topics, topic"
)
#: Proposal fields kept in ``planner_proposals.details``: the remainders too short
#: to schedule, the time conflicts, and what the student chose to leave out.
PROPOSAL_DETAIL_KEYS = (
    "trimmed",
    "conflicts",
    "deferred",
    "deferred_item_ids",
    # The horizon the proposal was built for, so resolving a conflict rebuilds
    # the same plan with one item left out, not a different one.
    "horizon_days",
    "start_date",
)


class PlannerStore(Protocol):
    """What the planner needs from storage: one state in, one state out."""

    def load(self, student_id: str) -> dict[str, Any]: ...

    def save(self, student_id: str, data: dict[str, Any]) -> None: ...

    def transaction(self, student_id: str) -> AbstractContextManager[dict[str, Any]]:
        """Yield the state with the write lock held, and save it on exit."""
        ...


class SqlitePlannerStore:
    """The planner state in the application database."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with db.session(self._db_path) as connection:
            yield connection

    def load(self, student_id: str) -> dict[str, Any]:
        with self._connection() as connection:
            return self._load(connection, student_id)

    def _load(self, connection: sqlite3.Connection, student_id: str) -> dict[str, Any]:
        state = empty_state()
        state["tasks"] = [
            _task_from_row(row)
            for row in connection.execute(
                "SELECT * FROM planner_tasks WHERE student_id = ? ORDER BY seq",
                (student_id,),
            ).fetchall()
        ]
        state["exams"] = [
            _exam_from_row(row)
            for row in connection.execute(
                "SELECT * FROM planner_exams WHERE student_id = ? ORDER BY seq",
                (student_id,),
            ).fetchall()
        ]
        state["availability"] = _availability_from_rows(
            connection.execute(
                "SELECT weekday, start_time, end_time FROM planner_availability "
                "WHERE student_id = ? ORDER BY weekday, seq",
                (student_id,),
            ).fetchall()
        )
        preferences = connection.execute(
            "SELECT session_minutes, break_minutes, max_daily_minutes "
            "FROM planner_preferences WHERE student_id = ?",
            (student_id,),
        ).fetchone()
        if preferences is not None:
            state["preferences"] = {
                "session_minutes": int(preferences["session_minutes"]),
                "break_minutes": int(preferences["break_minutes"]),
                "max_daily_minutes": int(preferences["max_daily_minutes"]),
            }
        state["approved_schedule"] = [
            _session_from_row(row)
            for row in connection.execute(
                "SELECT * FROM planner_sessions WHERE student_id = ? AND scope = ? "
                "ORDER BY start, seq",
                (student_id, APPROVED),
            ).fetchall()
        ]
        proposal = connection.execute(
            "SELECT id, created_at, feasible, unscheduled, details FROM planner_proposals "
            "WHERE student_id = ?",
            (student_id,),
        ).fetchone()
        if proposal is not None:
            sessions = [
                _session_from_row(row)
                for row in connection.execute(
                    "SELECT * FROM planner_sessions WHERE student_id = ? AND scope = ? "
                    "ORDER BY seq",
                    (student_id, PENDING),
                ).fetchall()
            ]
            state["pending_proposal"] = {
                "id": proposal["id"],
                "created_at": proposal["created_at"],
                "sessions": sessions,
                "unscheduled": json.loads(proposal["unscheduled"] or "[]"),
                "feasible": bool(proposal["feasible"]),
            }
            details = json.loads(proposal["details"] or "{}")
            for key in PROPOSAL_DETAIL_KEYS:
                if key in details:
                    state["pending_proposal"][key] = details[key]
        return state

    # --- write ---

    def save(self, student_id: str, data: dict[str, Any]) -> None:
        with self._connection() as connection:
            self._save(connection, student_id, data)

    def _save(self, connection: sqlite3.Connection, student_id: str, data: dict[str, Any]) -> None:
        proposal = data.get("pending_proposal")
        approved = list(data.get("approved_schedule") or [])
        for table in (
            "planner_sessions",
            "planner_proposals",
            "planner_preferences",
            "planner_availability",
            "planner_exams",
            "planner_tasks",
        ):
            connection.execute(f"DELETE FROM {table} WHERE student_id = ?", (student_id,))

        connection.executemany(
            f"INSERT INTO planner_tasks ({_TASK_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    student_id,
                    task["id"],
                    seq,
                    task["title"],
                    task.get("task_type", "assignment"),
                    task["deadline"],
                    int(task["duration_minutes"]),
                    int(task.get("completed_minutes", 0)),
                    task["priority"],
                    task["status"],
                    task.get("notes", ""),
                )
                for seq, task in enumerate(data.get("tasks") or [])
            ],
        )
        connection.executemany(
            f"INSERT INTO planner_exams ({_EXAM_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    student_id,
                    exam["id"],
                    seq,
                    exam["title"],
                    exam["exam_at"],
                    int(exam.get("exam_duration_minutes", 60)),
                    int(exam["preparation_minutes"]),
                    int(exam.get("completed_preparation_minutes", 0)),
                    json.dumps(list(exam.get("topics") or []), ensure_ascii=False),
                    exam["priority"],
                    exam.get("notes", ""),
                )
                for seq, exam in enumerate(data.get("exams") or [])
            ],
        )
        availability_rows = []
        for weekday, intervals in (data.get("availability") or {}).items():
            for seq, interval in enumerate(intervals):
                availability_rows.append(
                    (student_id, weekday, seq, interval["start"], interval["end"])
                )
        connection.executemany(
            "INSERT INTO planner_availability (student_id, weekday, seq, start_time, end_time) "
            "VALUES (?, ?, ?, ?, ?)",
            availability_rows,
        )
        preferences = data.get("preferences") or {}
        if preferences:
            connection.execute(
                "INSERT INTO planner_preferences "
                "(student_id, session_minutes, break_minutes, max_daily_minutes, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    student_id,
                    int(preferences["session_minutes"]),
                    int(preferences["break_minutes"]),
                    int(preferences["max_daily_minutes"]),
                    db.now_iso(),
                ),
            )
        if proposal is not None:
            connection.execute(
                "INSERT INTO planner_proposals "
                "(student_id, id, created_at, feasible, unscheduled, details) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    student_id,
                    proposal["id"],
                    proposal["created_at"],
                    int(bool(proposal.get("feasible", True))),
                    json.dumps(proposal.get("unscheduled") or [], ensure_ascii=False),
                    json.dumps(
                        {key: proposal[key] for key in PROPOSAL_DETAIL_KEYS if key in proposal},
                        ensure_ascii=False,
                    ),
                ),
            )
        session_rows = [
            _session_row(student_id, session, APPROVED, None, seq)
            for seq, session in enumerate(approved)
        ] + [
            _session_row(student_id, session, PENDING, proposal["id"], seq)
            for seq, session in enumerate((proposal or {}).get("sessions") or [])
        ]
        connection.executemany(
            f"INSERT INTO planner_sessions ({_SESSION_COLUMNS}) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            session_rows,
        )

    # --- one atomic read, change and write --------------------------------
    @contextmanager
    def transaction(self, student_id: str) -> Iterator[dict[str, Any]]:
        """Load, yield and save one student's state inside one transaction.

        ``BEGIN IMMEDIATE`` takes the write lock before the read, so two requests
        for the same student queue up instead of both reading the same state
        and the second one overwriting the first. Leaving the block with an
        exception rolls the whole thing back, which is how a refused action
        changes nothing.
        """
        with self._connection() as connection:
            connection.execute("BEGIN IMMEDIATE")
            state = self._load(connection, student_id)
            yield state
            self._save(connection, student_id, state)


# --- row mapping -----------------------------------------------------------


def _task_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "kind": "task",
        "task_type": row["task_type"],
        "deadline": row["deadline"],
        "duration_minutes": int(row["duration_minutes"]),
        "completed_minutes": int(row["completed_minutes"]),
        "priority": row["priority"],
        "status": row["status"],
        "notes": row["notes"],
    }


def _exam_from_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "title": row["title"],
        "kind": "exam",
        "exam_at": row["exam_at"],
        "exam_duration_minutes": int(row["exam_duration_minutes"]),
        "preparation_minutes": int(row["preparation_minutes"]),
        "completed_preparation_minutes": int(row["completed_preparation_minutes"]),
        "topics": json.loads(row["topics"] or "[]"),
        "priority": row["priority"],
        "notes": row["notes"],
    }


def _availability_from_rows(rows: Sequence[sqlite3.Row]) -> dict[str, list[dict[str, str]]]:
    availability: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        availability.setdefault(row["weekday"], []).append(
            {"start": row["start_time"], "end": row["end_time"]}
        )
    return availability


def _session_from_row(row: sqlite3.Row) -> dict[str, Any]:
    """Rebuild one session, deriving the calendar fields from start and end."""
    start = datetime.fromisoformat(row["start"])
    end = datetime.fromisoformat(row["end"])
    session: dict[str, Any] = {
        "id": row["id"],
        "item_id": row["item_id"],
        "title": row["title"],
        "kind": row["kind"],
        "start": row["start"],
        "end": row["end"],
        "date": start.date().isoformat(),
        "weekday": start.strftime("%A"),
        "start_time": start.strftime("%H:%M"),
        "end_time": end.strftime("%H:%M"),
        "duration_minutes": int(row["duration_minutes"]),
        "status": row["status"],
        "priority": row["priority"],
        "topics": json.loads(row["topics"] or "[]"),
    }
    if row["topic"]:
        session["topic"] = row["topic"]
    return session


def _session_row(
    student_id: str,
    session: dict[str, Any],
    scope: str,
    proposal_id: str | None,
    seq: int,
) -> tuple[Any, ...]:
    return (
        student_id,
        session["id"],
        scope,
        proposal_id,
        seq,
        session["item_id"],
        session["title"],
        session["kind"],
        session["start"],
        session["end"],
        int(session["duration_minutes"]),
        session["status"],
        session["priority"],
        json.dumps(list(session.get("topics") or []), ensure_ascii=False),
        session.get("topic"),
    )
