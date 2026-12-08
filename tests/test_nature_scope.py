import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

path=Path(__file__).resolve().parents[1]/"scripts"/"update_journals.py"
spec=importlib.util.spec_from_file_location("nature_scope_update",path)
update=importlib.util.module_from_spec(spec)
spec.loader.exec_module(update)

class NatureScopeTests(unittest.TestCase):
    def test_verified_non_articles_are_excluded_without_discarding_legacy_records(self):
        journal=next(j for j in update.JOURNALS if j["key"]=="nature-communications")
        payload={"scope_start":"2026-01-01","articles":[
            {"doi":"10.1038/s41467-026-10000-1","title":"Confirmed research","published_date":"2026-12-01","article_type":"Article","research_article":True},
            {"doi":"10.1038/s41467-026-10000-2","title":"Preserved legacy research","published_date":"2026-12-01"},
            {"doi":"10.1038/s41467-026-10000-3","title":"Verified review","published_date":"2026-12-01","article_type":"Review Article","research_article":False},
            {"doi":"10.1038/s41467-026-10000-4","title":"Verified discussion","published_date":"2026-12-01","article_type":"Matters Arising","research_article":False},
        ]}
        with patch.object(update,"load_json",return_value=payload):
            result=update.load_publisher_articles(Path("unused.json"),journal,minimum=1)
        self.assertEqual(set(result),{"10.1038/s41467-026-10000-1","10.1038/s41467-026-10000-2"})
        self.assertEqual(result["10.1038/s41467-026-10000-1"]["article_type"],"Article")
        self.assertEqual(len(payload["articles"]),4)

    def test_other_journals_keep_their_own_article_scope(self):
        journal=next(j for j in update.JOURNALS if j["key"]=="nature-main")
        payload={"scope_start":"2026-01-01","articles":[{"doi":"10.1038/s41586-026-10000-1","title":"Independent journal scope","published_date":"2026-12-01","research_article":False}]}
        with patch.object(update,"load_json",return_value=payload):
            result=update.load_publisher_articles(Path("unused.json"),journal,minimum=1)
        self.assertEqual(len(result),1)

if __name__=="__main__":unittest.main()
