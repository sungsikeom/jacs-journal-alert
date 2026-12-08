// Read-only RSC publisher layout probe. Never writes an article inventory.
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import {fileURLToPath} from "node:url";
import {chromium} from "playwright-core";

const ROOT=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
const visible=process.argv.includes("--visible");
const start="https://pubs.rsc.org/sc/latest-articles";
const profile=await fs.mkdtemp(path.join(os.tmpdir(),"journal-rsc-probe-"));
const report={mode:visible?"visible":"headless",started_at:new Date().toISOString(),pages:[]};
const chrome=path.join(process.env.ProgramFiles||"C:\\Program Files","Google","Chrome","Application","chrome.exe");
let context;
function isRsc(url){try{return new URL(url).origin==="https://pubs.rsc.org";}catch{return false;}}
async function inspect(page,url,kind){
  const response=await page.goto(url,{waitUntil:"domcontentloaded",timeout:60000});
  await page.waitForTimeout(3000);
  const data=await page.evaluate(()=>{
    const clean=x=>String(x||"").replace(/\s+/g," ").trim();
    const doiOf=s=>{
      const m=String(s||"").match(/(?:10\.1039\/|\/sc\/|\/)([a-z]\dsc\d+[a-z])(?=[/?#\s]|$)/i);
      return m?"10.1039/"+m[1].toLowerCase():"";
    };
    const all=[...document.querySelectorAll("a[href]")];
    const rows=new Map();
    for(const a of all){
      const doi=doiOf(a.href);
      if(!doi)continue;
      const title=a.closest("h1,h2,h3,h4,h5")||a.querySelector("h1,h2,h3,h4,h5");
      let item=a.closest(".sr-list,.al-article-items,.article-item,.issue-item,article,li");
      if(!item)item=a.parentElement;
      let p=item;
      for(let i=0;p&&i<5;i++,p=p.parentElement){
        const t=clean(p.innerText);
        if(t.length>50&&t.length<1600&&/published|open access|edge article|review article|perspective/i.test(t)){item=p;break;}
      }
      const text=clean(item?.innerText);
      const dates=[...(item?.querySelectorAll("time,[class*='date']")||[])].slice(0,6).map(e=>({text:clean(e.innerText),datetime:e.getAttribute("datetime"),class:e.className}));
      const row={doi,href:a.href,title:clean(title?.innerText||a.innerText),container:item?.className||"",dates,text:text.slice(0,650)};
      const old=rows.get(doi);
      if(!old||row.title.length>old.title.length)rows.set(doi,row);
    }
    const navigation=all.filter(a=>{
      const t=clean(a.innerText);
      return a.rel==="next"||/next|advance articles|latest articles|all issues|published issues|current issue|search results/i.test(t)||/\/sc\/issue\/|\/sc\/search-results/i.test(a.href)||/page=/.test(a.href);
    }).map(a=>({text:clean(a.innerText).slice(0,100),href:a.href,rel:a.rel,class:a.className})).slice(0,80);
    const meta=[...document.querySelectorAll("meta[name],meta[property]")].filter(e=>/citation_|publication|published|datePublished/i.test(e.name||e.getAttribute("property")||"")).map(e=>({name:e.name||e.getAttribute("property"),content:e.content})).slice(0,60);
    const labels=[...document.querySelectorAll("time,[class*='date'],[class*='pagination']")].map(e=>clean(e.innerText)).filter(t=>t&&t.length<120).slice(0,40);
    const body=clean(document.body?.innerText);
    return {title:document.title,body_start:body.slice(0,1400),rows:[...rows.values()],navigation,meta,labels,challenge:/checking your browser|verify you are human|security check|just a moment|access denied/i.test(document.title+" "+body.slice(0,500))};
  });
  const result={kind,url:page.url(),status:response?.status(),...data};
  report.pages.push(result);
  console.log(kind+": HTTP "+result.status+" | DOI="+result.rows.length+" | "+result.url);
  console.log("TITLE: "+result.title);
  if(result.challenge||!response?.ok())throw Error("RSC access not verified. No inventory changes.");
  if(!isRsc(result.url))throw Error("Unexpected publisher redirect.");
  return result;
}
try{
  context=await chromium.launchPersistentContext(profile,{executablePath:chrome,headless:!visible,viewport:{width:1400,height:1000}});
  const page=context.pages()[0]||await context.newPage();
  const latest=await inspect(page,start,"LATEST");
  for(const row of latest.rows.slice(0,3))console.log("SAMPLE "+row.doi+" | "+row.title+" | "+JSON.stringify(row.dates));
  const nav=latest.navigation.filter(x=>isRsc(x.href));
  for(const link of nav.slice(0,15))console.log("NAV "+link.text+" | "+link.href);
  const issue=nav.find(x=>/\/sc\/issue\/\d+\/\d+/i.test(x.href));
  const advance=nav.find(x=>/advance articles/i.test(x.text)&&x.href!==latest.url);
  if(advance){await page.waitForTimeout(3000);await inspect(page,advance.href,"ADVANCE");}
  if(issue){await page.waitForTimeout(3000);await inspect(page,issue.href,"ISSUE");}
  const article=latest.rows.find(x=>isRsc(x.href)&&!/\.pdf(?:[?#]|$)|\/articlepdf\//i.test(x.href));
  if(article){await page.waitForTimeout(3000);const detail=await inspect(page,article.href,"ARTICLE");console.log("ARTICLE METADATA "+JSON.stringify(detail.meta.filter(x=>/date|doi|title/i.test(x.name))));}
  report.status="probe-complete; collection rules not yet certified";
}catch(e){
  report.status="probe-failed";
  report.error=e.message;
  console.error(e.message);
  process.exitCode=1;
}finally{
  if(context)await context.close();
  await fs.mkdir(path.join(ROOT,"diagnostics"),{recursive:true});
  const output=path.join(ROOT,"diagnostics","rsc-layout-probe-"+Date.now()+".json");
  await fs.writeFile(output,JSON.stringify(report,null,2)+"\n","utf8");
  console.log("REPORT: "+output);
  console.log("READ-ONLY: article inventory unchanged.");
  await fs.rm(profile,{recursive:true,force:true}).catch(()=>{});
}
