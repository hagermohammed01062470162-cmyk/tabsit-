"""The adaptive part of the student's profile: which explanation worked, where.

The mastery table already records what the student knows per topic. This table
records the other half: which teaching strategy was used on that topic and how
the answers that followed went. The selector reads it, so a strategy that keeps
failing for one student stops being chosen for that student's topic.

One row per (student, topic, strategy), which is why the table can answer both
"what has worked for this student" and "what has worked on this topic" without a
scan.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from app.storage import db


@dataclass(frozen=True)
class StrategyRecord:
    """How one strategy has done on one topic for one student."""

    topic: str
    strategy_id: str
    exposures: int
    attempts: int
    correct: int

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

    def record_exposure(self, *, student_id: str, topic: str, strategy_id: str) -> None:
        """Record that a strategy explained a topic."""
        self._upsert(student_id=student_id, topic=topic, strategy_id=strategy_id, exposures=1)

    def record_answer(
        self, *, student_id: str, topic: str, strategy_id: str, correct: bool
    ) -> None:
        """Record the outcome of one graded answer under a strategy."""
        self._upsert(
            student_id=student_id,
            topic=topic,
            strategy_id=strategy_id,
            attempts=1,
            correct=1 if correct else 0,
        )

    def _upsert(
        self,
        *,
        student_id: str,
        topic: str,
        strategy_id: str,
        exposures: int = 0,
        attempts: int = 0,
        correct: int = 0,
    ) -> None:
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO learning_profiles "
                "(student_id, topic, strategy_id, exposures, attempts, correct, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (student_id, topic, strategy_id) DO UPDATE SET "
                "exposures = exposures + excluded.exposures, "
                "attempts = attempts + excluded.attempts, "
                "correct = correct + excluded.correct, "
                "updated_at = excluded.updated_at",
                (
                    student_id,
                    " ".join((topic or "").split())[:200],
                    strategy_id,
                    exposures,
                    attempts,
                    correct,
                    db.now_iso(),
                ),
            )

    def records(self, student_id: str) -> list[StrategyRecord]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT topic, strategy_id, exposures, attempts, correct "
                "FROM learning_profiles WHERE student_id = ? "
                "ORDER BY topic, strategy_id",
                (student_id,),
            ).fetchall()
        return [
            StrategyRecord(
                topic=row["topic"],
                strategy_id=row["strategy_id"],
                exposures=row["exposures"],
                attempts=row["attempts"],
                correct=row["correct"],
            )
            for row in rows
        ]

    def strategy_for(self, *, student_id: str, topic: str) -> str | None:
        """The strategy most recently used on this topic, if any."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT strategy_id FROM learning_profiles "
                "WHERE student_id = ? AND topic = ? ORDER BY updated_at DESC LIMIT 1",
                (student_id, " ".join((topic or "").split())[:200]),
            ).fetchone()
        return None if row is None else row["strategy_id"]

    def strategy_performance(self, student_id: str) -> dict[str, dict[str, float]]:
        """Per strategy: attempts, correct and accuracy across this student's topics."""
        totals: dict[str, dict[str, float]] = {}
        for record in self.records(student_id):
            bucket = totals.setdefault(record.strategy_id, {"attempts": 0, "correct": 0})
            bucket["attempts"] += record.attempts
            bucket["correct"] += record.correct
        for bucket in totals.values():
            attempts = bucket["attempts"]
            bucket["accuracy"] = bucket["correct"] / attempts if attempts else 0.0
        return totals
