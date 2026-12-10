"""Password hashing, using only the standard library.

PBKDF2-HMAC-SHA256 with a random salt per account. The stored value carries the
parameters that produced it::

    pbkdf2_sha256$<iterations>$<salt>$<hash>

so the cost can be raised later without invalidating anyone's password, and a
copy of the database never contains a password anyone can read. ``hashlib``
ships with Python, so there is no compiled dependency to install and nothing to
break on a machine that has never built a C extension.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

#: The algorithm name stored in the hash, so a future change can be recognized.
ALGORITHM = "pbkdf2_sha256"
#: Rounds for a new hash. Django's PBKDF2-SHA256 default, and a reasonable cost
#: on a laptop: about 60 ms per verification.
DEFAULT_ITERATIONS = 210_000
SALT_BYTES = 16
#: The shortest password the product accepts, checked in :mod:`app.services.auth`
#: so the refusal is a specific Arabic sentence rather than a generic one.
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 256
_HASH_NAME = "sha256"


def _encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(
    password: str, *, iterations: int = DEFAULT_ITERATIONS, salt: bytes | None = None
) -> str:
    """Hash one password. ``salt`` is injectable so a test can pin the output."""
    if not password:
        raise ValueError("A password is required.")
    if iterations < 1:
        raise ValueError("Iterations must be positive.")
    salt = salt if salt is not None else secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(_HASH_NAME, password.encode("utf-8"), salt, iterations)
    return f"{ALGORITHM}${iterations}${_encode(salt)}${_encode(digest)}"


def verify_password(stored: str | None, password: str | None) -> bool:
    """Whether ``password`` is the one behind ``stored``.

    A malformed or missing hash answers ``False`` instead of raising: a damaged
    row must lock the account, not crash the request. The comparison is
    constant-time.
    """
    if not stored or not password:
        return False
    parts = stored.split("$")
    if len(parts) != 4:
        return False
    algorithm, iterations, salt, expected = parts
    if algorithm != ALGORITHM:
        return False
    try:
        rounds = int(iterations)
        salt_bytes = _decode(salt)
        expected_bytes = _decode(expected)
    except (ValueError, TypeError):
        return False
    if rounds < 1 or not salt_bytes or not expected_bytes:
        return False
    digest = hashlib.pbkdf2_hmac(_HASH_NAME, password.encode("utf-8"), salt_bytes, rounds)
    return hmac.compare_digest(digest, expected_bytes)


def needs_rehash(stored: str | None, *, iterations: int = DEFAULT_ITERATIONS) -> bool:
    """Whether a stored hash was made with weaker parameters than we use now."""
    parts = (stored or "").split("$")
    if len(parts) != 4 or parts[0] != ALGORITHM:
        return True
    try:
        return int(parts[1]) < iterations
    except ValueError:
        return True
