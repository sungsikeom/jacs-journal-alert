import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.parse as up
import xml.etree.ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import abstract_sources as sources
import prepare_journal_sources as prepare


TEXT = ('We investigate molecular electronic structure using density functional theory. '
        'The complete study compares established methods and provides a detailed assessment of their performance. '
        'Our results show that the proposed electronic structure method improves agreement with reference calculations while preserving molecular geometry. '
        'These findings identify the computational conditions required for reliable predictions and indicate the limitations of the investigated approach.')


def article(doi='10.1021/acs.jcim.6c00001', title='Electronic structure predictions'):
    return {'doi': doi, 'title': title, 'journal_short': 'JCIM',
            'journal': 'Journal of Chemical Information and Modeling', 'published_date': '2026-12-01'}


def crossref(row, abstract=TEXT):
    return {'DOI': row['doi'], 'title': [row['title']], 'ISSN': ['1549-9596'],
            'publisher': 'American Chemical Society (ACS)', 'abstract': abstract}


def pubmed(row, pmid='12345', abstract=TEXT, issn='1549-9596'):
    return ('<PubmedArticle><MedlineCitation><PMID>' + pmid + '</PMID><Article>'
            '<Journal><ISSN>' + issn + '</ISSN><Title>Journal of Chemical Information and Modeling</Title></Journal>'
            '<ArticleTitle>' + row['title'] + '</ArticleTitle><Abstract><AbstractText>' + abstract + '</AbstractText></Abstract>'
            '</Article></MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType="doi">' + row['doi'] +
            '</ArticleId></ArticleIdList></PubmedData></PubmedArticle>')


