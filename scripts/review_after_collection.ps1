function Invoke-JournalPulseReviewAfterCollection {
    param([Parameter(Mandatory=$true)][string]$RepoRoot)
    $logDir = Join-Path $HOME 'journal-pulse-review-logs'
    New-Item -ItemType Directory -Force $logDir | Out-Null
    $commit = git -C $RepoRoot rev-parse HEAD
    if ($LASTEXITCODE -ne 0) { throw 'Cannot identify successful collection commit.' }
    $marker = @{ success=$true; at=[DateTimeOffset]::Now.ToString('o'); commit=[string]$commit; mode='successful-official-collection' }
    $path = Join-Path $logDir 'collection-success.json'
    $marker | ConvertTo-Json | Set-Content -LiteralPath ($path + '.tmp') -Encoding UTF8
    Move-Item -LiteralPath ($path + '.tmp') -Destination $path -Force
    Start-ScheduledTask -TaskName 'Journal Pulse AI Review'
    Write-Host 'Successful collection recorded; existing AI review task triggered.'
}
