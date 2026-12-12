# Security policy

This is a public repository of case studies. It holds no product code, no
client data and no tender documents, and it must stay that way.

## Reporting a vulnerability

Please report security issues privately to ayush@kriseva.in with the subject
"Security report: kriseva-engineering", or through GitHub's private
vulnerability reporting if it is enabled. We aim to acknowledge a report
within 3 working days.

## What must never be committed here

- Secrets of any kind (API keys, tokens, passwords, connection strings to real
  databases). CI uses only a throwaway password for its disposable database.
- Client or organisation names, tender or bid numbers, tender documents or
  extracts, internal hostnames, portal session data.
- Measurements or excerpts from the private repositories beyond what the case
  studies already describe.
