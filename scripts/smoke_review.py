"""Explicit, one-paper end-to-end diagnostic without changing the baseline."""
import datetime as dt
import json
from pathlib import Path
from review_journals import ROOT, SEOUL, CommentClient, exclusive_lock, now, read, run, write

doi='10.1038/s41467-026-79714-z'
data=ROOT/'data'
with exclusive_lock(data/'.review.lock'):
    a=next(x for x in read(data/'articles.json',{})['articles'] if x['doi']==doi)
    age=(dt.datetime.now(SEOUL).date()-dt.date.fromisoformat(a['published_date'])).days
    if a.get('date_note') or not 0<=age<=7:raise ValueError('smoke article must have a verified publication date within seven days')
    if CommentClient().comments(doi):raise ValueError('smoke article already has comments; no POST attempted')
    state=read(data/'review-state.json',{})
    original=list(state['known_dois'])
    state['pending'].setdefault(doi,{'attempts':0,'stage':'pending','reason':'explicit_single_paper_smoke_test','first_seen':now()})
    write(data/'review-state.json',state)
    verified=read(ROOT/'diagnostics/smoke-abstract.json',{})
    cache=read(data/'abstract_cache.json',{'version':1,'items':{}});cache['items'][doi]=verified;write(data/'abstract_cache.json',cache)
    report=run(data,only_doi=doi,ignore_backoff=True)
    if read(data/'review-state.json',{})['known_dois']!=original:raise ValueError('baseline unexpectedly changed')
    write(ROOT/'diagnostics/smoke-result.json',report)
    print(json.dumps(report,ensure_ascii=True),flush=True)
    if report['verified_published']!=1:raise SystemExit(1)
