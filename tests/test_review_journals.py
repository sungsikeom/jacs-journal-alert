import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import review_journals as r
import abstract_sources as a

TEXT=('We investigate molecular electronic structure using density functional theory. '
      'The complete study compares established methods and provides a detailed assessment of their performance. '
      'Our results show that the proposed electronic structure method improves agreement with reference calculations while preserving molecular geometry. '
      'These findings identify the computational conditions required for reliable predictions and indicate the limitations of the investigated approach.')
def article(doi='10.1021/example',date='2026-12-08',journal='JACS'):
    return {'doi':doi,'title':'Electronic structure predictions','published_date':date,'journal_short':journal,'journal':journal}
def evidence(row,cache=None):return a.evidence(row,TEXT,'https://api.crossref.org/works/'+row['doi'],'crossref','American Chemical Society (ACS)')
def generate(rows):
    return {'items':[{'doi':x['doi'],'interesting':True,'categories':['DFT / Quantum Chemistry'],'evidence':{'DFT / Quantum Chemistry':'density functional theory'},'review':{h:'밀도범함수 이론(DFT)으로 전자구조를 계산한 결과를 설명합니다.' for h in r.HEADINGS}} for x in rows]}
class Server:
    def __init__(self):self.rows=[];self.posts=0;self.lose_response=False;self.wrong_owner=False
    def request(self,method,doi,body):
        if method=='GET':return 200,{'comments':json.loads(json.dumps(self.rows))}
        self.posts+=1
        row={**body,'mine':not self.wrong_owner,'createdAt':'2026-12-08T10:00:00Z'}
        if not any(c['id']==body['id'] for c in self.rows):self.rows.append(row)
        if self.lose_response:raise TimeoutError('response lost')
        return 201,{'comment':row}
    def client(self):return r.CommentClient(request=self.request)

