"""Data access for subjects, materials, chunks, quizzes, mastery and activity.

Every method takes the owning student's id and every statement filters on it.
There is no method here that can read or write another student's row, which is
what makes the isolation a property of the data layer rather than a rule each
endpoint has to remember.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Sequence

import numpy as np

from app.core.arabic import normalize_arabic, tokenize
from app.core.chunking import Chunk
from app.core.errors import (
    ConflictError,
    InvalidRequestError,
    StorageError,
    SubjectNotFoundError,
)
from app.core.index import ChunkRecord
from app.storage import db

#: How many times one upload retries when another upload into the same subject
#: took the next sequence number first. The number is per subject, so this only
#: happens when two uploads into one subject overlap; the loser takes the number
#: after the winner instead of failing.
_SEQ_ATTEMPTS = 3


@dataclass(frozen=True)
class Subject:
    """A study subject owned by the student."""

    id: str
    name: str
    created_at: str
    material_count: int = 0
    chunk_count: int = 0


@dataclass(frozen=True)
class QuizQuestionInput:
    """One validated question, ready to store.

    ``kind`` is one of mcq, true_false, fill_blank, short_answer. Only the
    choice types use ``correct_index``; only fill_blank uses ``reference`` plus
    ``accepted``; short_answer carries ``reference`` and ``rubric`` for the
    model's grader.
    """

    question: str
    options: tuple[str, ...]
    correct_index: int
    explanation: str
    quote: str
    material: str
    page: int
    chunk_id: str
    topic: str
    kind: str = "mcq"
    correct_bool: bool | None = None
    accepted: tuple[str, ...] = ()
    reference: str = ""
    language: str = "ar"
    rubric: str = ""
    #: What the cited unit is called: page, slide, sheet, table or file.
    page_kind: str = "page"


@dataclass(frozen=True)
class QuizQuestion:
    """A stored question, including the answer that must not be shown early."""

    id: str
    quiz_id: str
    ordinal: int
    question: str
    options: tuple[str, ...]
    correct_index: int
    explanation: str
    quote: str
    material: str
    page: int
    chunk_id: str
    topic: str
    kind: str = "mcq"
    correct_bool: bool | None = None
    accepted: tuple[str, ...] = ()
    reference: str = ""
    language: str = "ar"
    rubric: str = ""
    page_kind: str = "page"


@dataclass(frozen=True)
class Quiz:
    """A stored quiz with its questions in order."""

    id: str
    subject_id: str
    created_at: str
    questions: tuple[QuizQuestion, ...]


@dataclass(frozen=True)
class ActivityEvent:
    """One entry of the recent-activity feed."""

    id: str
    type: str
    text: str
    at: str
    subject: str | None
    action: str | None = None
    #: The quiz a quiz line points at; None for a question.
    ref_id: str | None = None
    #: What the line showed when it was written (a question's answer and quotes).
    detail: dict = field(default_factory=dict)
    subject_id: str | None = None


@dataclass(frozen=True)
class DailyAnswers:
    """What a student answered on one day."""

    date: str
    answered: int
    correct: int


@dataclass(frozen=True)
class Mastery:
    """Stored mastery for one topic of one subject."""

    subject_id: str
    topic: str
    value: float
    attempts: int
    correct: int
    updated_at: str


@dataclass(frozen=True)
class Material:
    """An uploaded PDF or image inside a subject."""

    id: str
    subject_id: str
    seq: int
    filename: str
    page_count: int
    char_count: int
    chunk_count: int
    created_at: str
    kind: str = "pdf"
    vision_pages: int = 0
    vision_failed: int = 0
    #: page, slide, sheet, table or file: what one numbered unit of it is called.
    page_kind: str = "page"


#: Everything a student owns, in the order deleting it leaves no orphans.
_CLEARED_TABLES = (
    "planner_sessions",
    "planner_proposals",
    "planner_availability",
    "planner_preferences",
    "planner_exams",
    "planner_tasks",
    "quiz_answers",
    "quiz_questions",
    "quizzes",
    "chunks",
    "materials",
    "activity_events",
    "mastery",
    "learning_profiles",
)


class Repository:
    """All SQL lives here."""

    def __init__(self, db_path: Path, *, fold_hamza: bool = True, fold_taa_marbuta: bool = True):
        self._db_path = db_path
        self._fold_hamza = fold_hamza
        self._fold_taa_marbuta = fold_taa_marbuta

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with db.session(self._db_path) as connection:
            yield connection

    # --- subjects ----------------------------------------------------------
    def create_subject(self, student_id: str, name: str) -> Subject:
        cleaned = name.strip()
        if not cleaned:
            raise InvalidRequestError("اسم المادة مطلوب.")
        subject_id = uuid.uuid4().hex
        created_at = db.now_iso()
        with self._connection() as connection:
            exists = connection.execute(
                "SELECT 1 FROM subjects WHERE student_id = ? AND name = ? COLLATE NOCASE",
                (student_id, cleaned),
            ).fetchone()
            if exists:
                raise ConflictError()
            connection.execute(
                "INSERT INTO subjects (id, student_id, name, created_at, version) "
                "VALUES (?, ?, ?, ?, 0)",
                (subject_id, student_id, cleaned, created_at),
            )
        return Subject(id=subject_id, name=cleaned, created_at=created_at)

    def list_subjects(self, student_id: str) -> list[Subject]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT s.id, s.name, s.created_at,
                       (SELECT COUNT(*) FROM materials m WHERE m.subject_id = s.id) AS material_count,
                       (SELECT COUNT(*) FROM chunks c WHERE c.subject_id = s.id) AS chunk_count
                FROM subjects s
                WHERE s.student_id = ?
                ORDER BY s.created_at
                """,
                (student_id,),
            ).fetchall()
        return [
            Subject(
                id=row["id"],
                name=row["name"],
                created_at=row["created_at"],
                material_count=row["material_count"],
                chunk_count=row["chunk_count"],
            )
            for row in rows
        ]

    def get_subject(self, student_id: str, subject_id: str) -> Subject | None:
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT s.id, s.name, s.created_at,
                       (SELECT COUNT(*) FROM materials m WHERE m.subject_id = s.id) AS material_count,
                       (SELECT COUNT(*) FROM chunks c WHERE c.subject_id = s.id) AS chunk_count
                FROM subjects s WHERE s.id = ? AND s.student_id = ?
                """,
                (subject_id, student_id),
            ).fetchone()
        if row is None:
            return None
        return Subject(
            id=row["id"],
            name=row["name"],
            created_at=row["created_at"],
            material_count=row["material_count"],
            chunk_count=row["chunk_count"],
        )

    def subject_version(self, student_id: str, subject_id: str) -> int | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT version FROM subjects WHERE id = ? AND student_id = ?",
                (subject_id, student_id),
            ).fetchone()
        return None if row is None else int(row["version"])

    def delete_subject(self, student_id: str, subject_id: str) -> list[str]:
        """Delete a subject and everything under it; return stored file paths."""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT stored_path FROM materials WHERE subject_id = ? AND student_id = ?",
                (subject_id, student_id),
            ).fetchall()
            cursor = connection.execute(
                "DELETE FROM subjects WHERE id = ? AND student_id = ?", (subject_id, student_id)
            )
            if cursor.rowcount == 0:
                return []
        return [row["stored_path"] for row in rows]

    # --- materials ---------------------------------------------------------
    def next_material_seq(self, student_id: str, subject_id: str) -> int:
        """Sequence number the next upload into ``subject_id`` will receive."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM materials "
                "WHERE subject_id = ? AND student_id = ?",
                (subject_id, student_id),
            ).fetchone()
        return int(row["next_seq"])

    def create_material(
        self,
        student_id: str,
        *,
        material_id: str,
        subject_id: str,
        filename: str,
        stored_path: str,
        page_count: int,
        char_count: int,
        chunks: Sequence[Chunk],
        vectors: np.ndarray,
        kind: str = "pdf",
        vision_pages: int = 0,
        vision_failed: int = 0,
        page_kind: str = "page",
    ) -> Material:
        created_at = db.now_iso()
        if len(chunks) != len(vectors):
            raise StorageError("عدد المقاطع لا يطابق عدد المتجهات.")
        with self._connection() as connection:
            owner = connection.execute(
                "SELECT 1 FROM subjects WHERE id = ? AND student_id = ?",
                (subject_id, student_id),
            ).fetchone()
            if owner is None:
                raise SubjectNotFoundError()
            seq = 0
            for attempt in range(_SEQ_ATTEMPTS):
                row = connection.execute(
                    "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM materials "
                    "WHERE subject_id = ? AND student_id = ?",
                    (subject_id, student_id),
                ).fetchone()
                seq = int(row["next_seq"])
                try:
                    connection.execute(
                        """
                        INSERT INTO materials
                            (id, student_id, subject_id, seq, filename, stored_path, page_count,
                             char_count, kind, vision_pages, vision_failed, page_kind, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            material_id,
                            student_id,
                            subject_id,
                            seq,
                            filename,
                            stored_path,
                            page_count,
                            char_count,
                            kind,
                            vision_pages,
                            vision_failed,
                            page_kind,
                            created_at,
                        ),
                    )
                except sqlite3.IntegrityError:
                    # Another upload into this subject took that number first.
                    connection.rollback()
                    if attempt + 1 >= _SEQ_ATTEMPTS:
                        raise StorageError(
                            "تعذّر حفظ الملف في هذه المادة. جرّب رفعه مرة أخرى."
                        ) from None
                    continue
                break
            connection.executemany(
                """
                INSERT INTO chunks
                    (id, student_id, material_id, subject_id, page, ordinal, heading, text,
                     norm_text, token_estimate, text_quality, embedding)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        f"m{seq}-p{chunk.page}-c{chunk.ordinal}",
                        student_id,
                        material_id,
                        subject_id,
                        chunk.page,
                        chunk.ordinal,
                        chunk.heading,
                        chunk.text,
                        normalize_arabic(
                            chunk.text,
                            fold_hamza=self._fold_hamza,
                            fold_taa_marbuta=self._fold_taa_marbuta,
                        ),
                        chunk.token_estimate,
                        getattr(chunk, "text_quality", "ok"),
                        np.asarray(vector, dtype=np.float32).tobytes(),
                    )
                    for chunk, vector in zip(chunks, vectors)
                ],
            )
            connection.execute(
                "UPDATE subjects SET version = version + 1 WHERE id = ? AND student_id = ?",
                (subject_id, student_id),
            )
        return Material(
            id=material_id,
            subject_id=subject_id,
            seq=seq,
            filename=filename,
            page_count=page_count,
            char_count=char_count,
            chunk_count=len(chunks),
            created_at=created_at,
            kind=kind,
            vision_pages=vision_pages,
            vision_failed=vision_failed,
            page_kind=page_kind,
        )

    def list_materials(self, student_id: str, subject_id: str) -> list[Material]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT m.id, m.subject_id, m.seq, m.filename, m.page_count, m.char_count,
                       m.kind, m.vision_pages, m.vision_failed, m.page_kind, m.created_at,
                       (SELECT COUNT(*) FROM chunks c WHERE c.material_id = m.id) AS chunk_count
                FROM materials m
                WHERE m.subject_id = ? AND m.student_id = ?
                ORDER BY m.seq
                """,
                (subject_id, student_id),
            ).fetchall()
        return [
            Material(
                id=row["id"],
                subject_id=row["subject_id"],
                seq=row["seq"],
                filename=row["filename"],
                page_count=row["page_count"],
                char_count=row["char_count"],
                chunk_count=row["chunk_count"],
                created_at=row["created_at"],
                kind=row["kind"],
                vision_pages=row["vision_pages"],
                vision_failed=row["vision_failed"],
                page_kind=row["page_kind"] or "page",
            )
            for row in rows
        ]

    def delete_material(self, student_id: str, material_id: str) -> tuple[str, str] | None:
        """Delete one material; return ``(subject_id, stored_path)``."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT subject_id, stored_path FROM materials WHERE id = ? AND student_id = ?",
                (material_id, student_id),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "DELETE FROM materials WHERE id = ? AND student_id = ?",
                (material_id, student_id),
            )
            connection.execute(
                "UPDATE subjects SET version = version + 1 WHERE id = ? AND student_id = ?",
                (row["subject_id"], student_id),
            )
            return str(row["subject_id"]), str(row["stored_path"])

    # --- the settings a student chose --------------------------------------

    def get_preferences(self, student_id: str) -> dict[str, str]:
        """The appearance and read-images choices stored for one student."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT theme, read_images FROM students WHERE id = ?", (student_id,)
            ).fetchone()
        if row is None:
            return {"theme": "light", "read_images": ""}
        return {
            "theme": str(row["theme"] or "light"),
            "read_images": str(row["read_images"] or ""),
        }

    def set_preferences(
        self,
        student_id: str,
        *,
        theme: str | None = None,
        read_images: str | None = None,
    ) -> None:
        """Store the choices that changed; the others keep their stored value."""
        updates: list[str] = []
        values: list[str] = []
        if theme is not None:
            updates.append("theme = ?")
            values.append(theme)
        if read_images is not None:
            updates.append("read_images = ?")
            values.append(read_images)
        if not updates:
            return
        values.append(student_id)
        try:
            with self._connection() as connection:
                connection.execute(
                    f"UPDATE students SET {', '.join(updates)} WHERE id = ?", tuple(values)
                )
        except sqlite3.Error as exc:  # pragma: no cover - defensive
            raise StorageError() from exc

    def clear_student_data(self, student_id: str) -> None:
        """Remove everything a student made, keeping the account itself.

        The files on disk belong to the materials this deletes, so the caller
        removes them first; nothing here touches the filesystem.
        """
        try:
            with self._connection() as connection:
                for table in _CLEARED_TABLES:
                    connection.execute(f"DELETE FROM {table} WHERE student_id = ?", (student_id,))
        except sqlite3.Error as exc:  # pragma: no cover - defensive
            raise StorageError() from exc

    def stored_paths(self, student_id: str) -> list[str]:
        """Every stored file this student owns, as paths relative to the data folder."""
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT stored_path FROM materials WHERE student_id = ?", (student_id,)
            ).fetchall()
        return [str(row["stored_path"]) for row in rows]

    def export_rows(self, student_id: str) -> dict:
        """Everything this student made, as plain rows, for the data export.

        Materials are described, not included: no file bytes and no stored path.
        Chunks and their vectors are derived from the files and are left out.
        """
        with self._connection() as connection:

            def rows(sql: str) -> list[dict]:
                return [dict(row) for row in connection.execute(sql, (student_id,)).fetchall()]

            subjects = rows(
                "SELECT id, name, created_at FROM subjects WHERE student_id = ? ORDER BY created_at"
            )
            materials = rows(
                "SELECT m.id, m.subject_id, m.filename, m.kind, m.page_kind, m.page_count, "
                "m.char_count, m.vision_pages, m.vision_failed, m.created_at, "
                "(SELECT COUNT(*) FROM chunks c WHERE c.material_id = m.id) AS chunk_count "
                "FROM materials m WHERE m.student_id = ? ORDER BY m.subject_id, m.seq"
            )
            quizzes = rows(
                "SELECT id, subject_id, created_at FROM quizzes WHERE student_id = ? "
                "ORDER BY created_at"
            )
            questions = rows(
                "SELECT quiz_id, id, ordinal, kind, question, options, correct_index, correct_bool, "
                "accepted, reference, explanation, quote, material, page, page_kind, topic, "
                "language FROM quiz_questions WHERE student_id = ? ORDER BY quiz_id, ordinal"
            )
            answers = rows(
                "SELECT quiz_id, question_id, kind, chosen_index, answer_text, correct, answered_at "
                "FROM quiz_answers WHERE student_id = ? ORDER BY answered_at"
            )
            mastery = rows(
                "SELECT subject_id, topic, value, attempts, correct, updated_at FROM mastery "
                "WHERE student_id = ? ORDER BY subject_id, topic"
            )
            activity = rows(
                "SELECT id, kind, subject_id, text, ref_id, detail, created_at FROM activity_events "
                "WHERE student_id = ? ORDER BY created_at"
            )
        by_quiz: dict[str, dict] = {quiz["id"]: {**quiz, "questions": []} for quiz in quizzes}
        answer_of = {(row["quiz_id"], row["question_id"]): row for row in answers}
        for question in questions:
            for key in ("options", "accepted"):
                question[key] = json.loads(question[key] or "[]")
            answer = answer_of.get((question["quiz_id"], question["id"]))
            question["your_answer"] = (
                None
                if answer is None
                else {
                    "chosen_index": answer["chosen_index"],
                    "answer_text": answer["answer_text"],
                    "correct": bool(answer["correct"]),
                    "answered_at": answer["answered_at"],
                }
            )
            quiz = by_quiz.get(question.pop("quiz_id"))
            if quiz is not None:
                quiz["questions"].append(question)
        for event in activity:
            event["detail"] = json.loads(event["detail"] or "{}")
        return {
            "subjects": subjects,
            "materials": materials,
            "quizzes": list(by_quiz.values()),
            "mastery": mastery,
            "activity": activity,
        }

    # --- retrieval rows ----------------------------------------------------
    def load_chunk_records(self, student_id: str, subject_id: str) -> list[ChunkRecord]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT c.id, c.page, c.heading, c.text, c.norm_text, c.embedding,
                       c.text_quality, m.filename, m.id AS material_id, m.page_kind
                FROM chunks c JOIN materials m ON m.id = c.material_id
                WHERE c.subject_id = ? AND c.student_id = ?
                ORDER BY m.seq, c.page, c.ordinal
                """,
                (subject_id, student_id),
            ).fetchall()
        return [
            ChunkRecord(
                chunk_id=row["id"],
                material=row["filename"],
                page=int(row["page"]),
                heading=row["heading"],
                text=row["text"],
                tokens=tuple(tokenize(row["norm_text"])),
                vector=np.frombuffer(row["embedding"], dtype=np.float32),
                material_id=str(row["material_id"]),
                text_quality=row["text_quality"] or "ok",
                page_kind=row["page_kind"] or "page",
            )
            for row in rows
        ]

    # --- activity feed -----------------------------------------------------
    def record_activity(
        self,
        student_id: str,
        *,
        subject_id: str | None,
        kind: str,
        text: str,
        ref_id: str | None = None,
        detail: dict | None = None,
    ) -> None:
        """Append one entry to the student's recent-activity feed."""
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO activity_events "
                "(id, student_id, subject_id, kind, text, created_at, ref_id, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    uuid.uuid4().hex,
                    student_id,
                    subject_id,
                    kind,
                    text.strip()[:300],
                    db.now_iso(),
                    ref_id,
                    json.dumps(detail or {}, ensure_ascii=False),
                ),
            )

    def _normalized(self, text: str | None) -> str:
        """The form history search compares in: the retrieval normalization, casefolded."""
        return normalize_arabic(
            text or "",
            fold_hamza=self._fold_hamza,
            fold_taa_marbuta=self._fold_taa_marbuta,
        ).casefold()

    def list_activity(
        self,
        student_id: str,
        limit: int = 20,
        *,
        q: str | None = None,
        kind: str | None = None,
        subject_id: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[ActivityEvent]:
        """Newest first, with the subject name when the event belongs to one.

        Every filter is optional and they combine. ``q`` matches the event text
        after the same Arabic normalization retrieval uses, so a search for
        "الاسئلة" finds "الأسئلة". ``since`` and ``until`` are UTC instants:
        ``since <= created_at < until``.
        """
        clauses = ["a.student_id = ?"]
        values: list[object] = [student_id]
        if kind:
            clauses.append("a.kind = ?")
            values.append(kind)
        if subject_id:
            clauses.append("a.subject_id = ?")
            values.append(subject_id)
        if since:
            clauses.append("a.created_at >= ?")
            values.append(since)
        if until:
            clauses.append("a.created_at < ?")
            values.append(until)
        needle = self._normalized(q).strip() if q else ""
        if needle:
            clauses.append("instr(tabsit_norm(a.text), ?) > 0")
            values.append(needle)
        values.append(limit)
        with self._connection() as connection:
            if needle:
                connection.create_function("tabsit_norm", 1, self._normalized, deterministic=True)
            rows = connection.execute(
                f"""
                SELECT a.id, a.kind, a.text, a.created_at, a.ref_id, a.subject_id,
                       s.name AS subject
                FROM activity_events a LEFT JOIN subjects s ON s.id = a.subject_id
                WHERE {" AND ".join(clauses)}
                ORDER BY a.created_at DESC, a.rowid DESC
                LIMIT ?
                """,
                tuple(values),
            ).fetchall()
        return [
            ActivityEvent(
                id=row["id"],
                type=row["kind"],
                text=row["text"],
                at=row["created_at"],
                subject=row["subject"],
                ref_id=row["ref_id"],
                subject_id=row["subject_id"],
            )
            for row in rows
        ]

    def get_activity(self, student_id: str, event_id: str) -> ActivityEvent | None:
        """One event with what it stored. Another student's id reads as missing."""
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT a.id, a.kind, a.text, a.created_at, a.ref_id, a.detail, a.subject_id,
                       s.name AS subject
                FROM activity_events a LEFT JOIN subjects s ON s.id = a.subject_id
                WHERE a.id = ? AND a.student_id = ?
                """,
                (event_id, student_id),
            ).fetchone()
        if row is None:
            return None
        try:
            detail = json.loads(row["detail"] or "{}")
        except ValueError:
            detail = {}
        return ActivityEvent(
            id=row["id"],
            type=row["kind"],
            text=row["text"],
            at=row["created_at"],
            subject=row["subject"],
            ref_id=row["ref_id"],
            detail=detail if isinstance(detail, dict) else {},
            subject_id=row["subject_id"],
        )

    def delete_activity(self, student_id: str, event_id: str) -> bool:
        """Remove one history line. Nothing it points at is touched."""
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM activity_events WHERE id = ? AND student_id = ?",
                (event_id, student_id),
            )
        return cursor.rowcount > 0

    # --- quizzes -----------------------------------------------------------
    def create_quiz(
        self, student_id: str, *, subject_id: str, questions: Sequence[QuizQuestionInput]
    ) -> Quiz:
        """Store a generated quiz and return it with its assigned question ids."""
        quiz_id = uuid.uuid4().hex
        created_at = db.now_iso()
        stored: list[QuizQuestion] = []
        with self._connection() as connection:
            owner = connection.execute(
                "SELECT 1 FROM subjects WHERE id = ? AND student_id = ?",
                (subject_id, student_id),
            ).fetchone()
            if owner is None:
                raise SubjectNotFoundError()
            connection.execute(
                "INSERT INTO quizzes (id, student_id, subject_id, created_at) VALUES (?, ?, ?, ?)",
                (quiz_id, student_id, subject_id, created_at),
            )
            for ordinal, question in enumerate(questions, start=1):
                question_id = f"q{ordinal}"
                connection.execute(
                    """
                    INSERT INTO quiz_questions
                        (id, student_id, quiz_id, ordinal, question, options, correct_index,
                         explanation, quote, material, page, chunk_id, topic, kind, correct_bool,
                         accepted, reference, language, rubric, page_kind)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        question_id,
                        student_id,
                        quiz_id,
                        ordinal,
                        question.question,
                        json.dumps(list(question.options), ensure_ascii=False),
                        question.correct_index,
                        question.explanation,
                        question.quote,
                        question.material,
                        question.page,
                        question.chunk_id,
                        question.topic,
                        question.kind,
                        None if question.correct_bool is None else int(question.correct_bool),
                        json.dumps(list(question.accepted), ensure_ascii=False),
                        question.reference,
                        question.language,
                        question.rubric,
                        question.page_kind,
                    ),
                )
                stored.append(
                    QuizQuestion(
                        id=question_id,
                        quiz_id=quiz_id,
                        ordinal=ordinal,
                        question=question.question,
                        options=question.options,
                        correct_index=question.correct_index,
                        explanation=question.explanation,
                        quote=question.quote,
                        material=question.material,
                        page=question.page,
                        chunk_id=question.chunk_id,
                        topic=question.topic,
                        kind=question.kind,
                        correct_bool=question.correct_bool,
                        accepted=question.accepted,
                        reference=question.reference,
                        language=question.language,
                        rubric=question.rubric,
                        page_kind=question.page_kind,
                    )
                )
        return Quiz(
            id=quiz_id, subject_id=subject_id, created_at=created_at, questions=tuple(stored)
        )

    def get_quiz(self, student_id: str, quiz_id: str) -> Quiz | None:
        """Load a quiz with all of its questions."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT id, subject_id, created_at FROM quizzes WHERE id = ? AND student_id = ?",
                (quiz_id, student_id),
            ).fetchone()
            if row is None:
                return None
            question_rows = connection.execute(
                """
                SELECT id, quiz_id, ordinal, question, options, correct_index, explanation,
                       quote, material, page, chunk_id, topic, kind, correct_bool,
                       accepted, reference, language, rubric, page_kind
                FROM quiz_questions WHERE quiz_id = ? ORDER BY ordinal
                """,
                (quiz_id,),
            ).fetchall()
        return Quiz(
            id=row["id"],
            subject_id=row["subject_id"],
            created_at=row["created_at"],
            questions=tuple(_to_question(question_row) for question_row in question_rows),
        )

    def record_answer(
        self,
        student_id: str,
        *,
        quiz_id: str,
        question_id: str,
        correct: bool,
        chosen_index: int | None = None,
        answer_text: str = "",
        kind: str = "mcq",
    ) -> bool:
        """Store one answer. False when the question was already answered."""
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO quiz_answers
                    (quiz_id, student_id, question_id, chosen_index, correct, answered_at,
                     answer_text, kind)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    quiz_id,
                    student_id,
                    question_id,
                    -1 if chosen_index is None else chosen_index,
                    int(correct),
                    db.now_iso(),
                    answer_text,
                    kind,
                ),
            )
            return cursor.rowcount > 0

    def quiz_score(self, student_id: str, quiz_id: str) -> tuple[int, int, int]:
        """Return ``(answered, correct, total questions)`` for a quiz."""
        with self._connection() as connection:
            answered = connection.execute(
                "SELECT COUNT(*) AS n, COALESCE(SUM(correct), 0) AS c "
                "FROM quiz_answers WHERE quiz_id = ? AND student_id = ?",
                (quiz_id, student_id),
            ).fetchone()
            total = connection.execute(
                "SELECT COUNT(*) AS n FROM quiz_questions WHERE quiz_id = ? AND student_id = ?",
                (quiz_id, student_id),
            ).fetchone()
        return int(answered["n"]), int(answered["c"]), int(total["n"])

    # --- mastery -----------------------------------------------------------
    def list_mastery(self, student_id: str, subject_id: str) -> list[Mastery]:
        """All stored mastery rows of a subject, strongest first."""
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT subject_id, topic, value, attempts, correct, updated_at
                FROM mastery
                WHERE subject_id = ? AND student_id = ?
                ORDER BY value DESC, topic
                """,
                (subject_id, student_id),
            ).fetchall()
        return [
            Mastery(
                subject_id=row["subject_id"],
                topic=row["topic"],
                value=float(row["value"]),
                attempts=int(row["attempts"]),
                correct=int(row["correct"]),
                updated_at=row["updated_at"],
            )
            for row in rows
        ]

    def delete_mastery(self, student_id: str, subject_id: str, topic: str | None = None) -> int:
        """Forget mastery for one topic, or for every topic of a subject.

        Only the estimate goes: the graded answers stay, because they are the
        history the progress chart is drawn from, and the learning profile stays,
        because which explanation worked is a different claim from what is known.
        """
        with self._connection() as connection:
            if topic is None:
                cursor = connection.execute(
                    "DELETE FROM mastery WHERE subject_id = ? AND student_id = ?",
                    (subject_id, student_id),
                )
            else:
                cursor = connection.execute(
                    "DELETE FROM mastery WHERE subject_id = ? AND topic = ? AND student_id = ?",
                    (subject_id, topic, student_id),
                )
        return cursor.rowcount

    def mastery_history(
        self,
        student_id: str,
        subject_id: str,
        *,
        since: str,
        offset_minutes: int = 0,
        topic: str | None = None,
    ) -> list[DailyAnswers]:
        """What the student answered per day in one subject, oldest day first.

        One query over the graded answers, which are the record: there is no
        history table to keep in step. ``offset_minutes`` shifts each answer's
        UTC time into the student's own zone before it is assigned a day.
        """
        clauses = ["a.student_id = ?", "q.student_id = ?", "z.subject_id = ?", "a.answered_at >= ?"]
        values: list[object] = [
            f"{offset_minutes:+d} minutes",
            student_id,
            student_id,
            subject_id,
            since,
        ]
        if topic:
            clauses.append("q.topic = ?")
            values.append(topic)
        with self._connection() as connection:
            rows = connection.execute(
                f"""
                SELECT date(a.answered_at, ?) AS day,
                       COUNT(*) AS answered,
                       COALESCE(SUM(a.correct), 0) AS correct
                FROM quiz_answers a
                JOIN quiz_questions q ON q.quiz_id = a.quiz_id AND q.id = a.question_id
                JOIN quizzes z ON z.id = a.quiz_id
                WHERE {" AND ".join(clauses)}
                GROUP BY day
                ORDER BY day
                """,
                tuple(values),
            ).fetchall()
        return [
            DailyAnswers(
                date=row["day"], answered=int(row["answered"]), correct=int(row["correct"])
            )
            for row in rows
        ]

    def weakest_topics(self, student_id: str, limit: int = 50) -> list[str]:
        """The topics this student does worst on, weakest first.

        The planner uses the order to decide which work comes first, so a topic
        she has not mastered is studied earlier and with more days to spare.
        """
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT topic, MIN(value) AS worst
                FROM mastery
                WHERE student_id = ? AND attempts > 0
                GROUP BY topic
                ORDER BY worst ASC, topic
                LIMIT ?
                """,
                (student_id, limit),
            ).fetchall()
        return [str(row["topic"]) for row in rows]

    def get_mastery(self, student_id: str, subject_id: str, topic: str) -> Mastery | None:
        """Mastery for one topic, or ``None`` if the topic was never answered."""
        with self._connection() as connection:
            row = connection.execute(
                """
                SELECT subject_id, topic, value, attempts, correct, updated_at
                FROM mastery
                WHERE subject_id = ? AND topic = ? AND student_id = ?
                """,
                (subject_id, topic, student_id),
            ).fetchone()
        if row is None:
            return None
        return Mastery(
            subject_id=row["subject_id"],
            topic=row["topic"],
            value=float(row["value"]),
            attempts=int(row["attempts"]),
            correct=int(row["correct"]),
            updated_at=row["updated_at"],
        )

    def upsert_mastery(
        self, student_id: str, *, subject_id: str, topic: str, value: float, correct: bool
    ) -> Mastery:
        """Store the new mastery value for a topic, counting the attempt."""
        updated_at = db.now_iso()
        with self._connection() as connection:
            connection.execute(
                """
                INSERT INTO mastery
                    (student_id, subject_id, topic, value, attempts, correct, updated_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT (subject_id, topic) DO UPDATE SET
                    value = excluded.value,
                    attempts = mastery.attempts + 1,
                    correct = mastery.correct + excluded.correct,
                    updated_at = excluded.updated_at
                """,
                (student_id, subject_id, topic, value, int(correct), updated_at),
            )
        stored = self.get_mastery(student_id, subject_id, topic)
        assert stored is not None
        return stored


def _to_question(row: sqlite3.Row) -> QuizQuestion:
    """Map a quiz_questions row to its dataclass."""
    accepted_raw = row["accepted"] if "accepted" in row.keys() else "[]"
    try:
        accepted = tuple(json.loads(accepted_raw or "[]"))
    except (ValueError, TypeError):
        accepted = ()
    correct_bool = row["correct_bool"] if "correct_bool" in row.keys() else None
    return QuizQuestion(
        id=row["id"],
        quiz_id=row["quiz_id"],
        ordinal=int(row["ordinal"]),
        question=row["question"],
        options=tuple(json.loads(row["options"] or "[]")),
        correct_index=int(row["correct_index"]),
        explanation=row["explanation"],
        quote=row["quote"],
        material=row["material"],
        page=int(row["page"]),
        chunk_id=row["chunk_id"],
        topic=row["topic"],
        kind=row["kind"] if "kind" in row.keys() else "mcq",
        correct_bool=None if correct_bool is None else bool(correct_bool),
        accepted=accepted,
        reference=row["reference"] if "reference" in row.keys() else "",
        language=row["language"] if "language" in row.keys() else "ar",
        rubric=row["rubric"] if "rubric" in row.keys() else "",
        page_kind=(row["page_kind"] if "page_kind" in row.keys() else "") or "page",
    )
