// Read-only publisher candidate audit, not a complete publication-date audit.
import fs from "node:fs/promises";
import {mergeRscAudit} from "./merge_rsc_audit.mjs";
const applyMerge=process.argv.includes("--merge");
import path from "node:path";
import http from "node:http";
import {createHash, randomUUID} from "node:crypto";
import {spawn} from "node:child_process";
import {fileURLToPath} from "node:url";
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
const inventory=JSON.parse(await fs.readFile(path.join(root,"data","chemical_science_articles.json"),"utf8"));
const known=new Map(inventory.articles.map(a=>[String(a.doi).toLowerCase(),a]));
const boundary=[inventory.collected_at,process.env.JOURNAL_RECHECK_SINCE].filter(Boolean).map(x=>String(x).slice(0,10)).sort()[0];
if(!/^\d{4}-\d{2}-\d{2}$/.test(boundary||""))throw Error("Missing audit boundary");
const start="https://pubs.rsc.org/sc/latest-articles",browse="https://pubs.rsc.org/sc/issue/browse-by-year";
const issueArg=process.argv.find(a=>a.startsWith("--start-issue="))?.split("=")[1];
if(issueArg&&!/^\d+\/\d+$/.test(issueArg))throw Error("Use --start-issue=VOLUME/ISSUE");
const explicitIssue=issueArg?"https://pubs.rsc.org/sc/issue/"+issueArg:null;
const targetYear=String(new Date().getFullYear());
let expected=start,lastIssueDate=null,streak=0,last=Date.now(),issueCount=0,browseDepth=0;
const rows=new Map(),pages=[],seen=new Set();
const dir=path.join(root,"diagnostics");await fs.mkdir(dir,{recursive:true});
const report=path.join(dir,"rsc-issue-audit-"+Date.now()+".json");
const validDate=d=>/^\d{4}-\d{2}-\d{2}$/.test(d||"")&&Number.isFinite(Date.parse(d));
function canonical(u){const x=new URL(u);if(x.origin!=="https://pubs.rsc.org")throw Error("Unexpected host");return x.origin+x.pathname.replace(/\/$/,"")+x.search;}
async function save(status,error=null){
 const candidates=[...rows.values()].filter(a=>!known.has(a.doi)||(!validDate(known.get(a.doi)?.published_date)||known.get(a.doi)?.published_date?.endsWith("-01-01")||(a.published_date&&known.get(a.doi)?.date_source==="rsc-issue")));
 const data={status,error,boundary,existing:known.size,issueCount,streak,unique:rows.size,
  newDoi:[...rows.keys()].filter(d=>!known.has(d)).length,exactDateCandidates:candidates.filter(a=>a.published_date).length,
  unresolvedDateCandidates:candidates.filter(a=>!a.published_date).length,pages,candidates};
 const tmp=report+".tmp";await fs.writeFile(tmp,JSON.stringify(data,null,2)+"\n","utf8");await fs.rename(tmp,report);
}
function reply(res,code,body){res.writeHead(code,{"Content-Type":"application/json","Access-Control-Allow-Origin":"*"});res.end(JSON.stringify(body));}
// Keep a run-specific connection to a local extension page. This connection is
// independent of publisher redirects, interstitials and the content script.
const ownerPath = "/rsc-audit/owner/" + randomUUID();
let ownerStream;
let ownerStarted = false;
let firstActive = false;
let timer,closing=false;
let closeTimer;
function stopServer() {
  clearTimeout(closeTimer);
  server.close();
  server.closeAllConnections?.();
}
function close(code) {
  if (closing) return;
  closing = true;
  clearInterval(timer);
  process.exitCode = code;
  console.log("REPORT: " + report);
  console.log(applyMerge && code === 0 ? "MERGE COMPLETE" : "Inventory unchanged on read-only or failed scan.");
  ownerStream?.end("closed");
  closeTimer = setTimeout(() => {
    if (ownerStream) console.warn("RSC controller cleanup receipt unavailable");
    stopServer();
  }, ownerStream ? 15000 : 500);
}
const server=http.createServer(async(req,res)=>{
 try{
  if (req.method === "GET" && req.url === ownerPath) {
    if (closing || ownerStarted) { reply(res, 410, {active:false}); return; }
    ownerStarted = true;
    console.log("RSC collection window controller connected");
    reply(res, 200, {active:true});
    return;
  }
  if (req.method === "GET" && req.url === ownerPath + "/expected" && ownerStarted && !closing) {
    reply(res, 200, {expected}); return;
  }
  if (req.method === "POST" && ownerStarted && !closing &&
      [ownerPath + "/resumed", ownerPath + "/reloaded"].includes(req.url)) {
    console.log("RSC audit reattached on expected publisher page (" + req.url.split("/").at(-1) + ")");
    reply(res, 200, {ok:true}); return;
  }
  if (req.method === "GET" && req.url === ownerPath + "/wait") {
    if (!ownerStarted || closing || ownerStream) { reply(res, 410, {active:false}); return; }
    res.writeHead(200, {"Content-Type":"text/plain", "Cache-Control":"no-store"});
    ownerStream = res;
    res.write("open ");
    return;
  }
  if (req.method === "GET" && req.url.startsWith(ownerPath + "/closing?") && closing) {
    const params = new URL(req.url, "http://127.0.0.1").searchParams;
    const outcome = params.get("outcome");
    if (!["removed", "already-gone", "preserved", "unconfirmed"].includes(outcome)) {
      reply(res, 400, {error:"Unknown cleanup outcome"}); return;
    }
    console.log("RSC publisher tab cleanup=" + outcome + "; controller is sole remaining tab=" + (params.get("sole") === "1"));
    res.writeHead(200, {"Content-Type":"text/plain", "Cache-Control":"no-store"});
    res.on("close", () => {
      console.log("RSC controller document disconnected after self-close request");
      stopServer();
    });
    res.write("ack ");
    return;
  }
  if(req.method==="GET"&&req.url==="/rsc-audit/status"){reply(res,200,{active:!closing});return;}
  if(req.method==="GET"&&req.url.startsWith("/rsc-audit/active?")){
    let active=false;
    try{
      const u=canonical(new URL(req.url,"http://127.0.0.1").searchParams.get("url"));
      active=!closing&&u===expected&&!seen.has(u);
    }catch{}
    if (active && !firstActive) { firstActive = true; console.log("RSC publisher content script connected"); }
    reply(res,200,{active});return;
  }
  if(closing){reply(res,410,{error:"RSC audit has ended"});return;}
  if(req.method!=="POST"||!["/rsc-audit/batch","/rsc-audit/error"].includes(req.url)){reply(res,404,{error:"Not found"});return;}
  const chunks=[];let n=0;for await(const c of req){n+=c.length;if(n>5e6)throw Error("Batch too large");chunks.push(c);}
  const b=JSON.parse(Buffer.concat(chunks));last=Date.now();
  if(req.url.endsWith("/error"))throw Error("Browser error: "+b.message);
  const url=canonical(b.url);if(url!==expected||seen.has(url))throw Error("Unexpected/repeated page: "+url+" expected "+expected);
  seen.add(url);
  if(b.kind==="browse"){
    if(++browseDepth>4)throw Error("Issue index navigation limit");
    const links=b.issueLinks.map(canonical).map(u=>({u,m:u.match(/\/sc\/issue\/(\d+)\/(\d+)$/)})).filter(x=>x.m);
    links.sort((a,b)=>Number(b.m[1])-Number(a.m[1])||Number(b.m[2])-Number(a.m[2]));
    const yearLink=(b.yearLinks||[]).find(x=>x.year===targetYear && !seen.has(canonical(x.url)));
    if(url===browse&&yearLink){
      expected=canonical(yearLink.url);
      console.log("DISCOVERED year "+targetYear+": "+expected);
    }else if(links.length){
      expected=links[0].u;console.log("DISCOVERED latest listed issue: "+expected);
    }else if(yearLink){
      expected=canonical(yearLink.url);console.log("DISCOVERED year "+targetYear+": "+expected);
    }else throw Error("No navigable current-year or issue link. Use --start-issue=VOLUME/ISSUE only with a verified issue.");
    if(!expected.startsWith("https://pubs.rsc.org/sc/")||seen.has(expected))throw Error("Invalid or repeated issue index link");
    reply(res,200,{next:expected});return;
  }
  if(!Array.isArray(b.rows)||!b.rows.length||b.unresolved?.length||b.cards!==b.rows.length+b.excluded.length)throw Error("Incomplete card accounting: "+url);
  const pageIds=new Set();
  let fresh=0;
  const issueDate=b.kind==="issue"&&b.dates?.length===1?b.dates[0]:null;
  if(b.kind==="issue"&&!validDate(issueDate))throw Error("Invalid issue date");
  if(issueDate&&lastIssueDate&&issueDate>lastIssueDate)throw Error("Issue chronology reversed");
  for(const a of b.rows){
    if(!/^10\.1039\/[a-z]\dsc\d+[a-z]$/.test(a.doi)||!a.title||pageIds.has(a.doi))throw Error("Invalid/duplicate DOI on page: "+a.doi);
    pageIds.add(a.doi);if(!known.has(a.doi))fresh++;
    if(a.published_date&&!validDate(a.published_date))throw Error("Invalid publication date: "+a.doi);
    if(b.kind==="latest"&&!a.published_date)throw Error("Latest date unavailable");
    const previous=rows.get(a.doi);
    rows.set(a.doi,{doi:a.doi,title:previous?.title||a.title,published_date:previous?.published_date||a.published_date||null,issue_date:issueDate||previous?.issue_date||null});
  }
  if(b.kind==="issue"){
    issueCount++;lastIssueDate=issueDate;
    streak=issueDate<=boundary&&fresh===0?streak+1:0;
  }
  pages.push({kind:b.kind,url,cards:b.cards,articles:b.rows.length,excluded:b.excluded.length,new_dois:fresh,issue_date:issueDate,zero_streak:streak});
  console.log(b.kind+" "+url+" | cards="+b.cards+" | articles="+b.rows.length+" | excluded="+b.excluded.length+" | new="+fresh+" | issue_date="+(issueDate||"-")+" | zero_streak="+streak);
  await save("in-progress");
  if(b.kind==="issue"&&streak>=4){
    await save("issue-date-plus-three-issues; online-date coverage not certified");
    if(applyMerge)await mergeRscAudit(report,{apply:true,advance:!explicitIssue});
    reply(res,200,{done:true});close(0);return;
  }
  if(b.kind==="latest"){
    expected=explicitIssue||browse;
    if(explicitIssue)console.log("Using explicitly selected issue: "+explicitIssue+"; newer issue coverage not certified.");
  }
  else{
    if(!b.previous)throw Error("Previous issue missing before verified boundary");
    expected=canonical(b.previous);
    if(!/^https:\/\/pubs\.rsc\.org\/sc\/issue\/\d+\/\d+$/.test(expected))throw Error("Invalid previous issue");
  }
  if(issueCount>=100)throw Error("Issue scan safety limit");
  reply(res,200,{next:expected});
 }catch(e){console.error(e.message);await save("failed",e.message).catch(()=>{});reply(res,400,{error:e.message});close(1);}
});
server.on("error",e=>{console.error(e.message);clearInterval(timer);process.exitCode=1;});
server.listen(47823,"127.0.0.1",()=>{
 console.log("RSC issue audit | mode="+(applyMerge?"merge":"read-only")+" | boundary="+boundary+" | existing="+known.size);
 const chrome=path.join(process.env.ProgramFiles||"C:\\Program Files","Google","Chrome","Application","chrome.exe");
 // Chrome derives a Windows unpacked extension ID from the UTF-16LE absolute path.
 const extensionDir = path.join(root, "extension").replace(/^[a-z]:/, drive => drive.toUpperCase());
 const hex = createHash("sha256").update(Buffer.from(extensionDir, "utf16le")).digest("hex").slice(0, 32);
 const extensionId = hex.replace(/./g, digit => "abcdefghijklmnop"[parseInt(digit, 16)]);
 const controller = "chrome-extension://" + extensionId + "/rsc-window.html#" + ownerPath.split("/").at(-1);
 const child=spawn(chrome,["--profile-directory="+(process.env.PUBLISHER_CHROME_PROFILE_DIR||"Default"),"--new-window",controller],{detached:true,stdio:"ignore"});
 child.on("error",e=>{console.error(e.message);close(1);});child.unref();
});
timer=setInterval(async()=>{if(Date.now()-last>180000&&!closing){console.error("RSC audit timed out");await save("failed","timeout").catch(()=>{});close(1);}},5000);
