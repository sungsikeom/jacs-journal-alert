# File handle is held by the parent runner and released by Windows on exit or power loss.
param([switch]$WaitForCollectionLock)
$collectionLockPath = Join-Path $PSScriptRoot '..\diagnostics\collection.lock'
New-Item -ItemType Directory -Force (Split-Path $collectionLockPath) | Out-Null
$announcedWait = $false
while ($true) {
    try {
        $script:CollectionLock = [System.IO.File]::Open($collectionLockPath, [System.IO.FileMode]::OpenOrCreate, [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
        break
    } catch [System.IO.IOException] {
        if (($_.Exception.HResult -band 65535) -notin @(32,33)) { throw }
        if (!$WaitForCollectionLock) { throw "Journal Pulse collection lock is already held; stopping before any work." }
        if (!$announcedWait) {
            Write-Host 'Waiting for the running Journal Pulse collection to release its lock.'
            $announcedWait = $true
        }
        Start-Sleep -Seconds 5
    }
}
