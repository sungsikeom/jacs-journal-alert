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

JCIM (`Journal of Chemical Information and Modeling`) now always receives a
five-section review when a verified source is available, regardless of its AI
interest classification. The existing Nature-family rule is unchanged. Other
journals retain the interest-based review policy. An `interesting: false` JCIM
classification remains false; requiring a summary does not overwrite a manual
or AI interest decision. Pending JCIM entries with a cached classification but
no review are regenerated with the full-review requirement. Existing comments
remain protected; the independent static summary path below covers papers even
when the comment publisher must skip them.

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

## Complete existing JCIM inventory

An explicit whole-journal run selects every eligible paper already in the
inventory, including papers older than the personal review baseline and papers
previously classified outside the interest categories. It reuses existing
verified reviews or summaries and never resets `known_dois`, the review baseline,
comment history, or profile state.

```powershell
# Plan the complete current JCIM inventory without source or model calls.
python scripts/summarize_articles.py --journal JCIM --all-existing --limit 50 --checkpoint-dir diagnostics/jcim-backfill --plan

# Generate a bounded batch using two workers and independently prepared sources.
python scripts/summarize_articles.py --journal JCIM --all-existing --limit 50 --checkpoint-dir diagnostics/jcim-backfill --cached-only --workers 2

# Import a frozen batch of prepared results without invoking a model.
python scripts/summarize_articles.py --journal JCIM --all-existing --limit 50 --checkpoint-dir diagnostics/jcim-backfill --cached-only --import-results diagnostics/jcim-backfill/batch-results.json
```

`--all-existing` requires `--journal`. The journal must match an exact inventory
abbreviation or full name, ignoring letter case and redundant spaces; unknown or
ambiguous names are rejected. This mode ignores `--latest` and has no 500-paper
selection ceiling. Each invocation still attempts at most 50 papers, and
generation batches remain at most five. The site's existing journal-specific
publication cutoffs, date-verification requirements and future-date exclusions
apply without changing the cutoffs of other journals. Ordinary commands without
`--all-existing` keep the default latest-50, limit-10 behavior.

Static summaries use the existing model transport with personal classification
disabled. The schema's `interesting: false`, empty `categories`, and empty
`evidence` are fixed placeholders, not decisions about a reader's interests;
they are not exported or written to the AI classification feed. Every paper
still receives the full five-section review, with the same source identity,
evidence and numerical-claim validation. The comment review pipeline keeps its
existing classification mode by default.

`--workers 2` is available only for `--cached-only` generation, not preparation
or imported results. All source records are validated and checkpointed before
model batches are queued. At most two batches of at most five papers run
concurrently. A single main thread validates completed outputs and writes public
summaries and private checkpoints, so worker completion order cannot overwrite
another worker's saved records. Completed results are saved as each batch
finishes; failed batches and individual invalid papers retain retry state.
The default worker count remains one.

Plan and run reports provide these counts:

| Field | Meaning |
| --- | --- |
| `total` | Records in the selected journal inventory before date/scope exclusions |
| `eligible` | Unique DOI records with verified, nonfuture dates within the existing site scope |
| `selected` | Eligible records considered; equals `eligible` in whole-journal mode |
| `already_available` | Selected records with an existing verified review or static summary at run start |
| `remaining` | Selected records still lacking a summary, including deferred or uncached records |
| `deferred` | Missing summaries whose retry delay has not expired |
| `uncached` | Records without a prepared source when `--cached-only` is used |
| `actionable` | Missing records currently eligible for this mode, before the per-run limit |
| `batch_size` | Records selected for this bounded invocation |

Repeated successful batches progress through the complete eligible inventory.
`remaining` reaches zero only when every selected record has a verified summary.
An empty actionable batch with a positive remaining count means unresolved work,
not completion. Failed sources retain their retry state and source checks;
`--retry-now` never substitutes an unverifiable summary. `--prepare-only` stores
source evidence and does not count as summary completion.

`--checkpoint-dir` may select another subdirectory under the project's ignored
`diagnostics/` directory. A journal backfill can therefore keep its private
sources separate from a latest-article batch. Its `checkpoint.json` uses the same
version-1 DOI-keyed `items` schema; each prepared item has `source` containing the
verified evidence record. Source preparers and summary runners must share the
directory's `.lock` or run sequentially. Additional journal/plan metadata is
preserved. Public summaries still go only to `data/paper_summaries.json`.

