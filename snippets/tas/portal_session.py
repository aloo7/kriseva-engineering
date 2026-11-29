"""A portal search session that carries a CSRF token and re-establishes itself once.

A minimal re-implementation written for this case study (not the product code).
The portal issues session cookies and a CSRF token on its public listing page.
Every search must replay that token on the same cookie jar. A 403 means the
session went stale: bootstrap once more and retry; a second 403 is final, so a
broken portal cannot trap the scanner in a loop. 429 and 5xx back off and retry
a bounded number of times; 404 means "no results". Time is injected so tests
never sleep. tests/test_tas_snippets.py exercises it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

TOKEN = re.compile(r"""csrf[_-]?token["']?\s*[:=]\s*["']([A-Za-z0-9_\-]{16,})["']""", re.I)


class Response(Protocol):
    status_code: int
    text: str

    def json(self) -> Any: ...


class Transport(Protocol):
    def get(self, url: str) -> Response: ...
    def post(self, url: str, data: dict[str, str]) -> Response: ...


class PortalError(Exception):
    pass


@dataclass
class PortalSession:
    transport_factory: Callable[[], Transport]  # a fresh cookie jar per bootstrap
    listing_url: str
    search_url: str
    sleep: Callable[[float], None]
    max_attempts: int = 3
    backoff_seconds: float = 2.0
    bootstraps: int = field(default=0, init=False)
    _transport: Transport | None = field(default=None, init=False)
    _token: str = field(default="", init=False)

    def bootstrap(self) -> None:
        self._transport = self.transport_factory()
        page = self._transport.get(self.listing_url)
        match = TOKEN.search(page.text) if page.status_code == 200 else None
        if not match:
            raise PortalError("no CSRF token on the listing page")  # never guess a token
        self._token = match.group(1)
        self.bootstraps += 1

    def search(self, query: str, page: int = 1) -> list[dict[str, Any]]:
        if self._transport is None:
            self.bootstrap()
        rebootstrapped = False
        for attempt in range(self.max_attempts):
            assert self._transport is not None
            r = self._transport.post(
                self.search_url, {"q": query, "page": str(page), "csrf_token": self._token}
            )
            if r.status_code == 200:
                body = r.json()
                if not isinstance(body, dict) or not isinstance(body.get("results"), list):
                    raise PortalError("unexpected search payload")
                return body["results"]
            if r.status_code == 404:
                return []
            if r.status_code == 403:
                if rebootstrapped:
                    raise PortalError("403 after a fresh session: giving up")
                self.bootstrap()
                rebootstrapped = True
                continue
            if r.status_code == 429 or r.status_code >= 500:
                self.sleep(self.backoff_seconds * (attempt + 1))
                continue
            raise PortalError(f"unexpected status {r.status_code}")
        raise PortalError(f"gave up after {self.max_attempts} attempts")
