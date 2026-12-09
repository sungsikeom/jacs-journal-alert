export function assertStableSnapshot(initial, final, { incremental = false } = {}) {
  if (initial === final) return;
  const error = new Error("Publisher count changed during scan: "+initial+" -> "+final+"; inventory unchanged.");
  if (incremental) error.code = "PUBLISHER_SNAPSHOT_CHANGED";
  throw error;
}
export function assertIncrementalCoverage(expected, observed, startHead, endHead) {
  let reason;
  if (startHead !== endHead) {
    reason = "Publisher first-page DOI list changed during scan";
  } else if (expected !== observed) {
    reason = "Saved and scanned DOI count does not match the publisher: " + observed + " vs " + expected;
  }
  if (!reason) return;
  const error = new Error(reason + "; inventory unchanged.");
  error.code = "PUBLISHER_SNAPSHOT_CHANGED";
  throw error;
}

export async function withSnapshotRetry(operation, { attempts = 3, onRetry = () => {} } = {}) {
  for (let attempt = 1; attempt <= attempts; attempt++) {
    try { return await operation(); }
    catch (error) {
      if (error.code !== "PUBLISHER_SNAPSHOT_CHANGED" || attempt === attempts) throw error;
      await onRetry(error, attempt);
    }
  }
}
