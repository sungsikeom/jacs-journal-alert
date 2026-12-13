"""Exact source-defect quarantine; fixtures contain no retrieved paper text."""
import copy
import hashlib
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import abstract_sources as sources


ARTICLE = {'doi': '10.1021/acs.jcim.6c00001',
           'title': 'Synthetic source policy fixture'}
TEXT = (
    'Recommendations and structured section headings can appear in a legitimate abstract. '
    'We compare synthetic molecular representations using independently generated reference data. '
    'The analysis measures predictive accuracy across several controlled experimental settings. '
    'The resulting comparisons identify limitations in the current representation and describe '
    'conditions under which its predictions remain stable. These conclusions apply only to '
    'the synthetic evaluation presented in this test fixture.'
)
REPLACEMENT = TEXT + ' The corrected source supplies additional verified context.'
REASON = 'incomplete editorial body excerpt'
QUARANTINE = {(ARTICLE['doi'], 'openalex', hashlib.sha256(TEXT.encode()).hexdigest()): REASON}


def cached(text=TEXT):
    return sources.evidence(
        ARTICLE, text,
        'https://api.openalex.org/works/https://doi.org/' + ARTICLE['doi'],
        'openalex', 'Synthetic fixture journal')


def inverted(text):
    result = {}
    for index, word in enumerate(text.split()):
        result.setdefault(word, []).append(index)
    return result


class AbstractSourcePolicy(unittest.TestCase):
    def test_known_source_is_rejected_even_when_completeness_heuristic_passes(self):
        self.assertEqual(sources.complete(TEXT, allow_short=True), TEXT)
        with patch.dict(sources.SOURCE_QUARANTINE, QUARANTINE, clear=True):
            with self.assertRaisesRegex(ValueError, REASON):
                sources.check_source_policy(ARTICLE['doi'], 'openalex', TEXT)
            with self.assertRaisesRegex(ValueError, REASON):
                sources.evidence(ARTICLE, TEXT, 'https://api.openalex.org/works/W1',
                                 'openalex', 'Synthetic fixture journal')

    def test_case_normalization_cannot_bypass_exact_record_policy(self):
        with patch.dict(sources.SOURCE_QUARANTINE, QUARANTINE, clear=True):
            with self.assertRaisesRegex(ValueError, REASON):
                sources.check_source_policy(ARTICLE['doi'].upper(), 'OpenAlex', TEXT)

    def test_corrected_text_on_same_record_remains_eligible(self):
        with patch.dict(sources.SOURCE_QUARANTINE, QUARANTINE, clear=True):
            replacement = cached(REPLACEMENT)
            self.assertIsNone(sources.check_source_policy(
                ARTICLE['doi'], 'openalex', REPLACEMENT))
        self.assertEqual(replacement['abstract'], REPLACEMENT)
        self.assertEqual(replacement['abstract_sha256'],
                         hashlib.sha256(REPLACEMENT.encode()).hexdigest())

    def test_other_dois_or_source_kinds_remain_eligible(self):
        with patch.dict(sources.SOURCE_QUARANTINE, QUARANTINE, clear=True):
            for row, kind in [
                ({**ARTICLE, 'doi': '10.1021/acs.jcim.6c00002'}, 'openalex'),
                (ARTICLE, 'publisher'),
                (ARTICLE, 'semantic-scholar'),
            ]:
                with self.subTest(doi=row['doi'], kind=kind):
                    result = sources.evidence(
                        row, TEXT, 'https://doi.org/' + row['doi'],
                        kind, 'Synthetic fixture journal')
                    self.assertEqual(result['abstract'], TEXT)

    def test_quarantined_cache_cannot_return_when_alternatives_fail(self):
        evidence = cached()
        before = copy.deepcopy(evidence)
        with patch.dict(sources.SOURCE_QUARANTINE, QUARANTINE, clear=True):
            with patch.object(sources, 'request', side_effect=ValueError('offline')) as request:
                with self.assertRaisesRegex(ValueError, 'No verified complete abstract'):
                    sources.fetch_abstract(ARTICLE, evidence)
                self.assertGreater(request.call_count, 0)
        self.assertEqual(evidence, before)

    def test_corrected_cache_returns_without_any_network_request(self):
        evidence = cached(REPLACEMENT)
        with patch.dict(sources.SOURCE_QUARANTINE, QUARANTINE, clear=True):
            with patch.object(sources, 'request', side_effect=AssertionError('unexpected network')) as request:
                result = sources.fetch_abstract(ARTICLE, evidence)
                request.assert_not_called()
        self.assertEqual(result['abstract'], REPLACEMENT)

    def test_fresh_openalex_is_rejected_but_an_independent_source_can_succeed(self):
        calls = []

        def request(url, json_response=False):
            calls.append(url)
            if url.startswith('https://api.openalex.org/'):
                return {
                    'doi': 'https://doi.org/' + ARTICLE['doi'],
                    'title': ARTICLE['title'],
                    'abstract_inverted_index': inverted(TEXT),
                }, url
            if url.startswith('https://api.semanticscholar.org/'):
                return {
                    'externalIds': {'DOI': ARTICLE['doi']},
                    'title': ARTICLE['title'],
                    'abstract': TEXT,
                }, url
            raise ValueError('synthetic source unavailable')

        with patch.dict(sources.SOURCE_QUARANTINE, QUARANTINE, clear=True):
            with patch.object(sources, 'request', side_effect=request):
                result = sources.fetch_abstract(ARTICLE)
        self.assertEqual(result['source_kind'], 'semantic-scholar')
        self.assertEqual(result['abstract'], TEXT)
        self.assertTrue(any(a['source'] == 'openalex' and REASON in a['reason']
                            for a in result['attempts']))
        self.assertEqual(sum(url.startswith('https://api.openalex.org/') for url in calls), 1)


if __name__ == '__main__':
    unittest.main()

