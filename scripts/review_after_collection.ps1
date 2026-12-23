function Get-JournalPulseReviewDisposition {
    param([string[]]$SuccessfulCollectors = @(), [string[]]$FailedCollectors = @())
    $reviewable = $SuccessfulCollectors.Count -gt 0
    $mode = if (!$reviewable) { 'no-successful-collection' }
            elseif ($FailedCollectors.Count -gt 0) { 'partial-official-collection' }
            else { 'successful-official-collection' }
    [pscustomobject]@{reviewable=$reviewable; complete=($reviewable -and $FailedCollectors.Count -eq 0); mode=$mode}
}

function Invoke-JournalPulseReviewAfterCollection {
    param([Parameter(Mandatory=$true)][string]$RepoRoot,
          [ValidateSet('All','Morning','Evening')][string]$JournalSlot,
          [string]$CollectionDate,
          [string[]]$SuccessfulCollectors = @(),
          [string[]]$FailedCollectors = @())
    $result = Get-JournalPulseReviewDisposition -SuccessfulCollectors $SuccessfulCollectors -FailedCollectors $FailedCollectors
    if (!$result.reviewable) { throw 'No successful collector; previous review marker retained.' }
    $logDir = Join-Path $HOME 'journal-pulse-review-logs'
    New-Item -ItemType Directory -Force $logDir | Out-Null
    $commit = git -C $RepoRoot rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $commit -notmatch '^[0-9a-f]{40}$') { throw 'Cannot identify reviewable collection commit.' }
    $marker = @{ success=$true; at=[DateTimeOffset]::Now.ToString('o'); commit=[string]$commit; mode=$result.mode;
        complete=$result.complete; slot=$JournalSlot; collection_date=$CollectionDate;
        successful_collectors=@($SuccessfulCollectors); failed_collectors=@($FailedCollectors) }
    $path = Join-Path $logDir 'collection-success.json'
    $temp = "$path.tmp"
    [IO.File]::WriteAllText($temp, ($marker | ConvertTo-Json -Depth 4), [Text.UTF8Encoding]::new($false))
    if ([IO.File]::Exists($path)) { [IO.File]::Replace($temp, $path, [NullString]::Value) }
    else { [IO.File]::Move($temp, $path) }
    if ((Get-ScheduledTask -TaskName 'Journal Pulse AI Review').State -ne 'Running') {
        Start-ScheduledTask -TaskName 'Journal Pulse AI Review'
    }
    Write-Host "Reviewable collection recorded ($($result.mode)); publication gate still required. Failed collectors: $($FailedCollectors.Count)."
}
