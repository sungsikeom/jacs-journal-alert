// Read-only capability probe: standard headless Chrome, no challenge bypass.
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import {fileURLToPath} from "node:url";
import {chromium} from "playwright-core";
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
const configs={
  angew:{url:"https://onlinelibrary.wiley.com/action/doSearch?SeriesKey=15213773&startPage=0&sortBy=Earliest",prefix:"10.1002/anie."},
  jcc:{url:"https://onlinelibrary.wiley.com/action/doSearch?SeriesKey=1096987x&startPage=0&sortBy=Earliest",prefix:"10.1002/jcc."},
  science:{url:"https://www.science.org/toc/science/current",prefix:"10.1126/science."}
};
const keys=process.argv.slice(2);
if(!keys.length)keys.push(...Object.keys(configs));
if(keys.some(k=>!configs[k]))throw Error("Use angew, jcc, science or no arguments for all three.");
const chrome=path.join(process.env.ProgramFiles||"C:\\Program Files","Google","Chrome","Application","chrome.exe");
const results=[];
function targetUrl(key,url){
  const u=new URL(url), cfg=new URL(configs[key].url);
  return u.origin===cfg.origin&&(key==="science"?/^\/toc\/science\//.test(u.pathname):u.pathname===cfg.pathname&&u.searchParams.get("SeriesKey")===cfg.searchParams.get("SeriesKey"));
}
function parseDate(s){
  s=String(s||"").replace(/\s+/g," ").trim();
  const iso=s.match(/\b20\d{2}-\d{2}-\d{2}\b/);if(iso)return iso[0];
  const d=s.match(/\b(\d{1,2})\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(20\d{2})\b/i);
  const m=s.match(/\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})\b/i);
  const months="jan feb mar apr may jun jul aug sep oct nov dec".split(" ");
  const p=d?[d[3],months.indexOf(d[2].slice(0,3).toLowerCase())+1,d[1]]:m?[m[3],months.indexOf(m[1].slice(0,3).toLowerCase())+1,m[2]]:null;
  return p?p.map(x=>String(x).padStart(2,"0")).join("-"):null;
}
async function read(page,key){
  const raw=await page.evaluate(({key,prefix})=>{
    const clean=s=>String(s||"").replace(/\s+/g," ").trim();
    const doiOf=s=>{const v=String(s||"").toLowerCase().match(/10\.(?:1002|1126)\/[a-z0-9.]+/i)?.[0]||"";return v.startsWith(prefix)?v:"";};
    const section=key==="science"?[...document.querySelectorAll("section.toc__section")].find(s=>[...s.querySelectorAll("h5.to-section")].some(h=>clean(h.textContent).toLowerCase()==="research articles")):document;
    const cards=section?[...section.querySelectorAll(key==="science"?".card":".search__item, .item-container, article")].filter(c=>!c.closest(".card-related")):[];
    const rows=new Map();
    for(const c of cards){
      const anchors=[...c.querySelectorAll("a[href]")].filter(a=>!a.closest(".card-related"));
      const t=c.querySelector(key==="science"?".card-title a, h3 a, h4 a":"h2 a, h3 a, h4 a, .publication_title a, .sri-title a");
      const a=anchors.find(a=>doiOf(a.href));const doi=doiOf(t?.href)||doiOf(a?.href);
      if(!doi||rows.has(doi))continue;
      const title=clean(t?.textContent||a?.textContent);
      if(/^issue information$|^(?:inside |outside )?(?:front |back )?cover:|^frontispiece:/i.test(title))continue;
      const date=c.querySelector("time, .meta__epubDate, .sri-date");
      rows.set(doi,{doi,title,date:date?.getAttribute("datetime")||date?.textContent||c.textContent||""});
    }
    const prev=[...document.querySelectorAll("a[href]")].find(a=>/^\s*previous issue\s*$/i.test(a.textContent||""));
    const next=document.querySelector('a[rel="next"], a.pagination__btn--next');
    return {cards:cards.length,rows:[...rows.values()],previous:prev?.href||null,next:next?.href||null};
  },{key,prefix:configs[key].prefix});
  return {...raw,rows:raw.rows.map(r=>({doi:r.doi,title:r.title,published_date:parseDate(r.date)}))};
}
async function load(page,key,url){
  const res=await page.goto(url,{waitUntil:"domcontentloaded",timeout:60000});
  const status=res?.status();
  console.log(key+" HTTP "+status+" | "+page.url());
  if(!res?.ok())throw Error("HTTP "+status);
  if(!targetUrl(key,page.url()))throw Error("Unexpected destination "+page.url());
  let raw,last="",stable=0;
  for(let i=0;i<20;i++){
    const title=await page.title();
    if(/just a moment|access denied|security check|verify you are human|잠시만 기다리십시오/i.test(title))throw Error("Publisher access challenge: "+title);
    raw=await read(page,key);
    const valid=raw.rows.length&&raw.rows.every(r=>r.title&&r.title!==r.doi&&r.published_date);
    const sig=valid?JSON.stringify(raw.rows):"";
    stable=sig&&sig===last?stable+1:0;last=sig;
    if(stable>=2)return {url:page.url(),http:status,...raw};
    await page.waitForTimeout(1000);
  }
  throw Error("Unverified extraction: cards="+raw?.cards+", DOI="+raw?.rows.length+", valid date/title="+raw?.rows.filter(r=>r.title&&r.published_date).length);
}
for(const key of keys){
  const profile=await fs.mkdtemp(path.join(os.tmpdir(),"journal-headless-probe-"));
  let context;
  const result={journal:key,pages:[],status:"FAILED"};
  try{
    console.log("===== "+key+" =====");
    context=await chromium.launchPersistentContext(profile,{executablePath:chrome,headless:true,viewport:{width:1400,height:1000}});
    const page=context.pages()[0]||await context.newPage();
    const first=await load(page,key,configs[key].url);result.pages.push(first);
    let next;
    if(key==="science")next=first.previous;
    else{
      const u=new URL(first.url);u.searchParams.set("startPage","1");next=u.toString();
    }
    if(!next||!targetUrl(key,next))throw Error("Next result page or previous issue unavailable.");
    await page.waitForTimeout(3000);
    const second=await load(page,key,next);result.pages.push(second);
    const known=new Set(first.rows.map(r=>r.doi));
    const distinct=second.rows.filter(r=>!known.has(r.doi)).length;
    if(!distinct)throw Error("Second page repeats first-page DOI set.");
    if(key!=="science"&&new URL(second.url).searchParams.get("startPage")!=="1")throw Error("Wiley second-page redirect.");
    if(key==="science"&&first.url===second.url)throw Error("Science issue did not change.");
    result.status="TWO_PAGE_PROBE_PASS";
    console.log(key+" PASS: page1="+first.rows.length+", page2="+second.rows.length+", distinct second="+distinct);
  }catch(e){result.error=e.message;console.warn(key+" FAILED: "+e.message);}
  finally{
    if(context)await context.close().catch(()=>{});
    await fs.rm(profile,{recursive:true,force:true}).catch(()=>{});
    results.push(result);
  }
}
await fs.mkdir(path.join(root,"diagnostics"),{recursive:true});
const output=path.join(root,"diagnostics","remaining-headless-probe-"+Date.now()+".json");
await fs.writeFile(output,JSON.stringify(results,null,2)+"\n","utf8");
console.table(results.map(r=>({journal:r.journal,status:r.status,page1:r.pages[0]?.rows.length||0,page2:r.pages[1]?.rows.length||0,error:r.error||""})));
console.log("REPORT: "+output);
console.log("READ-ONLY: inventories and collection modes unchanged. Two-page pass is not full collection certification.");
if(results.some(r=>r.status!=="TWO_PAGE_PROBE_PASS"))process.exitCode=1;
