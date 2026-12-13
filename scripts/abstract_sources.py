"""Conservative, DOI-verified abstract retrieval from public scholarly sources.

Search snippets, graphical abstracts and publisher teaser descriptions are rejected.
No cookies, CAPTCHA solvers, proxies or challenge bypasses are used.
"""
import datetime as dt
import hashlib
import html
from html.parser import HTMLParser
import json
import re
import unicodedata
import urllib.parse as up
import urllib.request as ur
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher

PUBLISHERS = ('nature.com','acs.org','science.org','wiley.com','rsc.org','springer.com')
API_HOSTS = ('api.crossref.org','www.ebi.ac.uk','eutils.ncbi.nlm.nih.gov','pubmed.ncbi.nlm.nih.gov','pmc.ncbi.nlm.nih.gov','api.openalex.org','api.semanticscholar.org','doi.org')
BLOCK = re.compile(r'verify (?:that )?you are human|enable javascript and cookies|access denied|just a moment|captcha|security check|checking your browser|graphical abstract|table of contents (?:image|entry)|read (?:the )?full abstract|show (?:the )?full abstract',re.I)

# Exact, manually inspected source defects only. Do not generalize this to
# keywords or headings: legitimate structured abstracts can contain both.
# A corrected source with different text remains eligible for normal checks.
SOURCE_QUARANTINE = {
    ('10.1021/acs.jcim.6c02729', 'openalex',
     '061ea78108171a49830ca33de70e09f82877482905ee90cc96f7265885f287d1'):
        'incomplete editorial body excerpt in the OpenAlex abstract field',
}


def check_source_policy(doi, source_kind, abstract):
    """Reject an exact known source defect; otherwise return None.

    Compute the digest from the supplied text so a claimed hash cannot bypass
    the policy. Callers remain responsible for DOI/title and completeness
    checks; this does not verify arbitrary source text.
    """
    key = (str(doi or '').strip().lower(),
           str(source_kind or '').strip().lower(),
           hashlib.sha256(abstract.encode('utf-8')).hexdigest())
    reason = SOURCE_QUARANTINE.get(key)
    if reason:
        raise ValueError('quarantined abstract source: ' + reason)

def clean(s):
    s = re.sub(r'<[^>]*>', ' ', str(s or ''))
    return re.sub(r'\s+', ' ', html.unescape(s)).strip()

def norm(s):
    s = unicodedata.normalize('NFKC',clean(s)).casefold()
    s = re.sub(r'\s+open access$', '', s)
    return ''.join(c for c in s if c.isalnum())

def matches_title(a,b):
    a,b=norm(a),norm(b)
    return bool(a and b and (a==b or SequenceMatcher(None,a,b).ratio()>=0.94))

def complete(text, *, structured=True, allow_short=False):
    text = re.sub(r'^Abstract\s*[:.]?\s*', '', clean(text), flags=re.I)
    words = len(re.findall(r'\b\w+\b', text))
    truncated = re.search(r'(?:\.{3,}|…+|\[\s*(?:\.{3,}|…+)\s*\])\s*$', text)
    if not text or len(text) > 30000 or BLOCK.search(text) or truncated:
        raise ValueError('abstract missing, truncated or challenge content')
    if not re.search(r'[.!?][\)\]"\u201d]?$', text):
        raise ValueError('abstract completeness not established')
    quality = abstract_quality(text)
    if quality == 'standard_complete':
        return text
    if allow_short and structured and len(text) >= 120 and words >= 20:
        return text
    raise ValueError('abstract below short-complete threshold')


def abstract_quality(text):
    words = len(re.findall(r'\b\w+\b', text))
    return 'short_complete' if len(text) < 350 or words < 55 else 'standard_complete'


def allowed(url):
    p=up.urlparse(url);h=(p.hostname or '').lower()
    return p.scheme=='https' and not p.username and not p.password and (h in API_HOSTS or any(h==d or h.endswith('.'+d) for d in PUBLISHERS))

