import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import abstract_sources as sources
import review_journals as reviews
import summarize_articles as summaries
import summarize_notices as notices


TEXT = ('We investigate molecular electronic structure using density functional theory. '
        'The complete study compares established methods and provides a detailed assessment of their performance. '
        'Our results show that the proposed electronic structure method improves agreement with reference calculations '
        'while preserving molecular geometry. These findings identify computational conditions required for reliable '
        'predictions and indicate limitations of the investigated approach.')


def article(doi='10.1021/example', date='2026-12-12', journal='JACS'):
    return {'doi': doi, 'title': 'Electronic structure predictions', 'published_date': date,
            'journal': {'JACS': 'Journal of the American Chemical Society', 'JCIM': 'Journal of Chemical Information and Modeling'}.get(journal, journal),
            'journal_short': journal}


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

    def test_quarantined_prepared_source_cannot_reach_model_or_public_feed(self):
        self.run_summary(prepare_only=True)
        path = self.root / 'diagnostics' / 'paper-summaries' / 'checkpoint.json'
        checkpoint = reviews.read(path, {})
        row = checkpoint['items']['10.1021/example']['source']
        row.update(source_kind='openalex', source_url='https://api.openalex.org/works/W1')
        reviews.write(path, checkpoint)
        defect = {('10.1021/example', 'openalex', row['abstract_sha256']): 'incomplete body fixture'}
        with patch.dict(sources.SOURCE_QUARANTINE, defect, clear=True):
            report = summaries.run(self.data, cached_only=True,
                fetch=lambda *_: self.fail('cached-only source must not fetch'),
                generate=lambda *_: self.fail('quarantined evidence reached model'),
                today=dt.date(2026, 12, 13))
        self.assertEqual(report['summarized'], 0)
        self.assertEqual(report['prepared'], 0)
        self.assertEqual(len(report['failed']), 1)
        self.assertIn('quarantined abstract source', report['failed'][0]['reason'])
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

    def test_verified_notice_is_complete_without_requeue_or_classification_changes(self):
        row = {**article('10.1021/acs.jcim.6c00231', journal='JCIM'),
               'title': 'Correction to Electronic Structure Predictions'}
        self.inventory([row])
        entry = {'title': row['title'], 'review': {h: '정정 공지에서 확인한 변경 사항을 설명합니다.' for h in notices.HEADINGS},
                 'basis': notices.BASIS, 'generated_by': notices.GENERATOR, 'status': 'source_verified',
                 'notice_type': 'correction', 'source_kind': 'pmc', 'source_sha256': 'b' * 64,
                 'source_url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC12345678/',
                 'original_doi': '10.1021/acs.jcim.5c00123',
                 'verified_at': '2026-12-13T06:00:00+09:00', 'reviewed_at': '2026-12-13T06:01:00+09:00'}
        reviews.write(self.data / 'paper_summaries.json', {'version': 1, 'items': {row['doi']: entry}})
        reviews.write(self.data / 'ai_reviews.json', {'version': 1, 'items': {row['doi']: {'interesting': False, 'categories': []}}})
        original = (self.data / 'ai_reviews.json').read_bytes()
        report = summaries.run(self.data, journal='JCIM', all_existing=True,
                               fetch=lambda *_: self.fail('notice refetched'),
                               generate=lambda *_: self.fail('notice regenerated'), today=dt.date(2026, 12, 13))
        self.assertEqual(report['already_available'], 1)
        self.assertEqual(report['remaining'], 0)
        self.assertEqual(report['attempted'], 0)
        self.assertEqual(self.public()['items'][row['doi']], entry)
        self.assertEqual((self.data / 'ai_reviews.json').read_bytes(), original)
        self.assertFalse(summaries.existing_verified(entry, row, legacy=True))
        for changes in ({'source_kind': 'crossref'}, {'source_sha256': 'not-a-hash'}, {'notice_type': 'editorial'},
                        {'basis': 'abstract'}, {'basis': None}, {'abstract_sha256': 'a' * 64},
                        {'basis': 'abstract', 'generated_by': summaries.GENERATOR,
                         'review': generate([row])['items'][0]['review'], 'abstract_sha256': 'a' * 64}):
            with self.subTest(changes=changes):
                self.assertFalse(summaries.existing_verified({**entry, **changes}, row))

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

    def test_whole_journal_plan_is_not_truncated_at_500_but_run_stays_bounded(self):
        self.inventory([article('10.1021/jcim-' + str(i), journal='JCIM') for i in range(605)] + [article()])
        plan = self.run_summary(journal='JCIM', all_existing=True, latest=9000, limit=50, plan_only=True)
        self.assertEqual((plan['total'], plan['eligible'], plan['selected'], plan['remaining']), (605, 605, 605, 605))
        self.assertEqual(plan['actionable'], 605)
        self.assertEqual(plan['batch_size'], 50)
        self.assertEqual(len(plan['candidates']), 50)
        self.assertIsNone(plan['latest'])
        ordinary = self.run_summary(journal='JCIM', plan_only=True)
        self.assertEqual(ordinary['selected'], 50)
        self.assertEqual(ordinary['eligible'], 605)
        self.assertFalse((self.data / 'paper_summaries.json').exists())
        with self.assertRaises(ValueError):
            self.run_summary(journal='JCIM', all_existing=True, limit=51)

    def test_whole_journal_requires_known_unambiguous_exact_identity(self):
        self.inventory([article('10.1021/jcim', journal='JCIM'), article()])
        for options in ({'all_existing': True}, {'journal': 'JCI', 'all_existing': True},
                        {'journal': 'unknown', 'all_existing': True}):
            with self.assertRaises(ValueError):
                self.run_summary(plan_only=True, **options)
        plan = self.run_summary(journal='Journal of Chemical Information and Modeling', all_existing=True, plan_only=True)
        self.assertEqual(plan['journal'], 'JCIM')
        self.assertEqual(plan['total'], 1)
        self.inventory([article('10.1021/jcim', journal='JCIM'),
                        {**article('10.1021/ambiguous', journal='JCIM'), 'journal': 'Journal of Other Modeling'}])
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            self.run_summary(journal='JCIM', all_existing=True, plan_only=True)
        full = self.run_summary(journal='Journal of Chemical Information and Modeling', all_existing=True, plan_only=True)
        self.assertEqual(full['total'], 1)

    def test_whole_journal_honors_existing_scope_and_reports_exclusions(self):
        rows = [article('10.1021/jcim-current', journal='JCIM'), article('10.1021/jcim-old', '2025-12-12', 'JCIM'),
                article('10.1021/jcim-future', '2026-12-14', 'JCIM'),
                {**article('10.1021/jcim-uncertain', journal='JCIM'), 'date_note': 'Issue date'},
                article('10.1021/jacs-old', '2025-12-12')]
        reviews.write(self.data / 'articles.json', {'articles': rows, 'scope_start': '2026-01-01',
                                                  'journal_scope_starts': {'JACS': '2025-01-01'}})
        plan = self.run_summary(journal='JCIM', all_existing=True, plan_only=True)
        self.assertEqual((plan['total'], plan['eligible'], plan['remaining']), (4, 1, 1))
        self.assertEqual(plan['excluded']['outside_scope'], 1)
        self.assertEqual(plan['excluded']['future_date'], 1)
        self.assertEqual(plan['excluded']['unverified_date'], 1)
        jacs = self.run_summary(journal='JACS', all_existing=True, plan_only=True)
        self.assertEqual(jacs['eligible'], 1)

    def test_whole_journal_bounded_batches_progress_past_failures_and_resume(self):
        self.inventory([article('10.1021/jcim-' + str(i), journal='JCIM') for i in range(4)] + [article()])
        def partly_blocked(row, cache=None):
            if row['doi'].endswith('3'):
                raise ValueError('source unavailable')
            return evidence(row, cache)
        first = summaries.run(self.data, journal='JCIM', all_existing=True, limit=2, fetch=partly_blocked,
                              generate=generate, today=dt.date(2026, 12, 13))
        self.assertEqual((first['summarized'], first['remaining']), (1, 3))
        second = self.run_summary(journal='JCIM', all_existing=True, limit=2)
        self.assertEqual((second['summarized'], second['already_available'], second['deferred'], second['remaining']), (2, 1, 1, 1))
        final_plan = self.run_summary(journal='JCIM', all_existing=True, plan_only=True)
        self.assertEqual((final_plan['actionable'], final_plan['remaining'], final_plan['deferred']), (0, 1, 1))
        retry = self.run_summary(journal='JCIM', all_existing=True, retry_now=True)
        self.assertEqual((retry['summarized'], retry['remaining']), (1, 0))
        self.assertEqual(len(self.public()['items']), 4)
        self.assertNotIn('10.1021/example', self.public()['items'])

    def test_private_journal_checkpoint_and_frozen_import_resume_ignore_later_batch(self):
        papers = [article('10.1021/jcim-' + str(i), journal='JCIM') for i in range(5)]
        self.inventory(papers + [article()])
        private_dir = self.root / 'diagnostics' / 'jcim-backfill'
        source_rows = {paper['doi']: {**evidence(paper), 'force_review': True} for paper in papers}
        reviews.write(private_dir / 'checkpoint.json', {'version': 1, 'journal': 'JCIM', 'items': {
            doi: {'status': 'source_verified', 'source': row} for doi, row in source_rows.items()}})
        batch = [source_rows[papers[1]['doi']], source_rows[papers[3]['doi']]]
        results = generate(batch)
        imported = private_dir / 'batch.json'
        reviews.write(imported, results)
        saved = summaries.public_entry(papers[1], batch[0], results['items'][0])
        reviews.write(self.data / 'paper_summaries.json', {'version': 1, 'items': {papers[1]['doi']: saved}})
        result = summaries.run(self.data, journal='JCIM', all_existing=True, limit=2, checkpoint_dir=private_dir,
                               cached_only=True, import_results=imported, fetch=lambda *_: self.fail('unexpected source'),
                               generate=lambda *_: self.fail('unexpected model'), today=dt.date(2026, 12, 13))
        self.assertEqual((result['summarized'], result['already_available'], result['remaining']), (1, 1, 3))
        self.assertEqual(set(self.public()['items']), {papers[1]['doi'], papers[3]['doi']})
        self.assertEqual(reviews.read(private_dir / 'checkpoint.json', {})['journal'], 'JCIM')
        repeat = self.run_summary(journal='JCIM', all_existing=True, limit=2, checkpoint_dir=private_dir,
                                  cached_only=True, import_results=imported)
        self.assertEqual(repeat['summarized'], 0)
        self.assertEqual(repeat['remaining'], 3)
        self.assertFalse((self.root / 'diagnostics' / 'paper-summaries').exists())
        with self.assertRaises(ValueError):
            self.run_summary(journal='JCIM', all_existing=True, checkpoint_dir=self.data)

    def prepare_journal_cache(self, count):
        papers = [article('10.1021/jcim-' + str(i).zfill(2), journal='JCIM') for i in range(count)]
        self.inventory(papers)
        directory = self.root / 'diagnostics' / 'jcim-backfill'
        reviews.write(directory / 'checkpoint.json', {'version': 1, 'items': {
            paper['doi']: {'status': 'source_verified', 'source': evidence(paper)} for paper in papers}})
        return papers, directory

    def test_static_model_mode_omits_personal_classification_and_keeps_validation(self):
        row = {**evidence(article()), 'force_review': True}
        with patch.object(reviews, 'model', return_value=generate([row])) as transport:
            result = summaries.model_summaries([row])
        transport.assert_called_once_with([row], classify=False)
        self.assertIsNotNone(summaries.public_entry(article(), row, result['items'][0])['review'])
        changed = generate([row])
        changed['items'][0]['interesting'] = True
        with patch.object(reviews, 'model', return_value=changed):
            with self.assertRaisesRegex(ValueError, 'empty classification'):
                summaries.model_summaries([row])
        invented = generate([row])
        invented['items'][0]['review']['결과'] = '정확도가 99999배 향상되었습니다.'
        with patch.object(reviews, 'model', return_value=invented):
            result = summaries.model_summaries([row])
        with self.assertRaisesRegex(ValueError, 'numerical value'):
            summaries.public_entry(article(), row, result['items'][0])

    def test_two_workers_overlap_model_batches_but_all_public_writes_are_serial(self):
        papers, directory = self.prepare_journal_cache(12)
        guard = threading.Lock()
        first_pair = threading.Barrier(2)
        seen = {'active': 0, 'maximum': 0, 'calls': 0, 'sizes': []}
        main_thread = threading.get_ident()
        writer_threads = []
        original_write = reviews.write
        def writing(path, value):
            writer_threads.append(threading.get_ident())
            self.assertEqual(threading.get_ident(), main_thread)
            return original_write(path, value)
        def parallel_model(rows):
            with guard:
                seen['active'] += 1
                seen['maximum'] = max(seen['maximum'], seen['active'])
                seen['calls'] += 1
                call = seen['calls']
                seen['sizes'].append(len(rows))
            try:
                if call <= 2:
                    first_pair.wait(timeout=3)
                return generate(rows)
            finally:
                with guard:
                    seen['active'] -= 1
        with patch.object(reviews, 'write', side_effect=writing):
            report = summaries.run(self.data, journal='JCIM', all_existing=True, limit=50,
                                   checkpoint_dir=directory, cached_only=True, workers=2,
                                   fetch=lambda *_: self.fail('workers fetched a source'), generate=parallel_model,
                                   today=dt.date(2026, 12, 13))
        self.assertEqual(seen['maximum'], 2)
        self.assertEqual(sorted(seen['sizes']), [2, 5, 5])
        self.assertTrue(writer_threads)
        self.assertEqual(set(writer_threads), {main_thread})
        self.assertEqual((report['summarized'], report['remaining']), (12, 0))
        self.assertEqual(set(self.public()['items']), {paper['doi'] for paper in papers})

    def test_concurrent_batch_failure_and_bad_paper_leave_durable_successes_for_retry(self):
        papers, directory = self.prepare_journal_cache(10)
        def faulty(rows):
            if any(row['doi'].endswith('09') for row in rows):
                raise RuntimeError('model transport timed out')
            result = generate(rows)
            for item in result['items']:
                if item['doi'].endswith('04'):
                    item['review']['결과'] = '정확도가 99999배 향상되었습니다.'
            return result
        report = summaries.run(self.data, journal='JCIM', all_existing=True, limit=50,
                               checkpoint_dir=directory, cached_only=True, workers=2, generate=faulty,
                               fetch=lambda *_: self.fail('unexpected source'), today=dt.date(2026, 12, 13))
        self.assertEqual((report['summarized'], report['remaining'], len(report['failed'])), (4, 6, 6))
        saved = self.public()['items']
        checkpoint = reviews.read(directory / 'checkpoint.json', {})
        self.assertEqual(sum(row.get('status') == 'failed' for row in checkpoint['items'].values()), 6)
        deferred = self.run_summary(journal='JCIM', all_existing=True, checkpoint_dir=directory,
                                   cached_only=True, workers=2, plan_only=True)
        self.assertEqual((deferred['actionable'], deferred['deferred'], deferred['remaining']), (0, 6, 6))
        retry = self.run_summary(journal='JCIM', all_existing=True, checkpoint_dir=directory,
                                cached_only=True, workers=2, retry_now=True, limit=50)
        self.assertEqual((retry['summarized'], retry['remaining']), (6, 0))
        self.assertEqual(len(self.public()['items']), 10)
        for doi, entry in saved.items():
            self.assertEqual(self.public()['items'][doi], entry)

    def test_parallel_queue_accepts_only_validated_cached_sources_and_valid_worker_mode(self):
        papers, directory = self.prepare_journal_cache(3)
        checkpoint_path = directory / 'checkpoint.json'
        checkpoint = reviews.read(checkpoint_path, {})
        invalid_doi = papers[1]['doi']
        checkpoint['items'][invalid_doi]['source']['abstract_sha256'] = '0' * 64
        reviews.write(checkpoint_path, checkpoint)
        model_dois = []
        def checked_model(rows):
            model_dois.extend(row['doi'] for row in rows)
            return generate(rows)
        report = summaries.run(self.data, journal='JCIM', all_existing=True, checkpoint_dir=directory,
                               cached_only=True, workers=2, generate=checked_model,
                               fetch=lambda *_: self.fail('unexpected source'), today=dt.date(2026, 12, 13))
        self.assertNotIn(invalid_doi, model_dois)
        self.assertEqual((report['summarized'], len(report['failed'])), (2, 1))
        for options in ({'workers': 3}, {'workers': 2}, {'workers': 2, 'cached_only': True, 'prepare_only': True},
                        {'workers': 2, 'cached_only': True, 'import_results': directory / 'unused.json'}):
            with self.assertRaises(ValueError):
                self.run_summary(**options)


if __name__ == '__main__':
    unittest.main()
