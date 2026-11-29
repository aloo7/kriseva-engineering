# Engineering notes from KRISEVA AI

[![ci](https://github.com/aloo7/kriseva-engineering/actions/workflows/ci.yml/badge.svg)](https://github.com/aloo7/kriseva-engineering/actions/workflows/ci.yml)

KRISEVA AI builds procurement software for India's defence and space sector. The code is private: it works with real tender documents and bids. These are case studies of two of its systems, a hackathon prototype and an internal pilot: the architecture, the decisions, what an adversarial review of my own work found, and what I would do differently.

Nothing here is product code. Every snippet is a minimal re-implementation written for these pages, and every one runs in CI: the audit log SQL against PostgreSQL 16, the rest with pytest. Client and organisation names are left out on purpose.

| case study | what it is | the part worth reading |
|---|---|---|
| [KRISEVA Evaluator](evaluator/README.md) | Decision support for tender evaluation committees: FastAPI, PostgreSQL, Redis and Server-Sent Events, with a React and TypeScript client | An append-only, hash-chained audit log enforced in the database, the five gaps a review of my own design found, and a corrected design tested on PostgreSQL 16 |
| [TAS](tas/README.md) | A deterministic tender pipeline: session-backed acquisition from government portals, six deterministic stages, a rule-based BID / REVIEW / SKIP brief | A portal session that knows when it is stale, payloads judged by their own bytes, and named failure states for every tender |

## What I would do differently

**Evaluator.** Make the verifier, not just the trigger, carry the integrity claim; define what "the evidence paths agree" means before counting agreement; use a durable event stream instead of pub/sub and short sleeps.

**TAS.** A lockfile and a CI job that runs the suite from a clean install; one database, tested; evidence kept out of git, and guards that are gates rather than text checks run by hand.

The common thread: in both systems the code was mostly right and the claims about it were ahead of the evidence. The fix each time was a test that tries to break the claim, run where the claim has to hold.

## Run the snippets

```bash
pip install -r requirements.txt
DATABASE_URL=postgresql://postgres@localhost:5432/postgres pytest -q   # the PostgreSQL tests skip without it
python scripts/check_mermaid.py                                        # needs @mermaid-js/mermaid-cli
```

## How these were written

The Evaluator was built by a team of three, with one teammate and me writing the code; TAS mostly by me; both with Claude Code and Codex working from written specifications. These case studies were drafted with a coding agent that read both codebases, ran their test suites and probed their guarantees on a scratch database. Every snippet was written for this repository, and every number about the private code was measured on 2026-11-29 and says how.

Ayush Tiwary · [GitHub](https://github.com/aloo7) · [LinkedIn](https://www.linkedin.com/in/ayushtiwary7/) · [kriseva.in](https://kriseva.in)

## License

[MIT](LICENSE)