class PrepareJournalSources(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / 'repo'
        (self.root / 'data').mkdir(parents=True)
        self.private = self.root / 'diagnostics/jcim-backfill'

    def tearDown(self):
        self.temp.cleanup()

    def write(self, name, value):
        (self.root / 'data' / name).write_text(json.dumps(value, ensure_ascii=False), encoding='utf8')

    def inventory(self, rows):
        self.write('articles.json', {'articles': rows, 'scope_end': '2026-12-13'})
        self.write('ai_reviews.json', {'version': 1, 'items': {}})
        self.write('paper_summaries.json', {'version': 1, 'items': {}})

    def test_crossref_requires_doi_title_issn_publisher_and_complete_abstract(self):
        row = article()
        bulk = 'https://api.crossref.org/journals/1549-9596/works?rows=1000'
        ev = prepare.crossref_evidence(crossref(row), row, '1549-9596', bulk)
        self.assertEqual(ev['source_url'], 'https://api.crossref.org/works/' + row['doi'])
        self.assertEqual(ev['retrieval_url'], bulk)
        self.assertEqual(ev['retrieval_kind'], 'crossref-journal-bulk')
        self.assertEqual(ev['abstract_sha256'], hashlib.sha256(TEXT.encode()).hexdigest())
        for changes in [
            {'DOI': '10.1021/another'}, {'title': ['Unrelated mechanisms in another journal']},
            {'ISSN': ['0000-0000']}, {'publisher': 'Unrelated publisher'},
            {'abstract': 'A short teaser...'}, {'abstract': 'CAPTCHA challenge ' + TEXT},
        ]:
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                prepare.crossref_evidence({**crossref(row), **changes}, row, '1549-9596', bulk)

    def test_pubmed_requires_same_article_and_journal_and_records_bulk_provenance(self):
        row = article()
        bulk = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?id=12345,12346'
        ev = prepare.pubmed_evidence(ET.fromstring(pubmed(row)), row, '1549-9596', bulk)
        self.assertEqual(ev['source_url'], 'https://pubmed.ncbi.nlm.nih.gov/12345/')
        self.assertEqual(ev['retrieval_url'], bulk)
        self.assertEqual(ev['abstract'], TEXT)
        for xml in [pubmed(row, issn='0000-0000'), pubmed(row, abstract='Summary unavailable.'),
                    pubmed(article('10.1021/another')), pubmed(article(title='Completely different title'))]:
            with self.subTest(xml=xml[:80]), self.assertRaises(ValueError):
                prepare.pubmed_evidence(ET.fromstring(xml), row, '1549-9596', bulk)

    def test_bulk_sources_prepare_only_selected_journal_without_public_changes(self):
        first = article()
        second = article('10.1021/acs.jcim.6c00002')
        unrelated = {**article('10.1021/acs.jacs.6c00003'), 'journal_short': 'JACS'}
        self.inventory([first, second, unrelated])
        before = {path.name: path.read_bytes() for path in (self.root / 'data').iterdir()}
        calls = []

        def request(url, json_response):
            calls.append(url)
            if '/journals/' in url:
                return {'message': {'items': [crossref(first), crossref(second, '')], 'next-cursor': 'end'}}, url
            if '/esearch.' in url:
                return {'esearchresult': {'idlist': ['12345', '12346']}}, url
            if '/efetch.' in url:
                return '<PubmedArticleSet>' + pubmed(second) + pubmed(unrelated, '12346') + '</PubmedArticleSet>', url
            raise AssertionError('Unexpected request: ' + url)

        report = prepare.run(self.root, today=dt.date(2026, 12, 13), request=request, pause=lambda _: None)
        self.assertEqual(report['total'], 2)
        self.assertEqual(report['prepared'], 2)
        self.assertEqual(report['from_crossref'], 1)
        self.assertEqual(report['from_pubmed'], 1)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(up.urlsplit(url).hostname in ('api.crossref.org', 'eutils.ncbi.nlm.nih.gov') for url in calls))
        self.assertTrue(all('1549-9596' in up.unquote(url) for url in calls if 'efetch' not in url))
        checkpoint = json.loads((self.private / 'checkpoint.json').read_text())
        self.assertEqual(set(checkpoint['items']), {first['doi'], second['doi']})
        self.assertNotIn(unrelated['doi'], checkpoint['items'])
        self.assertEqual(before, {path.name: path.read_bytes() for path in (self.root / 'data').iterdir()})
        repeated = prepare.run(self.root, today=dt.date(2026, 12, 13), request=lambda *_: self.fail('resume must not refetch'), pause=lambda _: None)
        self.assertEqual(repeated['from_checkpoint'], 2)
        self.assertEqual(repeated['requests'], 0)

    def test_missing_abstract_remains_unavailable_without_fabricated_evidence(self):
        row = article()
        self.inventory([row])

        def request(url, _json):
            if '/journals/' in url:
                return {'message': {'items': [crossref(row, '')]}}, url
            return {'esearchresult': {'idlist': []}}, url

        report = prepare.run(self.root, today=dt.date(2026, 12, 13), request=request, pause=lambda _: None)
        self.assertEqual(report['prepared'], 0)
        self.assertEqual(report['unavailable'], 1)
        entry = json.loads((self.private / 'checkpoint.json').read_text())['items'][row['doi']]
        self.assertEqual(entry['status'], 'source_unavailable')
        self.assertNotIn('source', entry)

    def test_valid_private_cache_import_skips_all_network_and_rechecks_hash(self):
        row = article()
        self.inventory([row])
        evidence = sources.evidence(row, TEXT, 'https://api.crossref.org/works/' + row['doi'], 'crossref', 'American Chemical Society (ACS)')
        imported = self.root / 'diagnostics/import.json'
        imported.parent.mkdir()
        imported.write_text(json.dumps({'version': 1, 'items': {row['doi']: evidence}}))
        report = prepare.run(self.root, cache_import=imported, today=dt.date(2026, 12, 13), request=lambda *_: self.fail('verified cache must not refetch'))
        self.assertEqual(report['from_import'], 1)
        self.assertEqual(report['prepared'], 1)

    def test_cached_only_never_refetches_mismatched_cache_url(self):
        row = article()
        self.inventory([row])
        raw = self.private / 'raw'
        raw.mkdir(parents=True)
        (raw / 'crossref-001.json').write_text(json.dumps({'request_url': 'https://api.crossref.org/wrong', 'payload': {}}))
        report = prepare.run(self.root, today=dt.date(2026, 12, 13), cached_only=True, request=lambda *_: self.fail('cached-only must not access the network'))
        self.assertEqual(report['requests'], 0)
        self.assertEqual(report['prepared'], 0)
        self.assertTrue(report['errors'])

    def test_output_must_remain_private_and_journal_must_be_configured(self):
        self.inventory([article()])
        with self.assertRaises(ValueError):
            prepare.run(self.root, directory=self.root / 'data/private-sources')
        with self.assertRaises(ValueError):
            prepare.load_plan(self.root, 'NOT A JOURNAL', dt.date(2026, 12, 13))

    def test_preparation_shares_generation_checkpoint_lock(self):
        self.inventory([article()])
        self.private.mkdir(parents=True)
        with prepare.reviews.exclusive_lock(self.private / '.lock'):
            with self.assertRaises(RuntimeError):
                prepare.run(self.root, request=lambda *_: self.fail('locked preparation must not fetch'))

    def test_unchanged_verified_source_preserves_model_failure_backoff_on_resume(self):
        row = article()
        self.inventory([row])
        self.private.mkdir(parents=True)
        evidence = sources.evidence(row, TEXT, 'https://api.crossref.org/works/' + row['doi'], 'crossref', 'American Chemical Society (ACS)')
        failed = {'status': 'failed', 'source': evidence, 'attempts': 3,
                  'error': 'Model response lost after source preparation',
                  'last_attempt_at': '2026-12-13T08:00:00+09:00',
                  'next_retry_at': '2099-12-13T16:00:00+09:00'}
        checkpoint_path = self.private / 'checkpoint.json'
        checkpoint_path.write_text(json.dumps({'version': 1, 'items': {row['doi']: failed}}))
        report = prepare.run(self.root, today=dt.date(2026, 12, 13), cached_only=True,
                             request=lambda *_: self.fail('unchanged source must not refetch'))
        after = json.loads(checkpoint_path.read_text())['items'][row['doi']]
        self.assertEqual(after, failed)
        self.assertEqual(report['prepared'], 1)
        self.assertEqual(report['from_checkpoint'], 1)
        plan = prepare.summaries.run(self.root / 'data', journal='JCIM', all_existing=True,
                                     checkpoint_dir=self.private, cached_only=True, plan_only=True,
                                     today=dt.date(2026, 12, 13))
        self.assertEqual(plan['deferred'], 1)
        self.assertEqual(plan['actionable'], 0)

    def test_new_valid_evidence_resolves_missing_or_invalid_source_failure(self):
        row = article()
        self.inventory([row])
        self.private.mkdir(parents=True)
        evidence = sources.evidence(row, TEXT, 'https://api.crossref.org/works/' + row['doi'], 'crossref', 'American Chemical Society (ACS)')
        imported = self.root / 'diagnostics/import.json'
        imported.write_text(json.dumps({'version': 1, 'items': {row['doi']: evidence}}))
        for previous in [None, {**evidence, 'source_url': 'https://unapproved.example/paper'}]:
            with self.subTest(previous=bool(previous)):
                failure = {'status': 'source_unavailable', 'attempts': 2, 'error': 'No verified source',
                           'next_retry_at': '2099-12-13T16:00:00+09:00'}
                if previous:
                    failure['source'] = previous
                checkpoint_path = self.private / 'checkpoint.json'
                checkpoint_path.write_text(json.dumps({'version': 1, 'items': {row['doi']: failure}}))
                prepare.run(self.root, cache_import=imported, today=dt.date(2026, 12, 13), cached_only=True,
                            request=lambda *_: self.fail('valid import must not refetch'))
                after = json.loads(checkpoint_path.read_text())['items'][row['doi']]
                self.assertEqual(after['status'], 'source_verified')
                self.assertEqual(after['source']['abstract_sha256'], evidence['abstract_sha256'])
                self.assertEqual(after['attempts'], 2)
                self.assertNotIn('error', after)
                self.assertNotIn('next_retry_at', after)


if __name__ == '__main__':
    unittest.main()
