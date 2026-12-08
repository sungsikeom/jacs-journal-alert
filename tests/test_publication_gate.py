import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from publication_gate import inventory_digest

class PublicationGate(unittest.TestCase):
    def test_reordered_inventory_and_new_check_timestamp_match(self):
        a={'doi':'10.1038/a','title':'A','journal_short':'Nature','published_date':'2026-12-08'}
        b={**a,'doi':'10.1038/b','title':'B'}
        self.assertEqual(inventory_digest({'articles':[a,b],'checked_at':'old'}),inventory_digest({'articles':[b,a],'checked_at':'new'}))
    def test_new_paper_or_changed_title_requires_new_publication(self):
        a={'doi':'10.1038/a','title':'A','journal_short':'Nature','published_date':'2026-12-08'}
        self.assertNotEqual(inventory_digest({'articles':[a]}),inventory_digest({'articles':[{**a,'title':'Updated'}]}))
        self.assertNotEqual(inventory_digest({'articles':[a]}),inventory_digest({'articles':[a,{**a,'doi':'10.1038/b'}]}))

if __name__=='__main__':unittest.main()
