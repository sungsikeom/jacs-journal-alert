import copy
import datetime as dt
import hashlib
import html
import json
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.parse as up
import xml.etree.ElementTree as ET
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import summarize_notices as notices


BODY = ('The caption of Figure 3 contains an incorrect display range. '
        'The printed value was -0.07 kcal/mol; the correct value is -0.08 kcal/mol. '
        'The figure already used the correct value, so the underlying data and conclusions remain unaffected.')


def article(doi='10.1021/acs.jcim.6c01684'):
    return {'doi': doi, 'title': 'Correction to Deep GIST', 'journal_short': 'JCIM',
            'journal': notices.JCIM_TITLE, 'published_date': '2026-06-06'}


def xml_article(row, pmcid='PMC13292193', original='10.1021/acs.jcim.5c02389', body=BODY):
    return ('<article article-type="correction"><front><journal-meta><journal-title-group><journal-title>'
            + notices.JCIM_TITLE + '</journal-title></journal-title-group><issn>1549-9596</issn></journal-meta>'
            '<article-meta><article-id pub-id-type="doi">' + row['doi'] + '</article-id>'
            '<article-id pub-id-type="pmcid">' + pmcid + '</article-id><title-group><article-title>'
            + html.escape(row['title']) + '</article-title></title-group>'
            '<related-article related-article-type="corrected-article"><article-title>Deep GIST</article-title>'
            '<date><year>2025</year></date><pub-id pub-id-type="doi">' + original + '</pub-id></related-article>'
            '</article-meta></front><body><p>' + html.escape(body) + '</p></body></article>')


def raw(records):
    identifiers = ','.join(pmc.removeprefix('PMC') for _, pmc in records)
    url = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?' + up.urlencode({'db': 'pmc', 'id': identifiers, 'retmode': 'xml'})
    return {'request_url': url, 'response_url': url,
            'payload': '<pmc-articleset>' + ''.join(xml_article(row, pmc) for row, pmc in records) + '</pmc-articleset>'}


def result(row):
    return {'doi': row['doi'], 'review': {
        '공지 요약': '그림 3의 설명문에 적힌 범위를 바로잡는 정정 공지입니다.',
        '정정 내용': '설명문의 수치를 −0.07 kcal/mol에서 −0.08 kcal/mol로 수정했습니다.',
        '영향 범위': '공지에 따르면 그림은 이미 올바른 수치로 작성되어 원자료와 결론은 영향을 받지 않습니다.',
    }}


def publisher_capture(row, kind='Editorial', body=BODY, relations=None):
    return {
        'doi': row['doi'], 'title': row['title'], 'journal': row['journal'],
        'issn': '1549-9596', 'source_kind': 'publisher', 'publisher_article_type': kind,
        'observed_url': 'https://pubs.acs.org/doi/' + row['doi'],
        'canonical_url': 'https://pubs.acs.org/doi/' + row['doi'],
        'captured_at': '2026-12-14T03:00:00+09:00', 'body_text': body,
        'body_html': '<section><p>' + html.escape(body) + '</p></section>',
        'source_sha256': hashlib.sha256(body.encode()).hexdigest(),
        'complete': True,
        'completeness_observation': 'The scoped article body was visible from its first paragraph through its final paragraph.',
        'relations': relations or [],
    }


def typed_result(row, kind):
    return {'doi': row['doi'], 'review': dict(zip(notices.headings_for(kind), [
        '원문이 다루는 내용을 정리한 요약입니다.',
        '작성자가 제시한 설명과 논점을 정리했습니다.',
        '해석은 해당 원문에서 명시한 내용으로 한정합니다.',
    ]))}


