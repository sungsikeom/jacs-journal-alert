import datetime as dt
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import review_journals as r

class Reviews(unittest.TestCase):
    def test_abstract(self):
        text="This is a legitimate abstract describing molecular structures and computational results. "*3
        self.assertEqual(r.extract_abstract('<meta name="citation_doi" content="10.1038/a"><section id="Abs1"><h2>Abstract</h2><p>'+text+'</p></section>',"10.1038/a"),text.strip())
        with self.assertRaises(ValueError):
            r.extract_abstract("<html>captcha</html>","10.1038/a")
        with self.assertRaises(ValueError):
            r.extract_abstract('<meta name="citation_doi" content="10.1038/b"><section id="Abs1">'+text+'</section>',"10.1038/a")
    def test_run(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)
            a=[{"doi":"10.1038/a","title":"Nature","journal_short":"Nature","published_date":"2026-12-08"},
               {"doi":"10.1021/b","title":"old","journal_short":"JACS","published_date":"2026-01-01"},
               {"doi":"10.1021/c","title":"manual comment","journal_short":"JACS","published_date":"2026-12-08"},
               {"doi":"10.1021/d","title":"blocked","journal_short":"JACS","published_date":"2026-12-08"}]
            r.write(path/"articles.json",{"articles":a,"new_dois":[x["doi"] for x in a]})
            def abstract(doi):
                if doi.endswith("/d"): raise ValueError("explicit abstract not accessible")
                return "A verified abstract.","https://www.nature.com/articles/a"
            def model(rows):
                return {"items":[{"doi":x["doi"],"interesting":False,"categories":[],"review":{h:"확인된 설명입니다." for h in r.HEADINGS}} for x in rows]}
            report=r.run(path,20,model,abstract,lambda:{"10.1021/c"},dt.date(2026,12,8))
            self.assertEqual((report["reviews"],report["skipped_comments"],report["pending"]),(1,1,1))
            self.assertEqual(set(r.read(path/"ai_reviews.json",{})["items"]),{"10.1038/a"})
            report=r.run(path,20,model,abstract,lambda:{"10.1021/c"},dt.date(2026,12,8))
            self.assertEqual((report["reviews"],report["checked"]),(0,1))
            self.assertNotIn("10.1021/b",r.read(path/"review-state.json",{})["pending"])
            a.append({"doi":"10.1038/new","title":"new","journal_short":"Nature","published_date":"2026-01-02"})
            r.write(path/"articles.json",{"articles":a})
            report=r.run(path,20,model,abstract,lambda:{"10.1021/c"},dt.date(2026,12,9))
            self.assertEqual(report["reviews"],1)
    def test_validation(self):
        row={"doi":"10.1021/a","journal":"JACS","source_url":"https://pubs.acs.org/a"}
        self.assertIsNone(r.validate(row,{"doi":row["doi"],"interesting":False,"categories":[],"review":None})["review"])
        with self.assertRaises(ValueError):
            r.validate(row,{"doi":row["doi"],"interesting":True,"categories":["IR"],"review":None})

if __name__=="__main__": unittest.main()