In whole-journal mode, imported results identify a frozen batch of at most the
requested limit within the selected journal. They may resume after a partial
save without later queue entries entering that batch. Every imported DOI must
have a validated prepared source, and already saved entries must have identical
content and provenance; out-of-journal, changed, duplicate or mismatched records
are rejected before any public write.

### Durable Desktop01 backfill

Use a dedicated, clean clone on `main` with the normal authenticated GitHub and
Codex CLI accounts. Copy the existing review checkout's repository-local Git
author configuration when creating this clone; a global identity is not assumed.

```powershell
# First run: prepare sources in bulk, then process/publish finite waves.
.\scripts\run_journal_summary_backfill.ps1 -Journal JCIM -PrepareSources

# Resume after interruption; the completed DOI summaries are reused.
.\scripts\run_journal_summary_backfill.ps1 -Journal JCIM
```

The optional `-CacheImport` supplies a private, validated source-cache export.
`-ImportResults` reuses a frozen model-output JSON batch through the ordinary
source and result validators. Neither option copies full abstracts into public
data. The source preparer queries Crossref and PubMed in bounded bulk requests,
checks DOI/title/journal identity, and records the canonical source URL and the
actual bulk retrieval URL separately. Its private unavailable-record CSV records
the DOI, title, source link and publication type of records without abstracts.
Rechecking an unchanged verified source preserves a model failure's retry state.

The PowerShell wrapper holds the same
`$HOME\journal-pulse-review-logs\runner.lock` used by the daily reviewer.
Different summary checkpoint directories alone do not protect the shared public
feed, so do not run summary commands concurrently outside this wrapper. A busy
outer lock exits with code 75 and leaves the backfill available for retry.

The Python driver checks that the current inventory is already published, saves
each accepted DOI immediately, and commits/pushes only
`data/paper_summaries.json` after each wave of at most 50 articles. It rebases
against concurrent inventory updates and uses ordinary fast-forward pushes.
Unexpected local edits and merge conflicts stop the run with existing changes
preserved. Summary commits include `[skip journal notification]` so a backfill
does not create a new-paper notification issue. Source data and progress remain
under `diagnostics/jcim-backfill/`; `runner-status.json` reports published progress
and the last commit, while `checkpoint.json` retains individual DOI results.

The default run is finite: at most 40 waves, with two model batches of at most
five papers in flight. A whole failed wave stops further calls, preserving
successful earlier work. Failed papers retain their delay before retry. The
optional `-RetryNow` permits only one additional bounded recovery wave after
ordinary work, rather than repeatedly calling the same failed papers.

Exit 0 means the pass has exhausted currently prepared work. Check its state:
`completed` means no eligible summaries remain; `completed_with_source_gaps`
means explicitly counted records still lack a verified source. Exit 2 means
generation retries or additional bounded waves remain. Neither source gaps nor
model failures are reported as full journal coverage. A one-time Windows task
may use a logon trigger to recover after power loss. When passed its exact owned
task name, `Journal Pulse JCIM Summary Backfill`, the wrapper disables that
recovery trigger after the finite pass finishes successfully.

The existing daily review runner also runs a bounded complete-inventory JCIM
static summary pass. This pass is independent of personal interest labels,
existing comments and the older review admission baseline. It executes even if
the comment-review command reports a failure; successful static summaries are
checkpointed and published. `-VerifyOnly` plans both passes without model calls.

### Full-text articles without abstracts

Some JCIM records are corrections, retractions, editorials or replies with no
abstract. When their complete official text is available,
`scripts/summarize_notices.py` provides a separate, bounded import path for up to
20 records. The explicit publisher article type determines the presentation;
titles alone never establish the type or the original study's findings.

```powershell
python scripts/summarize_notices.py --prepare-only
# A union of cached PMC XML and scoped public ACS article captures:
python scripts/summarize_notices.py --publisher-sources diagnostics/jcim-publisher-notices/sources.json --prepare-only
# After the main backfill has finished and every draft is reviewed:
python scripts/summarize_notices.py --import-results diagnostics/jcim-notices/results.json
python scripts/summarize_notices.py --publisher-sources diagnostics/jcim-publisher-notices/sources.json --import-results diagnostics/jcim-notices/union-results.json
```

