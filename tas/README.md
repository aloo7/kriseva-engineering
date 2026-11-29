# TAS: a deterministic tender pipeline for a small defence supplier

A case study of a private codebase. No product code is reproduced here: every snippet is a minimal re-implementation written for this page, and each one is exercised by [`tests/test_tas_snippets.py`](../tests/test_tas_snippets.py) in this repository's CI.

## The problem

A small supplier to India's defence sector bids on government tenders published on two portals: a national government e-marketplace with a public search, and a defence e-procurement portal whose documents sit behind a CAPTCHA. Finding the right tenders, pulling every document in each bid bundle, and deciding quickly whether a tender is worth a response took days of manual work, and a missed corrigendum or an unread eligibility clause loses the bid.

TAS (Tender Automation System), run as an internal pilot, does the repetitive part and leaves the judgement to people. It discovers and scores tenders, acquires each document bundle through a real portal session, verifies every file, extracts a typed tender schema, and writes a rule-based approval brief that ends in BID, REVIEW or SKIP. Built from March to May 2026, mostly by me with Claude Code and Codex working from written specifications (104 of the 365 commits carry a Claude co-author line, which undercounts agent help because not every tool adds one).

## Scope

Measured on 2026-11-29 at the main branch head of the private repository:

| what | measured | how |
|---|---|---|
| Tests | 2,964 test functions; 3,275 cases collected after parametrisation, of which `make verify` selects 3,236 (39 need live services or local models and are deselected by marker) | `pytest --collect-only`, and a count of `def test_` |
| Clean-install run | 3,115 passed, 81 skipped, 40 failed or errored: 33 because a library the code imports is not declared, 4 because a PDF library's new major version changed text extraction, 3 environmental | `make verify` on a fresh environment, every failure traced |
| HTTP API | 110 operations on 103 paths (FastAPI) | the generated OpenAPI schema |
| Schema | 16 SQLAlchemy models, 13 Alembic migrations, SQLite as the working database | the models package and `alembic history` |

