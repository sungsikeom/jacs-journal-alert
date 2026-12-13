#!/usr/bin/env python3
"""Bounded, resumable article summaries, independent of profile/comment reviews.

Only generated summaries and provenance enter data/paper_summaries.json. Sources,
retry state and optional evidence exports remain under ignored diagnostics/.
"""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import datetime as dt
import hashlib
import json
from pathlib import Path
import re

import abstract_sources as sources
import review_journals as reviews


ROOT = Path(__file__).resolve().parents[1]
GENERATOR = 'journal-pulse-summary-v1'
SOURCE_KINDS = {'publisher', 'crossref', 'europe-pmc', 'pubmed', 'openalex', 'semantic-scholar'}
MAX_LATEST = 500
MAX_LIMIT = 50
BATCH_SIZE = 5


def check_bounds(latest, limit, *, all_existing=False):
    if not all_existing and not 1 <= latest <= MAX_LATEST:
        raise ValueError(f'latest must be between 1 and {MAX_LATEST}')
    if not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f'limit must be between 1 and {MAX_LIMIT}; unlimited runs are not supported')


def eligible_articles(payload, today, latest):
    """Select exact, nonfuture publication dates, newest first; never reset a baseline."""
    if not isinstance(payload, dict) or not isinstance(payload.get('articles'), list):
        raise ValueError('missing article inventory')
    articles = {}
    excluded = {'invalid_identity': 0, 'unverified_date': 0, 'future_date': 0}
    for article in payload['articles']:
        doi = reviews.key(article.get('doi'))
        if not reviews.DOI.fullmatch(doi) or not isinstance(article.get('title'), str) or not article['title'].strip():
            excluded['invalid_identity'] += 1
            continue
        date = article.get('published_date', '')
        try:
            if article.get('date_note') or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
                raise ValueError('unverified publication date')
            published = dt.date.fromisoformat(date)
        except (ValueError, TypeError):
            excluded['unverified_date'] += 1
            continue
        if published > today:
            excluded['future_date'] += 1
            continue
        articles[doi] = {**article, 'doi': doi}
    ordered = sorted(articles.values(), key=lambda a: (a['published_date'], a['doi']), reverse=True)
    return (ordered if latest is None else ordered[:latest]), excluded


def journal_identity(article):
    return tuple(' '.join(str(article.get(field, '')).split()).casefold() for field in ('journal_short', 'journal'))


def select_articles(payload, today, latest, *, journal=None, all_existing=False):
    """Resolve one exact journal and report its complete eligible inventory."""
    if not isinstance(payload, dict) or not isinstance(payload.get('articles'), list):
        raise ValueError('missing article inventory')
    if all_existing and not journal:
        raise ValueError('all-existing requires an explicit journal')
    rows = payload['articles']
    resolved = None
    if journal is not None:
        requested = ' '.join(str(journal).split()).casefold()
        if not requested:
            raise ValueError('journal must be an exact nonempty name or abbreviation')
        matches = {journal_identity(article) for article in rows if requested in journal_identity(article)}
        if not matches:
            raise ValueError('unknown journal; use an exact journal name or abbreviation from the inventory')
        if len(matches) != 1:
            raise ValueError('ambiguous journal; use an unambiguous exact journal name')
        identity = matches.pop()
        rows = [article for article in rows if journal_identity(article) == identity]
        resolved = {'journal': rows[0].get('journal_short') or rows[0].get('journal'),
                    'journal_name': rows[0].get('journal') or rows[0].get('journal_short')}
    eligible, excluded = eligible_articles({'articles': rows}, today, None)
    if resolved:
        # Explicit journal runs honor the site's existing publication scope.
        # The ordinary latest-article default retains its previous behavior.
        scoped = []
        excluded['outside_scope'] = 0
        cutoffs = payload.get('journal_scope_starts', {})
        for article in eligible:
            cutoff = cutoffs.get(article.get('journal_short'), payload.get('scope_start', '2026-01-01'))
            if article['published_date'] < cutoff:
                excluded['outside_scope'] += 1
            else:
                scoped.append(article)
        eligible = scoped
    scope = {'total': len(rows), 'eligible': len(eligible), 'journal': None, 'journal_name': None,
             'all_existing': all_existing, **(resolved or {})}
    return (eligible if all_existing else eligible[:latest]), excluded, scope


