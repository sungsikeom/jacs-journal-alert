#!/usr/bin/env python3
"""Prepare verified abstracts for one journal using bounded public bulk requests.

This command never generates summaries or changes public data. All raw responses,
provenance and retry checkpoints remain in the project's ignored diagnostics tree.
Crossref journal works and PubMed journal records are matched to the exact target
inventory by DOI, title and journal identity before the existing source validators
can admit them. Publisher webpages are not requested.

Windows / Desktop01 (from the isolated repository checkout):
  python scripts/prepare_journal_sources.py --journal JCIM --checkpoint-dir diagnostics/jcim-backfill
  python scripts/prepare_journal_sources.py --journal JCIM --checkpoint-dir diagnostics/jcim-backfill --cache-import diagnostics/jcim-cache.json
  python scripts/summarize_articles.py --journal JCIM --all-existing --limit 50 --checkpoint-dir diagnostics/jcim-backfill --cached-only --plan

The --cached-only preparation option performs no network access; it can rebuild
checkpoints from prior bulk responses. Source preparation and summary generation
use the same private checkpoint lock and must not run concurrently.
"""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
import time
import urllib.parse as up
import urllib.error as ue
import xml.etree.ElementTree as ET

import abstract_sources as sources
import review_journals as reviews
import summarize_articles as summaries
from update_journals import JOURNALS

ROOT = Path(__file__).resolve().parents[1]
MAX_CROSSREF_PAGES = 10
MAX_PUBMED_RECORDS = 5000
PUBMED_BATCH = 250