class NoticeSummaries(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / 'data').mkdir()
        self.private = self.root / 'diagnostics/jcim-notices'
        self.raw_file = self.root / 'diagnostics/jcim-backfill/raw/remaining-pmc-fulltext.json'
        self.raw_file.parent.mkdir(parents=True)
        self.runner_lock = self.root / 'diagnostics/test-runner.lock'

    def tearDown(self):
        self.temp.cleanup()

    def setup_records(self, rows):
        (self.root / 'data/articles.json').write_text(json.dumps({'articles': rows}))
        notices.reviews.write(self.raw_file, raw([(row, 'PMC' + str(13292193 + index)) for index, row in enumerate(rows)]))
        notices.reviews.write(self.root / 'data/paper_summaries.json', {'version': 1, 'items': {'existing-unrelated': {'keep': True}}})

    def run_import(self, outputs):
        path = self.private / 'results.json'
        notices.reviews.write(path, {'items': outputs})
        return notices.run(self.root, import_results=path, runner_lock=self.runner_lock)

    def test_prepare_is_network_and_model_free_and_preserves_public_data(self):
        row = article()
        self.setup_records([row])
        public_path = self.root / 'data/paper_summaries.json'
        before = public_path.read_bytes()
        with patch.object(notices.sources, 'request', side_effect=AssertionError('network forbidden')), patch.object(notices.reviews, 'model', side_effect=AssertionError('model forbidden')):
            report = notices.run(self.root, prepare_only=True)
        self.assertEqual(report['prepared'], 1)
        self.assertEqual(report['imported'], 0)
        self.assertEqual(public_path.read_bytes(), before)
        source = json.loads((self.private / 'evidence.json').read_text())['items'][row['doi']]
        self.assertEqual(source['basis'], notices.BASIS)
        self.assertEqual(source['original_year'], '2025')
        self.assertEqual(source['original_doi'], '10.1021/acs.jcim.5c02389')
        self.assertEqual(source['source_sha256'], hashlib.sha256(source['source_body'].encode()).hexdigest())
        self.assertNotIn('abstract_sha256', source)

    def test_wrong_doi_title_issn_article_type_pmc_or_relation_is_rejected(self):
        row = article()
        original = raw([(row, 'PMC13292193')])
        mutations = [
            ('10.1021/acs.jcim.6c01684', '10.1021/acs.jcim.different'),
            ('Correction to Deep GIST', 'Unrelated correction title'),
            ('1549-9596', '0000-0000'),
            ('article-type="correction"', 'article-type="research-article"'),
            ('PMC13292193', 'PMC99999999'),
            ('related-article-type="corrected-article"', 'related-article-type="commentary"'),
            ('10.1021/acs.jcim.5c02389', row['doi']),
        ]
        for old, new in mutations:
            with self.subTest(old=old):
                candidate = {**original, 'payload': original['payload'].replace(old, new)}
                with self.assertRaises(ValueError):
                    notices.extract_sources(candidate, {row['doi']: row})

    def test_raw_provenance_truncated_body_and_duplicate_records_are_rejected(self):
        row = article()
        original = raw([(row, 'PMC13292193')])
        for candidate in [
            {**original, 'request_url': original['request_url'].replace('eutils.ncbi.nlm.nih.gov', 'unapproved.example')},
            {**original, 'response_url': original['response_url'].replace('db=pmc', 'db=pubmed')},
            {**original, 'payload': original['payload'][:-12]},
            {**original, 'payload': original['payload'].replace(html.escape(BODY), 'Just a moment. CAPTCHA challenge content.')},
            {**original, 'payload': original['payload'].replace(html.escape(BODY), 'The notice text was truncated...')},
            raw([(row, 'PMC13292193'), (row, 'PMC13292193')]),
        ]:
            with self.subTest(candidate=str(candidate)[:100]), self.assertRaises(ValueError):
                notices.extract_sources(candidate, {row['doi']: row})

    def test_bounded_batch_and_private_path_boundaries(self):
        row = article()
        self.setup_records([row])
        for limit in (0, 21):
            with self.assertRaises(ValueError):
                notices.run(self.root, prepare_only=True, limit=limit)
        with self.assertRaises(ValueError):
            notices.run(self.root, prepare_only=True, checkpoint_dir=self.root / 'data/notices')
        with self.assertRaises(ValueError):
            notices.run(self.root, prepare_only=True, raw_file=self.root / 'data/raw.json')

    def test_import_publishes_only_three_notice_sections_and_provenance(self):
        row = article()
        self.setup_records([row])
        report = self.run_import([result(row)])
        self.assertEqual(report['imported'], 1)
        feed = json.loads((self.root / 'data/paper_summaries.json').read_text())
        entry = feed['items'][row['doi']]
        self.assertTrue(notices.valid_entry(entry, row))
        self.assertEqual(entry['basis'], 'notice_full_text')
        self.assertEqual(set(entry['review']), set(notices.HEADINGS))
        self.assertNotIn('abstract_sha256', entry)
        self.assertNotIn('source_body', entry)
        self.assertNotIn('retrieval_url', entry)
        self.assertEqual(feed['items']['existing-unrelated'], {'keep': True})

    def test_entire_batch_is_validated_before_any_public_write(self):
        rows = [article(), article('10.1021/acs.jcim.6c02461')]
        self.setup_records(rows)
        before = (self.root / 'data/paper_summaries.json').read_bytes()
        outputs = [result(row) for row in rows]
        outputs[1]['review']['정정 내용'] = '수치를 123456으로 수정했습니다.'
        with self.assertRaisesRegex(ValueError, 'numerical'):
            self.run_import(outputs)
        self.assertEqual((self.root / 'data/paper_summaries.json').read_bytes(), before)

    def test_notice_review_requires_korean_three_headings_and_one_to_three_sentences(self):
        row = article()
        source = notices.extract_sources(raw([(row, 'PMC13292193')]), {row['doi']: row})[row['doi']]
        for review in [
            {'공지 요약': '제목뿐입니다.'},
            {**result(row)['review'], '정정 내용': 'English only.'},
            {**result(row)['review'], '정정 내용': '첫 문장입니다. 다음 문장입니다. 또 있습니다. 마지막 문장입니다.'},
            {**result(row)['review'], '정정 내용': '문장입니다.\n다음 문장입니다.'},
        ]:
            with self.subTest(review=review), self.assertRaises(ValueError):
                notices.validate_result({'doi': row['doi'], 'review': review}, source)

    def test_numerical_signs_and_source_body_hash_cannot_be_changed(self):
        row = article()
        source = notices.extract_sources(raw([(row, 'PMC13292193')]), {row['doi']: row})[row['doi']]
        bad = result(row)
        bad['review']['정정 내용'] = '수치를 0.08 kcal/mol로 수정했습니다.'
        with self.assertRaisesRegex(ValueError, 'numerical'):
            notices.public_entry(row, source, bad)
        with self.assertRaisesRegex(ValueError, 'hash'):
            notices.public_entry(row, {**source, 'source_body': source['source_body'] + ' altered'}, result(row))

    def test_public_entry_rejects_abstract_masquerade_private_body_and_invalid_fields(self):
        row = article()
        source = notices.extract_sources(raw([(row, 'PMC13292193')]), {row['doi']: row})[row['doi']]
        entry = notices.public_entry(row, source, result(row))
        for mutation in [
            {'basis': 'abstract'}, {'generated_by': 'journal-pulse-summary-v1'},
            {'notice_type': 'research-article'}, {'source_kind': 'crossref'},
            {'source_sha256': 'bad-hash'}, {'source_url': 'https://pmc.ncbi.nlm.nih.gov.evil.example/articles/PMC13292193/'},
            {'source_url': 'https://pmc.ncbi.nlm.nih.gov/articles/PMC13292193'},
            {'original_doi': row['doi']}, {'verified_at': '2026-12-13T08:00:00'},
            {'abstract_sha256': 'a' * 64}, {'source_body': BODY},
        ]:
            with self.subTest(mutation=mutation):
                self.assertFalse(notices.valid_entry({**entry, **mutation}, row))

    def test_identical_import_is_noop_and_existing_different_entry_is_preserved(self):
        row = article()
        self.setup_records([row])
        self.run_import([result(row)])
        public_path = self.root / 'data/paper_summaries.json'
        before = public_path.read_bytes()
        report = self.run_import([result(row)])
        self.assertEqual(report['imported'], 0)
        self.assertEqual(report['already_available'], 1)
        self.assertEqual(public_path.read_bytes(), before)
        different = result(row)
        different['review']['영향 범위'] = '공지에 따르면 결론에는 영향이 없습니다.'
        with self.assertRaisesRegex(ValueError, 'existing different'):
            self.run_import([different])
        self.assertEqual(public_path.read_bytes(), before)

    def test_active_runner_or_backfill_queue_blocks_the_public_writer(self):
        row = article()
        self.setup_records([row])
        path = self.root / 'data/paper_summaries.json'
        before = path.read_bytes()
        for locked_path in (self.runner_lock, self.root / 'diagnostics/jcim-backfill/.lock'):
            with self.subTest(locked_path=locked_path), notices.reviews.exclusive_lock(locked_path):
                with self.assertRaisesRegex(RuntimeError, 'active'):
                    self.run_import([result(row)])
        self.assertEqual(path.read_bytes(), before)

    def test_duplicate_or_partial_import_cannot_publish(self):
        rows = [article(), article('10.1021/acs.jcim.6c02461')]
        self.setup_records(rows)
        path = self.root / 'data/paper_summaries.json'
        before = path.read_bytes()
        for outputs in ([result(rows[0])], [result(rows[0]), result(rows[0])]):
            with self.assertRaisesRegex(ValueError, 'entire prepared'):
                self.run_import(outputs)
        self.assertEqual(path.read_bytes(), before)

    def test_explicit_type_heading_contract_and_unknown_types(self):
        expected = {
            'correction': ('공지 요약', '정정 내용', '영향 범위'),
            'retraction': ('공지 요약', '철회 내용', '영향 범위'),
            'editorial': ('내용 요약', '핵심 내용', '해석 범위'),
            'reply': ('내용 요약', '주요 답변', '해석 범위'),
        }
        for kind, headings in expected.items():
            self.assertEqual(notices.headings_for(kind), headings)
            self.assertEqual(notices.headings_for({'notice_type': kind}), headings)
        for bad in ('research-article', None, {}, []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                notices.headings_for(bad)

    def test_all_publisher_types_preserve_full_text_basis_without_invented_original(self):
        row = article('10.1021/acs.jcim.6c00010')
        for kind in notices.TYPE_HEADINGS:
            with self.subTest(kind=kind):
                raw_capture = {'version': 1, 'sources': {
                    row['doi']: publisher_capture(row, kind.title())}}
                source = notices.extract_publisher_sources(raw_capture, {row['doi']: row})[row['doi']]
                entry = notices.public_entry(row, source, typed_result(row, kind))
                self.assertTrue(notices.valid_entry(entry, row))
                self.assertEqual(entry['source_kind'], 'publisher')
                self.assertEqual(entry['notice_type'], kind)
                self.assertEqual(tuple(entry['review']), notices.headings_for(kind))
                self.assertNotIn('original_doi', entry)
                self.assertNotIn('source_body', entry)
                self.assertNotIn('body_html', entry)
                self.assertNotIn('abstract_sha256', entry)
                wrong_heading = {**entry, 'review': result(row)['review']}
                if kind != 'correction':
                    self.assertFalse(notices.valid_entry(wrong_heading, row))

    def test_publisher_capture_requires_identity_explicit_type_hash_and_completeness(self):
        row = article('10.1021/acs.jcim.6c00010')
        capture = publisher_capture(row)
        mutations = [
            {'doi': '10.1021/acs.jcim.different'}, {'title': 'Unrelated title'},
            {'journal': 'Another journal'}, {'issn': '0000-0000'},
            {'publisher_article_type': 'Research Article'}, {'publisher_article_type': ''},
            {'source_kind': 'pmc'}, {'complete': False},
            {'body_text': 'Access denied. Verify that you are human.'},
            {'body_text': 'The full body was truncated...'},
            {'source_sha256': 'a' * 64}, {'captured_at': '2026-12-14T03:00:00'},
            {'completeness_observation': ''},
            {'body_html': '<script>unscoped page state</script>'},
            {'canonical_url': 'https://pubs.acs.org.evil.example/doi/' + row['doi']},
            {'canonical_url': 'https://pubs.acs.org/doi/10.1021/acs.jcim.other'},
            {'observed_url': 'https://pubs.acs.org/doi/' + row['doi'] + '?session=private'},
        ]
        for change in mutations:
            with self.subTest(change=change), self.assertRaises(ValueError):
                notices.extract_publisher_sources(
                    {'version': 1, 'sources': {row['doi']: {**capture, **change}}},
                    {row['doi']: row})

    def test_explicit_publisher_relation_is_optional_but_cannot_be_invented(self):
        row = article('10.1021/acs.jcim.6c00010')
        original = '10.1021/acs.jcim.5c00010'
        relation = {'relation_type': 'retracts', 'doi': original,
                    'url': 'https://doi.org/' + original,
                    'evidence_text': 'This notice retracts the explicitly linked original article.'}
        captured = {'version': 1, 'sources': {
            row['doi']: publisher_capture(row, 'Retraction', relations=[relation])}}
        source = notices.extract_publisher_sources(captured, {row['doi']: row})[row['doi']]
        entry = notices.public_entry(row, source, typed_result(row, 'retraction'))
        self.assertEqual(entry['original_doi'], original)
        self.assertTrue(notices.valid_entry(entry, row))
        with self.assertRaisesRegex(ValueError, 'verified relation'):
            notices.public_entry(row, {**source, 'original_doi': '10.1021/acs.jcim.5c99999'},
                                 typed_result(row, 'retraction'))
        for change in ({'evidence_text': ''}, {'doi': row['doi']},
                       {'url': 'https://unapproved.example/' + original}):
            bad = copy.deepcopy(captured)
            bad['sources'][row['doi']]['relations'][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                notices.extract_publisher_sources(bad, {row['doi']: row})

    def test_scoped_dom_capture_boundaries_must_match_the_whole_body(self):
        row = article('10.1021/acs.jcim.6c00010')
        capture = publisher_capture(row)
        del capture['body_html']
        capture['body_dom'] = {
            'selector': '.widget-ArticleFulltext', 'tag': 'DIV', 'visible_text_field': 'body_text',
            'visible_text_length': len(BODY.encode('utf-16-le')) // 2,
            'nodes': [{'tag': 'P', 'start': 0, 'length': len(BODY)}],
        }
        raw_capture = {'version': 1, 'sources': {row['doi']: capture}}
        source = notices.extract_publisher_sources(raw_capture, {row['doi']: row})[row['doi']]
        self.assertEqual(source['source_body'], BODY)
        self.assertIn('body_dom_sha256', source)
        for change in ({'visible_text_length': len(BODY) - 1}, {'selector': 'body'},
                       {'nodes': [{'tag': 'P', 'start': len(BODY), 'length': 1}]}):
            bad = copy.deepcopy(raw_capture)
            bad['sources'][row['doi']]['body_dom'].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                notices.extract_publisher_sources(bad, {row['doi']: row})

    def test_canonical_acs_journal_route_is_supported_but_other_routes_are_rejected(self):
        doi = '10.1021/acs.jcim.6c00010'
        self.assertTrue(notices.publisher_url(
            'https://pubs.acs.org/jcisd8/article/66/1/1/3100000/Example-Editorial', doi))
        for url in (
            'http://pubs.acs.org/doi/' + doi,
            'https://user:password@pubs.acs.org/doi/' + doi,
            'https://pubs.acs.org/jcisd8/article/../../account',
            'https://pubs.acs.org/doi/pdf/' + doi,
            'https://pubs.acs.org/journal/jcisd8',
        ):
            self.assertFalse(notices.publisher_url(url, doi))

    def test_mixed_pmc_publisher_batch_is_atomic_and_repeatable(self):
        pmc_row = article()
        publisher_row = {**article('10.1021/acs.jcim.6c00010'), 'title': 'Editorial on synthetic resources'}
        self.setup_records([pmc_row])
        notices.reviews.write(self.root / 'data/articles.json', {'articles': [pmc_row, publisher_row]})
        captures = self.root / 'diagnostics/jcim-publisher-notices/sources.json'
        notices.reviews.write(captures, {'version': 1, 'sources': {
            publisher_row['doi']: publisher_capture(publisher_row)}})
        public_path = self.root / 'data/paper_summaries.json'
        before = public_path.read_bytes()
        with patch.object(notices.sources, 'request', side_effect=AssertionError('network forbidden')), patch.object(notices.reviews, 'model', side_effect=AssertionError('model forbidden')):
            prepared = notices.run(self.root, prepare_only=True, publisher_sources=captures)
        self.assertEqual(prepared['prepared'], 2)
        self.assertEqual(public_path.read_bytes(), before)
        results = self.private / 'results.json'
        outputs = [result(pmc_row), typed_result(publisher_row, 'editorial')]
        bad = copy.deepcopy(outputs)
        bad[1]['review']['핵심 내용'] = '실제 원문에 없는 수치 999999가 있습니다.'
        notices.reviews.write(results, {'items': bad})
        with self.assertRaisesRegex(ValueError, 'numerical'):
            notices.run(self.root, publisher_sources=captures, import_results=results, runner_lock=self.runner_lock)
        self.assertEqual(public_path.read_bytes(), before)
        notices.reviews.write(results, {'items': outputs})
        imported = notices.run(self.root, publisher_sources=captures, import_results=results, runner_lock=self.runner_lock)
        self.assertEqual(imported['imported'], 2)
        after = public_path.read_bytes()
        repeated = notices.run(self.root, publisher_sources=captures, import_results=results, runner_lock=self.runner_lock)
        self.assertEqual(repeated['imported'], 0)
        self.assertEqual(repeated['already_available'], 2)
        self.assertEqual(public_path.read_bytes(), after)

    def test_union_limit_duplicates_and_publisher_private_path_are_enforced(self):
        row = article()
        self.setup_records([row])
        captures = self.root / 'diagnostics/jcim-publisher-notices/sources.json'
        notices.reviews.write(captures, {'version': 1, 'sources': {
            row['doi']: publisher_capture(row, 'Correction')}})
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            notices.run(self.root, publisher_sources=captures, prepare_only=True)
        other = article('10.1021/acs.jcim.6c00010')
        notices.reviews.write(self.root / 'data/articles.json', {'articles': [row, other]})
        notices.reviews.write(captures, {'version': 1, 'sources': {
            other['doi']: publisher_capture(other)}})
        with self.assertRaisesRegex(ValueError, 'union'):
            notices.run(self.root, publisher_sources=captures, prepare_only=True, limit=1)
        with self.assertRaises(ValueError):
            notices.run(self.root, publisher_sources=self.root / 'data/sources.json', prepare_only=True)


if __name__ == '__main__':
    unittest.main()