The clean-install failures are a finding in themselves, and they are the first item under [What I would do differently](#what-i-would-do-differently).

## The pipeline

Six deterministic stages sit behind a session-backed acquisition front end. A local language model layer runs afterwards for compliance drafting; it is kept out of the deterministic path.

```mermaid
flowchart TB
  subgraph acquire["Acquisition (live portal session)"]
    boot["bootstrap session<br/>cookies + CSRF token"] --> search["search and score<br/>keyword taxonomy, 3 bands"]
    search --> short["shortlist above threshold"]
    short --> page["fetch and parse tender page"]
    page --> docs["download main bid and<br/>linked documents"]
    docs --> verify["verify every payload<br/>by its own bytes"]
  end
  subgraph core["Deterministic core"]
    s1["1. download (skipped when<br/>acquisition already did it)"] --> s2["2. build bundle<br/>classify, completeness"]
    s2 --> s3["3. extract PDF text<br/>native, OCR per page"]
    s3 --> s4["4. readiness verdict"]
    s4 --> s5["5. typed schema extraction<br/>dates, deposits, eligibility"]
    s5 --> s6["6. approval brief"]
  end
  verify --> s1
  s6 --> out{"BID / REVIEW / SKIP"}
  out --> llm["local model layer<br/>clause verdicts, draft statements<br/>(not deterministic, reviewed by people)"]
```

Each stage is wrapped on its own, so a failure returns a partial result that says exactly how far the tender got, instead of an exception and nothing. The brief rule is plain arithmetic a reviewer can check: SKIP below a relevance floor or on a critical compliance gap, BID only when relevance, timeline and bundle completeness all clear, REVIEW otherwise.

The defence portal's documents are never fetched automatically. They are CAPTCHA-gated, and TAS records those tenders as `captcha_blocked` with the reason, rather than attempting a bypass. An operator can upload the documents by hand.

## Acquisition: a session that knows when it is stale

```mermaid
sequenceDiagram
  actor Operator
  participant TAS
  participant Portal
  Operator->>TAS: start a scan (keywords)
  TAS->>Portal: GET public listing page
  Portal-->>TAS: cookies + page with a CSRF token
  loop each keyword and result page (fixed pauses between calls)
    TAS->>Portal: POST search, same cookies, token replayed
    alt 200
      Portal-->>TAS: results
    else 403: the session went stale
      TAS->>Portal: bootstrap once more, retry with the new token
      Note over TAS,Portal: a second 403 is final
    else 429 or 5xx
      TAS->>TAS: back off, retry up to 3 attempts
    else 404
      TAS->>TAS: no results
    end
  end
  loop each shortlisted tender
    TAS->>Portal: GET tender page, main bid, linked documents
    alt login redirect, 401/403, or a login page served as 200
      TAS->>Portal: one re-bootstrap, one retry
      Note over TAS: still blocked: AUTH_REQUIRED, no more retries
    else bytes received
      TAS->>TAS: classify the payload, delete it unless verified
    end
  end
  TAS-->>Operator: per-tender status and a reason for every document
```

Two rules carry most of the reliability. First, a session gets exactly one second chance: a broken portal cannot trap the scanner in a retry loop. Second, a `200` proves nothing. Expired sessions come back as a login page with status 200, so every payload is classified from its own bytes before anything downstream may read it:

```python
def classify(payload: bytes, declared_type: str, final_url: str) -> Truth:
    if any(m in final_url.lower() for m in _LOGIN_URL_MARKERS):
        return Truth.AUTH_REDIRECT
    if not payload.strip():
        return Truth.EMPTY
    head = payload[:1024].lstrip().lower()
    if head.startswith((b"<!doctype html", b"<html")) or b"<body" in head:
        if any(m in payload[:65536].lower() for m in _LOGIN_BODY_MARKERS):
            return Truth.AUTH_BLOCKED_HTML
        return Truth.INTERSTITIAL
    if payload.startswith(b"%PDF-"):
        return Truth.VERIFIED_PDF
    ...
```

Full versions: [`snippets/tas/download_truth.py`](../snippets/tas/download_truth.py) and [`snippets/tas/portal_session.py`](../snippets/tas/portal_session.py), with tests for the token replay, the single re-bootstrap, bounded back-off on injected time, and a login page served as 200.

## Honest failure states

Every tender ends with two named labels, one for acquisition and one for extraction, that say what happened, and only verified documents reach extraction. The names below are the ones the code writes.

```mermaid
stateDiagram-v2
  [*] --> Shortlisted: search hit, scored, shortlisted
  Shortlisted --> main_bid_download_failed: page fetch error, or main bid not verified
  Shortlisted --> ready_for_extraction: main bid and every linked document verified
  Shortlisted --> partial_bundle_ready: main bid verified, some linked documents missing or auth-blocked
  main_bid_download_failed --> extraction_blocked_no_main_bid: extraction never starts
  ready_for_extraction --> Pipeline
  partial_bundle_ready --> Pipeline: the main bid alone is enough to try
  Pipeline --> extraction_blocked_no_main_bid: readiness BLOCKED
  Pipeline --> extraction_failed_actual: a stage failed or raised
  Pipeline --> extraction_complete: brief written
  extraction_blocked_no_main_bid --> [*]
  extraction_failed_actual --> [*]
  extraction_complete --> [*]
```

A tender whose linked documents are behind a login is also flagged `linked_doc_auth_required`, so an operator knows to upload them. Below these sit nine per-document statuses (`ACQUIRED_VERIFIED`, `AUTH_REQUIRED`, `HTML_INTERSTITIAL`, `VALIDATION_FAILED` and others) and four readiness verdicts. A tender from the CAPTCHA portal stops at `inventory_only_captcha_blocked`.

## Append-only history, and where it is only a convention

| table | rule | enforced by |
|---|---|---|
| `audit_events` | append-only | database triggers that abort any UPDATE or DELETE; the migration and the test fixture install the same DDL from one module |
| `pipeline_runs` | append-only | the code path only inserts, and tests check that a rerun adds a row and a failure keeps earlier history; no trigger |
| `tenders` | latest state, overwritten on purpose | design: history lives in `pipeline_runs`, the current state in `tenders` |

The pattern worth reusing is the single source of DDL. The trigger SQL lives in one module; the migration installs it and the test fixture installs the very same statements on its in-memory database, so the tests exercise the production rule rather than a copy of it:

```python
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
```

Full version: [`snippets/tas/audit_ddl.py`](../snippets/tas/audit_ddl.py). The honest gap: the run history in `pipeline_runs` is append-only by construction, not by the database, and an UPDATE on it would succeed.

## Testing approach

| layer | approach |
|---|---|
| Parsers, scorers, normalisers | unit tests, with dedicated input-form test classes for Indian currency (₹, Rs., lakh, crore) and date formats |
| Portal integration | recorded portal responses and hand-written fake sessions; time injected so retry tests never sleep |
| Services and API | injected fakes; FastAPI `TestClient` with the database dependency overridden per test |
| Database contracts | the production trigger DDL installed in every test database (above) |
| End to end, offline | the real six-stage pipeline over committed demo bundles; gold tenders pin exact extracted field values |
| Live and UI | marker-gated tests for the live portal, local models and Playwright UI packs, run separately |

Pinning exact values is what made the suite catch a real regression: a major release of the PDF library changed extracted text, and four gold-tender tests failed on a clean install. A `Makefile` guard also runs before work starts and after it ends: it keeps mocks out of production code, checks that the coordination log is current, counts tests against a floor, and checks that every API route appears in the coordination document and every model column appears in a migration. These are text checks, run by hand; the third item below says what that cost.

## What I would do differently

1. **A lockfile and a CI job that runs the suite from a clean install.** The suite ran on my machine and was green there. On a clean install it surfaced an undeclared dependency and a breaking PDF library release in the first run. Every pin was a floor (`>=`), and no CI ran the tests, so neither problem could be seen from inside the project.
2. **Pick one database and test on it.** The code was written for "PostgreSQL preferred, SQLite fallback", but every test and the demo ran on SQLite, and the migration chain did not reach the head on PostgreSQL. Either run migrations and trigger tests on both in CI, or commit to SQLite for a single-operator, local-first tool and say so. A Celery and Redis scaffold sat unused beside a simpler in-process design that worked; it should have been deleted.
3. **Keep evidence out of git, and make the guards real gates.** Downloaded tender files, screenshots and probe databases went into the repository as evidence of each milestone, which bloated it and kept it private. A content-addressed store keyed by the hash the downloader already computes would have kept the evidence reproducible and the repository clean. The guard checks were good ideas implemented as text matching and run by hand; enums for the status vocabularies and a CI gate would have caught more.