def private_directory(root: Path, directory: Path | None, journal: str) -> Path:
    allowed = (root / 'diagnostics').resolve()
    path = (directory or allowed / (journal.lower() + '-backfill')).resolve()
    if path != allowed and allowed not in path.parents:
        raise ValueError('source preparation output must stay beneath diagnostics')
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_plan(root: Path, journal: str, today: dt.date) -> tuple[dict, dict]:
    config = next((item for item in JOURNALS if item['short_name'] == journal), None)
    if config is None:
        raise ValueError('unknown configured journal')
    inventory = reviews.read(root / 'data/articles.json', {})
    public = reviews.read(root / 'data/paper_summaries.json', {'items': {}})['items']
    legacy = reviews.read(root / 'data/ai_reviews.json', {'items': {}})['items']
    selected = {}
    counts = {'total': 0, 'already_available': 0, 'excluded': 0}
    for original in inventory.get('articles', []):
        if original.get('journal_short') != journal:
            continue
        counts['total'] += 1
        article = {**original, 'doi': reviews.key(original.get('doi'))}
        try:
            date = dt.date.fromisoformat(article.get('published_date', ''))
            if article.get('date_note') or date > today or not reviews.DOI.fullmatch(article['doi']):
                raise ValueError('ineligible date or DOI')
        except (TypeError, ValueError):
            counts['excluded'] += 1
            continue
        if summaries.existing_verified(public.get(article['doi']), article) or summaries.existing_verified(legacy.get(article['doi']), article, legacy=True):
            counts['already_available'] += 1
            continue
        if article['doi'] in selected:
            raise ValueError('duplicate DOI in journal inventory')
        selected[article['doi']] = article
    digest = hashlib.sha256(json.dumps(sorted((a['doi'], a['title'], a['published_date']) for a in selected.values()), ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    return selected, {**counts, 'remaining': len(selected), 'journal': journal, 'issn': config['issn'],
                      'inventory_digest': digest, 'scope_end': inventory.get('scope_end') or today.isoformat()}


def crossref_evidence(record: dict, article: dict, issn: str, retrieval_url: str) -> dict:
    if reviews.key(record.get('DOI')) != article['doi']:
        raise ValueError('Crossref DOI mismatch')
    title = (record.get('title') or [''])[0]
    if not sources.matches_title(title, article['title']):
        raise ValueError('Crossref title mismatch')
    if issn not in record.get('ISSN', []):
        raise ValueError('Crossref journal ISSN mismatch')
    abstract = sources.complete(record.get('abstract'), allow_short=True)
    source = sources.evidence({**article, 'title': title}, abstract,
                              'https://api.crossref.org/works/' + up.quote(article['doi'], safe='/'),
                              'crossref', record.get('publisher', ''))
    source.update(retrieval_url=retrieval_url, retrieval_kind='crossref-journal-bulk')
    return summaries.validate_source(article, source)


def pubmed_metadata(record: ET.Element, article: dict, issn: str, retrieval_url: str) -> dict:
    dois = {reviews.key(node.text) for node in record.findall('.//ArticleId[@IdType="doi"]')}
    if article['doi'] not in dois:
        raise ValueError('PubMed DOI mismatch')
    title_node = record.find('.//ArticleTitle')
    title = ''.join(title_node.itertext()) if title_node is not None else ''
    if not sources.matches_title(title, article['title']):
        raise ValueError('PubMed title mismatch')
    journal_issns = {node.text for node in record.findall('.//Journal/ISSN')} | {node.text for node in record.findall('.//MedlineJournalInfo/ISSNLinking')}
    if issn not in journal_issns:
        raise ValueError('PubMed journal ISSN mismatch')
    pmid = record.findtext('./MedlineCitation/PMID')
    if not pmid or not pmid.isdigit():
        raise ValueError('missing PubMed identifier')
    return {'doi': article['doi'], 'title': title, 'pmid': pmid,
            'publication_types': [node.text for node in record.findall('.//PublicationType') if node.text],
            'pmc_id': record.findtext('.//ArticleId[@IdType="pmc"]'),
            'source_url': 'https://pubmed.ncbi.nlm.nih.gov/' + pmid + '/',
            'retrieval_url': retrieval_url,
            'abstract_available': bool(record.findall('./MedlineCitation/Article/Abstract/AbstractText'))}


def pubmed_evidence(record: ET.Element, article: dict, issn: str, retrieval_url: str) -> dict:
    metadata = pubmed_metadata(record, article, issn, retrieval_url)
    abstract = ' '.join(''.join(node.itertext()) for node in record.findall('./MedlineCitation/Article/Abstract/AbstractText'))
    abstract = sources.complete(abstract, allow_short=True)
    source = sources.evidence({**article, 'title': metadata['title']}, abstract,
                              metadata['source_url'], 'pubmed',
                              record.findtext('.//Journal/Title') or article.get('journal', 'PubMed indexed journal'))
    source.update(retrieval_url=retrieval_url, retrieval_kind='pubmed-journal-bulk', pmid=metadata['pmid'])
    return summaries.validate_source(article, source)


class Retrieval:
    """One request at a time, cached on disk; no publisher-page fallback."""
    def __init__(self, raw: Path, request=sources.request, pause=time.sleep, cached_only=False):
        self.raw = raw
        self.request = request
        self.pause = pause
        self.calls = 0
        self.cached_only = cached_only
        self.raw.mkdir(parents=True, exist_ok=True)

    def get(self, name: str, url: str, *, json_response=True):
        path = self.raw / name
        cached = reviews.read(path, None)
        if isinstance(cached, dict) and cached.get('request_url') == url:
            return cached['payload'], cached.get('response_url', url)
        if self.cached_only:
            raise ValueError('matching cached bulk response is unavailable')
        if self.calls:
            self.pause(0.4)
        for attempt in range(2):
            try:
                self.calls += 1
                payload, response_url = self.request(url, json_response)
                break
            except (ue.URLError, TimeoutError) as exc:
                retryable = not isinstance(exc, ue.HTTPError) or exc.code in (429, 500, 502, 503, 504)
                if attempt or not retryable:
                    raise
                self.pause(1.0)
        # Exact retrieval URL is retained separately from a record's canonical
        # public source URL. A bulk response is never claimed to be an individual
        # DOI request that this command did not perform.
        reviews.write(path, {'request_url': url, 'response_url': response_url, 'payload': payload})
        return payload, response_url


def _run_unlocked(root=ROOT, *, journal='JCIM', directory=None, cache_import=None, today=None,
        skip_pubmed=False, cached_only=False, request=sources.request, pause=time.sleep):
    root = Path(root).resolve()
    today = today or dt.datetime.now(reviews.SEOUL).date()
    private = private_directory(root, Path(directory) if directory else None, journal)
    targets, plan = load_plan(root, journal, today)
    checkpoint_path = private / 'checkpoint.json'
    checkpoint = reviews.read(checkpoint_path, {'version': 1, 'items': {}})
    if checkpoint.get('version') != 1 or not isinstance(checkpoint.get('items'), dict):
        raise ValueError('invalid private checkpoint')
    if checkpoint.get('journal') not in (None, journal):
        raise ValueError('checkpoint belongs to a different journal')
    checkpoint.update(journal=journal, plan=plan)
    report = {'at': reviews.now(), **plan, 'prepared': 0, 'from_checkpoint': 0, 'from_import': 0,
              'from_crossref': 0, 'from_pubmed': 0, 'requests': 0, 'rejected': {}, 'errors': []}
    retriever = Retrieval(private / 'raw', request=request, pause=pause, cached_only=cached_only)
    ready = set()

    def save():
        report['prepared'] = len(ready)
        report['requests'] = retriever.calls
        report['unavailable'] = len(targets) - len(ready)
        checkpoint['last_run'] = report
        reviews.write(checkpoint_path, checkpoint)
        reviews.write(private / 'report.json', report)

    def admit(doi, source, origin):
        row = summaries.validate_source(targets[doi], source)
        state = checkpoint['items'].setdefault(doi, {})
        previous = state.get('source')
        same_verified_source = False
        if isinstance(previous, dict) and previous.get('abstract_sha256') == row['abstract_sha256']:
            try:
                old = summaries.validate_source(targets[doi], previous)
                same_verified_source = old['doi'] == row['doi'] and sources.matches_title(old['title'], row['title'])
            except ValueError:
                pass
        # Rechecking an unchanged valid source is not a model retry. Preserve
        # generation status, error, attempts and backoff across restarts. New
        # evidence can resolve a missing/invalid source and clear that error.
        if not same_verified_source:
            state.update(status='source_verified',
                source={key: value for key, value in row.items() if key != 'force_review'}, last_attempt_at=reviews.now())
            for key in ('error', 'next_retry_at'):
                state.pop(key, None)
        ready.add(doi)
        report[origin] += 1

    def reject(doi, exc):
        report['rejected'][doi] = str(exc)[:400]

    for doi, article in targets.items():
        source = checkpoint['items'].get(doi, {}).get('source')
        if source:
            try:
                admit(doi, source, 'from_checkpoint')
            except ValueError as exc:
                reject(doi, exc)
    if cache_import:
        imported = reviews.read(Path(cache_import), {'items': {}})
        for doi, source in imported.get('items', {}).items():
            doi = reviews.key(doi)
            if doi in targets and doi not in ready:
                try:
                    admit(doi, source, 'from_import')
                except ValueError as exc:
                    reject(doi, exc)
    save()
    if not targets or len(ready) == len(targets):
        return report
    dates = [a['published_date'] for a in targets.values()]
    start = min(dates)[:4] + '-01-01'
    end = min(plan['scope_end'], today.isoformat())
    cursor = '*'
    seen_cursors = set()
    for page in range(1, MAX_CROSSREF_PAGES + 1):
        query = up.urlencode({'filter': f'from-pub-date:{start},until-pub-date:{end}', 'rows': 1000,
                              'cursor': cursor, 'select': 'DOI,title,publisher,abstract,ISSN'})
        url = f'https://api.crossref.org/journals/{plan["issn"]}/works?' + query
        name = f'crossref-{page:03d}.json'
        if cached_only and not (private / 'raw' / name).exists():
            break
        try:
            data, response_url = retriever.get(name, url)
            message = data.get('message', {})
            items = message.get('items', [])
            if not isinstance(items, list):
                raise ValueError('invalid Crossref page')
            for record in items:
                doi = reviews.key(record.get('DOI'))
                if doi not in targets or doi in ready:
                    continue
                try:
                    admit(doi, crossref_evidence(record, targets[doi], plan['issn'], response_url), 'from_crossref')
                except (TypeError, ValueError) as exc:
                    reject(doi, exc)
            save()
            next_cursor = message.get('next-cursor')
            if len(items) < 1000 or not next_cursor or next_cursor == cursor or next_cursor in seen_cursors or len(ready) == len(targets):
                break
            seen_cursors.add(cursor)
            cursor = next_cursor
        except Exception as exc:
            report['errors'].append({'source': 'crossref', 'page': page, 'reason': str(exc)[:400]})
            save()
            break
    if skip_pubmed or len(ready) == len(targets):
        save()
        return report
    first_year, last_year = min(dates)[:4], max(dates)[:4]
    year_query = first_year + '[Date - Publication]' if first_year == last_year else f'{first_year}:{last_year}[Date - Publication]'
    search_url = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?' + up.urlencode({
        'db': 'pubmed', 'term': plan['issn'] + '[ISSN] AND ' + year_query, 'retmode': 'json', 'retmax': 10000})
    if cached_only and not (private / 'raw/pubmed-search.json').exists():
        save()
        return report
    try:
        search, _ = retriever.get('pubmed-search.json', search_url)
        ids = search.get('esearchresult', {}).get('idlist', [])
        if len(ids) > MAX_PUBMED_RECORDS or any(not isinstance(value, str) or not value.isdigit() for value in ids):
            raise ValueError('PubMed journal query exceeded the bounded preparation size')
        for offset in range(0, len(ids), PUBMED_BATCH):
            batch = ids[offset:offset + PUBMED_BATCH]
            url = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?' + up.urlencode({'db': 'pubmed', 'id': ','.join(batch), 'retmode': 'xml'})
            name = f'pubmed-{offset // PUBMED_BATCH + 1:03d}.json'
            if cached_only and not (private / 'raw' / name).exists():
                continue
            xml, response_url = retriever.get(name, url, json_response=False)
            for record in ET.fromstring(xml).findall('./PubmedArticle'):
                if record.findtext('./MedlineCitation/PMID') not in batch:
                    continue
                for doi in {reviews.key(node.text) for node in record.findall('.//ArticleId[@IdType="doi"]')}:
                    if doi not in targets or doi in ready:
                        continue
                    try:
                        checkpoint['items'].setdefault(doi, {})['source_metadata'] = pubmed_metadata(record, targets[doi], plan['issn'], response_url)
                        admit(doi, pubmed_evidence(record, targets[doi], plan['issn'], response_url), 'from_pubmed')
                    except (TypeError, ValueError) as exc:
                        reject(doi, exc)
            save()
            if len(ready) == len(targets):
                break
    except Exception as exc:
        report['errors'].append({'source': 'pubmed', 'reason': str(exc)[:400]})
    for doi in targets.keys() - ready:
        checkpoint['items'].setdefault(doi, {}).update(status='source_unavailable',
            error=report['rejected'].get(doi, 'No DOI/title/journal matched complete abstract in bulk public sources'), last_attempt_at=reviews.now())
    save()
    return report


