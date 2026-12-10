"""The adaptive part of the student's profile: which explanation worked, where.

The mastery table already records what the student knows per topic. This table
records the other half: which teaching strategy was used on that topic and how
the answers that followed went. The selector reads it, so a strategy that keeps
failing for one student stops being chosen for that student's topic.

One row per (student, subject, topic, strategy). The subject matters because a
strategy that worked in a networks course is not evidence for a marketing one,
so the selector prefers the subject's own record and only falls back to the
student-wide one when the subject has not measured that strategy yet. Rows
written before the subject was stored keep an empty subject, which is exactly
that student-wide tier.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from app.storage import db

#: How many answers a subject needs on a strategy before its own figure is used.
MIN_SUBJECT_ATTEMPTS = 2


@dataclass(frozen=True)
class StrategyRecord:
    """How one strategy has done on one topic for one student."""

    topic: str
    strategy_id: str
    exposures: int
    attempts: int
    correct: int
    subject_id: str = ""

    @property
    def accuracy(self) -> float:
        return self.correct / self.attempts if self.attempts else 0.0


class LearningProfileStore:
    """Reads and writes :class:`StrategyRecord` rows."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with db.session(self._db_path) as connection:
            yield connection

    def record_exposure(
        self, *, student_id: str, subject_id: str = "", topic: str, strategy_id: str
    ) -> None:
        """Record that a strategy explained a topic in one subject."""
        self._upsert(
            student_id=student_id,
            subject_id=subject_id,
            topic=topic,
            strategy_id=strategy_id,
            exposures=1,
        )

    def record_answer(
        self,
        *,
        student_id: str,
        subject_id: str = "",
        topic: str,
        strategy_id: str,
        correct: bool,
    ) -> None:
        """Record the outcome of one graded answer under a strategy."""
        self._upsert(
            student_id=student_id,
            subject_id=subject_id,
            topic=topic,
            strategy_id=strategy_id,
            attempts=1,
            correct=1 if correct else 0,
        )

    def _upsert(
        self,
        *,
        student_id: str,
        subject_id: str,
        topic: str,
        strategy_id: str,
        exposures: int = 0,
        attempts: int = 0,
        correct: int = 0,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO learning_profiles "
                "(student_id, subject_id, topic, strategy_id, exposures, attempts, correct, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (student_id, subject_id, topic, strategy_id) DO UPDATE SET "
                "exposures = exposures + excluded.exposures, "
                "attempts = attempts + excluded.attempts, "
                "correct = correct + excluded.correct, "
                "updated_at = excluded.updated_at",
                (
                    student_id,
                    subject_id or "",
                    " ".join((topic or "").split())[:200],
                    strategy_id,
                    exposures,
                    attempts,
                    correct,
                    db.now_iso(),
                ),
            )

    def records(self, student_id: str, subject_id: str | None = None) -> list[StrategyRecord]:
        """Every stored row, or only one subject's when ``subject_id`` is given."""
        query = (
            "SELECT topic, strategy_id, subject_id, exposures, attempts, correct "
            "FROM learning_profiles WHERE student_id = ?"
        )
        params: list[str] = [student_id]
        if subject_id is not None:
            query += " AND subject_id = ?"
            params.append(subject_id)
        query += " ORDER BY topic, strategy_id"
        with self._connection() as connection:
            rows = connection.execute(query, params).fetchall()
        return [
            StrategyRecord(
                topic=row["topic"],
                strategy_id=row["strategy_id"],
                exposures=row["exposures"],
                attempts=row["attempts"],
                correct=row["correct"],
                subject_id=row["subject_id"],
            )
            for row in rows
        ]

    def strategy_for(self, *, student_id: str, subject_id: str = "", topic: str) -> str | None:
        """The strategy most recently used on this topic, this subject first."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT strategy_id FROM learning_profiles "
                "WHERE student_id = ? AND topic = ? AND subject_id IN (?, '') "
                "ORDER BY (subject_id = ?) DESC, updated_at DESC LIMIT 1",
                (student_id, " ".join((topic or "").split())[:200], subject_id, subject_id),
            ).fetchone()
        return None if row is None else row["strategy_id"]

    def strategy_performance(
        self, *, student_id: str, subject_id: str | None = None
    ) -> dict[str, dict[str, float]]:
        """Per strategy: exposures, attempts, correct and accuracy.

        Without ``subject_id`` this is the whole account, which is the tier the
        selector falls back to when a subject has not measured a strategy yet.
        """
        totals: dict[str, dict[str, float]] = {}
        for record in self.records(student_id, subject_id):
            bucket = totals.setdefault(
                record.strategy_id, {"exposures": 0, "attempts": 0, "correct": 0}
            )
            bucket["exposures"] += record.exposures
            bucket["attempts"] += record.attempts
            bucket["correct"] += record.correct
        for bucket in totals.values():
            attempts = bucket["attempts"]
            bucket["accuracy"] = bucket["correct"] / attempts if attempts else 0.0
        return totals

    def performance_for(self, *, student_id: str, subject_id: str) -> dict[str, dict[str, float]]:
        """What the selector reads for one subject: its own evidence, then the rest.

        A strategy the subject has measured at least :data:`MIN_SUBJECT_ATTEMPTS`
        times is judged on the subject's own answers. Anything thinner is judged
        on the whole account, because a handful of answers in one subject is not
        a measurement yet.
        """
        merged = self.strategy_performance(student_id=student_id)
        own = self.strategy_performance(student_id=student_id, subject_id=subject_id)
        for strategy_id, bucket in own.items():
            if bucket["attempts"] >= MIN_SUBJECT_ATTEMPTS:
                merged[strategy_id] = bucket
        return merged