class Reviews(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.p=Path(self.tmp.name);self.server=Server()
    def tearDown(self):self.tmp.cleanup()
    def inventory(self,rows):r.write(self.p/'articles.json',{'articles':rows,'new_dois':[x['doi'] for x in rows]})
    def run_pipeline(self,**kw):return r.run(self.p,generate=generate,fetch=evidence,client=self.server.client(),today=dt.date(2026,12,8),ignore_backoff=True,**kw)
    def test_actual_persistence_is_required_and_repeat_is_noop(self):
        self.inventory([article()]);report=self.run_pipeline()
        self.assertEqual(report['verified_published'],1);self.assertEqual(self.server.posts,1)
        self.assertEqual(self.run_pipeline()['checked'],0);self.assertEqual(self.server.posts,1)
        self.assertEqual(r.read(self.p/'review-state.json',{})['history']['10.1021/example']['status'],'verified_published')
    def test_existing_comment_is_never_changed(self):
        self.inventory([article()]);self.server.rows=[{'id':'manual','doi':'10.1021/example','text':'Manual note','author':'A000001','mine':False}]
        before=json.dumps(self.server.rows);report=self.run_pipeline()
        self.assertEqual(report['skipped_comments'],1);self.assertEqual(json.dumps(self.server.rows),before);self.assertEqual(self.server.posts,0)
    def test_timeout_after_insert_recovers_without_second_post(self):
        self.inventory([article()]);self.server.lose_response=True
        self.assertEqual(self.run_pipeline()['verified_recovered'],1);self.assertEqual(self.server.posts,1)
    def test_wrong_ownership_stays_pending_and_no_completed_claim(self):
        self.inventory([article()]);self.server.wrong_owner=True
        report=self.run_pipeline();self.assertEqual(report['verified_published'],0)
        self.assertIn('10.1021/example',r.read(self.p/'review-state.json',{})['pending'])
    def test_baseline_and_history_not_reset_by_new_badge(self):
        old=article('10.1021/old','2026-01-02');new=article()
        self.inventory([old,new]);report=self.run_pipeline();self.assertEqual(report['checked'],1)
        self.inventory([old,new,article('10.1021/discovered','2026-02-01')]);self.run_pipeline()
        state=r.read(self.p/'review-state.json',{});self.assertEqual(state['history']['10.1021/discovered']['status'],'historical_discovery');self.assertEqual(self.server.posts,1)
    def test_failed_abstract_retains_retry_without_review(self):
        self.inventory([article()])
        def blocked(*args):raise ValueError('no verified abstract')
        report=r.run(self.p,generate=generate,fetch=blocked,client=self.server.client(),today=dt.date(2026,12,8))
        self.assertEqual(report['pending'],1);self.assertEqual(self.server.posts,0)
        self.assertEqual(self.run_pipeline()['verified_published'],1)
    def test_interrupted_generated_state_recovers(self):
        self.inventory([article()]);self.run_pipeline(prepare_only=True)
        state=r.read(self.p/'review-state.json',{});self.assertEqual(state['pending']['10.1021/example']['stage'],'abstract_verified')
        self.assertEqual(self.run_pipeline()['verified_published'],1)
    def test_nature_sister_policy(self):
        self.assertTrue(r.nature({'journal':'Nature Physics'}));self.assertFalse(r.nature({'journal':'Nature-inspired Materials'}))
    def test_batching_still_verifies_each_saved_comment(self):
        self.inventory([article('10.1021/batch'+str(i)) for i in range(5)])
        batches=[]
        def batch_model(rows):batches.append(len(rows));return generate(rows)
        report=r.run(self.p,generate=batch_model,fetch=evidence,client=self.server.client(),today=dt.date(2026,12,8))
        self.assertEqual(batches,[5]);self.assertEqual(report['verified_published'],5);self.assertEqual(len(self.server.rows),5)
    def test_future_publication_is_not_reviewed_early(self):
        self.inventory([article(),article('10.1021/future','2026-12-09')]);self.run_pipeline()
        state=r.read(self.p/'review-state.json',{});self.assertEqual(self.server.posts,1);self.assertEqual(state['pending']['10.1021/future']['stage'],'future_publication')
    def test_stale_collection_retries_do_not_admit_new_papers(self):
        self.inventory([article()]);self.run_pipeline();self.inventory([article(),article('10.1021/unadmitted')])
        self.run_pipeline(retry_only=True);state=r.read(self.p/'review-state.json',{})
        self.assertNotIn('10.1021/unadmitted',state['known_dois']);self.assertEqual(self.server.posts,1)
        self.run_pipeline();self.assertEqual(self.server.posts,2)
    def test_missing_evidence_rejected(self):
        row={**evidence(article()),'force_review':False};result=generate([row])['items'][0];result['evidence']={}
        with self.assertRaises(ValueError):r.validate(row,result)
    def test_duplicate_process_lock(self):
        with r.exclusive_lock(self.p/'.review.lock'):
            with self.assertRaises(RuntimeError):
                with r.exclusive_lock(self.p/'.review.lock'):pass
    def test_identity_matches_existing_profile_author(self):self.assertEqual(r.identity('sungsikeom')[1],'A417716')
    def test_challenge_and_teaser_rejected(self):
        for value in ['A short publisher teaser describing a new molecule.','This is a full abstract...','CAPTCHA challenge '+TEXT]:
            with self.assertRaises(ValueError):a.complete(value)
        self.assertEqual(a.complete(TEXT),TEXT)
    def test_publisher_identity_required(self):
        markup='<meta name="citation_doi" content="10.1021/example"><meta name="citation_title" content="Electronic structure predictions"><section id="Abs1"><h2>Abstract</h2><p>'+TEXT+'</p></section>'
        self.assertEqual(a.publisher_html(markup,article(),'https://pubs.acs.org/a')['abstract'],TEXT)
        with self.assertRaises(ValueError):a.publisher_html(markup,article('10.1021/wrong'),'https://pubs.acs.org/a')

if __name__=='__main__':unittest.main()
