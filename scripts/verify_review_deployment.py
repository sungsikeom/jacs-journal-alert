"""Read-only verification of live assets, comments and original user records."""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request
from review_journals import CommentClient, ROOT, read, write, now
from publication_gate import check as publication_matches

def fetch(url,headers=None):
    with urllib.request.urlopen(urllib.request.Request(url,headers=headers or {}),timeout=25) as r:
        return r.status,r.read().decode('utf8')

def verify(before):
    base='https://sungsikeom.github.io/jacs-journal-alert/'
    status,index=fetch(base)
    assets={}
    for name in ['app.js','ai-policy.js']:
        code,text=fetch(base+name)
        assets[name]={'http':code,'matches_checkout':text.replace('\r\n','\n')==(ROOT/name).read_text(encoding='utf8').replace('\r\n','\n')}
    _,raw=fetch(base+'data/ai_reviews.json');feed=json.loads(raw)
    client=CommentClient();comments=client.comments();byid={c['id']:c for c in comments}
    original=read(before/'comments-before.json',{})['comments']
    fields=('id','doi','author','text','createdAt','updatedAt','mine')
    changed=[c['id'] for c in original if c['id'] not in byid or any(c.get(k)!=byid[c['id']].get(k) for k in fields)]
    profile_url=client.request.__globals__['COMMENTS'].replace('/comments','/profile-state')
    _,raw=fetch(profile_url,{'X-Profile-Owner':client.owner,'Accept':'application/json'})
    state=json.loads(raw)['state'];oldstate=read(before/'profile-state-before.json',{})['state']
    verified=[];failed=[]
    for doi,item in feed.get('items',{}).items():
        if item.get('publication_status')!='verified_published':continue
        c=byid.get(item.get('comment_id'))
        good=bool(c and c['doi']==doi and c['author']==client.author and c.get('mine') is True and hashlib.sha256(c['text'].encode()).hexdigest()==item.get('comment_sha256'))
        (verified if good else failed).append(doi)
    result={'at':now(),'index_http':status,'article_inventory_matches_checkout':publication_matches(ROOT/'data'),'new_policy_script_in_index':'ai-policy.js?v=20261208-ai2' in index,'assets':assets,'live_feed_items':len(feed.get('items',{})),'comments_before':len(original),'comments_now':len(comments),'original_comments_unchanged':not changed,'changed_original_comment_ids':changed,'profile_state_unchanged':state==oldstate,'profile_counts_before':{k:len(v) for k,v in oldstate.items()},'profile_counts_now':{k:len(v) for k,v in state.items()},'verified_live_ai_comments':verified,'failed_live_ai_comments':failed,'smoke_doi_comment_count':sum(c['doi']=='10.1038/s41467-026-79714-z' for c in comments)}
    write(ROOT/'diagnostics/deployment-verification.json',result)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--before',type=Path,default=ROOT/'diagnostics');args=p.parse_args();result=verify(args.before)
    print(json.dumps(result,ensure_ascii=True))
    if not (result['index_http']==200 and result['article_inventory_matches_checkout'] and result['new_policy_script_in_index'] and all(x['matches_checkout'] for x in result['assets'].values()) and result['original_comments_unchanged'] and result['profile_state_unchanged'] and not result['failed_live_ai_comments'] and result['smoke_doi_comment_count']==1):raise SystemExit(1)
