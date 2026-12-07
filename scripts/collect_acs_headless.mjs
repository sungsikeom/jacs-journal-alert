import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import process from "node:process";
import {fileURLToPath} from "node:url";
import {chromium} from "playwright-core";
import "../extension/stop-policy.js";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const configs = {
  acs: {slug:"jacsat",journal:"1000059",site:"1000113",prefix:"10.1021/jacs.",file:"acs_articles.json",cutoff:"2025-01-01"},
  jctc: {slug:"jctcce",journal:"1000064",site:"1000123",prefix:"10.1021/acs.jctc.",file:"jctc_articles.json"},
  jcim: {slug:"jcisd8",journal:"1000088",site:"1000171",prefix:"10.1021/acs.jcim.",file:"jcim_articles.json"},
  jpcl: {slug:"jpclcd",prefix:"10.1021/acs.jpclett.",file:"jpcl_articles.json"}
};
const key=process.argv[2], cfg=configs[key];
if(!cfg) throw Error("Use acs, jctc, jcim, or jpcl.");
const merge=process.argv.includes("--merge");
const probe=process.argv.includes("--probe");
if(probe && merge) throw Error("Probe is read-only.");
const output=path.join(ROOT,"data",cfg.file);
const cutoff=cfg.cutoff || "2026-01-01";

