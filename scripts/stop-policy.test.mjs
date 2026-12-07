import test from "node:test";
import assert from "node:assert/strict";
import "../extension/stop-policy.js";
const {advance} = globalThis.JournalStopPolicy;
const row=(doi,day)=>({doi,title:"Title "+doi,published_date:"2026-10-"+String(day).padStart(2,"0")});
const known=new Set("abcdefghij");
const step=(s,rows)=>advance(s,rows,known,"2026-01-01");
test("date boundary, reset on new DOI, and three additional pages",()=>{
  const s={last_success_date:"2026-10-15"};
  assert.equal(step(s,[row("a",16)]).streak,0);
  assert.equal(step(s,[row("b",15)]).streak,1);
  assert.equal(step(s,[row("c",14)]).streak,2);
  assert.equal(step(s,[row("d",13),row("new",13)]).streak,0);
  for(let i=0;i<4;i++) assert.equal(step(s,[row("efgh"[i],12-i)]).stop,i===3);
  assert.throws(()=>step(s,[row("h",9)]),/Repeated/);
});
test("missing baseline, empty page, missing metadata, and reversed dates",()=>{
  assert.equal(step({},[row("a",10)]).stop,false);
  assert.throws(()=>step({},[]),/Empty/);
  assert.throws(()=>step({},[{doi:"a",title:"Title"}]),/incomplete/);
  const s={last_success_date:"2026-10-15"};
  step(s,[row("a",10)]);
  assert.equal(step(s,[row("b",11)]).orderWarning,true);
  assert.equal(step(s,[row("c",9)]).streak,0);
});