def unavailable_records(private: Path, root: Path, checkpoint: dict) -> dict:
    """Private operational trace; no abstract or synthesized notice text."""
    articles = {reviews.key(article.get('doi')): article for article in reviews.read(root / 'data/articles.json', {}).get('articles', [])}
    result = {}
    for doi, state in checkpoint.get('items', {}).items():
        if state.get('status') != 'source_unavailable':
            continue
        metadata = state.get('source_metadata', {})
        result[doi] = {
            'doi': doi, 'title': articles.get(doi, {}).get('title', ''),
            'pmid': metadata.get('pmid', ''), 'types': metadata.get('publication_types', []),
            'abstract_available': metadata.get('abstract_available'),
            'pmc_id': metadata.get('pmc_id'),
            'url': metadata.get('source_url') or 'https://doi.org/' + doi,
            'reason': state.get('error', ''),
        }
    reviews.write(private / 'unavailable-record-types.json', result)
    output = io.StringIO(newline='')
    columns = ['doi', 'title', 'publication_types', 'abstract_available', 'pmid', 'pmc_id', 'url', 'reason']
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for doi, row in sorted(result.items()):
        writer.writerow({key: ('; '.join(row['types']) if key == 'publication_types' else row.get(key)) for key in columns})
    (private / 'unavailable-record-types.csv').write_text(output.getvalue(), encoding='utf-8-sig')
    return dict(Counter(kind for row in result.values() for kind in row['types']))