function parseDate(text) {
  text=String(text||"").replace(/\s+/g," ").trim();
  const iso=text.match(/\b20\d{2}-\d{2}-\d{2}\b/);
  if(iso)return iso[0];
  const month={jan:1,feb:2,mar:3,apr:4,may:5,jun:6,jul:7,aug:8,sep:9,oct:10,nov:11,dec:12};
  const m=text.match(/\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})\b/i);
  const d=text.match(/\b(\d{1,2})\s+(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s+(20\d{2})\b/i);
  const parts=m?[m[3],month[m[1].slice(0,3).toLowerCase()],m[2]]:d?[d[3],month[d[2].slice(0,3).toLowerCase()],d[1]]:null;
  return parts?parts.map(x=>String(x).padStart(2,"0")).join("-"):null;
}
function searchUrl(n){
  const u=new URL("https://pubs.acs.org/"+cfg.slug+"/search-results");
  u.searchParams.set("sort","Date - Newest First");
  u.searchParams.set("f_ContentType","Journal Articles");
  u.searchParams.set("qb",'{"q":""}');
  u.searchParams.set("page",String(n));
  if(cfg.journal)u.searchParams.set("f_JournalID",cfg.journal);
  if(cfg.site)u.searchParams.set("fl_SiteID",cfg.site);
  return u;
}
async function readPage(page){
  return page.evaluate(({prefix})=>{
    const cards=[...document.querySelectorAll(".sr-list")];
    const rows=[], unresolved=[];
    const doiOf=value=>{
      const match=String(value||"").toLowerCase().match(/10\.1021\/(?:jacs|acs\.(?:jctc|jcim|jpclett))\.[a-z0-9]+/i);
      return match?.[0]||"";
    };
    for(const card of cards){
      const titleNode=card.querySelector(".sri-title h4 a, .sri-title a, h2 a, h3 a, h4 a, h5 a");
      const dateNode=card.querySelector(".sri-date.al-pub-date, .sri-date");
      const anchors=[...card.querySelectorAll('a[href*="/doi/"], a[href*="doi.org/"]')];
      const nodes=[card,...card.querySelectorAll("[data-doi]")];
      const candidates=[titleNode?.href,...anchors.map(a=>a.href),...nodes.map(n=>n.getAttribute("data-doi"))].map(doiOf);
      const doi=candidates.find(d=>d.startsWith(prefix));
      const title=String(titleNode?.textContent||"").replace(/\s+/g," ").trim();
      const date=String(dateNode?.textContent||"").trim();
      if(doi && title && date) rows.push({doi,title,date});
      else unresolved.push({title,doi:doi||null,otherJournal:candidates.some(Boolean),text:String(card.textContent||"").trim().slice(0,160)});
    }
    const body=document.body?.innerText||"";
    const range=body.match(/\b([\d,]+)\s*[-–]\s*([\d,]+)\s+of\s+([\d,]+)\b/i);
    const counts=range?range.slice(1).map(x=>Number(x.replaceAll(",",""))):null;
    return {rows,unresolved,cards:cards.length,counts};
  },{prefix:cfg.prefix});
}
async function load(page,n){
  const response=await page.goto(searchUrl(n).toString(),{waitUntil:"domcontentloaded",timeout:60000});
  if(!response||!response.ok())throw Error("ACS HTTP "+response?.status()+"; headless not verified.");
  const current=new URL(page.url());
  if(current.origin!=="https://pubs.acs.org"||current.pathname!==searchUrl(n).pathname||current.searchParams.get("f_ContentType")!=="Journal Articles"||Number(current.searchParams.get("page")||"1")!==n)throw Error("ACS search filter or page changed: "+page.url());
  let last="", streak=0, raw;
  for(let attempt=0;attempt<20;attempt++){
    raw=await readPage(page);
    const rows=raw.rows.map(r=>({doi:r.doi,title:r.title,published_date:parseDate(r.date),url:"https://doi.org/"+r.doi}));
    const unique=new Set(rows.map(r=>r.doi));
    const count=raw.counts?raw.counts[1]-raw.counts[0]+1:null;
    const good=rows.length>0 && unique.size===rows.length && rows.every(r=>r.published_date) && raw.unresolved.length===0 && count===rows.length && raw.counts[0]===(n-1)*20+1;
    const signature=good?JSON.stringify(rows):"";
    streak=signature&&signature===last?streak+1:0;last=signature;
    if(streak>=2)return {rows,total:raw.counts[2]};
    await page.waitForTimeout(1000);
  }
  throw Error("Unverified ACS page "+n+": cards="+raw?.cards+", rows="+raw?.rows.length+", range="+JSON.stringify(raw?.counts)+", unresolved="+JSON.stringify(raw?.unresolved?.slice(0,3)));
}
async function main(){
  const raw=await fs.readFile(output,"utf8");
  const previous=JSON.parse(raw);
  if(!Array.isArray(previous.articles)||!previous.articles.length)throw Error("Missing baseline.");
  const known=new Map(previous.articles.map(a=>[String(a.doi).toLowerCase(),a]));
  const baseline=new Set(known.keys());
  const boundary=[previous.collected_at,process.env.JOURNAL_RECHECK_SINCE].filter(Boolean).map(x=>String(x).slice(0,10)).sort()[0];
  const state={last_success_date:boundary};
  const profile=await fs.mkdtemp(path.join(os.tmpdir(),"journal-pulse-acs-"));
  let context;
  try{
    context=await chromium.launchPersistentContext(profile,{channel:"chrome",headless:true,viewport:{width:1400,height:1000}});
    const page=context.pages()[0]||await context.newPage();
    let complete=false, reason="",total;
    const found=new Map();
    console.log("ACS HEADLESS "+key+" | boundary="+boundary+" | "+(merge?"merge":"read-only"));
    for(let n=1;n<=1000;n++){
      const data=await load(page,n);
      if(n===1)total=data.total;
      else if(data.total!==total)throw Error("Official result count changed during scan.");
      const decision=JournalStopPolicy.advance(state,data.rows,baseline,cutoff);
      if(decision.orderWarning)throw Error("Search results not ordered newest first.");
      for(const row of data.rows)if(row.published_date>=cutoff&&!baseline.has(row.doi))found.set(row.doi,row);
      console.log("Page "+n+" | rows="+data.rows.length+" | newest="+decision.newest+" | new="+decision.fresh+" | zero_streak="+decision.streak);
      if(probe){console.log("PROBE_OK: first page validated; inventory unchanged.");return;}
      if(decision.stop||decision.cutoff||n===Math.ceil(total/20)){
        complete=true;reason=decision.stop?"date-plus-3-pages":decision.cutoff?"cutoff":"verified-last-page";break;
      }
      await page.waitForTimeout(3500);
    }
    if(!complete)throw Error("Page limit reached before verification.");
    for(const row of found.values())console.log("MISSING "+row.published_date+" "+row.doi+" "+row.title);
    console.log("AUDIT: reason="+reason+", existing="+known.size+", missing="+found.size);
    if(merge){
      if(await fs.readFile(output,"utf8")!==raw)throw Error("Inventory changed during scan.");
      for(const row of found.values())known.set(row.doi,row);
      const articles=[...known.values()].sort((a,b)=>b.published_date.localeCompare(a.published_date)||b.doi.localeCompare(a.doi));
      const payload={...previous,source:"ACS official search results (headless)",collected_at:new Date().toISOString(),collection_mode:reason,article_count:articles.length,articles};
      const tmp=output+".headless.tmp";
      await fs.writeFile(tmp,JSON.stringify(payload,null,2)+"\n","utf8");
      await fs.rename(tmp,output);
      console.log("MERGED "+articles.length);
    }else console.log("READ-ONLY: inventory unchanged.");
  }finally{
    try{if(context)await context.close();}finally{await fs.rm(profile,{recursive:true,force:true}).catch(()=>{});}
  }
}
main().catch(e=>{console.error("FAILED: "+e.message);process.exitCode=1;});
