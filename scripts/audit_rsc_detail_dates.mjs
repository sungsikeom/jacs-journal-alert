// Read-only, resumable RSC article-history audit. Defaults to five candidates.
import fs from "node:fs/promises";
import path from "node:path";
import http from "node:http";
import {spawn} from "node:child_process";
import {createHash} from "node:crypto";
import {fileURLToPath} from "node:url";
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
const input=process.argv[2];if(!input)throw Error("Usage: node scripts/audit_rsc_detail_dates.mjs REPORT [--limit=5]");
const limit=Number(process.argv.find(a=>a.startsWith("--limit="))?.split("=")[1]??5);
if(!Number.isInteger(limit)||limit<0)throw Error("Invalid limit; 0 means all");
const raw=await fs.readFile(input,"utf8"),source=JSON.parse(raw);
if(!Array.isArray(source.unresolved_rows)||source.unresolved_rows.length!==source.unresolved)throw Error("Invalid resolution report");
const doiRx=/^10\.1039\/[a-z]\dsc\d+[a-z]$/i;
const candidates=new Map();
for(const a of source.unresolved_rows){
 if(!doiRx.test(a.doi)||candidates.has(a.doi))throw Error("Invalid DOI list");
 candidates.set(a.doi,a);
}
const hash=createHash("sha256").update(raw).digest("hex");
const out=path.join(root,"diagnostics","rsc-detail-dates-"+hash.slice(0,16)+".json");
const old=await fs.readFile(out,"utf8").then(JSON.parse).catch(e=>{if(e.code==="ENOENT")return null;throw e});
if(old&&old.source_sha256!==hash)throw Error("Checkpoint source mismatch");
const resolved=new Map((old?.resolved_rows||[]).map(a=>[a.doi,a]));
const unresolved=new Map((old?.unresolved_rows||[]).map(a=>[a.doi,a]));
const retryUnresolved=process.argv.includes("--retry-unresolved");
const queue=[...candidates.keys()].filter(d=>!resolved.has(d)&&(retryUnresolved||!unresolved.has(d)));
// Test known article first if it is in the unresolved set.
const sample="10.1039/d6sc05790j";
if(queue.includes(sample)){queue.splice(queue.indexOf(sample),1);queue.unshift(sample);}
let expected=queue.shift(),processed=0,last=Date.now(),closing=false,timer;
function nextUrl(d){return "https://doi.org/"+d+"#rsc-detail";}
async function save(status){
 const data={status,source_sha256:hash,source_report:path.basename(input),candidate_count:candidates.size,resolved:resolved.size,unresolved_attempts:unresolved.size,resolved_rows:[...resolved.values()],unresolved_rows:[...unresolved.values()]};
 const tmp=out+".tmp";await fs.writeFile(tmp,JSON.stringify(data,null,2)+"\n");await fs.rename(tmp,out);
}
function reply(res,code,obj){res.writeHead(code,{"Content-Type":"application/json","Access-Control-Allow-Origin":"*"});res.end(JSON.stringify(obj));}
function stop(code){if(closing)return;closing=true;clearInterval(timer);process.exitCode=code;console.log("REPORT: "+out);console.log("READ-ONLY: inventory unchanged");setTimeout(()=>{server.close();server.closeAllConnections?.()},600)}
if(!expected){console.log("No remaining unattempted candidates. Resolved="+resolved.size+"; unresolved="+unresolved.size+". Use --retry-unresolved to revisit unresolved entries.");console.log("REPORT: "+out);process.exit(0);}
const validDate=d=>/^\d{4}-\d{2}-\d{2}$/.test(d||"")&&Number.isFinite(Date.parse(d))&&new Date(d).toISOString().slice(0,10)===d;
const server=http.createServer(async(req,res)=>{
 try{
  if(req.method!=="POST"||req.url!=="/rsc-detail"){reply(res,404,{error:"Not found"});return;}
  const chunks=[];let size=0;for await(const c of req){size+=c.length;if(size>1000000)throw Error("Payload too large");chunks.push(c)}
  const b=JSON.parse(Buffer.concat(chunks));last=Date.now();
  if(b.doi!==expected||String(b.journal).toLowerCase()!=="chemical science")throw Error("Wrong article: "+b.doi+" expected "+expected);
  if(!validDate(b.published_date)||!b.matches?.length||b.matches.some(m=>m.date!==b.published_date)){
   unresolved.set(expected,{...candidates.get(expected),diagnostic:b});
   console.log("UNRESOLVED "+expected+" | no unambiguous labelled online date; saved for review");
  }else{
   resolved.set(expected,{...candidates.get(expected),published_date:b.published_date,date_source:"rsc-labelled-article-history",date_evidence:b.matches,issue_meta:b.issue_meta});
   unresolved.delete(expected);
   console.log("["+resolved.size+"/"+candidates.size+"] "+expected+" "+b.published_date+" | "+b.matches.map(m=>m.context).join(" / "));
  }
  processed++;
  const done=!queue.length||(limit>0&&processed>=limit);
  await save(done?"batch-complete":"in-progress");
  if(done){
   console.log("SUMMARY: attempted this run="+processed+"; resolved="+resolved.size+"; unresolved="+unresolved.size+"; unattempted="+(candidates.size-resolved.size-unresolved.size));
   reply(res,200,{done:true,message:"batch complete; unresolved retained"});stop(0);return;
  }
  expected=queue.shift();reply(res,200,{next:nextUrl(expected)});
 }catch(e){console.error(e.message);await save("failed").catch(()=>{});reply(res,400,{error:e.message});stop(1)}
});
server.on("error",e=>{console.error(e.message);clearInterval(timer);process.exitCode=1});
server.listen(47823,"127.0.0.1",()=>{
 console.log("RSC labelled date audit | remaining="+(queue.length+1)+" | batch="+(limit||"all"));
 const chrome=path.join(process.env.ProgramFiles||"C:\\Program Files","Google","Chrome","Application","chrome.exe");
 const child=spawn(chrome,["--profile-directory="+(process.env.PUBLISHER_CHROME_PROFILE_DIR||"Default"),"--new-window",nextUrl(expected)],{detached:true,stdio:"ignore"});child.on("error",e=>{console.error(e.message);stop(1)});child.unref();
});
timer=setInterval(async()=>{
 if(closing||Date.now()-last<=180000)return;
 clearInterval(timer);
 console.error("Timeout; expected "+expected+" (check DOI redirect, #rsc-detail fragment, or publisher access)");
 // A missing browser response is not evidence of a missing publication date.
 // Save a retryable deferred DOI, then stop to avoid repeatedly requesting a possibly unavailable site.
 if(expected&&!resolved.has(expected)){
  unresolved.set(expected,{...candidates.get(expected),diagnostic:{reason:"browser-response-timeout",expected_doi:expected,recorded_at:new Date().toISOString()}});
 }
 try{
  await save("paused-timeout-deferred");
  console.log("Deferred "+expected+"; next normal run skips it. Use --retry-unresolved to revisit deferred articles.");
 }catch(e){console.error("Could not save timeout checkpoint: "+e.message);}
 stop(1);
},5000);