def run(root=ROOT, *, journal='JCIM', directory=None, cache_import=None, today=None,
        skip_pubmed=False, cached_only=False, request=sources.request, pause=time.sleep):
    root = Path(root).resolve()
    private = private_directory(root, Path(directory) if directory else None, journal)
    # Generation/import uses the same lock, so a resumable batch cannot race a
    # source checkpoint replacement and lose either completed work or provenance.
    with reviews.exclusive_lock(private / '.lock'):
        report = _run_unlocked(root, journal=journal, directory=private, cache_import=cache_import,
                               today=today, skip_pubmed=skip_pubmed, cached_only=cached_only,
                               request=request, pause=pause)
        checkpoint = reviews.read(private / 'checkpoint.json', {'items': {}})
        report['unavailable_publication_types'] = unavailable_records(private, root, checkpoint)
        reviews.write(private / 'report.json', report)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--journal', default='JCIM', choices=[j['short_name'] for j in JOURNALS])
    parser.add_argument('--checkpoint-dir', type=Path)
    parser.add_argument('--cache-import', '--cache-file', type=Path)
    parser.add_argument('--skip-pubmed', action='store_true')
    parser.add_argument('--cached-only', action='store_true')
    args = parser.parse_args()
    report = run(args.root, journal=args.journal, directory=args.checkpoint_dir, cache_import=args.cache_import,
                 skip_pubmed=args.skip_pubmed, cached_only=args.cached_only)
    print(json.dumps({key: value for key, value in report.items() if key != 'rejected'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
