"""Login sessions.

A session is a random token kept in an HttpOnly cookie. Only its SHA-256 hash is
stored, so a copy of the database does not hand anyone a working session, and a
session can be revoked by deleting one row.

This layer is deliberately independent of *how* the student proved who they are.
A password today; a magic link or a one-time code tomorrow. None of those change
this table, the cookie or the dependency that reads it.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Iterator

from app.storage import db


def new_token() -> str:
    """A fresh session token: 256 bits of randomness, URL-safe."""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    """What is stored for a token. Never the token itself."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class StoredSession:
    """One session row, as far as the service needs it."""

    student_id: str
    last_seen_at: str
    expires_at: str


class SessionRepository:
    """All session SQL lives here."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with db.session(self._db_path) as connection:
            yield connection

    def create(self, *, student_id: str, token: str, ttl: timedelta) -> str:
        """Store one session and return its expiry."""
        now = db.utc_now()
        expires_at = (now + ttl).isoformat(timespec="seconds")
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO sessions (token_hash, student_id, created_at, last_seen_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    token_hash(token),
                    student_id,
                    now.isoformat(timespec="seconds"),
                    now.isoformat(timespec="seconds"),
                    expires_at,
                ),
            )
        return expires_at

    def get(self, token: str) -> StoredSession | None:
        """The session for ``token``, expired or not. The service judges expiry."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT student_id, last_seen_at, expires_at FROM sessions WHERE token_hash = ?",
                (token_hash(token),),
            ).fetchone()
        if row is None:
            return None
        return StoredSession(
            student_id=row["student_id"],
            last_seen_at=row["last_seen_at"],
            expires_at=row["expires_at"],
        )

    def touch(self, token: str) -> None:
        with self._connection() as connection:
            connection.execute(
                "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?",
                (db.utc_now().isoformat(timespec="seconds"), token_hash(token)),
            )

    def delete(self, token: str) -> None:
        with self._connection() as connection:
            connection.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(token),))

    def delete_others(self, student_id: str, keep_token: str | None) -> int:
        """Sign every other device out: all of a student's sessions but this one."""
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM sessions WHERE student_id = ? AND token_hash != ?",
                (student_id, token_hash(keep_token) if keep_token else ""),
            )
            return cursor.rowcount

    def delete_expired(self) -> int:
        """Housekeeping: drop sessions that can no longer be used."""
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM sessions WHERE expires_at < ?",
                (db.utc_now().isoformat(timespec="seconds"),),
            )
            return cursor.rowcount
