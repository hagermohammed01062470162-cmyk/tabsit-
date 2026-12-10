"""IANA time zones, and the one place a missing zone database is reported.

``zoneinfo`` reads the database the operating system provides. Windows ships
none, so there the data comes from the ``tzdata`` package that
``requirements.txt`` installs. Without it every lookup fails, and a
``ZoneInfo("Africa/Cairo")`` at module level would turn that into a traceback
before the app can say anything useful. Resolving through this module keeps the
failure at the call that needs a zone, as an :class:`~app.core.errors.AppError`
the API already knows how to answer.
"""

from __future__ import annotations

from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.errors import InvalidRequestError, TimeZoneDataMissingError

#: The planner's default zone, and the one a new account starts in.
DEFAULT_ZONE = "Africa/Cairo"


def has_zone_database() -> bool:
    """Whether any IANA database can be read at all."""
    try:
        ZoneInfo(DEFAULT_ZONE)
    except (ZoneInfoNotFoundError, ModuleNotFoundError):
        return False
    return True


@lru_cache(maxsize=None)
def resolve(name: str) -> ZoneInfo:
    """The zone called ``name``.

    Cached because the planner asks for the same zone on every request, and the
    data behind it never changes while the process runs.
    """
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ModuleNotFoundError) as exc:
        # Two different problems wear the same exception: no database at all
        # (a Windows install without tzdata), or a name that is not in it.
        if not has_zone_database():
            raise TimeZoneDataMissingError() from exc
        raise InvalidRequestError(
            "المنطقة الزمنية غير معروفة. استخدم اسمًا مثل Africa/Cairo."
        ) from exc
