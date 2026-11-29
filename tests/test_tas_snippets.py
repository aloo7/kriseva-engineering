"""Exercises the TAS snippets: download truth, CSRF session replay, shared audit DDL."""

from __future__ import annotations

import json
import sqlite3
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "snippets" / "tas"))
from audit_ddl import migrate, record  # noqa: E402
from download_truth import TRUSTED, Truth, classify  # noqa: E402
from portal_session import PortalError, PortalSession  # noqa: E402

# ------------------------------------------------------------------ download truth


@pytest.mark.parametrize(
    ("payload", "declared", "url", "expected"),
    [
        (b"%PDF-1.7\n...", "application/pdf", "https://portal/doc/1", Truth.VERIFIED_PDF),
        (b"PK\x03\x04rest", "application/octet-stream", "https://portal/doc/2", Truth.VERIFIED_OFFICE),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", "application/msword", "https://portal/doc/3",
         Truth.VERIFIED_LEGACY_OFFICE),
        (b"%PDF-1.4", "application/pdf", "https://portal/login?next=/doc/4", Truth.AUTH_REDIRECT),
        (b"<!DOCTYPE html><form><input type=\"password\"></form>", "application/pdf",
         "https://portal/doc/5", Truth.AUTH_BLOCKED_HTML),
        (b"<html><body>Please wait, preparing your file</body></html>", "application/pdf",
         "https://portal/doc/6", Truth.INTERSTITIAL),
        (b"   \n", "application/pdf", "https://portal/doc/7", Truth.EMPTY),
        (b"\x89PNG\r\n", "application/pdf", "https://portal/doc/8", Truth.CONTENT_MISMATCH),
        (b"\x00\x01\x02", "application/octet-stream", "https://portal/doc/9", Truth.UNVERIFIED_BINARY),
    ],
)  # fmt: skip
def test_payloads_are_judged_by_their_bytes(payload: bytes, declared: str, url: str, expected: Truth) -> None:  # noqa: E501
    assert classify(payload, declared, url) is expected


def test_a_login_page_served_with_status_200_is_never_trusted() -> None:
    login = b"<html><body><h1>Sign in</h1><input type='password'></body></html>"
    assert classify(login, "application/pdf", "https://portal/doc/10") not in TRUSTED


# ------------------------------------------------------------------ portal session


@dataclass
class FakeResponse:
    status_code: int
    text: str = ""
    body: Any = None

    def json(self) -> Any:
        return self.body


@dataclass
class FakePortal:
    """Answers search POSTs from a script; checks the CSRF token of each one."""

    script: list[int]
    token_generation: int = 0
    seen_tokens: list[str] = field(default_factory=list)

    def factory(self) -> Any:
        portal = self

        class Jar:
            def get(self, url: str) -> FakeResponse:
                portal.token_generation += 1
                token = f"tok{portal.token_generation:016d}"
                return FakeResponse(200, text=f'<script>var csrf_token = "{token}";</script>')

            def post(self, url: str, data: dict[str, str]) -> FakeResponse:
                portal.seen_tokens.append(data["csrf_token"])
                status = portal.script.pop(0) if portal.script else 200
                if status == 200:
                    return FakeResponse(200, body={"results": [{"bid": data["q"]}]})
                return FakeResponse(status)

        return Jar()


def session(portal: FakePortal, sleeps: list[float]) -> PortalSession:
    return PortalSession(portal.factory, "https://portal/list", "https://portal/search", sleeps.append)


def test_every_search_replays_the_current_token() -> None:
    portal, sleeps = FakePortal(script=[200, 200]), []
    s = session(portal, sleeps)
    assert s.search("radar") == [{"bid": "radar"}]
    assert s.search("sonar") == [{"bid": "sonar"}]
    assert portal.seen_tokens == ["tok0000000000000001"] * 2
    assert s.bootstraps == 1


def test_a_403_rebootstraps_once_and_retries_with_the_new_token() -> None:
    portal, sleeps = FakePortal(script=[403, 200]), []
    s = session(portal, sleeps)
    assert s.search("radar") == [{"bid": "radar"}]
    assert portal.seen_tokens == ["tok0000000000000001", "tok0000000000000002"]
    assert s.bootstraps == 2


def test_a_second_403_is_final() -> None:
    portal, sleeps = FakePortal(script=[403, 403, 200]), []
    s = session(portal, sleeps)
    with pytest.raises(PortalError, match="403 after a fresh session"):
        s.search("radar")
    assert s.bootstraps == 2


def test_rate_limits_back_off_with_injected_time_and_give_up() -> None:
    portal, sleeps = FakePortal(script=[429, 503, 429]), []
    s = session(portal, sleeps)
    with pytest.raises(PortalError, match="gave up after 3 attempts"):
        s.search("radar")
    assert sleeps == [2.0, 4.0, 6.0]


def test_not_found_means_no_results() -> None:
    portal, sleeps = FakePortal(script=[404]), []
    assert session(portal, sleeps).search("radar") == []


def test_a_listing_page_without_a_token_is_an_error_not_a_guess() -> None:
    class NoToken:
        def get(self, url: str) -> FakeResponse:
            return FakeResponse(200, text="<html>maintenance</html>")

        def post(self, url: str, data: dict[str, str]) -> FakeResponse:
            raise AssertionError("must not search without a token")

    s = PortalSession(NoToken, "https://portal/list", "https://portal/search", lambda _: None)
    with pytest.raises(PortalError, match="no CSRF token"):
        s.search("radar")


# ------------------------------------------------------------------ shared audit DDL


@pytest.fixture
def db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", isolation_level=None)
    migrate(conn)  # the same statements the migration runs
    return conn


def test_audit_rows_can_be_appended_and_read(db: sqlite3.Connection) -> None:
    record(db, "tender_scored", "scanner", json.dumps({"score": 82}))
    record(db, "brief_generated", "pipeline", json.dumps({"recommendation": "REVIEW"}))
    assert db.execute("SELECT count(*) FROM audit_events").fetchone() == (2,)


@pytest.mark.parametrize("statement", ["UPDATE audit_events SET actor = 'x'", "DELETE FROM audit_events"])
def test_audit_rows_cannot_be_changed_or_removed(db: sqlite3.Connection, statement: str) -> None:
    record(db, "decision_signed", "operator-1", json.dumps({"decision": "BID"}))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute(statement)


def test_unregistered_event_types_are_refused(db: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="unregistered"):
        record(db, "something_new", "scanner", "{}")
