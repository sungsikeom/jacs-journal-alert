# Automated paper reviews

`Journal Pulse AI Review` is the existing Desktop01 daily task at 06:30 KST.
The successful official collector also triggers that same task. The collector
records its commit only after all collectors and the inventory push succeed.
The runner waits for a successful Pages workflow, prevents concurrent execution,
and checkpoints any interrupted run before updating its checkout.
It also compares the live DOI, title, journal and publication-date inventory with
the review checkout before starting, so an older successful build cannot admit
an unpublished inventory.
Missed runs start when Desktop01 becomes available. The review task allows up
to four hours for a recovered backlog and retains its IgnoreNew overlap policy.
If the collection marker is older than 48 hours, the task retries the existing
queue without admitting unseen DOIs. A failed collector cannot silently stop
already pending review retries or convert unverified new inventory into new work.

## Processing and data protection

`data/review-state.json` retains the original `known_dois` baseline. Only unseen
DOIs and the unresolved queue are considered automatically. Newly discovered old
papers are recorded as historical discoveries. An uncertain publication date is
retained for verification, not treated as a new publication. The explicit
single-paper smoke test is separately recorded and never resets the baseline.

Every completed DOI has an outcome in `history`. A generated review is not a
completed publication. Immediately before POST the client checks the server's
comments. It uses a stable UUID, checkpoints its expected content hash, then reads
the server again to verify DOI, exact text, author and `mine: true`. A response
lost after insertion can therefore be recovered without a second comment.
The working complete-list API used by app.js is reused; a snapshot reaching the
server's 10,000 comment limit fails closed rather than implying completeness.

All read, saved and manual interest flags are untouched by the review pipeline.
AI classifications are a separate feed and manual choices take precedence.
AI settings control display per profile. Turning off reviews filters only
explicitly identified AI comments; ordinary comments remain visible.

## Abstract sources

The retriever tries publisher HTML, publisher-deposited Crossref abstracts,
Europe PMC, PubMed, OpenAlex and Semantic Scholar. DOI and title must match.
Crossref publisher identity is checked. Explicit full abstract sections take
precedence over short metadata descriptions. Short teasers, terminal ellipses,
challenge pages and incomplete records are rejected and retried with backoff.
No CAPTCHA solver, paywall bypass, credential extraction or cookie copying is
used. The browser collection scripts and normal publisher profiles are preserved.
Up to two source requests run together; generation batches at most five papers.
Publication, ownership checks and durable outcomes remain individual per DOI.

Verified abstract text is cached privately in ignored
`data/abstract_cache.json`. Full abstracts are not published to GitHub Pages.
Public review entries retain the source URL, source type and content digest.
Transcripts are in the existing user's `journal-pulse-review-logs` directory.

## Commands

```powershell
./scripts/install_review_pipeline.ps1
python scripts/review_journals.py --plan
python scripts/review_journals.py --prepare-only --retry-now
python scripts/review_journals.py --limit 0
```

Zero is an unlimited queue, not a zero-paper run. `--retry-now` bypasses only the
retry delay. It never bypasses source validation or existing-comment checks.

## Operational limits

Account settings currently use the existing profile-specific browser storage.
The production backend does not expose a verified preferences capability.
Its published source is newer than the old Desktop01 `shared-comments` checkout;
that stale checkout must not be deployed. Cross-device preference synchronization
requires retrieving and testing the current production source first.

Unreadable abstracts and uncertain dates remain in `pending` with per-source
errors. They are not replaced by search snippets or speculative reviews.