Preparation verifies the cached official PMC XML's request/response provenance,
DOI, title, JCIM journal/ISSN, PMC identifier, `correction` document type,
`corrected-article` DOI relation, complete body and content hash. Publisher inputs
must have a matching DOI/title/journal, an explicit supported article type,
official ACS observed and canonical URLs, a timestamp with timezone, a complete
visible body and matching hash, plus the observer's completeness record. Scoped
DOM boundaries are checked when included. Security-check pages and visibly
truncated bodies are rejected. Original-paper links require an explicitly
verified DOI relationship; missing links are omitted.

The union is validated before any public write. The importer acquires the
shared review runner and JCIM queue locks and refuses to replace a different
existing entry. Repeating the same import preserves already saved notices.
There are no model calls or network requests in this importer; input drafts
must be checked against the private verified evidence first.

Public notices use `basis: notice_full_text`,
`generated_by: journal-pulse-notice-v1`, a supported `notice_type`, and
`source_kind: pmc` or `publisher`. They carry `source_sha256` for the full text
and an optional verified `original_doi`. Neither an `abstract_sha256` field nor
source text is accepted in this public schema. The shared validator supplies
the ordered headings to both catalog and detail files:

| Type | Korean sections |
| --- | --- |
| `correction` | 공지 요약 · 정정 내용 · 영향 범위 |
| `retraction` | 공지 요약 · 철회 내용 · 영향 범위 |
| `editorial` | 내용 요약 · 핵심 내용 · 해석 범위 |
| `reply` | 내용 요약 · 주요 답변 · 해석 범위 |

The UI names each article type, links its official source, and verifies that
detail metadata and headings match the catalog. Ordinary abstracts keep their
existing five-section format.

Valid notices count as completed summaries in later whole-JCIM scans. Entries
without a verified abstract or complete notice remain pending source access.
An absent abstract does not establish that the full text is unavailable.

Known source defects can be quarantined by an exact DOI/source-kind/content-hash
tuple. The OpenAlex field for JCIM `10.1021/acs.jcim.6c02729` was manually found
to contain an incomplete editorial-body excerpt, despite passing the generic
length and punctuation checks. Only that observed version is blocked. Fresh
retrievals, reusable abstract caches and prepared summary checkpoints all apply
the same check; corrected text and independent sources remain eligible.

On Windows, `tests/python-resolution.test.ps1` exercises both runners' actual
executable-resolution expressions against multiple Python candidates and a
missing executable, then runs only the harmless selected `python --version`.
It does not launch either runner, generate summaries or change scheduled tasks.

## Runtime configuration and recovery

The Windows collector, daily reviewer, and finite summary backfill use
`scripts/review_runtime.ps1`. It validates the Journal Pulse HTTPS origin and
main branch first, repairs only missing repository-local Git author settings
using the existing review bot identity, preserves existing authors and global
configuration, and checks required executables and GitHub CLI authentication.
Review runners also test Codex login and the selected Python interpreter.
A failed preflight stops before new paper processing; it does not reset data.
Before long collection/review runs a non-mutating Git push dry run checks
transport access.

After saving a validated checkpoint, publication refreshes main and retries a
normal push up to three times. Rebase conflicts stop without force-push or
discarding local work. A collector interrupted after committing an inventory
replays only commits verified to contain publisher inventory files. Unrelated
changes are preserved for inspection. The source and DOI validation rules
remain unchanged.

Test without launching the collector, model, or a remote push:

```powershell
powershell -NoProfile -File tests/review-runtime.test.ps1
powershell -NoProfile -File tests/python-resolution.test.ps1
```

The ordinary review queue now pauses after three consecutive generation or
comment publication service failures. A model generation outage also skips the
JCIM generation phase. Per-DOI source failures are still independent; they do
not trip the service circuit breaker. Pending records and verified checkpoints
remain available for a future retry.

For a finite Nature Machine Intelligence / Nature Computational Science
priority backfill, `scripts/run_priority_summary_backfill.ps1` uses the same
shared review lock, validates the summary JSON before committing, restores
unfinished waves from checkpoints, and retries publication without overwriting
unrelated work. A recovery task can safely poll even while a previous worker
runs: the lock prevents duplicate work. It disables itself on completion or
after three consecutive recovery failures, leaving the log and private state
for inspection. Deferred source gaps are not claimed as completed summaries.

A shared lock permits only actual Windows sharing violations to count as an
already-running worker; access-denied or missing-directory errors now fail
explicitly instead of appearing as a successful duplicate-execution skip.
