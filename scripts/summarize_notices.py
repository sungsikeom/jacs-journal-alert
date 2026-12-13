#!/usr/bin/env python3
"""Prepare and import typed summaries from cached official full article texts.

This command has no network or model-generation path. It verifies cached PMC
full texts and scoped public ACS article captures, then accepts a reviewed batch. Full bodies
and retrieval provenance remain below diagnostics; only short summaries and
public source metadata enter paper_summaries.json.

Run --prepare-only during research. Run --import-results only after the JCIM
backfill has finished; the importer also acquires the review runner and queue
locks before writing the public feed.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import unicodedata
import urllib.parse as up
import xml.etree.ElementTree as ET

import abstract_sources as sources
import review_journals as reviews

ROOT = Path(__file__).resolve().parents[1]
BASIS = 'notice_full_text'
GENERATOR = 'journal-pulse-notice-v1'
TYPE_HEADINGS = {
    'correction': ('공지 요약', '정정 내용', '영향 범위'),
    'retraction': ('공지 요약', '철회 내용', '영향 범위'),
    'editorial': ('내용 요약', '핵심 내용', '해석 범위'),
    'reply': ('내용 요약', '주요 답변', '해석 범위'),
}
HEADINGS = TYPE_HEADINGS['correction']
NOTICE_TYPE = 'correction'
MAX_BATCH = 20
MAX_XML_BYTES = 2_000_000
JCIM_TITLE = 'Journal of Chemical Information and Modeling'
JCIM_ISSNS = {'1549-9596', '1549-960X'}
PMC_URL = re.compile(r'https://pmc\.ncbi\.nlm\.nih\.gov/articles/(PMC[1-9]\d*)/')
CHALLENGE = re.compile(r'verify (?:that )?you are human|enable javascript and cookies|access denied|just a moment|captcha|security check|checking your browser', re.I)
PUBLIC_FIELDS = {
    'title', 'review', 'basis', 'generated_by', 'notice_type', 'source_kind',
    'source_sha256', 'original_doi', 'source_url', 'verified_at', 'reviewed_at', 'status',
}


def headings_for(entry_or_type):
    kind = entry_or_type.get('notice_type') if isinstance(entry_or_type, dict) else entry_or_type
    try:
        return TYPE_HEADINGS[kind]
    except (KeyError, TypeError) as exc:
        raise ValueError('unsupported explicit full-text article type') from exc


def publisher_url(url, doi):
    """Allow canonical ACS DOI links or journal article URLs; no tracking/query URLs."""
    if not isinstance(url, str):
        return False
    try:
        parsed = up.urlsplit(url)
        if (parsed.scheme != 'https' or parsed.hostname != 'pubs.acs.org'
                or parsed.username or parsed.password or parsed.port not in (None, 443)
                or parsed.query or parsed.fragment):
            return False
    except ValueError:
        return False
    if parsed.path.startswith('/doi/'):
        return parsed.path == '/doi/' + reviews.key(doi)
    # The ACS journal route does not carry a DOI. Its identity is checked from
    # the scoped capture against the inventory during source preparation.
    return bool(re.fullmatch(r'/jcisd8/article/(?:\d+/){2,5}[A-Za-z0-9][A-Za-z0-9%._~-]*/?', parsed.path))


def source_url_valid(kind, url, doi):
    if kind == 'pmc':
        return isinstance(url, str) and bool(PMC_URL.fullmatch(url))
    return kind == 'publisher' and publisher_url(url, doi)


def timestamp(value):
    if not isinstance(value, str):
        return False
    try:
        return dt.datetime.fromisoformat(value.replace('Z', '+00:00')).tzinfo is not None
    except ValueError:
        return False


def valid_review(review, notice_type=NOTICE_TYPE):
    try:
        headings = headings_for(notice_type)
    except ValueError:
        return False
    if not isinstance(review, dict) or set(review) != set(headings):
        return False
    for value in review.values():
        if (not isinstance(value, str) or not value.strip() or len(value) > 2000
                or not re.search('[가-힣]', value) or '\n' in value.strip()):
            return False
        if not 1 <= len(re.split(r'(?<=[.!?])\s+(?=[가-힣A-Z0-9])', value.strip())) <= 3:
            return False
    return True


def valid_entry(entry, article):
    """Public-schema check for builder/UI use; never reinterpret a notice as an abstract."""
    if not isinstance(entry, dict) or not isinstance(article, dict) or not set(entry).issubset(PUBLIC_FIELDS):
        return False
    if not reviews.DOI.fullmatch(reviews.key(article.get('doi'))):
        return False
    if (entry.get('basis') != BASIS or entry.get('generated_by') != GENERATOR
            or not isinstance(entry.get('notice_type'), str) or entry.get('notice_type') not in TYPE_HEADINGS
            or entry.get('status') != 'source_verified'
            or not valid_review(entry.get('review'), entry.get('notice_type'))):
        return False
    if not isinstance(entry.get('title'), str) or not sources.matches_title(entry['title'], article.get('title')):
        return False
    if not source_url_valid(entry.get('source_kind'), entry.get('source_url'), article.get('doi')):
        return False
    if entry.get('source_kind') == 'pmc' and entry.get('notice_type') != 'correction':
        return False
    if not isinstance(entry.get('source_sha256'), str) or not re.fullmatch('[0-9a-f]{64}', entry['source_sha256']):
        return False
    original = entry.get('original_doi')
    if entry.get('source_kind') == 'pmc' and original is None:
        return False
    if 'original_doi' in entry and (not isinstance(original, str) or original != reviews.key(original)
                                  or not reviews.DOI.fullmatch(original) or original == reviews.key(article.get('doi'))):
        return False
    return timestamp(entry.get('verified_at')) and timestamp(entry.get('reviewed_at'))


def clean_text(value):
    return ' '.join(str(value or '').split())


def retrieval_ids(url):
    """Only the exact official PMC efetch endpoint is accepted as cached provenance."""
    if not isinstance(url, str):
        raise ValueError('missing official retrieval URL')
    parsed = up.urlsplit(url)
    query = up.parse_qs(parsed.query)
    if (parsed.scheme != 'https' or parsed.hostname != 'eutils.ncbi.nlm.nih.gov'
            or parsed.username or parsed.password or parsed.port not in (None, 443)
            or parsed.path != '/entrez/eutils/efetch.fcgi' or query.get('db') != ['pmc']
            or query.get('retmode') != ['xml'] or len(query.get('id', [])) != 1):
        raise ValueError('unapproved cached PMC retrieval provenance')
    ids = query['id'][0].split(',')
    if not ids or any(not re.fullmatch(r'[1-9]\d*', value) for value in ids):
        raise ValueError('invalid requested PMC identifiers')
    return {'PMC' + value for value in ids}


def private_path(root, path, default):
    base = (root / 'diagnostics').resolve()
    target = (Path(path) if path is not None else base / default).resolve()
    if target == base or base not in target.parents:
        raise ValueError('notice source files must stay below diagnostics')
    return target


def extract_sources(raw, articles, *, limit=4):
    if not 1 <= limit <= MAX_BATCH:
        raise ValueError('notice batch limit must be between 1 and 20')
    if not isinstance(raw, dict) or not isinstance(raw.get('payload'), str):
        raise ValueError('missing cached official PMC XML')
    requested = retrieval_ids(raw.get('request_url'))
    if retrieval_ids(raw.get('response_url')) != requested:
        raise ValueError('PMC response provenance does not match the request')
    xml = raw['payload']
    if not xml.strip() or len(xml.encode('utf8')) > MAX_XML_BYTES:
        raise ValueError('cached PMC XML exceeds the bounded import size')
    try:
        tree = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError('cached PMC XML is not a complete document') from exc
    nodes = tree.findall('.//article') if tree.tag != 'article' else [tree]
    if not 1 <= len(nodes) <= limit:
        raise ValueError('cached PMC notice count exceeds this bounded batch')
    output = {}
    seen_pmcs = set()
    for node in nodes:
        if node.get('article-type') != NOTICE_TYPE:
            raise ValueError('only explicit correction notices are supported')
        meta = node.find('./front/article-meta')
        journal = node.find('./front/journal-meta')
        if meta is None or journal is None:
            raise ValueError('missing PMC article identity')
        dois = [reviews.key(value.text) for value in meta.findall('./article-id[@pub-id-type="doi"]')]
        if len(dois) != 1 or not reviews.DOI.fullmatch(dois[0]) or dois[0] not in articles or dois[0] in output:
            raise ValueError('PMC notice DOI is missing, duplicated, or outside the inventory')
        doi = dois[0]
        article = articles[doi]
        if article.get('journal_short') != 'JCIM':
            raise ValueError('this notice preparation is limited to JCIM')
        title_node = meta.find('./title-group/article-title')
        title = clean_text(''.join(title_node.itertext())) if title_node is not None else ''
        if not sources.matches_title(title, article.get('title')):
            raise ValueError('PMC notice title does not match the inventory')
        journal_title = clean_text(journal.findtext('./journal-title-group/journal-title'))
        issns = {clean_text(value.text) for value in journal.findall('./issn')}
        if not JCIM_ISSNS.intersection(issns) or not sources.matches_title(journal_title, article.get('journal', JCIM_TITLE)):
            raise ValueError('PMC notice journal/ISSN mismatch')
        pmcs = [clean_text(value.text) for value in meta.findall('./article-id[@pub-id-type="pmcid"]')]
        if len(pmcs) != 1 or pmcs[0] not in requested or pmcs[0] in seen_pmcs:
            raise ValueError('PMC identifier does not match cached retrieval provenance')
        pmcid = pmcs[0]
        seen_pmcs.add(pmcid)
        relations = meta.findall('./related-article[@related-article-type="corrected-article"]')
        if len(relations) != 1:
            raise ValueError('missing unambiguous corrected-article relation')
        relation = relations[0]
        originals = [reviews.key(value.text) for value in relation.findall('./pub-id[@pub-id-type="doi"]')]
        if len(originals) != 1 or not reviews.DOI.fullmatch(originals[0]) or originals[0] == doi:
            raise ValueError('invalid corrected original DOI')
        body_node = node.find('./body')
        if body_node is None or not body_node.findall('.//p'):
            raise ValueError('complete notice body is unavailable')
        body = clean_text(' '.join(body_node.itertext()))
        if (not 40 <= len(body) <= 40_000 or sources.BLOCK.search(body)
                or re.search(r'(?:\.{3,}|…+)\s*$', body)
                or not any(re.search(r'[.!?][”\"\)]?$', clean_text(' '.join(p.itertext()))) for p in body_node.findall('.//p'))):
            raise ValueError('notice body is empty, truncated, or challenge content')
        original_title_node = relation.find('./article-title')
        output[doi] = {
            'doi': doi, 'title': title, 'notice_type': NOTICE_TYPE, 'basis': BASIS,
            'original_doi': originals[0],
            'original_title': clean_text(''.join(original_title_node.itertext())) if original_title_node is not None else '',
            'original_year': relation.findtext('./date/year'),
            'source_kind': 'pmc', 'source_url': f'https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/',
            'pmcid': pmcid, 'journal': journal_title, 'journal_issns': sorted(issns),
            'source_body': body, 'source_sha256': hashlib.sha256(body.encode('utf8')).hexdigest(),
            'complete': True, 'verified_at': reviews.now(),
            'retrieval_url': raw['response_url'], 'xml_sha256': hashlib.sha256(xml.encode('utf8')).hexdigest(),
            'supplement_links_present': bool(body_node.findall('.//ext-link')),
            'supplement_files_reviewed': False,
        }
    return output


def explicit_publisher_type(value):
    """Map only publisher-displayed type labels; never infer a type from a title."""
    labels = {
        'correction': 'correction', 'additions and corrections': 'correction',
        'addition/correction': 'correction', 'editorial': 'editorial',
        'retraction': 'retraction', 'retraction notice': 'retraction', 'reply': 'reply',
    }
    if not isinstance(value, str) or clean_text(value).lower() not in labels:
        raise ValueError('publisher article type is missing or unsupported')
    return labels[clean_text(value).lower()]


def publisher_relations(capture, notice_type, doi):
    relations = capture.get('relations', [])
    if not isinstance(relations, list) or len(relations) > 10:
        raise ValueError('invalid publisher article relations')
    expected = {'correction': 'corrects', 'retraction': 'retracts', 'reply': 'replies_to'}.get(notice_type)
    originals = []
    for relation in relations:
        if not isinstance(relation, dict):
            raise ValueError('invalid publisher article relation')
        if relation.get('relation_type') != expected:
            continue
        original = relation.get('doi')
        proof = relation.get('evidence_text')
        url = relation.get('url')
        if (not isinstance(original, str) or original != reviews.key(original)
                or not reviews.DOI.fullmatch(original) or original == doi
                or not isinstance(proof, str) or len(proof.strip()) < 15
                or not isinstance(url, str)
                or not (url == 'https://doi.org/' + original or publisher_url(url, original))):
            raise ValueError('publisher relation lacks an explicitly verified DOI/link')
        originals.append(original)
    if len(set(originals)) > 1:
        raise ValueError('publisher original-article relation is ambiguous')
    return originals[0] if originals else None


def extract_publisher_sources(raw, articles, *, limit=MAX_BATCH):
    """Validate private, scoped captures of publicly rendered official ACS articles."""
    if not 1 <= limit <= MAX_BATCH:
        raise ValueError('notice batch limit must be between 1 and 20')
    records = raw.get('sources') if isinstance(raw, dict) and raw.get('version') == 1 else None
    if not isinstance(records, dict) or len(records) > limit:
        raise ValueError('invalid or oversized publisher full-text capture batch')
    output = {}
    for key, capture in records.items():
        doi = reviews.key(key)
        if (not isinstance(capture, dict) or key != doi or capture.get('doi') != doi
                or not reviews.DOI.fullmatch(doi) or doi not in articles):
            raise ValueError('publisher DOI is missing or outside the inventory')
        article = articles[doi]
        if article.get('journal_short') != 'JCIM':
            raise ValueError('this publisher preparation is limited to JCIM')
        title = capture.get('title')
        journal = capture.get('journal')
        if not isinstance(title, str) or not sources.matches_title(title, article.get('title')):
            raise ValueError('publisher title does not match the inventory')
        if not isinstance(journal, str) or not sources.matches_title(journal, article.get('journal', JCIM_TITLE)):
            raise ValueError('publisher journal does not match the inventory')
        issns = capture.get('issn')
        if issns is not None:
            issns = [issns] if isinstance(issns, str) else issns
            if not isinstance(issns, list) or not set(issns).intersection(JCIM_ISSNS):
                raise ValueError('publisher journal ISSN mismatch')
        notice_type = explicit_publisher_type(capture.get('publisher_article_type'))
        if capture.get('source_kind') != 'publisher':
            raise ValueError('publisher capture source kind mismatch')
        canonical = capture.get('canonical_url')
        observed = capture.get('observed_url')
        if not publisher_url(canonical, doi) or not publisher_url(observed, doi):
            raise ValueError('publisher canonical/observed URL is not an approved ACS article')
        if not timestamp(capture.get('captured_at')):
            raise ValueError('publisher capture timestamp is missing or lacks a timezone')
        observation = capture.get('completeness_observation')
        body = capture.get('body_text')
        if (capture.get('complete') is not True or not isinstance(observation, str) or len(observation.strip()) < 20
                or not isinstance(body, str) or not 40 <= len(body) <= 60_000
                or CHALLENGE.search(body) or re.search(r'(?:\.{3,}|…+)\s*$', body)
                or not re.search(r'[.!?][”"\)]?(?:\s|$)', body)):
            raise ValueError('publisher full article body is incomplete or challenge content')
        digest = hashlib.sha256(body.encode('utf8')).hexdigest()
        if capture.get('source_sha256') != digest:
            raise ValueError('publisher full-text body hash does not match the capture')
        markup = capture.get('body_html')
        if markup is not None and (not isinstance(markup, str) or len(markup.encode('utf8')) > MAX_XML_BYTES
                                   or re.search(r'<\s*(?:script|iframe|form|input)\b', markup, re.I)):
            raise ValueError('publisher body HTML must be scoped and sanitized')
        dom = capture.get('body_dom')
        if dom is not None:
            code_units = len(body.encode('utf-16-le')) // 2
            if (not isinstance(dom, dict) or dom.get('selector') != '.widget-ArticleFulltext'
                    or dom.get('visible_text_field') != 'body_text' or dom.get('visible_text_length') != code_units
                    or not isinstance(dom.get('nodes'), list) or not 1 <= len(dom['nodes']) <= 10000):
                raise ValueError('publisher scoped DOM boundaries do not match its body text')
            for node in dom['nodes']:
                if (not isinstance(node, dict) or not isinstance(node.get('start'), int)
                        or not isinstance(node.get('length'), int) or node['start'] < 0 or node['length'] < 0
                        or node['start'] + node['length'] > code_units):
                    raise ValueError('publisher DOM node exceeds the captured body')
        original = publisher_relations(capture, notice_type, doi)
        source = {
            'doi': doi, 'title': title, 'notice_type': notice_type, 'basis': BASIS,
            'source_kind': 'publisher', 'source_url': canonical, 'journal': journal,
            'source_body': body, 'source_sha256': digest, 'complete': True,
            'verified_at': capture['captured_at'], 'retrieval_url': observed,
            'retrieval_kind': 'public-publisher-browser-capture',
            'publisher_article_type': capture['publisher_article_type'],
            'completeness_observation': observation,
            'verified_relations': capture.get('relations', []),
        }
        if original:
            source['original_doi'] = original
        if markup is not None:
            source['body_html_sha256'] = hashlib.sha256(markup.encode('utf8')).hexdigest()
        if dom is not None:
            source['body_dom_sha256'] = hashlib.sha256(
                json.dumps(dom, ensure_ascii=False, sort_keys=True).encode('utf8')).hexdigest()
        output[doi] = source
    return output


def number_tokens(value):
    text = unicodedata.normalize('NFKC', value).replace('−', '-').replace('–', '-')
    return set(re.findall(r'(?<![A-Za-z0-9.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?', text))


def validate_result(result, source):
    if not isinstance(result, dict) or set(result) != {'doi', 'review'} or reviews.key(result.get('doi')) != source['doi']:
        raise ValueError('notice result DOI or schema mismatch')
    review = result['review']
    headings = headings_for(source)
    if not valid_review(review, source['notice_type']):
        raise ValueError('notice requires exactly three Korean sections of one to three sentences')
    text = ' '.join(review[heading] for heading in headings)
    if number_tokens(text) - number_tokens(source['source_body']):
        raise ValueError('notice summary contains a numerical value absent from its verified body')
    return {heading: review[heading].strip() for heading in headings}


def public_entry(article, source, result):
    body = source.get('source_body') if isinstance(source, dict) else None
    if (not isinstance(body, str) or source.get('complete') is not True
            or source.get('doi') != reviews.key(article.get('doi'))
            or not sources.matches_title(source.get('title'), article.get('title'))
            or source.get('basis') != BASIS or not isinstance(source.get('notice_type'), str)
            or source.get('notice_type') not in TYPE_HEADINGS
            or not source_url_valid(source.get('source_kind'), source.get('source_url'), source.get('doi'))
            or hashlib.sha256(body.encode('utf8')).hexdigest() != source.get('source_sha256')):
        raise ValueError('notice source identity or body hash does not match')
    if source['source_kind'] == 'pmc' and (
            source['notice_type'] != 'correction' or not source.get('original_doi')
            or source['source_url'] != f'https://pmc.ncbi.nlm.nih.gov/articles/{source.get("pmcid")}/'):
        raise ValueError('PMC notice source relation or identity does not match')
    if source['source_kind'] == 'publisher':
        if (explicit_publisher_type(source.get('publisher_article_type')) != source['notice_type']
                or not publisher_url(source.get('retrieval_url'), source['doi'])
                or source.get('retrieval_kind') != 'public-publisher-browser-capture'):
            raise ValueError('publisher source provenance/type does not match')
        original = publisher_relations(
            {'relations': source.get('verified_relations', [])}, source['notice_type'], source['doi'])
        if original != source.get('original_doi'):
            raise ValueError('publisher original DOI lacks a verified relation')
    review = validate_result(result, source)
    entry = {
        'title': article['title'], 'review': review, 'basis': BASIS, 'generated_by': GENERATOR,
        'notice_type': source['notice_type'], 'source_kind': source['source_kind'], 'source_sha256': source['source_sha256'],
        'source_url': source['source_url'],
        'verified_at': source['verified_at'], 'reviewed_at': reviews.now(), 'status': 'source_verified',
    }
    if source.get('original_doi'):
        entry['original_doi'] = source['original_doi']
    if not valid_entry(entry, article):
        raise ValueError('invalid public notice summary')
    return entry


def prepare(root, raw_file, private, limit, publisher_sources=None):
    if not 1 <= limit <= MAX_BATCH:
        raise ValueError('notice batch limit must be between 1 and 20')
    inventory = reviews.read(root / 'data/articles.json', {})
    articles = {reviews.key(article.get('doi')): article for article in inventory.get('articles', [])}
    extracted = {}
    if raw_file.exists() or publisher_sources is None:
        raw = reviews.read(raw_file, {})
        extracted = extract_sources(raw, articles, limit=limit)
    if publisher_sources is not None:
        publisher = extract_publisher_sources(reviews.read(publisher_sources, {}), articles, limit=limit)
        if set(extracted).intersection(publisher):
            raise ValueError('PMC/publisher batch contains duplicate notice DOIs')
        extracted.update(publisher)
    if not extracted or len(extracted) > limit:
        raise ValueError('full-text source union is empty or exceeds the bounded batch')
    previous = reviews.read(private / 'evidence.json', {'items': {}}).get('items', {})
    for doi, row in extracted.items():
        old = previous.get(doi, {})
        if (old.get('source_sha256') == row['source_sha256'] and old.get('xml_sha256') == row.get('xml_sha256')
                and old.get('source_url') == row['source_url'] and old.get('original_doi') == row.get('original_doi')
                and old.get('source_kind') == row['source_kind'] and old.get('notice_type') == row['notice_type']
                and old.get('doi') == doi and timestamp(old.get('verified_at'))):
            row['verified_at'] = old['verified_at']
    reviews.write(private / 'evidence.json', {'version': 1, 'basis': BASIS, 'items': extracted})
    return articles, extracted


def run(root=ROOT, *, raw_file=None, checkpoint_dir=None, limit=MAX_BATCH,
        prepare_only=False, import_results=None, runner_lock=None, publisher_sources=None):
    if prepare_only == (import_results is not None):
        raise ValueError('choose exactly one of prepare-only or import-results')
    root = Path(root).resolve()
    raw_file = private_path(root, raw_file, 'jcim-backfill/raw/remaining-pmc-fulltext.json')
    private = private_path(root, checkpoint_dir, 'jcim-notices')
    publisher_sources = private_path(root, publisher_sources, '') if publisher_sources is not None else None
    with ExitStack() as stack:
        stack.enter_context(reviews.exclusive_lock(private / '.lock'))
        if import_results is not None:
            # The Windows launcher holds this outer lock between bounded waves,
            # in addition to the per-queue lock held during generation/import.
            shared_runner = Path(runner_lock) if runner_lock is not None else Path.home() / 'journal-pulse-review-logs/runner.lock'
            try:
                stack.enter_context(reviews.exclusive_lock(shared_runner))
                stack.enter_context(reviews.exclusive_lock(root / 'diagnostics/jcim-backfill/.lock'))
            except (OSError, RuntimeError) as exc:
                raise RuntimeError('review/backfill is active; import notices only after it finishes') from exc
        articles, evidence = prepare(root, raw_file, private, limit, publisher_sources)
        report = {'at': reviews.now(), 'basis': BASIS, 'prepared': len(evidence), 'imported': 0,
                  'already_available': 0, 'dois': sorted(evidence)}
        if prepare_only:
            reviews.write(private / 'preparation-report.json', report)
            return report
        imported = reviews.read(Path(import_results), {})
        outputs = imported.get('items') if isinstance(imported, dict) else None
        if not isinstance(outputs, list) or any(not isinstance(item, dict) for item in outputs):
            raise ValueError('invalid notice result batch')
        indexed = {reviews.key(item.get('doi')): item for item in outputs}
        if len(indexed) != len(outputs) or set(indexed) != set(evidence):
            raise ValueError('notice import must match the entire prepared DOI batch exactly')
        # Every source and result is checked before even the first public write.
        entries = {doi: public_entry(articles[doi], evidence[doi], result) for doi, result in indexed.items()}
        path = root / 'data/paper_summaries.json'
        feed = reviews.read(path, {'version': 1, 'items': {}})
        if feed.get('version') != 1 or not isinstance(feed.get('items'), dict):
            raise ValueError('invalid public summaries feed; refusing to replace it')
        comparable = PUBLIC_FIELDS - {'verified_at', 'reviewed_at'}
        for doi, entry in entries.items():
            if doi in feed['items']:
                old = feed['items'][doi]
                if not valid_entry(old, articles[doi]) or any(old.get(field) != entry.get(field) for field in comparable):
                    raise ValueError('existing different summary preserved: ' + doi)
                report['already_available'] += 1
        for doi, entry in entries.items():
            if doi not in feed['items']:
                feed['items'][doi] = entry
                report['imported'] += 1
        if report['imported']:
            feed['updated_at'] = reviews.now()
            feed['notice_last_run'] = report
            reviews.write(path, feed)
        reviews.write(private / 'import-report.json', report)
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--raw-file', type=Path)
    parser.add_argument('--publisher-sources', type=Path, help='Scoped official ACS full-text captures below diagnostics')
    parser.add_argument('--checkpoint-dir', type=Path)
    parser.add_argument('--limit', type=int, default=MAX_BATCH)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument('--prepare-only', action='store_true')
    actions.add_argument('--import-results', type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.root, raw_file=args.raw_file, checkpoint_dir=args.checkpoint_dir,
                         limit=args.limit, prepare_only=args.prepare_only, import_results=args.import_results,
                         publisher_sources=args.publisher_sources), ensure_ascii=False))


if __name__ == '__main__':
    main()
