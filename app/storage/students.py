"""The student account: the row every other row belongs to.

One row per person who signs up: a name, an email, an id and a password hash.
The email is the account key and is unique case-insensitively.

The hash is a PBKDF2 string (:mod:`app.core.passwords`), never a password. This
module stores and returns it only to :mod:`app.services.auth`, which is the one
place that compares it; nothing in the API layer ever sees it.
"""

from __future__ import annotations

import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from app.core.errors import ConflictError
from app.storage import db


@dataclass(frozen=True)
class Student:
    """One account."""

    id: str
    display_name: str
    email: str
    created_at: str
    #: IANA name. The planner schedules this student's sessions in this zone.
    timezone: str = "Africa/Cairo"


def normalize_email(email: str) -> str:
    """The form an address is stored and compared in."""
    return (email or "").strip().lower()


class StudentRepository:
    """All student SQL lives here."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with db.session(self._db_path) as connection:
            yield connection

    def create(
        self,
        *,
        display_name: str,
        email: str,
        password_hash: str,
        timezone: str = "Africa/Cairo",
    ) -> Student:
        """Add one account. The email is the key and is unique."""
        name = (display_name or "").strip()
        address = normalize_email(email)
        if not name:
            raise ConflictError("الاسم مطلوب.")
        if not address:
            raise ConflictError("البريد الإلكتروني مطلوب.")
        student_id = uuid.uuid4().hex
        created_at = db.now_iso()
        with self._connection() as connection:
            exists = connection.execute(
                "SELECT 1 FROM students WHERE email = ? COLLATE NOCASE", (address,)
            ).fetchone()
            if exists:
                raise ConflictError("يوجد حساب بنفس البريد الإلكتروني بالفعل. سجّل الدخول.")
            connection.execute(
                "INSERT INTO students "
                "(id, display_name, email, password_hash, created_at, timezone) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (student_id, name, address, password_hash, created_at, timezone),
            )
        return Student(
            id=student_id,
            display_name=name,
            email=address,
            created_at=created_at,
            timezone=timezone,
        )

    def get(self, student_id: str) -> Student | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT id, display_name, email, created_at, timezone FROM students WHERE id = ?",
                (student_id,),
            ).fetchone()
        return None if row is None else _to_student(row)

    def credentials(self, email: str) -> tuple[Student, str] | None:
        """The account behind an address and its stored hash, or ``None``.

        Only :mod:`app.services.auth` calls this: it is the one read that has to
        see the hash, and it keeps it out of every other code path.
        """
        with self._connection() as connection:
            row = connection.execute(
                "SELECT id, display_name, email, created_at, password_hash, timezone "
                "FROM students "
                "WHERE email = ? COLLATE NOCASE",
                (normalize_email(email),),
            ).fetchone()
        if row is None or not row["password_hash"]:
            return None
        return _to_student(row), row["password_hash"]

    def set_password_hash(self, student_id: str, password_hash: str) -> None:
        """Replace a stored hash, after a rehash or a password change."""
        with self._connection() as connection:
            connection.execute(
                "UPDATE students SET password_hash = ? WHERE id = ?",
                (password_hash, student_id),
            )

    def set_email(self, student_id: str, email: str) -> Student:
        """Move an account to another address. The address is the account key, so
        one already in use is the same conflict sign-up reports."""
        address = normalize_email(email)
        with self._connection() as connection:
            taken = connection.execute(
                "SELECT 1 FROM students WHERE email = ? COLLATE NOCASE AND id != ?",
                (address, student_id),
            ).fetchone()
            if taken:
                raise ConflictError("يوجد حساب بنفس البريد الإلكتروني بالفعل. سجّل الدخول.")
            connection.execute("UPDATE students SET email = ? WHERE id = ?", (address, student_id))
        student = self.get(student_id)
        assert student is not None
        return student

    def delete(self, student_id: str) -> bool:
        """Remove the account. Every table it owns cascades with it."""
        with self._connection() as connection:
            cursor = connection.execute("DELETE FROM students WHERE id = ?", (student_id,))
        return cursor.rowcount > 0


def _to_student(row: sqlite3.Row) -> Student:
    return Student(
        id=row["id"],
        display_name=row["display_name"],
        email=row["email"],
        created_at=row["created_at"],
        timezone=row["timezone"] or "Africa/Cairo",
    )
