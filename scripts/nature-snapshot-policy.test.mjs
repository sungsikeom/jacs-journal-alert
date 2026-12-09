import test from "node:test";
import assert from "node:assert/strict";
import {assertIncrementalCoverage,assertStableSnapshot,withSnapshotRetry} from "./nature-snapshot-policy.mjs";
test("moving incremental snapshot cannot commit stale records and retries from the head",async()=>{
 const original=["saved"];let inventory=[...original],runs=0;
 await withSnapshotRetry(async()=>{
  runs++;
  if(runs===1){assertStableSnapshot(11443,11462,{incremental:true});inventory.push("stale");}
  assertStableSnapshot(11462,11462,{incremental:true});inventory.push("verified-new");
 });
 assert.equal(runs,2);assert.deepEqual(inventory,["saved","verified-new"]);
});
test("repeated drift is bounded and preserves existing records",async()=>{
 let runs=0,committed=false;
 await assert.rejects(withSnapshotRetry(async()=>{runs++;assertStableSnapshot(10,11,{incremental:true});committed=true;}),/inventory unchanged/);
 assert.equal(runs,3);assert.equal(committed,false);
});
test("full audits and concurrent inventory changes are never automatically repeated",async()=>{
 for(const operation of [()=>assertStableSnapshot(10,11),()=>{throw Error("Inventory changed during scan")}]){let runs=0;await assert.rejects(withSnapshotRetry(async()=>{runs++;operation();}));assert.equal(runs,1);}
});
test("explicit resume can disable automatic retries",async()=>{
 let runs=0;await assert.rejects(withSnapshotRetry(async()=>{runs++;assertStableSnapshot(10,11,{incremental:true});},{attempts:1}));assert.equal(runs,1);
});

test("unchanged headline counts cannot hide missing DOIs or a change to the first page", () => {
  assert.throws(() => assertIncrementalCoverage(11462, 11443, "same", "same"), {code:"PUBLISHER_SNAPSHOT_CHANGED"});
  assert.throws(() => assertIncrementalCoverage(11462, 11462, "old", "new"), {code:"PUBLISHER_SNAPSHOT_CHANGED"});
  assert.doesNotThrow(() => assertIncrementalCoverage(11462, 11462, "same", "same"));
});
