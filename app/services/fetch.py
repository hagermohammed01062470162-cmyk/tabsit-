"""Bringing in a page from a link, without letting a link reach this machine.

The app runs on the student's own computer, where ``http://127.0.0.1:8000/api/``
and the home router's admin page are one request away. A link pasted into the
importer is therefore treated as untrusted:

* only ``http`` and ``https``;
* the host is resolved first, and every address it resolves to must be public:
  a private, loopback, link-local, multicast, reserved or unspecified address
  refuses the whole request;
* redirects are followed by hand, at most five, and every hop is checked again,
  so a public page cannot bounce the request onto a local one;
* the body is read up to the cap and no further.

What is returned is the final URL, the bytes exactly as served, and the content
type, so the caller decides which parser reads it.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urljoin, urlsplit

import httpx

from app.core.errors import UrlFetchError, UrlNotAllowedError

#: Redirects followed before giving up.
MAX_REDIRECTS = 5

LOCAL_ADDRESS_MESSAGE = (
    "هذا الرابط يشير إلى عنوان محلي على جهازك أو شبكتك، وغير مسموح بتحميله. "
    "استخدم رابطًا عامًا على الإنترنت."
)
SCHEME_MESSAGE = "الرابط لازم يبدأ بـ http:// أو https://."

Resolver = Callable[[str, int], list[str]]


@dataclass(frozen=True)
class FetchedPage:
    """One downloaded page."""

    url: str
    content: bytes
    #: The media type without parameters, lowercased, e.g. ``text/html``.
    content_type: str
    #: The ``charset`` parameter of Content-Type, when the server sent one.
    charset: str | None


def resolve_host(host: str, port: int) -> list[str]:
    """Every address ``host`` resolves to, as strings."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise UrlFetchError("تعذّر العثور على هذا الموقع. تأكد من كتابة الرابط صحيحًا.") from exc
    return [str(info[4][0]) for info in infos]


def is_public_address(address: str) -> bool:
    """False for anything a page on the internet must never be able to reach."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def check_url(url: str, *, resolver: Resolver = resolve_host) -> None:
    """Refuse a URL that is not http(s) or that resolves to a non-public address."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UrlNotAllowedError(SCHEME_MESSAGE)
    port = parts.port or (443 if parts.scheme == "https" else 80)
    addresses = resolver(parts.hostname, port)
    if not addresses or not all(is_public_address(address) for address in addresses):
        raise UrlNotAllowedError(LOCAL_ADDRESS_MESSAGE)


def _media_type(header: str | None) -> tuple[str, str | None]:
    """``("text/html", "utf-8")`` from a Content-Type header."""
    if not header:
        return "", None
    main, _, rest = header.partition(";")
    charset = None
    for parameter in rest.split(";"):
        key, _, value = parameter.partition("=")
        if key.strip().lower() == "charset" and value.strip():
            charset = value.strip().strip("\"'")
    return main.strip().lower(), charset


def fetch_url(
    url: str,
    *,
    max_bytes: int,
    max_mb: int,
    timeout_s: float,
    resolver: Resolver = resolve_host,
    transport: httpx.BaseTransport | None = None,
) -> FetchedPage:
    """Download ``url`` under the rules in this module's docstring."""
    current = url.strip()
    with httpx.Client(
        timeout=timeout_s,
        follow_redirects=False,
        transport=transport,
        headers={"User-Agent": "Tabsit/3 (study material import)"},
    ) as client:
        for _hop in range(MAX_REDIRECTS + 1):
            check_url(current, resolver=resolver)
            try:
                with client.stream("GET", current) as response:
                    if response.is_redirect:
                        location = response.headers.get("location")
                        if not location:
                            raise UrlFetchError()
                        current = urljoin(current, location)
                        continue
                    if response.status_code >= 400:
                        raise UrlFetchError(
                            f"الموقع رفض الطلب (رمز {response.status_code}). "
                            "تأكد أن الصفحة عامة وتفتح بدون تسجيل دخول."
                        )
                    too_big = UrlFetchError(
                        f"حجم الصفحة أكبر من الحد المسموح للاستيراد من رابط ({max_mb} ميجابايت)."
                    )
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise too_big
                    body = bytearray()
                    for piece in response.iter_bytes():
                        body += piece
                        if len(body) > max_bytes:
                            raise too_big
                    media, charset = _media_type(response.headers.get("content-type"))
                    return FetchedPage(
                        url=str(response.url),
                        content=bytes(body),
                        content_type=media,
                        charset=charset,
                    )
            except httpx.TimeoutException as exc:
                raise UrlFetchError(
                    "الموقع لم يرد في الوقت المسموح. جرّب مرة أخرى أو استخدم رابطًا آخر."
                ) from exc
            except httpx.HTTPError as exc:
                raise UrlFetchError() from exc
    raise UrlFetchError("الرابط يحوّل لصفحات كثيرة متتالية. استخدم الرابط النهائي للصفحة.")
