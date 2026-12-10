"""Sign-up, sign-in, sign-out and session lookup.

One place decides what a session means and how a password is proved. The API
layer only moves the cookie.

Passwords are hashed with PBKDF2-HMAC-SHA256 (:mod:`app.core.passwords`), so the
database never holds a password. A wrong password and an address with no account
get the same answer, in the same shape and at the same cost, so the sign-in form
cannot be used to find out who has an account here.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Callable

from app.core import passwords, zones
from app.core.errors import InvalidCredentialsError, InvalidRequestError
from app.storage.sessions import SessionRepository, new_token
from app.storage.students import Student, StudentRepository, normalize_email

#: A session's last-seen stamp is refreshed at most this often, so a page that
#: polls does not write to the database on every request.
TOUCH_INTERVAL = timedelta(minutes=5)


def _checked_timezone(name: str) -> str:
    """The IANA zone the planner will schedule in. ``zones.resolve`` refuses a bad name."""
    zone_name = (name or zones.DEFAULT_ZONE).strip()
    zones.resolve(zone_name)
    return zone_name


class AuthService:
    """Accounts and sessions."""

    def __init__(
        self,
        *,
        students: StudentRepository,
        sessions: SessionRepository,
        ttl: timedelta = timedelta(days=30),
        iterations: int = passwords.DEFAULT_ITERATIONS,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._students = students
        self._sessions = sessions
        self._ttl = ttl
        self._iterations = iterations
        self._clock = clock or (lambda: datetime.now(timezone.utc).replace(microsecond=0))
        # A real hash to compare against when the address has no account, so an
        # unknown email costs the same wall time as a wrong password.
        self._decoy_hash = passwords.hash_password(
            "no-account-uses-this-hash", iterations=iterations
        )

    @property
    def ttl(self) -> timedelta:
        return self._ttl

    # --- account lifecycle -------------------------------------------------
    def sign_up(
        self,
        *,
        name: str,
        email: str,
        password: str,
        timezone_name: str = zones.DEFAULT_ZONE,
    ) -> tuple[Student, str]:
        """Create the account and open a session for it.

        Signing up with an email that already has an account is a conflict, not a
        silent sign-in: a student who mistypes an address must find out here and
        not on someone else's dashboard.
        """
        address = normalize_email(email)
        if not address:
            raise InvalidRequestError("البريد الإلكتروني مطلوب.")
        self._check_password(password)
        student = self._students.create(
            display_name=name,
            email=address,
            password_hash=passwords.hash_password(password, iterations=self._iterations),
            timezone=_checked_timezone(timezone_name),
        )
        return student, self._open(student)

    def sign_in(self, *, email: str, password: str) -> tuple[Student, str]:
        """Open a session for an existing account, or answer one 401."""
        address = normalize_email(email)
        found = self._students.credentials(address) if address else None
        if found is None:
            passwords.verify_password(self._decoy_hash, password or "")
            raise InvalidCredentialsError()
        student, stored = found
        if not passwords.verify_password(stored, password):
            raise InvalidCredentialsError()
        if passwords.needs_rehash(stored, iterations=self._iterations):
            self._students.set_password_hash(
                student.id, passwords.hash_password(password, iterations=self._iterations)
            )
        return student, self._open(student)

    def verify(self, student: Student, password: str) -> None:
        """Prove the password again, or raise the same 401 sign-in raises.

        Changing the password or the address, or deleting the account, needs the
        password itself, because a stolen session alone must not be enough.
        """
        found = self._students.credentials(student.email)
        if found is None or not passwords.verify_password(found[1], password or ""):
            raise InvalidCredentialsError()

    def change_password(
        self, student: Student, *, current: str, new: str, keep_token: str | None
    ) -> None:
        """Replace the password and sign every other session out; this one stays."""
        self.verify(student, current)
        self._check_password(new)
        self._students.set_password_hash(
            student.id, passwords.hash_password(new, iterations=self._iterations)
        )
        self._sessions.delete_others(student.id, keep_token)

    def change_email(self, student: Student, *, password: str, email: str) -> Student:
        """Move the account to another address, after proving the password."""
        self.verify(student, password)
        address = normalize_email(email)
        if not address:
            raise InvalidRequestError("البريد الإلكتروني مطلوب.")
        if address == student.email:
            return student
        return self._students.set_email(student.id, address)

    def delete_account(self, student: Student, *, password: str) -> None:
        """Remove the account and, by cascade, everything it owns."""
        self.verify(student, password)
        self._students.delete(student.id)

    def sign_out(self, token: str | None) -> None:
        """Revoke one session. A missing or unknown token is not an error."""
        if token:
            self._sessions.delete(token)

    # --- session lookup ----------------------------------------------------
    def resolve(self, token: str | None) -> Student | None:
        """The student behind a token, or ``None`` when it is not usable."""
        if not token:
            return None
        stored = self._sessions.get(token)
        if stored is None:
            return None
        now = self._clock()
        if datetime.fromisoformat(stored.expires_at) <= now:
            self._sessions.delete(token)
            return None
        student = self._students.get(stored.student_id)
        if student is None:
            return None
        if now - datetime.fromisoformat(stored.last_seen_at) >= TOUCH_INTERVAL:
            self._sessions.touch(token)
        return student

    # --- helpers -----------------------------------------------------------
    def _check_password(self, password: str) -> None:
        """Refuse a password the product will not accept, in a specific sentence."""
        if len(password or "") < passwords.MIN_PASSWORD_LENGTH:
            raise InvalidRequestError(
                f"كلمة المرور لازم تكون {passwords.MIN_PASSWORD_LENGTH} أحرف على الأقل."
            )
        if len(password) > passwords.MAX_PASSWORD_LENGTH:
            raise InvalidRequestError(f"كلمة المرور أطول من {passwords.MAX_PASSWORD_LENGTH} حرفًا.")

    def _open(self, student: Student) -> str:
        # Housekeeping on the sign-in path: a session that can no longer be used
        # is dropped here, so the table cannot grow without bound and the app
        # needs no background timer to keep it clean.
        self._sessions.delete_expired()
        token = new_token()
        self._sessions.create(student_id=student.id, token=token, ttl=self._ttl)
        return token
