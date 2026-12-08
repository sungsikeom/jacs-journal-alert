# File handle is held by the parent runner and released by Windows on exit or power loss.
$collectionLockPath = Join-Path $PSScriptRoot '..\diagnostics\collection.lock'
New-Item -ItemType Directory -Force (Split-Path $collectionLockPath) | Out-Null
try {
    $script:CollectionLock = [System.IO.File]::Open($collectionLockPath, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
} catch [System.IO.IOException] {
    Write-Host 'SKIPPED: another Journal Pulse collection owns the shared lock.'
    throw "Journal Pulse collection lock is already held; stopping before any work."
}
