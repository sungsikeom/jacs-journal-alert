import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import abstract_sources as sources
import review_journals as reviews
import summarize_articles as summaries


TEXT = ('We investigate molecular electronic structure using density functional theory. '
        'The complete study compares established methods and provides a detailed assessment of their performance. '
        'Our results show that the proposed electronic structure method improves agreement with reference calculations '
        'while preserving molecular geometry. These findings identify computational conditions required for reliable '
        'predictions and indicate limitations of the investigated approach.')


def article(doi='10.1021/example', date='2026-12-12'):
    return {'doi': doi, 'title': 'Electronic structure predictions', 'published_date': date,
            'journal': 'Journal of the American Chemical Society', 'journal_short': 'JACS'}


def evidence(row, cache=None):
    return sources.evidence(row, TEXT, 'https://api.crossref.org/works/' + row['doi'],
                            'crossref', 'American Chemical Society (ACS)')


def generate(rows):
    return {'items': [{'doi': row['doi'], 'interesting': False, 'categories': [], 'evidence': {},
                       'review': {h: '검증된 초록의 전자구조 계산 방법과 결과를 설명합니다.' for h in reviews.HEADINGS}}
                      for row in rows]}


class GeneralSummaries(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data = self.root / 'data'
        self.inventory([article()])

    def tearDown(self):
        self.tmp.cleanup()

    def inventory(self, rows):
        reviews.write(self.data / 'articles.json', {'articles': rows})

    def run_summary(self, **kwargs):
        return summaries.run(self.data, fetch=evidence, generate=generate,
                             today=dt.date(2026, 12, 13), **kwargs)

    def public(self):
        return reviews.read(self.data / 'paper_summaries.json', {'items': {}})

    def test_general_summary_does_not_require_personal_interest_or_touch_comments(self):
        sentinel = {'known_dois': ['10.1021/old'], 'pending': {'keep': {}}, 'history': {'keep': {}}}
        reviews.write(self.data / 'review-state.json', sentinel)
        original = (self.data / 'review-state.json').read_bytes()
        with patch.object(reviews, 'CommentClient', side_effect=AssertionError('comments must not be used')):
            report = self.run_summary()
        self.assertEqual(report['summarized'], 1)
        self.assertEqual((self.data / 'review-state.json').read_bytes(), original)
        self.assertFalse((self.data / 'ai_reviews.json').exists())
        entry = self.public()['items']['10.1021/example']
        self.assertEqual(entry['status'], 'source_verified')
        self.assertEqual(entry['generated_by'], 'journal-pulse-summary-v1')
        self.assertEqual(set(entry['review']), set(reviews.HEADINGS))
        self.assertNotIn('abstract', entry)
        self.assertNotIn('interesting', entry)
        self.assertNotIn('comment_id', entry)
        self.assertNotIn(TEXT, (self.data / 'paper_summaries.json').read_text())

    def test_prepare_only_and_cached_resume_never_retrieve_or_publish_twice(self):
        report = self.run_summary(prepare_only=True, export_evidence=True)
        self.assertEqual(report['prepared'], 1)
        self.assertFalse((self.data / 'paper_summaries.json').exists())
        path = self.root / 'diagnostics' / 'paper-summaries' / 'evidence.json'
        self.assertEqual(reviews.read(path, {})['items'][0]['abstract'], TEXT)
        with patch.object(reviews, 'CommentClient', side_effect=AssertionError('no comment access')):
            result = summaries.run(self.data, generate=generate, fetch=lambda *_: self.fail('unexpected network'),
                                   cached_only=True, today=dt.date(2026, 12, 13))
        self.assertEqual(result['summarized'], 1)
        result = summaries.run(self.data, generate=lambda *_: self.fail('regenerated'), fetch=lambda *_: self.fail('refetched'),
                               today=dt.date(2026, 12, 13))
        self.assertEqual(result['already_available'], 1)
        self.assertEqual(result['attempted'], 0)

    def test_wrong_source_identity_hash_or_domain_fail_before_generation(self):
        for field, value in [('doi', '10.1021/wrong'), ('title', 'Unrelated clinical trial'),
                             ('abstract_sha256', '0' * 64), ('source_url', 'https://example.org/fake'),
                             ('complete', False), ('verified_at', '2026-12-13')]:
            with self.subTest(field=field):
                def wrong(row, cache=None):
                    result = evidence(row)
                    result[field] = value
                    return result
                report = summaries.run(self.data, fetch=wrong, generate=lambda *_: self.fail('invalid source reached model'),
                                       today=dt.date(2026, 12, 13), retry_now=True)
                self.assertEqual(len(report['failed']), 1)
                self.assertEqual(self.public()['items'], {})

    def test_unsupported_generated_numbers_fail_without_publication(self):
        def invented(rows):
            result = generate(rows)
            result['items'][0]['review'][reviews.HEADINGS[0]] = '정확도가 98765배 향상되었습니다.'
            return result
        report = summaries.run(self.data, fetch=evidence, generate=invented, today=dt.date(2026, 12, 13))
        self.assertEqual(report['summarized'], 0)
        self.assertIn('numerical value', report['failed'][0]['reason'])
        self.assertFalse((self.data / 'paper_summaries.json').exists())

    def test_newest_exact_dates_only_and_limits_are_real(self):
        rows = [article('10.1021/old', '2026-01-01'), article('10.1021/new', '2026-12-12'),
                article('10.1021/newer', '2026-12-13'), article('10.1021/future', '2026-12-14'),
                {**article('10.1021/uncertain'), 'date_note': 'Issue date only'},
                article('10.1021/invalid', '2026-02-31')]
        self.inventory(rows)
        report = self.run_summary(latest=2, limit=1)
        self.assertEqual(list(self.public()['items']), ['10.1021/newer'])
        self.assertEqual(report['attempted'], 1)
        self.assertEqual(report['excluded']['future_date'], 1)
        self.assertEqual(report['excluded']['unverified_date'], 2)
        for bound in (dict(latest=0), dict(limit=0), dict(limit=51), dict(latest=501)):
            with self.assertRaises(ValueError):
                self.run_summary(**bound)

    def test_existing_verified_review_is_reused_without_duplicate_feed_entry(self):
        row = {**evidence(article()), 'force_review': True}
        entry = reviews.validate(row, generate([row])['items'][0])
        entry['publication_status'] = 'verified_published'
        reviews.write(self.data / 'ai_reviews.json', {'version': 1, 'items': {'10.1021/example': entry}})
        original = (self.data / 'ai_reviews.json').read_bytes()
        report = self.run_summary()
        self.assertEqual(report['already_available'], 1)
        self.assertEqual(report['attempted'], 0)
        self.assertFalse((self.data / 'paper_summaries.json').exists())
        self.assertEqual((self.data / 'ai_reviews.json').read_bytes(), original)

    def test_wrong_model_dois_fail_entire_batch_and_retry_uses_valid_cache(self):
        self.inventory([article('10.1021/one'), article('10.1021/two')])
        def duplicate(rows):
            item = generate(rows)['items'][0]
            return {'items': [item, item]}
        report = summaries.run(self.data, fetch=evidence, generate=duplicate, today=dt.date(2026, 12, 13))
        self.assertEqual(len(report['failed']), 2)
        self.assertEqual(self.public()['items'], {})
        deferred = self.run_summary()
        self.assertEqual(deferred['deferred'], 2)
        result = summaries.run(self.data, generate=generate, fetch=lambda *_: self.fail('unexpected refetch'),
                               cached_only=True, retry_now=True, today=dt.date(2026, 12, 13))
        self.assertEqual(result['summarized'], 2)

    def test_plan_and_uncached_only_make_no_network_or_public_write(self):
        for options in ({'plan_only': True}, {'cached_only': True}):
            result = summaries.run(self.data, fetch=lambda *_: self.fail('unexpected network'),
                                   generate=lambda *_: self.fail('unexpected model'), today=dt.date(2026, 12, 13), **options)
            self.assertEqual(result['attempted'], 0)
        self.assertFalse((self.data / 'paper_summaries.json').exists())

    def test_batches_never_exceed_five_and_partial_bad_results_do_not_erase_good_ones(self):
        self.inventory([article('10.1021/paper' + str(i)) for i in range(7)])
        seen = []
        def model(rows):
            seen.append(len(rows))
            result = generate(rows)
            result['items'][0]['review']['결과'] = 'unsupported English only'
            return result
        report = summaries.run(self.data, fetch=evidence, generate=model, today=dt.date(2026, 12, 13))
        self.assertEqual(seen, [5, 2])
        self.assertEqual(report['summarized'], 5)
        self.assertEqual(len(report['failed']), 2)
        self.assertEqual(len(self.public()['items']), 5)

    def test_imported_results_validate_without_network_model_or_comment_calls(self):
        self.inventory([article('10.1021/one'), article('10.1021/two')])
        self.run_summary(prepare_only=True, export_evidence=True)
        rows = reviews.read(self.root / 'diagnostics' / 'paper-summaries' / 'evidence.json', {})['items']
        imported = self.root / 'diagnostics' / 'generated.json'
        reviews.write(imported, generate(rows))
        with patch.object(reviews, 'CommentClient', side_effect=AssertionError('no comments')):
            result = summaries.run(self.data, fetch=lambda *_: self.fail('unexpected network'),
                                   generate=lambda *_: self.fail('unexpected model'), cached_only=True,
                                   import_results=imported, today=dt.date(2026, 12, 13))
        self.assertEqual(result['summarized'], 2)
        self.assertEqual(len(self.public()['items']), 2)
        before = (self.data / 'paper_summaries.json').read_bytes()
        repeated = summaries.run(self.data, fetch=lambda *_: self.fail('unexpected network'),
                                 generate=lambda *_: self.fail('unexpected model'), cached_only=True,
                                 import_results=imported, today=dt.date(2026, 12, 13))
        self.assertEqual(repeated['summarized'], 0)
        self.assertEqual(repeated['already_available'], 2)
        self.assertEqual((self.data / 'paper_summaries.json').read_bytes(), before)

    def test_import_resumes_partial_public_write_and_rejects_changed_completed_content(self):
        self.inventory([article('10.1021/one'), article('10.1021/two')])
        self.run_summary(prepare_only=True, export_evidence=True)
        rows = reviews.read(self.root / 'diagnostics' / 'paper-summaries' / 'evidence.json', {})['items']
        imported = self.root / 'diagnostics' / 'generated.json'
        outputs = generate(rows)
        reviews.write(imported, outputs)
        first = rows[0]
        existing = summaries.public_entry(article(first['doi']), first, outputs['items'][0])
        reviews.write(self.data / 'paper_summaries.json', {'version': 1, 'items': {first['doi']: existing}})
        before = (self.data / 'paper_summaries.json').read_bytes()
        changed = json.loads(json.dumps(outputs))
        changed['items'][0]['review']['결과'] = '이미 저장된 요약을 변경하려고 합니다.'
        reviews.write(imported, changed)
        with self.assertRaises(ValueError):
            summaries.run(self.data, cached_only=True, import_results=imported, today=dt.date(2026, 12, 13))
        self.assertEqual((self.data / 'paper_summaries.json').read_bytes(), before)
        reviews.write(imported, outputs)
        result = summaries.run(self.data, fetch=lambda *_: self.fail('unexpected network'),
                               generate=lambda *_: self.fail('unexpected model'), cached_only=True,
                               import_results=imported, today=dt.date(2026, 12, 13))
        self.assertEqual(result['summarized'], 1)
        self.assertEqual(result['already_available'], 1)
        self.assertEqual(self.public()['items'][first['doi']], existing)
        self.assertEqual(len(self.public()['items']), 2)

    def test_bad_import_is_rejected_before_any_public_or_checkpoint_write(self):
        self.inventory([article('10.1021/one'), article('10.1021/two')])
        self.run_summary(prepare_only=True, export_evidence=True)
        checkpoint = self.root / 'diagnostics' / 'paper-summaries' / 'checkpoint.json'
        before = checkpoint.read_bytes()
        rows = reviews.read(self.root / 'diagnostics' / 'paper-summaries' / 'evidence.json', {})['items']
        imported = self.root / 'diagnostics' / 'generated.json'
        for issue in ('doi', 'number'):
            result = generate(rows)
            if issue == 'doi':
                result['items'][1]['doi'] = '10.1021/unknown'
            else:
                result['items'][1]['review']['결과'] = '정확도가 98765배 향상되었습니다.'
            reviews.write(imported, result)
            with self.assertRaises(ValueError):
                summaries.run(self.data, fetch=lambda *_: self.fail('unexpected network'),
                              generate=lambda *_: self.fail('unexpected model'), cached_only=True,
                              import_results=imported, today=dt.date(2026, 12, 13))
            self.assertFalse((self.data / 'paper_summaries.json').exists())
            self.assertEqual(checkpoint.read_bytes(), before)
        with self.assertRaises(ValueError):
            self.run_summary(import_results=imported)


if __name__ == '__main__':
    unittest.main()
