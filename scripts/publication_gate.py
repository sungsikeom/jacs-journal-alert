"""Confirm that the review inventory is already present on GitHub Pages."""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request

def inventory_digest(payload):
    rows=payload.get('articles')
    if not isinstance(rows,list) or not rows:raise ValueError('missing article inventory')
    projected=sorted((str(a.get('doi','')).strip().lower(),a.get('title',''),a.get('journal_short',''),a.get('published_date','')) for a in rows)
    return hashlib.sha256(json.dumps(projected,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()

def check(data):
    local=json.loads((data/'articles.json').read_text(encoding='utf-8-sig'))
    req=urllib.request.Request('https://sungsikeom.github.io/jacs-journal-alert/data/articles.json',headers={'Accept':'application/json'})
    with urllib.request.urlopen(req,timeout=25) as response:
        live=json.load(response)
    return inventory_digest(local)==inventory_digest(live)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--data',type=Path,default=Path(__file__).resolve().parents[1]/'data');args=p.parse_args()
    try:ok=check(args.data)
    except Exception as e:print('Live inventory verification unavailable: '+type(e).__name__);raise SystemExit(1)
    print('Live publication inventory matches.' if ok else 'Waiting for the current inventory to be published.')
    raise SystemExit(0 if ok else 1)