def private_directory(data, checkpoint_dir=None):
    base = (Path(data).parent / 'diagnostics').resolve()
    directory = Path(checkpoint_dir).resolve() if checkpoint_dir is not None else base / 'paper-summaries'
    if directory == base or not directory.is_relative_to(base):
        raise ValueError('checkpoint-dir must be a subdirectory of the project diagnostics directory')
    return directory


def validate_source(article, evidence):
    """Recheck cached/injected evidence before it can become model input."""
    if not isinstance(evidence, dict) or evidence.get('complete') is not True:
        raise ValueError('source completeness not verified')
    if evidence.get('doi') != article['doi'] or not sources.matches_title(evidence.get('title'), article['title']):
        raise ValueError('source DOI/title mismatch')
    abstract = evidence.get('abstract')
    if not isinstance(abstract, str):
        raise ValueError('missing verified abstract')
    sources.complete(abstract, allow_short=True)
    digest = hashlib.sha256(abstract.encode('utf8')).hexdigest()
    if evidence.get('abstract_sha256') != digest:
        raise ValueError('source content hash mismatch')
    if not sources.allowed(evidence.get('source_url', '')) or evidence.get('source_kind') not in SOURCE_KINDS:
        raise ValueError('unapproved summary source')
    sources.check_source_policy(article['doi'], evidence['source_kind'], abstract)
    try:
        verified_at = dt.datetime.fromisoformat(evidence.get('verified_at', '').replace('Z', '+00:00'))
        if verified_at.tzinfo is None:
            raise ValueError('source verification timestamp requires timezone')
    except (TypeError, ValueError) as exc:
        raise ValueError('invalid source verification timestamp') from exc
    quality = sources.abstract_quality(abstract)
    if evidence.get('abstract_quality') != quality:
        raise ValueError('source abstract quality mismatch')
    return {**evidence, 'force_review': True, 'journal': article.get('journal', ''),
            'journal_short': article.get('journal_short', '')}


def existing_verified(entry, article, *, legacy=False):
    if not isinstance(entry, dict):
        return False
    import summarize_notices as notices
    if entry.get('basis') == notices.BASIS:
        return not legacy and notices.valid_entry(entry, article)
    if entry.get('generated_by') == notices.GENERATOR or any(
            field in entry for field in ('notice_type', 'original_doi', 'source_sha256')):
        return False
    review = entry.get('review')
    if not isinstance(review, dict) or set(review) != set(reviews.HEADINGS):
        return False
    if not all(isinstance(review[h], str) and re.search('[가-힣]', review[h]) for h in reviews.HEADINGS):
        return False
    if not sources.allowed(entry.get('source_url', '')) or not re.fullmatch(r'[0-9a-f]{64}', entry.get('abstract_sha256', '')):
        return False
    if legacy:
        return entry.get('publication_status') == 'verified_published' and entry.get('generated_by') == 'journal-pulse-ai-v2'
    return (entry.get('status') == 'source_verified' and entry.get('generated_by') == GENERATOR
            and entry.get('basis') == 'abstract' and sources.matches_title(entry.get('title'), article['title']))


def public_entry(article, row, result):
    validated = reviews.validate(row, result)
    # Classification is independent of this general summary; do not change AI
    # interests or public comment identifiers in either direction.
    return {
        'title': article['title'], 'review': validated['review'],
        'source_url': row['source_url'], 'source_kind': row['source_kind'],
        'abstract_sha256': row['abstract_sha256'], 'verified_at': row['verified_at'],
        'abstract_quality': row['abstract_quality'], 'reviewed_at': validated['reviewed_at'],
        'generated_by': GENERATOR, 'status': 'source_verified', 'basis': 'abstract',
    }


