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

## General article summaries

`scripts/summarize_articles.py` supplies separate static summaries for papers
outside the personal interest review policy. It does not call the comments API,
post comments, change personal classifications, or modify `review-state.json`
and its original baseline. Existing verified reviews and summaries are reused.

The default run considers the latest 50 articles with exact, nonfuture publication
dates and attempts at most 10 missing summaries. `--latest` is limited to 500;
`--limit` is limited to 50. Zero and unlimited runs are rejected. Unknown dates,
issue-date substitutes with `date_note`, and future publication dates are excluded.

```powershell
# Read-only candidate list: no source requests, model calls, or file writes.
python scripts/summarize_articles.py --latest 50 --limit 20 --plan

# Verify public sources without generating or publishing anything.
python scripts/summarize_articles.py --latest 50 --limit 20 --prepare-only --export-evidence

# Generate only from those prepared sources, with no new source requests.
python scripts/summarize_articles.py --latest 50 --limit 20 --cached-only

# Alternatively validate prepared JSON results without invoking a model.
python scripts/summarize_articles.py --latest 50 --limit 20 --cached-only --import-results diagnostics/paper-summaries/generated.json
```

DOI, title, complete abstract, source domain, source digest and verification time
are rechecked before generation. The existing Korean five-section validator also
rejects numerical claims absent from the source. Every article is summarized
regardless of personal interest classification. Generation uses batches of at
most five; each valid summary is checkpointed individually. Failed attempts use
backoff, and `--retry-now` bypasses only that delay, not evidence checks.
Imported results use the existing model schema (`items` list with DOI,
classification, supporting evidence and five-section `review`). They must match
all selected prepared DOIs exactly. The entire imported batch and its cached
sources are validated before the first public write; this mode cannot make a
source request or invoke a model. Repeating the same imported file after an
interruption skips only already saved entries with identical validated content
and provenance; changed completed entries are rejected instead of overwritten.

Public output is `data/paper_summaries.json`, with `version: 1` and DOI-keyed
`items`. Each item has `title`, `review` (the five Korean sections), `source_url`,
`source_kind`, `abstract_sha256`, `verified_at`, `abstract_quality`, `reviewed_at`,
`generated_by: "journal-pulse-summary-v1"`, `basis: "abstract"`, and
`status: "source_verified"`. This status describes the source verification; the
generated text remains an AI summary of the abstract, not full-paper review.
Full abstracts, errors, retry state and optional evidence exports stay in ignored
`diagnostics/paper-summaries/`. The original private abstract cache may be read
but is never changed by this script. The static site build exports only validated
summary text and provenance, not the private source or checkpoint files.
