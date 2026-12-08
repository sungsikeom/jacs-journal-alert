// RSC inventory recovery: explicit issue-date fallback, never invent an online date.
import fs from "node:fs/promises";
import path from "node:path";
import {createHash} from "node:crypto";
import {fileURLToPath} from "node:url";
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
const output=path.join(root,"data","chemical_science_articles.json");
const doiRx=/^10\.1039\/[a-z]\dsc\d+[a-z]$/;
const validDate=d=>/^\d{4}-\d{2}-\d{2}$/.test(d||"")&&Number.isFinite(Date.parse(d))&&new Date(d).toISOString().slice(0,10)===d;
const validOnline=(a)=>validDate(a?.online_published_date)?a.online_published_date:
  a?.date_source!=="rsc-issue"&&validDate(a?.published_date)&&!a.published_date.endsWith("-01-01")?a.published_date:null;
export async function mergeRscAudit(auditPath,{detailPath=null,apply=false,advance=true}={}){
 const audit=JSON.parse(await fs.readFile(auditPath,"utf8"));
 if(!String(audit.status).startsWith("issue-date-plus-three-issues")||audit.streak<4||audit.error||!audit.pages?.some(p=>p.kind==="latest"))throw Error("Completed issue audit required");
 const raw=await fs.readFile(output,"utf8"),inv=JSON.parse(raw);
 const known=new Map(inv.articles.map(a=>[a.doi.toLowerCase(),a]));
 if(known.size!==inv.articles.length||known.size!==inv.article_count)throw Error("Invalid baseline count");
 const candidates=new Map();
 for(const a of audit.candidates){
  if(!doiRx.test(a.doi)||!a.title?.trim()||candidates.has(a.doi))throw Error("Invalid candidate "+a.doi);
  if((a.published_date&&!validDate(a.published_date))||(a.issue_date&&!validDate(a.issue_date)))throw Error("Invalid candidate date "+a.doi);
  candidates.set(a.doi,a);
 }
 if(candidates.size!==audit.exactDateCandidates+audit.unresolvedDateCandidates)throw Error("Audit candidate count mismatch");
 const detail=new Map();
 if(detailPath){
  const checkpoint=JSON.parse(await fs.readFile(detailPath,"utf8"));
  const sourcePath=path.join(path.dirname(detailPath),path.basename(checkpoint.source_report));
  const sourceRaw=await fs.readFile(sourcePath,"utf8"),source=JSON.parse(sourceRaw);
  if(createHash("sha256").update(sourceRaw).digest("hex")!==checkpoint.source_sha256||path.basename(source.audit)!==path.basename(auditPath))throw Error("Detail checkpoint belongs to a different audit");
  if(checkpoint.resolved!==checkpoint.resolved_rows.length)throw Error("Detail count mismatch");
  for(const a of checkpoint.resolved_rows){
   if(!candidates.has(a.doi)||detail.has(a.doi)||!validDate(a.published_date)||!a.date_evidence?.length||a.date_evidence.some(e=>e.date!==a.published_date))throw Error("Invalid detail evidence "+a.doi);
   detail.set(a.doi,a.published_date);
  }
 }
 const now=new Date().toISOString(),today=new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Seoul",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
 const stats={before:known.size,candidates:candidates.size,detail_exact:detail.size,new_online:0,new_issue:0,updated_online:0,updated_issue:0,unchanged:0,outside_scope:0,undated:0};
 for(const [doi,a] of candidates){
  const old=known.get(doi);
  const verified=a.published_date||detail.get(doi)||null;
  if(verified&&detail.has(doi)&&verified!==detail.get(doi))throw Error("Conflicting publisher dates "+doi);
  const online=verified||validOnline(old);
  const issue=a.issue_date||old?.issue_date||null;
  const effective=online||issue;
  if(!effective){stats.undated++;continue;}
  if(effective<inv.scope_start||effective>today){stats.outside_scope++;continue;}
  // Retain existing true online dates instead of overwriting them with issue dates.
  const source=verified?(a.published_date?"rsc-online":"rsc-labelled-article-history"):online?(old.date_source||"legacy-online"):"rsc-issue";
  const row={...old,doi,title:a.title,published_date:effective,online_published_date:online,issue_date:issue,date_source:source,url:"https://doi.org/"+doi};
  if(!old){row.first_collected_at=now;stats[online?"new_online":"new_issue"]++;}
  else if(old.published_date!==effective||old.date_source!==source||old.online_published_date!==online||old.issue_date!==issue){stats[online?"updated_online":"updated_issue"]++;}
  else stats.unchanged++;
  known.set(doi,row);
 }
 stats.after=known.size;
 console.log(JSON.stringify(stats,null,2));
 if(!apply){console.log("DRY RUN: inventory unchanged.");return stats;}
 if(stats.undated)throw Error("Undated candidates remain; cannot advance collection boundary");
 if(await fs.readFile(output,"utf8")!==raw)throw Error("Inventory changed during merge");
 const stamp=now.replace(/[:.]/g,"-"),backup=path.join(root,"diagnostics","chemical_science-before-"+stamp+".json");
 await fs.mkdir(path.dirname(backup),{recursive:true});
 await fs.writeFile(backup,raw,{flag:"wx"});
 inv.articles=[...known.values()].sort((a,b)=>b.published_date.localeCompare(a.published_date)||a.doi.localeCompare(b.doi));
 inv.article_count=known.size;
 if(advance)inv.collected_at=now;
 inv.source="RSC Chemical Science latest articles and issue inventory";
 inv.last_issue_audit={merged_at:now,report:path.basename(auditPath),boundary:audit.boundary,online_date_coverage_certified:false,full_year_coverage_certified:false,...stats};
 const tmp=output+".tmp";await fs.writeFile(tmp,JSON.stringify(inv,null,2)+"\n");await fs.rename(tmp,output);
 console.log("MERGED: "+known.size+" | BACKUP: "+backup);return stats;
}
if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url)){
 const audit=process.argv[2];if(!audit)throw Error("Usage: node scripts/merge_rsc_audit.mjs AUDIT [DETAIL] [--merge]");
 const detail=process.argv[3]&&!process.argv[3].startsWith("--")?process.argv[3]:null;
 await mergeRscAudit(audit,{detailPath:detail,apply:process.argv.includes("--merge"),advance:true});
}
