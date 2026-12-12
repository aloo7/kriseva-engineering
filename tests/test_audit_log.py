"""Executes snippets/evaluator/audit_log_v1.sql and audit_log_v2.sql on real PostgreSQL.

v1 tests pin down both what the first design guaranteed and the gaps a review
found in it. v2 tests show each gap closed. Every test gets a fresh database.

Needs DATABASE_URL pointing at a server where the user may CREATE DATABASE.
"""

from __future__ import annotations

import hashlib
import os
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from psycopg import sql

SNIPPETS = Path(__file__).resolve().parent.parent / "snippets" / "evaluator"
ADMIN_URL = os.environ.get("DATABASE_URL", "")
GENESIS = bytes(32)

pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="DATABASE_URL is not set")


def _url_for(db: str) -> str:
    return psycopg.conninfo.make_conninfo(ADMIN_URL, dbname=db)


@pytest.fixture
def fresh_db() -> Iterator[str]:
    name = f"caselog_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield _url_for(name)
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _load(url: str, snippet: str) -> None:
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute((SNIPPETS / snippet).read_text(encoding="utf-8"))


def _insert(conn: psycopg.Connection, event_type: str, payload: str) -> None:
    conn.execute("INSERT INTO event_log (event_type, actor_id, payload) VALUES (%s, 'reviewer-1', %s)",
                 (event_type, payload))


# ---------------------------------------------------------------- v1, as shipped


@pytest.fixture
def v1(fresh_db: str) -> str:
    _load(fresh_db, "audit_log_v1.sql")
    return fresh_db


def test_v1_rows_link_from_a_zero_genesis_and_hashes_recompute(v1: str) -> None:
    with psycopg.connect(v1, autocommit=True) as conn:
        for i in range(3):
            _insert(conn, "verdict_emitted", f'{{"cell": {i}}}')
        rows = conn.execute("SELECT payload::text, prev_hash, this_hash FROM event_log ORDER BY seq").fetchall()
    prev = GENESIS
    for payload, prev_hash, this_hash in rows:
        assert bytes(prev_hash) == prev
        assert bytes(this_hash) == hashlib.sha256(prev + payload.encode()).digest()
        prev = bytes(this_hash)


@pytest.mark.parametrize("statement", ["UPDATE event_log SET payload = '{}'", "DELETE FROM event_log"])
def test_v1_refuses_update_and_delete(v1: str, statement: str) -> None:
    with psycopg.connect(v1, autocommit=True) as conn:
        _insert(conn, "committee_action", '{"action": "confirm"}')
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            conn.execute(statement)


def test_v1_gap_fields_outside_the_payload_are_not_hashed(v1: str) -> None:
    with psycopg.connect(v1, autocommit=True) as conn:
        _insert(conn, "committee_action", '{"final_verdict": "FAILED"}')
        conn.execute("ALTER TABLE event_log DISABLE TRIGGER USER")
        conn.execute("UPDATE event_log SET actor_id = 'someone-else', event_type = 'note' WHERE seq = 1")
        conn.execute("ALTER TABLE event_log ENABLE TRIGGER USER")
        payload, prev, this = conn.execute(
            "SELECT payload::text, prev_hash, this_hash FROM event_log WHERE seq = 1"
        ).fetchone()
    # Even a verifier that recomputes every digest cannot see the change: the hash never covered it.
    assert bytes(this) == hashlib.sha256(bytes(prev) + payload.encode()).digest()


def test_v1_gap_truncate_is_allowed(v1: str) -> None:
    with psycopg.connect(v1, autocommit=True) as conn:
        _insert(conn, "committee_action", '{"action": "confirm"}')
        conn.execute("TRUNCATE event_log")
        assert conn.execute("SELECT count(*) FROM event_log").fetchone() == (0,)


def test_v1_gap_link_only_verification_misses_a_rewritten_payload(v1: str) -> None:
    with psycopg.connect(v1, autocommit=True) as conn:
        _insert(conn, "committee_action", '{"final_verdict": "FAILED"}')
        _insert(conn, "workflow_completed", '{"cells": 105}')
        # The table owner can switch the guard off, rewrite history and switch it back on.
        conn.execute("ALTER TABLE event_log DISABLE TRIGGER USER")
        conn.execute("""UPDATE event_log SET payload = '{"final_verdict": "VERIFIED"}' WHERE seq = 1""")
        conn.execute("ALTER TABLE event_log ENABLE TRIGGER USER")
        rows = conn.execute("SELECT payload::text, prev_hash, this_hash FROM event_log ORDER BY seq").fetchall()

    links_ok = all(bytes(rows[i][1]) == bytes(rows[i - 1][2]) for i in range(1, len(rows)))
    digests_ok = all(bytes(this) == hashlib.sha256(bytes(prev) + payload.encode()).digest()
                     for payload, prev, this in rows)
    assert links_ok, "a verifier that only checks links reports the chain as intact"
    assert not digests_ok, "recomputing the digests exposes the rewrite"


