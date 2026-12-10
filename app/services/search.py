"""Web search providers for the explicit external-answer mode.

Two adapters, chosen by configuration: **Brave Search** and **Tavily**. Both are
paid APIs with their own terms; nothing here scrapes Google or Bing, which
breaks those terms and breaks whenever the markup changes.

Request shapes come from each provider's current documentation:

* Brave: ``GET https://api.search.brave.com/res/v1/web/search?q=...`` with the
  key in the ``X-Subscription-Token`` header, results under ``web.results[]``
  with ``title``, ``url`` and ``description``.
* Tavily: ``POST https://api.tavily.com/search`` with a JSON body
  (``query``, ``max_results``, ``search_depth``) and the key as
  ``Authorization: Bearer <key>``, results under ``results[]`` with ``title``,
  ``url`` and ``content``.

Neither provider is called unless the student presses the button and
``TABSIT_EXTERNAL_SEARCH_ENABLED`` is true.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.errors import (
    ExternalSearchError,
    ExternalSearchNotConfiguredError,
)
from app.settings import Settings

#: Longest snippet kept from a provider, in characters.
MAX_SNIPPET_CHARS = 600


@dataclass(frozen=True)
class SearchResult:
    """One web result, as the answer prompt sees it."""

    title: str
    url: str
    snippet: str


class SearchProvider(Protocol):
    """Anything that can turn a query into a short list of web results."""

    name: str

    @property
    def configured(self) -> bool: ...

    @property
    def key_name(self) -> str:
        """The environment variable a missing key would go in."""
        ...

    def search(self, query: str, *, limit: int) -> list[SearchResult]: ...


def _clean(value: object) -> str:
    text = " ".join(str(value or "").split())
    return text[:MAX_SNIPPET_CHARS]


class BraveSearchProvider:
    """Brave Search API adapter."""

    name = "brave"
    key_name = "BRAVE_API_KEY"
    endpoint = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._settings.brave_api_key)

    def search(self, query: str, *, limit: int) -> list[SearchResult]:
        if not self.configured:
            raise ExternalSearchNotConfiguredError(self.missing_key_message())
        try:
            with httpx.Client(
                timeout=self._settings.external_search_timeout_s, transport=self._transport
            ) as client:
                response = client.get(
                    self.endpoint,
                    params={"q": query, "count": max(1, min(limit, 20))},
                    headers={
                        "X-Subscription-Token": str(self._settings.brave_api_key),
                        "Accept": "application/json",
                    },
                )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ExternalSearchError(
                "تعذّر الوصول إلى خدمة البحث. تحقق من الإنترنت ثم جرّب مرة أخرى."
            ) from exc

        _raise_for_status(response, self.key_name)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ExternalSearchError("وصل رد غير مفهوم من خدمة البحث.") from exc

        results = []
        for item in (payload.get("web") or {}).get("results") or []:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=_clean(item.get("title")) or url,
                    url=url,
                    snippet=_clean(item.get("description")),
                )
            )
        return results[:limit]

    def missing_key_message(self) -> str:
        return (
            "البحث الخارجي يحتاج مفتاح Brave. أضِف السطر BRAVE_API_KEY= في ملف .env "
            "ثم أعد تشغيل الخادم."
        )


class TavilySearchProvider:
    """Tavily Search API adapter."""

    name = "tavily"
    key_name = "TAVILY_API_KEY"
    endpoint = "https://api.tavily.com/search"

    def __init__(self, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> None:
        self._settings = settings
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._settings.tavily_api_key)

    def search(self, query: str, *, limit: int) -> list[SearchResult]:
        if not self.configured:
            raise ExternalSearchNotConfiguredError(self.missing_key_message())
        body = {
            "query": query,
            "max_results": max(1, min(limit, 20)),
            "search_depth": "basic",
        }
        try:
            with httpx.Client(
                timeout=self._settings.external_search_timeout_s, transport=self._transport
            ) as client:
                response = client.post(
                    self.endpoint,
                    json=body,
                    headers={
                        "Authorization": f"Bearer {self._settings.tavily_api_key}",
                        "Content-Type": "application/json",
                    },
                )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ExternalSearchError(
                "تعذّر الوصول إلى خدمة البحث. تحقق من الإنترنت ثم جرّب مرة أخرى."
            ) from exc

        _raise_for_status(response, self.key_name)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ExternalSearchError("وصل رد غير مفهوم من خدمة البحث.") from exc

        results = []
        for item in payload.get("results") or []:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=_clean(item.get("title")) or url,
                    url=url,
                    snippet=_clean(item.get("content")),
                )
            )
        return results[:limit]

    def missing_key_message(self) -> str:
        return (
            "البحث الخارجي يحتاج مفتاح Tavily. أضِف السطر TAVILY_API_KEY= في ملف .env "
            "ثم أعد تشغيل الخادم."
        )


def _raise_for_status(response: httpx.Response, key_name: str) -> None:
    """Turn a provider failure into a readable Arabic error."""
    status = response.status_code
    if status in (401, 403):
        raise ExternalSearchNotConfiguredError(
            f"خدمة البحث رفضت المفتاح. تأكد أن {key_name} صحيح وأن الحساب مفعّل."
        )
    if status == 429:
        raise ExternalSearchError(
            "خدمة البحث مشغولة الآن (تم تجاوز حد الطلبات). انتظر قليلاً ثم جرّب مرة أخرى."
        )
    if status >= 400:
        raise ExternalSearchError("رفضت خدمة البحث الطلب. جرّب مرة أخرى بعد قليل.")


def build_search_provider(
    settings: Settings, *, transport: httpx.BaseTransport | None = None
) -> SearchProvider:
    """The provider named by configuration, defaulting to Brave."""
    if settings.external_search_provider == "tavily":
        return TavilySearchProvider(settings, transport=transport)
    return BraveSearchProvider(settings, transport=transport)