class Redirect(ur.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        parsed=up.urlparse(newurl)
        if parsed.scheme=='http' and any((parsed.hostname or '')==d or (parsed.hostname or '').endswith('.'+d) for d in PUBLISHERS):
            newurl=up.urlunparse(parsed._replace(scheme='https'))
        if not allowed(newurl):raise ValueError('redirect outside scholarly source allowlist')
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def request(url, json_response=False):
    if not allowed(url):raise ValueError('unapproved scholarly source')
    req=ur.Request(url,headers={'User-Agent':'JournalPulse/2.0 (literature review; contact via github.com/sungsikeom/jacs-journal-alert)','Accept':'application/json' if json_response else 'text/html,application/xml;q=0.9'})
    with ur.build_opener(Redirect()).open(req,timeout=18) as r:
        raw=r.read(6_000_001)
        if len(raw)>6_000_000:raise ValueError('source exceeds size limit')
        text=raw.decode(r.headers.get_content_charset() or 'utf8','replace')
        return (json.loads(text) if json_response else text),r.url

class PublisherParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta={}; self.stack=[];self.capture=None;self.parts=[];self.sections=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='meta':
            self.meta[(a.get('name') or a.get('property') or '').lower()]=a.get('content','')
        if tag in {'meta','link','img','br','hr','input','source','wbr','area','base','embed','param','track','col'}:return
        self.stack.append(tag)
        ident=a.get('id','').lower();cls=set(a.get('class','').lower().split())
        if self.capture is None and (ident in {'abstract','abs1','abstract-1','abstractsection','abstractsection1','abstract-content','article-abstract'} or cls.intersection({'abstract','abstractinfull','abstract-content','abstract__content','article-abstract','article_abstract','article-section__abstract'})):
            self.capture=len(self.stack);self.parts=[]
    def handle_endtag(self,tag):
        if tag not in self.stack:return
        pos=len(self.stack)-1-self.stack[::-1].index(tag)
        if self.capture is not None and pos<self.capture:
            self.sections.append(' '.join(self.parts));self.capture=None;self.parts=[]
        self.stack=self.stack[:pos]
    def handle_data(self,data):
        if self.capture is not None and not set(self.stack).intersection({'script','style','nav','button','svg'}):self.parts.append(data)

def publisher_html(markup, article, url):
    p=PublisherParser();p.feed(markup)
    doi=article['doi'].lower();m=p.meta
    actual=m.get('citation_doi') or m.get('dc.identifier') or m.get('dc.identifier.doi') or ''
    actual=actual.lower().removeprefix('https://doi.org/').removeprefix('doi:').strip()
    title=m.get('citation_title') or m.get('dc.title') or m.get('og:title','').split(' | ')[0]
    if actual!=doi or not matches_title(title,article['title']):raise ValueError('publisher DOI/title mismatch or missing metadata')
    publisher=m.get('citation_publisher') or m.get('dc.publisher') or up.urlparse(url).hostname
    # Prefer the explicit full abstract section over citation_abstract metadata.
    for t in sorted(p.sections,key=len,reverse=True)+[m.get('citation_abstract','')]:
        try:return evidence(article,complete(t, allow_short=True),url,'publisher',publisher)
        except ValueError:pass
    raise ValueError('explicit complete publisher abstract not accessible')

def evidence(article,text,url,kind,publisher):
    check_source_policy(article['doi'],kind,text)
    expected={'10.1039/':'royal society of chemistry','10.1021/':'american chemical society','10.1038/':'springer','10.1126/':'american association','10.1002/':'wiley'}
    if kind=='crossref':
        for prefix,name in expected.items():
            if article['doi'].startswith(prefix) and name not in publisher.lower() and not (prefix=='10.1038/' and 'nature' in publisher.lower()):
                raise ValueError('Crossref publisher mismatch')
    return {'doi':article['doi'].lower(),'title':article['title'],'abstract':text,'source_url':url,'source_kind':kind,'publisher':publisher,'abstract_quality':abstract_quality(text),'complete':True,'verified_at':dt.datetime.now(dt.timezone.utc).isoformat(),'abstract_sha256':hashlib.sha256(text.encode()).hexdigest()}

def fetch_abstract(article, cache=None):
    doi=article['doi'].lower();errors=[]
    if cache and cache.get('complete') is True and cache.get('doi')==doi and matches_title(cache.get('title'),article['title']):
        try:
            complete(cache['abstract'], allow_short=True)
            if hashlib.sha256(cache['abstract'].encode()).hexdigest()!=cache.get('abstract_sha256'):raise ValueError('cache hash mismatch')
            if not allowed(cache['source_url']):raise ValueError('cache source not allowed')
            check_source_policy(doi,cache.get('source_kind'),cache['abstract'])
            cache['abstract_quality'] = abstract_quality(cache['abstract'])
            return cache
        except (ValueError,KeyError):pass
    def attempt(kind,fn):
        try:return fn()
        except Exception as e:
            reason='HTTP '+str(e.code) if hasattr(e,'code') else str(e)[:160]
            errors.append({'source':kind,'reason':reason});return None
    def publisher():
        markup,url=request('https://doi.org/'+up.quote(doi,safe='/():;._-'))
        return publisher_html(markup,article,url)
    result=attempt('publisher',publisher)
    if result:result['attempts']=errors;return result
    crossref=None
    def cr():
        nonlocal crossref
        u='https://api.crossref.org/works/'+up.quote(doi,safe='/')
        d,_=request(u,True);crossref=d['message']
        if crossref.get('DOI','').lower()!=doi or not matches_title((crossref.get('title') or [''])[0],article['title']):raise ValueError('Crossref DOI/title mismatch')
        return evidence(article,complete(crossref.get('abstract'), allow_short=True),u,'crossref',crossref.get('publisher',''))
    result=attempt('crossref',cr)
    if result:result['attempts']=errors;return result
    # Deposited resource URLs can identify the publisher's current platform.
    if crossref:
        u=crossref.get('resource',{}).get('primary',{}).get('URL','')
        if u.startswith('http://'):u='https://'+u[7:]
        if allowed(u) and up.urlparse(u).hostname!='doi.org':
            result=attempt('publisher-resource',lambda:publisher_html(request(u)[0],article,u))
            if result:result['attempts']=errors;return result
    def epmc():
        u='https://www.ebi.ac.uk/europepmc/webservices/rest/search?'+up.urlencode({'query':'DOI:'+doi,'format':'json','resultType':'core'})
        d,_=request(u,True)
        for row in d.get('resultList',{}).get('result',[]):
            if row.get('doi','').lower()==doi and matches_title(row.get('title'),article['title']):
                publisher=(crossref or {}).get('publisher') or row.get('journalInfo',{}).get('journal',{}).get('title','')
                return evidence(article,complete(row.get('abstractText'), allow_short=True),u,'europe-pmc',publisher)
        raise ValueError('no DOI/title matched complete Europe PMC abstract')
    result=attempt('europe-pmc',epmc)
    if result:result['attempts']=errors;return result
    def pubmed():
        base='https://eutils.ncbi.nlm.nih.gov/entrez/eutils/'
        d,_=request(base+'esearch.fcgi?'+up.urlencode({'db':'pubmed','term':doi+'[DOI]','retmode':'json'}),True)
        ids=d.get('esearchresult',{}).get('idlist',[])
        if not ids:raise ValueError('DOI not indexed in PubMed')
        xml,_=request(base+'efetch.fcgi?'+up.urlencode({'db':'pubmed','id':','.join(ids[:3]),'retmode':'xml'}))
        for row in ET.fromstring(xml).findall('.//PubmedArticle'):
            actual=[(n.text or '').lower() for n in row.findall('.//ArticleId[@IdType="doi"]')]
            title=''.join(row.find('.//ArticleTitle').itertext()) if row.find('.//ArticleTitle') is not None else ''
            if doi not in actual or not matches_title(title,article['title']):continue
            abstract=' '.join(''.join(n.itertext()) for n in row.findall('.//Abstract/AbstractText'))
            pmid=row.findtext('.//PMID');return evidence(article,complete(abstract, allow_short=True),'https://pubmed.ncbi.nlm.nih.gov/'+pmid+'/','pubmed',(crossref or {}).get('publisher','PubMed indexed journal'))
        raise ValueError('PubMed DOI/title mismatch')
    result=attempt('pubmed',pubmed)
    if result:result['attempts']=errors;return result
    def openalex():
        u='https://api.openalex.org/works/https://doi.org/'+up.quote(doi,safe='/')
        d,_=request(u,True)
        if d.get('doi','').lower()!='https://doi.org/'+doi or not matches_title(d.get('title'),article['title']):raise ValueError('OpenAlex DOI/title mismatch')
        words={pos:word for word,positions in (d.get('abstract_inverted_index') or {}).items() for pos in positions}
        if not words or sorted(words)!=list(range(max(words)+1)):raise ValueError('OpenAlex incomplete inverted abstract')
        return evidence(article,complete(' '.join(words[i] for i in range(max(words)+1)), allow_short=True),u,'openalex',(crossref or {}).get('publisher','OpenAlex matched journal'))
    result=attempt('openalex',openalex)
    if result:result['attempts']=errors;return result
    def semantic():
        u='https://api.semanticscholar.org/graph/v1/paper/DOI:'+up.quote(doi,safe='/')+'?fields=title,abstract,externalIds,openAccessPdf'
        d,_=request(u,True)
        if d.get('externalIds',{}).get('DOI','').lower()!=doi or not matches_title(d.get('title'),article['title']):raise ValueError('Semantic Scholar DOI/title mismatch')
        return evidence(article,complete(d.get('abstract'), allow_short=True),u,'semantic-scholar',(crossref or {}).get('publisher','Semantic Scholar matched journal'))
    result=attempt('semantic-scholar',semantic)
    if result:result['attempts']=errors;return result
    exc=ValueError('No verified complete abstract: '+'; '.join(x['source']+': '+x['reason'] for x in errors));exc.attempts=errors;raise exc
