# KRISEVA Evaluator: an evidence-first tender evaluation workbench

A case study of a private codebase. No product code is reproduced here: every snippet is a minimal re-implementation written for this page, and each one runs in this repository's CI, the SQL against PostgreSQL 16 ([`tests/`](../tests)).

## The problem

When a government buyer evaluates bids, a committee checks every bidder against every eligibility criterion in the tender: turnover over three years, similar completed work, certificates, solvency, registrations. The evidence is scattered across each bidder's PDFs, spreadsheets and scanned certificates. Mistakes are expensive in both directions: a wrongly rejected bidder can dispute the result, and a wrongly accepted one is a procurement risk. Whatever the committee decides has to be traceable to the document and page that justified it.

The Evaluator is decision support, not decision making. It extracts the criteria from the tender, finds the evidence for each (criterion, bidder) cell, proposes one of six verdicts, and sends uncertain cells to a person. It is designed never to rank bidders and never to reject one on its own; the review below shows where the first version fell short of that.

Built in May 2026 by a team of three for a national AI hackathon. One teammate and I wrote the code (64 of the 93 commits on the main branch are mine, the other 29 are my teammate's); the third member owned security and threat modelling and made no commits. Codex and Claude Code wrote much of the code under our specifications and review.

## Scope

Measured on 2026-11-29 at the main branch head of the private repository:

| what | measured | how |
|---|---|---|
| HTTP routes | 50 (48 under `/api`, plus `/` and `/health`), 3 of them Server-Sent Event streams | FastAPI `app.routes` at runtime, cross-checked against the route decorators and the OpenAPI schema |
| Backend tests | 106 test functions, 116 cases after parametrisation: 113 pass, 3 skip (they need local models or a real tender file) | `pytest --collect-only`, then a full run |
| Client tests | 37, all pass | `vitest run` |
| Database | PostgreSQL 16, 12 tables (the audit log among them), 5 Alembic migrations | `alembic upgrade head` on a scratch database |

## Architecture

```mermaid
flowchart TB
  ui["React + TypeScript client"] -- "REST" --> api["FastAPI<br/>48 endpoints under /api"]
  ui -. "EventSource" .-> sse["3 SSE endpoints"]
  api -- "starts" --> workers["background workers"]
  api --> pg[("PostgreSQL 16<br/>12 tables, incl. event_log")]
  workers --> pg
  workers -- "PUBLISH per run" --> redis[("Redis pub/sub")]
  redis -- "SUBSCRIBE" --> sse
  workers --> local["local models<br/>(extraction, OCR)"]
  workers --> vec[("vector store")]
```

Documents arrive per bidder and go through a two-tier parser: native PDF, Word and Excel parsers first, and a local vision OCR model only when a page has no usable text layer. Long-running work (ingestion, evaluation runs) happens in background workers, which publish progress to a Redis channel per run. Each SSE endpoint subscribes to that channel and forwards events to the browser, so the committee watches every cell being evaluated in real time.

```mermaid
sequenceDiagram
  participant B as Browser (EventSource)
  participant S as SSE endpoint
  participant R as Redis
  participant W as Worker
  B->>S: GET /api/v2/workflow/{run_id}/events
  S->>R: SUBSCRIBE workflow:{run_id}
  S-->>B: data: {"type": "ready"}
  W->>R: PUBLISH cell_started, verdict_emitted, ...
  R-->>S: message
  S-->>B: data: {...}
  Note over S,B: ": keepalive" comment after 15 s of silence
  W->>R: PUBLISH workflow_completed
  S-->>B: data: {"type": "workflow_completed"}
  S->>R: UNSUBSCRIBE
```

## The audit log: refuse edits, make tampering evident

Every state change (criteria approved, a verdict emitted, a committee member overriding a verdict) is written to one table, `event_log`. Two properties matter: nobody, including the application itself, should be able to change or delete a row; and if someone with enough privilege does, it must be detectable.

```mermaid
erDiagram
  TENDER ||--o{ CRITERION : defines
  TENDER ||--o{ BIDDER_SUBMISSION : receives
  BIDDER_SUBMISSION ||--o{ DOCUMENT : contains
  DOCUMENT ||--o{ DOC_BLOCK : "split into"
  CRITERION ||--o{ EVIDENCE_ENVELOPE : "judged in"
  BIDDER_SUBMISSION ||--o{ EVIDENCE_ENVELOPE : "judged in"
  EVIDENCE_ENVELOPE ||--o{ EXTRACTION_ATTEMPT : "one per path"
  EVIDENCE_ENVELOPE ||--o{ COMMITTEE_ACTION : "reviewed in"
  EVENT_LOG }o..o| EVIDENCE_ENVELOPE : "refers to (no FK)"
  EVENT_LOG {
    bigint seq PK
    timestamptz ts
    text event_type
    text actor_id
    text reference_entity
    uuid reference_id
    jsonb payload
    bytea prev_hash
    bytea this_hash
  }
```

The log refers to other rows by `(reference_entity, reference_id)` without foreign keys, on purpose: a log entry must outlive the row it describes.

Enforcement lives in the database, not in application code, so it holds for every client. `BEFORE UPDATE` and `BEFORE DELETE` triggers raise an exception, and a `BEFORE INSERT` trigger fills in the hash chain:

```sql
CREATE FUNCTION event_log_reject_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'event_log is append-only';
END $$;

CREATE TRIGGER event_log_no_update BEFORE UPDATE ON event_log
    FOR EACH ROW EXECUTE FUNCTION event_log_reject_change();

CREATE FUNCTION event_log_chain() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE last bytea;
BEGIN
    SELECT this_hash INTO last FROM event_log ORDER BY seq DESC LIMIT 1;
    NEW.prev_hash := coalesce(last, decode(repeat('00', 32), 'hex'));   -- genesis: 32 zero bytes
    NEW.this_hash := digest(NEW.prev_hash || convert_to(NEW.payload::text, 'UTF8'), 'sha256');
    RETURN NEW;
END $$;
```

Full version: [`snippets/evaluator/audit_log_v1.sql`](../snippets/evaluator/audit_log_v1.sql). What happens when someone tries to edit a row:

```mermaid
sequenceDiagram
  participant App as API
  participant PG as PostgreSQL
  participant T as Triggers
  App->>PG: INSERT INTO event_log (event_type, payload)
  PG->>T: BEFORE INSERT
  T-->>PG: prev_hash = last row's hash, this_hash = sha256(prev_hash, row)
  PG-->>App: INSERT 0 1
  App->>PG: UPDATE event_log SET payload = ...
  PG->>T: BEFORE UPDATE
  T-->>PG: RAISE EXCEPTION 'event_log is append-only'
  PG-->>App: ERROR, nothing changed
```

### What an adversarial review of my own design found

In November 2026 I had a coding agent attack these guarantees on a real PostgreSQL 16 instead of trusting the code, and checked its findings. Gaps 1 to 4 are each pinned by a `test_v1_gap_*` test in [`tests/test_audit_log.py`](../tests/test_audit_log.py) that passes against the first design; gap 5 is the reason that file exists:

1. **Only the payload was hashed.** The event type, the actor and the timestamp could be changed without breaking the chain.
2. **The verifier checked links, not digests.** It confirmed each `prev_hash` equalled the previous `this_hash` but never recomputed a hash. The table's owner can disable the triggers, rewrite a payload and enable them again, and the chain still "verifies".
3. **`TRUNCATE` was not covered**, and the application connected as the table owner, so it could also disable the triggers.
4. **Two concurrent writers forked the chain.** Each read the same last hash before either committed, so both rows claimed the same predecessor, and verification then raised a false alarm under normal load.
5. **None of it was tested.** The test suite ran on in-memory SQLite, where the triggers are never created.

### The design after review

[`snippets/evaluator/audit_log_v2.sql`](../snippets/evaluator/audit_log_v2.sql) closes each gap, and `tests/test_audit_log.py` tests each fix on PostgreSQL 16:

| gap | fix | test |
|---|---|---|
| payload-only hash | hash a canonical JSON of position, timestamp, type, actor and payload | `test_v2_detects_a_rewritten_field_even_outside_the_payload` |
| link-only verifier | `event_log_verify()` recomputes every digest and checks positions, links and the chain head | same, plus `test_v2_detects_a_removed_tail_row` |
| `TRUNCATE` and owner privileges | a `BEFORE TRUNCATE` trigger; the app role gets only `SELECT` and `INSERT` | `test_v2_refuses_update_delete_and_truncate`, `test_v2_application_role_can_append_but_cannot_disable_the_guard` |
| concurrent fork | a one-row chain head read `FOR UPDATE`, so writers queue | `test_v2_concurrent_writers_are_serialised` |

The tests were themselves checked against planted regressions: removing the `FOR UPDATE`, the truncate trigger, or the actor from the hashed fields each makes exactly one test fail.

What this still does not stop: a database superuser can rebuild the whole chain from scratch. The answer to that is anchoring, publishing the chain head somewhere outside the database (for example inside each signed decision memo), so a rebuilt chain no longer matches what was already handed out.

## Three evidence paths, one verdict

Each (criterion, bidder) cell is read three independent ways, and a rule turns the three results into one of the verdicts.

```mermaid
flowchart TB
  cell["one criterion x one bidder"] --> det["deterministic<br/>parsers and regex"]
  cell --> ret["retrieval<br/>keyword + vector search"]
  cell --> mod["model reads the<br/>retrieved passages"]
  det --> found{"did any path<br/>find a value?"}
  ret --> found
  mod --> found
  found -- no --> missing["MISSING: human review"]
  found -- yes --> same{"same canonical value<br/>from every path?"}
  same -- no --> review["NEEDS_REVIEW: human review"]
  same -- yes --> judge{"same judgement<br/>(met / not met)?"}
  judge -- no --> review
  judge -- yes --> quorum{"at least 2 paths<br/>judged it?"}
  quorum -- no --> insufficient["INSUFFICIENT: human review"]
  quorum -- yes --> auto["VERIFIED or FAILED"]
```

This is the rule after review. The shipped rule counted how many paths found anything and called two or more "agreement" without comparing the values, so two paths reporting different turnover figures produced VERIFIED with no human in the loop, and a single dissenting path produced FAILED, also with no human. In the demo build, the third path replayed a hand-checked answer key rather than calling a model, and wherever that key had an entry it decided the cell outright, overriding the other two paths; the audit log recorded those verdicts honestly as `golden_fallback`. The corrected rule exists here as a re-implementation; it was not shipped in the prototype. Both rules are in [`snippets/evaluator/converge.py`](../snippets/evaluator/converge.py), and [`tests/test_converge.py`](../tests/test_converge.py) pins the shipped rule's two failure modes and checks the corrected one over all 729 combinations of three paths, three values and three judgements: no automatic verdict when paths disagree, and no automatic verdict from fewer than two paths that actually judged the value.

That exhaustive test caught a mistake in my first draft of the fix: it counted paths that found a value toward the quorum, so one path's "not met" plus another path's silent agreement on the value still produced an automatic FAILED. The quorum now counts only paths that made a judgement.

## Testing approach

| layer | approach |
|---|---|
| API | 77 tests, 62 of them through FastAPI's `TestClient` with the database dependency overridden per test |
| Ingestion and analysis | module-level tests for the MIME router, the native parsers, the draft-tender checks and the cross-tender pattern views |
| Database | in-memory SQLite with type shims (JSONB as JSON, UUID as text), schema from the ORM models |
| External systems | language models, OCR, the vector store and Redis replaced with `monkeypatch`; tests that need a local model skip |
| Client | Vitest and Testing Library over pages, the SSE stream reducer and a virtualised 21-bidder grid |

The weakness is in the third row: SQLite made the suite fast and needed no services, but it meant the database guarantees, the most important claims in the system, were never executed by a test. The audit log tests in this repository are what that suite should have had: a real PostgreSQL in CI and tests that try to break the guarantees rather than use them.

## What I would do differently

1. **Make the verifier carry the integrity claim, and test it against the real database.** Triggers that refuse edits are the easy half. The claim a committee relies on is "this log is complete and unchanged", and only a verifier that recomputes digests, run in CI against PostgreSQL, earns it.
2. **Define agreement before counting it.** "Three paths" sounds rigorous, but the guarantee came from the comparison rule, and the first rule never compared anything. I now write the disagreement cases as tests before writing the rule.
3. **Use a durable event stream instead of pub/sub and short sleeps.** Redis pub/sub keeps no history, so events published before the browser subscribed, or while it reconnected, were lost, and the workers waited a second or two to give subscribers a head start. Redis Streams with event ids, mapped to SSE `id:` fields and `Last-Event-ID` replay, would remove both the sleeps and the lost events.
