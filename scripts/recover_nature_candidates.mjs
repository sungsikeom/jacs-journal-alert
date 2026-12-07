// Recover validated individual candidates without claiming a complete collection.
import fs from "node:fs/promises";
import path from "node:path";
import {fileURLToPath} from "node:url";

const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
const cfgs={
  "nature": {file:"nature_communications_articles.json",prefix:"10.1038/s41467-"},
  "nature-main": {file:"nature_articles.json",prefix:"10.1038/s41586-"},
  "nature-chemistry": {file:"nature_chemistry_articles.json",prefix:"10.1038/s41557-"},
  "nature-machine-intelligence": {file:"nature_machine_intelligence_articles.json",prefix:"10.1038/s42256-"}
};
async function run(){
  const cfg=cfgs[process.argv[2]];
  const name=process.argv[3];
  if(!cfg||!name)throw Error("Usage: node scripts/recover_nature_candidates.mjs JOURNAL CHECKPOINT [--merge]");
  const checkpoint=JSON.parse(await fs.readFile(path.resolve(name),"utf8"));
  if(!Array.isArray(checkpoint.candidates)||!/^20\d{2}$/.test(checkpoint.year)||
      !Number.isInteger(checkpoint.completedPages)||checkpoint.completedPages<1||
      !Number.isInteger(checkpoint.uniqueScanned)||checkpoint.uniqueScanned<checkpoint.candidates.length)
    throw Error("Invalid checkpoint metadata.");
  const output=path.join(root,"data",cfg.file);
  const raw=await fs.readFile(output,"utf8");
  const payload=JSON.parse(raw);
  if(!Array.isArray(payload.articles)||payload.article_count!==payload.articles.length)throw Error("Invalid inventory.");
  const known=new Map(payload.articles.map(a=>[String(a.doi).toLowerCase(),a]));
  if(known.size!==payload.articles.length)throw Error("Duplicate baseline DOI.");
  const candidates=new Map();
  for(const a of checkpoint.candidates){
    const doi=String(a.doi||"").toLowerCase();
    const date=String(a.published_date||"");
    if(!doi.startsWith(cfg.prefix)||!/^[a-z0-9./-]+$/.test(doi)||doi.length<=cfg.prefix.length||
       !a.title||typeof a.title!=="string"||a.title.trim().length===0||
       !date.startsWith(checkpoint.year+"-")||!/^\d{4}-\d{2}-\d{2}$/.test(date)||
       !Number.isFinite(Date.parse(date))||new Date(date).toISOString().slice(0,10)!==date)
      throw Error("Invalid checkpoint candidate: "+doi+" "+date);
    if(candidates.has(doi))throw Error("Duplicate checkpoint candidate: "+doi);
    candidates.set(doi,{doi,title:a.title,published_date:date,url:"https://doi.org/"+doi});
  }
  const additions=[...candidates.values()].filter(a=>!known.has(a.doi));
  console.log("CHECKPOINT: "+checkpoint.completedPages+" completed pages, "+checkpoint.uniqueScanned+" unique scanned, "+candidates.size+" saved candidates.");
  console.log("RECOVERY: existing="+known.size+", recoverable="+additions.length+", projected="+(known.size+additions.length));
  console.log("Full-year coverage is NOT established. Official count from failed scan: "+checkpoint.officialTotal);
  if(!process.argv.includes("--merge")){console.log("READ-ONLY: add --merge to recover candidates.");return;}
  if(!additions.length){console.log("No additional DOI; inventory unchanged.");return;}
  if(await fs.readFile(output,"utf8")!==raw)throw Error("Inventory changed during recovery.");
  for(const a of additions)known.set(a.doi,a);
  const articles=[...known.values()].sort((a,b)=>b.published_date.localeCompare(a.published_date)||b.doi.localeCompare(a.doi));
  const backup=output+".before-recovery-"+Date.now()+".bak";
  // Preserve last successful scan and full audit timestamps: candidate recovery is neither.
  const next={...payload,article_count:articles.length,articles,last_partial_recovery:{
    recovered_at:new Date().toISOString(),source_checkpoint:path.basename(name),
    added:additions.length,completed_pages:checkpoint.completedPages,full_audit_verified:false
  }};
  await fs.writeFile(backup,raw,{encoding:"utf8",flag:"wx"});
  const tmp=output+".recovery.tmp";
  await fs.writeFile(tmp,JSON.stringify(next,null,2)+"\n","utf8");
  await fs.rename(tmp,output);
  console.log("RECOVERED "+additions.length+" DOI(s); total="+articles.length+"; previous successful scan timestamp preserved.");
  console.log("Backup: "+backup);
}
run().catch(e=>{console.error(e.message);process.exitCode=1;});
