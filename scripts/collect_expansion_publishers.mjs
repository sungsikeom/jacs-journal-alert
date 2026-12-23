import fs from "node:fs/promises";
import path from "node:path";
import {chromium} from "playwright-core";

const YEAR = "2026";
const root = path.resolve(import.meta.dirname, "..");
const target = path.join(root, "data/expansion_publisher_articles.json");
const catalog = JSON.parse(await fs.readFile(path.join(root,"data/expansion_journals.json"),"utf8"));
const journals = new Map(catalog.map(journal=>[journal.key,journal]));
const nature = {
  "nature-reviews-materials":["natrevmats","s41578"], "nature-energy":["nenergy","s41560"],
  "nature-reviews-chemistry":["natrevchem","s41570"], "nature-catalysis":["natcatal","s41929"],
  "nature-reviews-physics":["natrevphys","s42254"], "nature-electronics":["natelectron","s41928"],
  "nature-photonics":["nphoton","s41566"], "nature-materials":["nmat","s41563"],
  "nature-nanotechnology":["nnano","s41565"], "nature-chemical-engineering":["natchemeng","s44286"],
  "nature-computational-science":["natcomputsci","s43588"]
};
const springer = {
  "nano-micro-letters":["40820","s40820"], "electrochemical-energy-reviews":["41918","s41918"], "elight":["43593","s43593"]
};
const feeds = {
  "advanced-materials":["https://onlinelibrary.wiley.com/feed/15214095/most-recent",/^10\.1002\/adma\./],
  "chemical-reviews":["https://pubs.acs.org/rss/chreay/asap.xml",/^10\.1021\/acs\.chemrev\./],
  "advances-in-optics-and-photonics":["https://opg.optica.org/rss/aop_feed.xml",/^10\.1364\/aop\./],
  "acm-computing-surveys":["https://dl.acm.org/action/showFeed?type=etoc&feed=rss&jc=csur",/^10\.1145\/\d+$/],
};
const allowedTypes = /^(article|review(?: article| paper)?|research article|original(?: research)?(?: article| paper)?|perspective|analysis|brief communication|letter|communication|resource|research brief|tutorial|colloquium)$/i;
const excludedTitle = /^(?:author correction|publisher correction|correction|corrigendum|erratum|retraction|editorial|issue information)(?:\s*[:.–—-]|$)/i;
const keys = Object.keys(nature).concat(Object.keys(springer),["reviews-of-modern-physics"],Object.keys(feeds));
const requested = process.argv.slice(2).filter(value=>!value.startsWith("--"));
if (requested.some(key=>!keys.includes(key))) throw Error("Unknown official expansion journal");
const selected = requested.length ? requested : keys;
const merge = process.argv.includes("--merge");
const full = process.argv.includes("--full");
const today = new Date(Date.now()+9*3600000).toISOString().slice(0,10);
const end = today < YEAR+"-12-31" ? today : YEAR+"-12-31";
const old = await fs.readFile(target,"utf8").then(JSON.parse).catch(error=>{
  if(error.code==="ENOENT") return {scope_start:YEAR+"-01-01",journals:{},coverage:{}};
  throw error;
});
if(old.scope_start!==YEAR+"-01-01") throw Error("Unexpected saved scope");
const browser = await chromium.launch({channel:"chrome",headless:true});
const reports = {};
const additions = {};
let pending = selected.slice();