def model_summaries(rows):
    """Reuse the existing transport, without irrelevant personal classification."""
    result = reviews.model(rows, classify=False)
    if not isinstance(result, dict) or not isinstance(result.get('items'), list):
        raise ValueError('invalid static summary model response')
    if any(not isinstance(item, dict) or item.get('interesting') is not False
           or item.get('categories') != [] or item.get('evidence') != {} for item in result['items']):
        raise ValueError('static summary mode requires fixed empty classification fields')
    return result


def run(data, *, latest=50, limit=10, today=None, fetch=sources.fetch_abstract,
        generate=model_summaries, prepare_only=False, export_evidence=False,
        cached_only=False, retry_now=False, plan_only=False, import_results=None,
        journal=None, all_existing=False, checkpoint_dir=None, workers=1):
    check_bounds(latest, limit, all_existing=all_existing)
    if workers not in (1, 2):
        raise ValueError('workers must be 1 or 2')
    if workers == 2 and (not cached_only or prepare_only or import_results is not None):
        raise ValueError('workers=2 requires cached-only generation and cannot be used with preparation or imports')
    if import_results is not None and (not cached_only or prepare_only or plan_only):
        raise ValueError('import-results requires cached-only and cannot be combined with prepare-only or plan')
    data = Path(data)
    today = today or dt.datetime.now(reviews.SEOUL).date()
    selected, excluded, scope = select_articles(reviews.read(data / 'articles.json', {}), today, latest,
                                               journal=journal, all_existing=all_existing)
    public_path = data / 'paper_summaries.json'
    feed = reviews.read(public_path, {'version': 1, 'items': {}})
    if feed.get('version') != 1 or not isinstance(feed.get('items'), dict):
        raise ValueError('invalid public summaries file; refusing to replace it')
    legacy = reviews.read(data / 'ai_reviews.json', {'items': {}}).get('items', {})
    private_dir = private_directory(data, checkpoint_dir)
    checkpoint_path = private_dir / 'checkpoint.json'
    checkpoint = reviews.read(checkpoint_path, {'version': 1, 'items': {}})
    if checkpoint.get('version') != 1 or not isinstance(checkpoint.get('items'), dict):
        raise ValueError('invalid summary checkpoint; refusing to replace it')
    report = {'at': reviews.now(), 'latest': None if all_existing else latest, 'limit': limit, 'workers': workers, **scope, 'selected': len(selected),
              'attempted': 0, 'prepared': 0, 'summarized': 0, 'already_available': 0,
              'deferred': 0, 'uncached': 0, 'excluded': excluded, 'failed': []}
    candidates = []
    for article in selected:
        doi = article['doi']
        if existing_verified(feed['items'].get(doi), article) or existing_verified(legacy.get(doi), article, legacy=True):
            report['already_available'] += 1
            continue
        state = checkpoint['items'].get(doi, {})
        if not retry_now and state.get('next_retry_at', '') > report['at']:
            report['deferred'] += 1
            continue
        if cached_only and not state.get('source'):
            report['uncached'] += 1
            continue
        candidates.append(article)
    report['remaining'] = len(selected) - report['already_available']
    report['actionable'] = len(candidates)
    actionable = candidates
    candidates = actionable[:limit]
    report['batch_size'] = len(candidates)
    if plan_only:
        return {**report, 'candidates': [{k: article.get(k) for k in ('doi', 'title', 'journal_short', 'published_date')}
                                       for article in candidates]}
    if import_results is not None:
        imported = reviews.read(Path(import_results), {})
        outputs = imported.get('items') if isinstance(imported, dict) else None
        if not isinstance(outputs, list) or any(not isinstance(item, dict) for item in outputs):
            raise ValueError('invalid imported summary results')
        indexed = {reviews.key(item.get('doi')): item for item in outputs}
        selected_by_doi = {article['doi']: article for article in selected}
        if all_existing:
            # An explicit whole-journal run may import a frozen bounded batch.
            # Later queue entries must not displace a partially saved batch on
            # recovery. Unknown/out-of-journal/changed entries still fail below.
            candidates = [article for article in actionable if article['doi'] in indexed]
            report['batch_size'] = len(candidates)
        pending_dois = {article['doi'] for article in candidates}
        if (len(outputs) > limit or len(indexed) != len(outputs) or not pending_dois.issubset(indexed)
                or not set(indexed).issubset(selected_by_doi)):
            raise ValueError('imported results must match all selected prepared DOIs exactly')
        # Validate the entire imported set before writing even the first public
        # summary. A malformed DOI, source or numerical claim cannot partially
        # publish an externally authored batch or trigger a model call.
        for doi, result in indexed.items():
            article = selected_by_doi[doi]
            source = checkpoint['items'].get(doi, {}).get('source')
            row = validate_source(article, source)
            entry = public_entry(article, row, result)
            if doi not in pending_dois:
                previous = feed['items'].get(doi)
                # Resume after a partial write, or repeat an already completed
                # import, only when its verified content/provenance is identical.
                # Never interpret an unrelated extra DOI as a harmless replay.
                if (not existing_verified(previous, article)
                        or any(previous.get(field) != value for field, value in entry.items() if field != 'reviewed_at')):
                    raise ValueError('imported extra DOI is not an identical already saved summary')
        def imported_generator(rows):
            return {'items': [indexed[row['doi']] for row in rows]}
        generate = imported_generator
    source_cache = reviews.read(data / 'abstract_cache.json', {'items': {}}).get('items', {})
    prepared = []
    batch = []

    def save_checkpoint():
        report['remaining'] = len(selected) - report['already_available'] - report['summarized']
        checkpoint['last_run'] = report
        reviews.write(checkpoint_path, checkpoint)

    def failure(article, exc):
        doi = article['doi']
        state = checkpoint['items'].setdefault(doi, {})
        attempts = state.get('attempts', 0) + 1
        state.update(status='failed', attempts=attempts, error=str(exc)[:1800], last_attempt_at=reviews.now(),
                     next_retry_at=(dt.datetime.now(reviews.SEOUL) + dt.timedelta(hours=min(24, 2 ** min(attempts, 4)))).isoformat(timespec='seconds'))
        report['failed'].append({'doi': doi, 'reason': str(exc)[:1800]})
        save_checkpoint()

    def accept_batch(current_batch, result):
        """Only the calling main thread validates results and writes state."""
        try:
            outputs = result.get('items') if isinstance(result, dict) else None
            if not isinstance(outputs, list) or any(not isinstance(item, dict) for item in outputs):
                raise ValueError('invalid model batch')
            indexed = {reviews.key(item.get('doi')): item for item in outputs}
            if len(outputs) != len(current_batch) or set(indexed) != {a['doi'] for a, _ in current_batch}:
                raise ValueError('model batch DOI mismatch')
        except Exception as exc:
            for article, _ in current_batch:
                failure(article, exc)
            return
        for article, row in current_batch:
            doi = article['doi']
            try:
                entry = public_entry(article, row, indexed[doi])
            except Exception as exc:
                failure(article, exc)
                continue
            feed['items'][doi] = entry
            report['summarized'] += 1
            # Save each validated result before marking its checkpoint complete.
            # Interruption is recovered by existing_verified on the next run.
            feed['updated_at'] = reviews.now()
            reviews.write(public_path, feed)
            state = checkpoint['items'][doi]
            state.update(status='summarized', summarized_at=reviews.now())
            for key in ('error', 'next_retry_at'):
                state.pop(key, None)
            save_checkpoint()

    def generate_batch(current_batch):
        if not current_batch:
            return
        try:
            result = generate([row for _, row in current_batch])
        except Exception as exc:
            for article, _ in current_batch:
                failure(article, exc)
            return
        accept_batch(current_batch, result)

    for article in candidates:
        doi = article['doi']
        report['attempted'] += 1
        state = checkpoint['items'].setdefault(doi, {})
        try:
            cached = state.get('source')
            if cached:
                try:
                    row = validate_source(article, cached)
                except ValueError:
                    if cached_only:
                        raise
                    row = validate_source(article, fetch(article, source_cache.get(doi)))
            else:
                row = validate_source(article, fetch(article, source_cache.get(doi)))
            state.update(status='source_verified', source={k: v for k, v in row.items() if k != 'force_review'},
                         last_attempt_at=reviews.now())
            state.pop('error', None)
            state.pop('next_retry_at', None)
            report['prepared'] += 1
            prepared.append(row)
            save_checkpoint()
            if not prepare_only:
                batch.append((article, row))
                if workers == 1 and len(batch) == BATCH_SIZE:
                    generate_batch(batch)
                    batch.clear()
        except Exception as exc:
            failure(article, exc)
    if workers == 1:
        generate_batch(batch)
    elif batch:
        # All sources above are validated and checkpointed before queueing. Only
        # model calls run in the two workers; completed batches are consumed and
        # saved by this main thread, with at most two calls in flight.
        chunks = iter([batch[index:index + BATCH_SIZE] for index in range(0, len(batch), BATCH_SIZE)])
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='summary-model') as pool:
            inflight = {}

            def fill_workers():
                while len(inflight) < workers:
                    current_batch = next(chunks, None)
                    if current_batch is None:
                        break
                    future = pool.submit(generate, [row for _, row in current_batch])
                    inflight[future] = current_batch

            fill_workers()
            while inflight:
                finished, _ = wait(inflight, return_when=FIRST_COMPLETED)
                for future in finished:
                    current_batch = inflight.pop(future)
                    try:
                        result = future.result()
                    except Exception as exc:
                        for article, _ in current_batch:
                            failure(article, exc)
                    else:
                        accept_batch(current_batch, result)
                fill_workers()
    if export_evidence:
        # Fixed ignored destination: callers cannot accidentally publish sources
        # by choosing data/ or the site output as the evidence export path.
        evidence_path = private_dir / 'evidence.json'
        reviews.write(evidence_path, {'version': 1, 'prepared_at': reviews.now(), 'items': prepared})
        report['evidence_path'] = str(evidence_path)
    save_checkpoint()
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, default=ROOT / 'data')
    parser.add_argument('--latest', type=int, default=50, help='Latest exact-date articles to consider (1-500)')
    parser.add_argument('--limit', type=int, default=10, help='Maximum source attempts in this run (1-50)')
    parser.add_argument('--journal', help='Exact inventory journal name or abbreviation (for example JCIM)')
    parser.add_argument('--all-existing', action='store_true', help='Consider the complete in-scope inventory of the explicit journal; ignore latest')
    parser.add_argument('--checkpoint-dir', type=Path, help='Private checkpoint subdirectory under project diagnostics/')
    parser.add_argument('--workers', type=int, choices=(1, 2), default=1, help='Concurrent model batches; 2 requires cached-only generation')
    parser.add_argument('--prepare-only', action='store_true', help='Verify/cache sources without generation or public writes')
    parser.add_argument('--export-evidence', action='store_true', help='Export verified sources only under ignored diagnostics/')
    parser.add_argument('--cached-only', action='store_true', help='Generate only from already prepared sources; no source requests')
    parser.add_argument('--import-results', type=Path, help='Validate supplied JSON model results against all selected cached sources; no model call')
    parser.add_argument('--retry-now', action='store_true', help='Retry failed candidates without waiting for backoff')
    parser.add_argument('--plan', action='store_true', help='List bounded candidates without network calls or file writes')
    args = parser.parse_args()
    try:
        check_bounds(args.latest, args.limit, all_existing=args.all_existing)
        if args.all_existing and not args.journal:
            raise ValueError('all-existing requires --journal')
        private_dir = private_directory(args.data, args.checkpoint_dir)
    except ValueError as exc:
        parser.error(str(exc))
    options = dict(latest=args.latest, limit=args.limit, prepare_only=args.prepare_only,
                   export_evidence=args.export_evidence, cached_only=args.cached_only,
                   retry_now=args.retry_now, plan_only=args.plan, import_results=args.import_results,
                   journal=args.journal, all_existing=args.all_existing, checkpoint_dir=private_dir, workers=args.workers)
    if args.plan:
        report = run(args.data, **options)
    else:
        with reviews.exclusive_lock(private_dir / '.lock'):
            report = run(args.data, **options)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 2 if report['failed'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
