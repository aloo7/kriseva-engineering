"""One definition of the append-only rule, used by the migration and by the tests.

A minimal re-implementation written for this case study (not the product code).
The trigger SQL lives in one module. The schema migration installs it, and the
test fixture installs the very same statements on its in-memory database, so the
tests exercise production DDL rather than a look-alike. tests/test_tas_snippets.py
exercises it with the standard library's sqlite3.
"""

from __future__ import annotations

import sqlite3

AUDIT_TABLE = """
CREATE TABLE audit_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    event_type  TEXT    NOT NULL,
    actor       TEXT    NOT NULL,
    payload     TEXT    NOT NULL
)
"""

APPEND_ONLY_TRIGGERS = (
    """
    CREATE TRIGGER audit_events_no_update BEFORE UPDATE ON audit_events
    BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END
    """,
    """
    CREATE TRIGGER audit_events_no_delete BEFORE DELETE ON audit_events
    BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END
    """,
)

# A closed vocabulary: the writer refuses event types nobody registered.
EVENT_TYPES = frozenset({"tender_scored", "bundle_acquired", "brief_generated", "decision_signed"})


def migrate(conn: sqlite3.Connection) -> None:
    """What the schema migration runs."""
    conn.execute(AUDIT_TABLE)
    for statement in APPEND_ONLY_TRIGGERS:
        conn.execute(statement)


def record(conn: sqlite3.Connection, event_type: str, actor: str, payload: str) -> int:
    if event_type not in EVENT_TYPES:
        raise ValueError(f"unregistered audit event type: {event_type}")
    cur = conn.execute(
        "INSERT INTO audit_events (event_type, actor, payload) VALUES (?, ?, ?)",
        (event_type, actor, payload),
    )
    return int(cur.lastrowid or 0)