const pause = ms=>new Promise(resolve=>setTimeout(resolve,ms));
function isoDate(raw) {
  if (!raw) return null;
  if (/^\d{4}-\d\d-\d\d/.test(raw)) return raw.slice(0,10);
  const ms=Date.parse(raw.replace(/^Published\s+/i,""));
  return Number.isNaN(ms)?null:new Date(ms).toISOString().slice(0,10);
}
function signature(cards) {
  return cards.map(card=>card.doi+":"+card.date).sort().join("|");
}
async function load(page,url) {
  const response=await page.goto(url,{waitUntil:"domcontentloaded",timeout:20000});
  if(!response?.ok()) throw Error("HTTP "+response?.status()+" "+url);
  const current=new URL(page.url()), intended=new URL(url);
  if(current.origin!==intended.origin || current.pathname!==intended.pathname || /challenge|just a moment|captcha/i.test(await page.title())) {
    throw Error("Publisher access interstitial or unexpected redirect");
  }
  for(const key of ["year","page"]) if(intended.searchParams.has(key) && current.searchParams.get(key)!==intended.searchParams.get(key)) throw Error("Publisher changed "+key);
}
function prepareRow(row,key) {
  const journal=journals.get(key);
  return {doi:row.doi,title:row.title,journal:journal.name,journal_short:journal.short_name,published_date:row.date,url:"https://doi.org/"+row.doi,sources:["publisher-expansion"],...(row.type ? {article_type:row.type} : {})};
}
async function readPage(page,key,n) {
  const kind = nature[key]?"nature":springer[key]?"springer":"aps";
  let url;
  if(kind==="nature"){
    url=new URL("https://www.nature.com/"+nature[key][0]+"/articles");
    url.search=new URLSearchParams({searchType:"journalSearch",sort:"PubDate",year:YEAR,page:String(n)});
  }else if(kind==="springer"){
    url=new URL("https://link.springer.com/journal/"+springer[key][0]+"/articles");
    url.search=new URLSearchParams({filterOpenAccess:"false",page:String(n)});
  }else{
    url=new URL("https://journals.aps.org/rmp/recent");
    url.searchParams.set("page",String(n));
  }
  await load(page,url.href);
  const selector = kind==="nature"?"li.app-article-list-row__item":kind==="springer"?".app-card-open":"main h2.title a[href*='/rmp/abstract/10.1103/']";
  await page.locator(selector).first().waitFor({state:"attached",timeout:5000});
  const snapshot=()=>page.locator(selector).evaluateAll((nodes,kind)=>({
    body:(document.querySelector("main")??document.body).innerText.slice(0,1100),
    rows:nodes.map(card=>{
      const a = kind==="aps" ? card : card.querySelector('h3 a[href*="/article"],h2 a[href*="/article"],a[href*="/article"]');
      const href=a?.href??"";
      let dateText, type;
      if(kind==="aps"){
        let parent=a;
        for(let i=0;parent&&i<6;i++,parent=parent.parentElement){
          const match=parent.innerText.match(/Published\s+(\d{1,2}\s+[A-Za-z]+,?\s+\d{4})/);
          if(match){dateText=match[1];break;}
        }
        type="Review";
      }else{
        const time=card.querySelector("time");
        const datePattern=/\b\d{1,2}\s+[A-Za-z]{3,9}\.?\s+20\d\d\b/;
        dateText=time?.getAttribute("datetime")||time?.innerText||card.innerText.match(datePattern)?.[0];
        type=card.querySelector(".c-meta__type")?.innerText.trim() || [...card.querySelectorAll('li,span')].map(x=>x.innerText.trim()).find(x=>/^(Article|Review|OriginalPaper|Original Article|Review Article|Correction|Editorial|Brief Communication|Perspective|Research Article)$/i.test(x));
      }
      return {href,title:a?.textContent.replace(/\s+/g," ").trim(),dateText,type};
    })
  }),kind);
  const raw=await snapshot();
  const rows=raw.rows.map(item=>{
    const slug=item.href.match(/\/articles\/([^/?#]+)/)?.[1];
    const doi=(kind==="nature"&&slug?"10.1038/"+slug:item.href.match(/\/(10\.(?:1007|1186|1103)\/[^?#]+)/i)?.[1]??"").toLowerCase();
    const prefix=kind==="nature"?"10.1038/"+nature[key][1]+"-":kind==="springer"?(key==="elight"?"10.1186/":"10.1007/")+springer[key][1]+"-":"10.1103/";
    const date=isoDate(item.dateText);
    if(!doi.startsWith(prefix)||!item.title||!date) throw Error("Unverified DOI, title or date on publisher page "+n);
    return {doi,date,title:item.title,type:item.type?.replace("OriginalPaper","Original Paper")};
  });
  const displayed=kind==="nature"?raw.body.match(/\b2026\s*\(([\d,]+)\)/)?.[1]:kind==="springer"?raw.body.match(/\bof\s+([\d,]+)\s+articles\b/i)?.[1]:raw.body.match(/\bof\s+([\d,]+)\s+Results\b/i)?.[1];
  const total=Number(displayed?.replaceAll(",",""));
  const size=kind==="springer"?50:20;
  if(!Number.isInteger(total)||total<1||rows.length!==Math.min(size,total-(n-1)*size)||new Set(rows.map(row=>row.doi)).size!==rows.length) throw Error("Publisher card count mismatch on page "+n+" ("+rows.length+" / "+total+")");
  if(kind==="nature"&&rows.some(row=>!row.date.startsWith(YEAR+"-")||!row.type)) throw Error("Nature year or article type scope mismatch");
  return {rows,total,size};
}
async function readFeed(page,key) {
  const [url,prefix]=feeds[key];
  const response=await page.goto(url,{waitUntil:"domcontentloaded",timeout:15000});
  if(!response?.ok()) throw Error("Publisher feed HTTP "+response?.status());
  if(new URL(page.url()).hostname!==new URL(url).hostname) throw Error("Publisher feed redirected");
  const sampled=await page.evaluate(raw=>{
    const doc=new DOMParser().parseFromString(raw,"text/xml");
    if(doc.querySelector("parsererror")) throw Error("Invalid publisher feed XML");
    return [...doc.querySelectorAll("item,entry")].map(node=>{
      const read=(name)=>[...node.children].find(child=>child.localName===name)?.textContent?.trim();
      const linked=[...node.children].find(child=>child.localName==="link");
      return {
        identifiers:[read("doi"),read("identifier"),read("guid"),read("id"),linked?.getAttribute("href"),linked?.textContent],
        title:read("title"),date:read("pubDate")||read("published")||read("date"),type:read("type")
      };
    });
  },await response.text());
  const records=new Map();
  let validated=0;
  for(const item of sampled){
    const doi=item.identifiers.flatMap(value=>value?.toLowerCase().match(/10\.\d{4,9}\/[a-z0-9._-]+/g)??[]).find(value=>prefix.test(value));
    if(!doi||!item.title) continue;
    const date=isoDate(item.date);
    if(!date) throw Error("Missing date for publisher DOI "+doi);
    validated++;
    if(date.startsWith(YEAR+"-")&&date<=end&&!excludedTitle.test(item.title)) records.set(doi,prepareRow({...item,doi,date},key));
  }
  if(!validated) throw Error("No dated DOI found in publisher feed");
  return {rows:[...records.values()],coverage:"recent publisher feed",pages:1};
}
async function collect(page,key) {
  if(feeds[key]) return readFeed(page,key);
  const first=await readPage(page,key,1);
  const seen=new Set(), records=new Map();
  const baseline=new Set((old.journals[key]??[]).map(row=>row.doi));
  const canStop=!full && baseline.size && old.coverage[key]?.annual_verified;
  let n=1,clean=0,complete=false,finished=false;
  for(;n<=Math.ceil(first.total/first.size)&&n<=100;n++){
    const current=n===1?first:await readPage(page,key,n);
    if(current.total!==first.total) throw Error("Publisher changed its total while paginating");
    let fresh=0, older=0;
    for(const row of current.rows){
      if(seen.has(row.doi)) throw Error("Repeated DOI across publisher pages");
      seen.add(row.doi);
      if(row.date<YEAR+"-01-01") older++;
      if(row.date<YEAR+"-01-01"||row.date>end||excludedTitle.test(row.title)) continue;
      if(nature[key]&&!allowedTypes.test(row.type)) continue;
      if(springer[key]&&row.type&&!allowedTypes.test(row.type)) continue;
      records.set(row.doi,prepareRow(row,key));
      if(!baseline.has(row.doi)) fresh++;
    }
    clean=fresh?0:clean+1;
    if(n===Math.ceil(first.total/first.size)||(!nature[key]&&older===current.rows.length)){
      complete=true;finished=true;break;
    }
    if(canStop&&clean>=4){finished=true;break;}
    await pause(200);
  }
  if(!finished) throw Error("Publisher pagination exceeded the safety limit");
  const lastHead=await readPage(page,key,1);
  if(lastHead.total!==first.total||signature(lastHead.rows)!==signature(first.rows)) throw Error("Publisher first page changed during the run");
  if(!records.size) throw Error("No eligible dated publisher articles");
  return {rows:[...records.values()],coverage:complete?"2026 publisher archive scan":"publisher overlap check",pages:n,annual_verified:complete||Boolean(old.coverage[key]?.annual_verified),official_total:first.total};
}
try{
  await Promise.all(Array.from({length:Math.min(3,selected.length)},async()=>{
    const page=await browser.newPage();
    while(pending.length){
      const key=pending.shift();
      let failure;
      for(let attempt=0;attempt<2;attempt++) {
        try {
          const result=await collect(page,key);
          const {rows,...evidence}=result;
          additions[key]=rows;
          reports[key]={status:"verified",...evidence,count:rows.length};
          console.log(key+": "+rows.length+" DOI(s), "+evidence.coverage+", "+evidence.pages+" pages");
          break;
        }catch(error){failure=error;if(attempt===0&&!/HTTP 403|CAPTCHA|interstitial/i.test(error.message)){await pause(1000);continue;}break;}
      }
      if(!reports[key]){
        reports[key]={status:"failed",reason:failure.message};
        console.warn(key+": "+failure.message);
      }
    }
    await page.close();
  }));
}finally{await browser.close();}
const now=new Date().toISOString();
await fs.mkdir(path.join(root,"diagnostics"),{recursive:true});
await fs.writeFile(path.join(root,"diagnostics","expansion-publisher-"+Date.now()+".json"),JSON.stringify({checked_at:now,reports},null,2)+"\n");
if(merge && Object.keys(additions).length){
  const result={...old,journals:{...old.journals},coverage:{...old.coverage},scope_end:end};
  for(const [key,rows] of Object.entries(additions)){
    const ids=new Map((old.journals[key]??[]).map(row=>[row.doi,row]));
    for(const row of rows) ids.set(row.doi,row);
    result.journals[key]=[...ids.values()].sort((a,b)=>b.published_date.localeCompare(a.published_date)||a.doi.localeCompare(b.doi));
    result.coverage[key]={...reports[key],checked_at:now};
  }
  const tmp=target+".tmp";
  const handle=await fs.open(tmp,"w");
  try{await handle.writeFile(JSON.stringify(result)+"\n");await handle.sync();}finally{await handle.close();}
  await fs.rename(tmp,target);
}
if(Object.values(reports).some(report=>report.status==="failed"))process.exitCode=1;