def test_v1_gap_concurrent_writers_fork_the_chain(v1: str) -> None:
    a = psycopg.connect(v1)
    b = psycopg.connect(v1)
    try:
        _insert(a, "verdict_emitted", '{"writer": "a"}')    # not yet committed
        _insert(b, "verdict_emitted", '{"writer": "b"}')    # cannot see a's row, reads the same last hash
        a.commit()
        b.commit()
        with psycopg.connect(v1) as conn:
            prevs = [bytes(r[0]) for r in conn.execute("SELECT prev_hash FROM event_log ORDER BY seq")]
        assert prevs[0] == prevs[1] == GENESIS, "both rows claim the same predecessor: the chain forked"
    finally:
        a.close()
        b.close()


# ---------------------------------------------------------------- v2, after review


@pytest.fixture
def v2(fresh_db: str) -> str:
    _load(fresh_db, "audit_log_v2.sql")
    return fresh_db


def _problems(conn: psycopg.Connection) -> list[tuple[int, str]]:
    return conn.execute("SELECT pos, problem FROM event_log_verify()").fetchall()


def test_v2_definer_trigger_has_a_fixed_search_path_and_no_public_execute(v2: str) -> None:
    with psycopg.connect(v2) as conn:
        config, public_may_execute = conn.execute(
            "SELECT proconfig, has_function_privilege('public', 'event_log_chain()', 'EXECUTE') "
            "FROM pg_proc WHERE oid = 'event_log_chain()'::regprocedure").fetchone()
    assert config == ["search_path=pg_catalog, pg_temp"]
    assert public_may_execute is False


def test_v2_chain_verifies_clean(v2: str) -> None:
    with psycopg.connect(v2, autocommit=True) as conn:
        for i in range(5):
            _insert(conn, "verdict_emitted", f'{{"cell": {i}}}')
        assert _problems(conn) == []
        assert conn.execute("SELECT array_agg(pos ORDER BY pos) FROM event_log").fetchone() == ([1, 2, 3, 4, 5],)


@pytest.mark.parametrize("statement", [
    "UPDATE event_log SET payload = '{}'", "DELETE FROM event_log", "TRUNCATE event_log",
])
def test_v2_refuses_update_delete_and_truncate(v2: str, statement: str) -> None:
    with psycopg.connect(v2, autocommit=True) as conn:
        _insert(conn, "committee_action", '{"action": "confirm"}')
        with pytest.raises(psycopg.errors.RaiseException, match="append-only"):
            conn.execute(statement)


def test_v2_detects_a_rewritten_field_even_outside_the_payload(v2: str) -> None:
    with psycopg.connect(v2, autocommit=True) as conn:
        _insert(conn, "committee_action", '{"final_verdict": "FAILED"}')
        _insert(conn, "workflow_completed", '{"cells": 105}')
        conn.execute("ALTER TABLE event_log DISABLE TRIGGER USER")
        conn.execute("UPDATE event_log SET actor_id = 'someone-else' WHERE pos = 1")
        conn.execute("ALTER TABLE event_log ENABLE TRIGGER USER")
        assert _problems(conn) == [(1, "row content changed")]


def test_v2_detects_a_removed_tail_row(v2: str) -> None:
    with psycopg.connect(v2, autocommit=True) as conn:
        for i in range(3):
            _insert(conn, "verdict_emitted", f'{{"cell": {i}}}')
        conn.execute("ALTER TABLE event_log DISABLE TRIGGER USER")
        conn.execute("DELETE FROM event_log WHERE pos = 3")
        conn.execute("ALTER TABLE event_log ENABLE TRIGGER USER")
        assert _problems(conn) == [(3, "head does not match the last row")]


def test_v2_concurrent_writers_are_serialised(v2: str) -> None:
    a = psycopg.connect(v2)
    _insert(a, "verdict_emitted", '{"writer": "a"}')      # holds the chain head lock until commit

    def second_writer() -> None:
        with psycopg.connect(v2, autocommit=True) as b:
            _insert(b, "verdict_emitted", '{"writer": "b"}')   # waits for a, then chains onto it

    t = threading.Thread(target=second_writer)
    t.start()
    t.join(timeout=1.0)
    assert t.is_alive(), "the second writer must wait while the first holds the head"
    a.commit()
    a.close()
    t.join(timeout=10)
    assert not t.is_alive()
    with psycopg.connect(v2) as conn:
        assert _problems(conn) == []
        writers = conn.execute("SELECT payload->>'writer' FROM event_log ORDER BY pos").fetchall()
        assert writers == [("a",), ("b",)]


def test_v2_application_role_can_append_but_cannot_disable_the_guard(v2: str) -> None:
    role = f"app_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(v2, autocommit=True) as owner:
        owner.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
        owner.execute(sql.SQL("GRANT SELECT, INSERT ON event_log TO {r}; GRANT SELECT ON event_log_head TO {r}")
                      .format(r=sql.Identifier(role)))
    try:
        with psycopg.connect(v2, autocommit=True) as conn:
            conn.execute(sql.SQL("SET ROLE {}").format(sql.Identifier(role)))
            _insert(conn, "committee_action", '{"action": "override"}')
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("ALTER TABLE event_log DISABLE TRIGGER USER")
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute("UPDATE event_log_head SET pos = 0")
            assert _problems(conn) == []
    finally:
        with psycopg.connect(v2, autocommit=True) as owner:
            owner.execute(sql.SQL("DROP OWNED BY {r}; DROP ROLE {r}").format(r=sql.Identifier(role)))
