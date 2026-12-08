// Standalone read-only pilot for new Nature research and review journals.
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import {chromium} from "playwright-core";
import {fileURLToPath} from "node:url";
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
const config={
 nrm:{name:"Nature Reviews Molecular Cell Biology",prefix:"s41580-",kind:"reviews-and-analysis",type:"review-article"},
 natrevmats:{name:"Nature Reviews Materials",prefix:"s41578-",kind:"reviews-and-analysis",type:"review-article"},
 nenergy:{name:"Nature Energy",prefix:"s41560-",kind:"research-articles",type:null},
 natrevchem:{name:"Nature Reviews Chemistry",prefix:"s41570-",kind:"reviews-and-analysis",type:"review-article"}
};
const keys=process.argv.slice(2);
if(!keys.length||keys.some(k=>!config[k]))throw Error("Specify one or more verified Nature journal slugs: "+Object.keys(config).join(", "));
const year=String(new Date().getFullYear());
const report={mode:"read-only two-page pilot",year,results:[]};
const dir=path.join(root,"diagnostics");await fs.mkdir(dir,{recursive:true});
const output=path.join(dir,"nature-expansion-pilot-"+Date.now()+".json");
const profile=await fs.mkdtemp(path.join(os.tmpdir(),"journal-expansion-"));
const ctx=await chromium.launchPersistentContext(profile,{headless:true,executablePath:path.join(process.env.ProgramFiles||"C:\\Program Files","Google","Chrome","Application","chrome.exe")});
try{
 const page=ctx.pages()[0]||await ctx.newPage();
 for(const key of keys){
  const c=config[key],result={key,journal:c.name,type:c.type||"all research article types",pages:[],status:"failed"};
  report.results.push(result);
  try{
   const seen=new Set();
   for(let n=1;n<=2;n++){
    const url=new URL("https://www.nature.com/"+key+"/"+c.kind);
    url.searchParams.set("year",year);url.searchParams.set("sort","PubDate");url.searchParams.set("page",String(n));if(c.type)url.searchParams.set("type",c.type);
    const response=await page.goto(url.href,{waitUntil:"domcontentloaded",timeout:45000});
    if(!response?.ok())throw Error("HTTP "+response?.status());
    const actual=new URL(page.url());if(actual.origin!==url.origin||actual.pathname!==url.pathname||actual.searchParams.get("year")!==year||Number(actual.searchParams.get("page")||"1")!==n||(c.type&&actual.searchParams.get("type")!==c.type))throw Error("Unexpected redirect");
    const cards=page.locator("li.app-article-list-row__item");await cards.first().waitFor({state:"attached",timeout:30000});
    const rows=await cards.evaluateAll((items,prefix)=>items.map(item=>{
     const a=[...item.querySelectorAll('a[href*="/articles/"]')].find(a=>new URL(a.href).pathname.startsWith("/articles/"+prefix));
     const t=item.querySelector("time");return {doi:a?"10.1038/"+new URL(a.href).pathname.split("/").pop():null,title:a?.textContent?.trim(),date:t?.getAttribute("datetime")||t?.textContent?.trim(),type:item.querySelector(".c-meta__type")?.textContent?.trim()||null};
    }),c.prefix);
    const body=await page.locator("body").innerText();
    const count=Number((body.match(new RegExp("\\b"+year+"\\s*\\(([\\d,]+)\\)"))?.[1]||"").replace(/,/g,""));
    if(!count||rows.length!==Math.min(20,count-(n-1)*20))throw Error("Card count mismatch: "+rows.length+" vs total "+count);
    for(const r of rows){if(!r.doi||!r.title||!r.date||!r.date.includes(year)||seen.has(r.doi))throw Error("Invalid or duplicate card");seen.add(r.doi);}
    result.pages.push({url:url.href,official_total:count,rows});
    if(count<=20)break;
    await page.waitForTimeout(3000);
   }
   result.status="pilot_pass";console.log(c.name+" | "+seen.size+" validated cards | annual total "+result.pages[0].official_total);
  }catch(e){result.error=e.message;console.warn(c.name+": "+e.message);}
  await fs.writeFile(output,JSON.stringify(report,null,2)+"\n");
 }
}finally{await ctx.close();await fs.rm(profile,{recursive:true,force:true});}
console.log("READ ONLY: "+output);
if(report.results.some(x=>x.status!=="pilot_pass"))process.exitCode=1;
