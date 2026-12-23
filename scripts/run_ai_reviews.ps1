param([int]$Limit = 0, [switch]$VerifyOnly)
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
Set-Location $repo
. (Join-Path $PSScriptRoot 'review_schedule_policy.ps1')
. (Join-Path $PSScriptRoot 'review_runtime.ps1')
$env:GIT_TERMINAL_PROMPT = '0'
$env:PYTHONUTF8 = '1'
$logDir = Join-Path $HOME 'journal-pulse-review-logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$lock = $null
try { $lock = [IO.File]::Open((Join-Path $logDir 'runner.lock'), 'OpenOrCreate', 'ReadWrite', 'None') }
catch { Write-Output 'Another review runner is active; duplicate execution skipped.'; exit 0 }
$exitCode = 0
$transcriptStarted = $false
function Save-ReviewCheckpoint {
    $allowed = @('data/ai_reviews.json', 'data/review-state.json', 'data/paper_summaries.json')
    $dirty = @(git status --porcelain)
    foreach ($line in $dirty) {
        $file = $line.Substring(3).Trim('"')
        if ($file -notin $allowed) { throw "Unrelated change preserved: $file" }
    }
    $existing = @($allowed | Where-Object { Test-Path -LiteralPath $_ })
    git add -- @existing
    if ($LASTEXITCODE -ne 0) { throw 'Review staging failed.' }
    git diff --cached --quiet
    if ($LASTEXITCODE -eq 1) {
        git commit -m 'Checkpoint verified AI journal review processing [skip journal notification]'
        if ($LASTEXITCODE -ne 0) { throw 'Checkpoint commit failed.' }
    } elseif ($LASTEXITCODE -ne 0) { throw 'Checkpoint comparison failed.' }
}
try {
    Start-Transcript -Path (Join-Path $logDir ('review-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.log'))
    $transcriptStarted = $true
    $pythonExe = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    Initialize-JournalPulseRuntime -RequireCodex -PythonExecutable $pythonExe
    $markerPath = Join-Path $logDir 'collection-success.json'
    if (!(Test-Path -LiteralPath $markerPath)) { throw 'Successful collection/publication marker missing; waiting for the collector.' }
    $marker = Get-Content -LiteralPath $markerPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($marker.at -isnot [string] -or $marker.commit -isnot [string]) { throw 'Invalid collection marker schema; rebuild it with the installer.' }
    if (!$marker.success) { throw 'Reviewable collection/publication marker required.' }
    if ($marker.mode -eq 'partial-official-collection') {
        if (!@($marker.successful_collectors).Count -or !@($marker.failed_collectors).Count) { throw 'Invalid partial collection marker.' }
        Write-Warning ("Partial collection; reviewing verified published inventory. Failed collectors: " + (@($marker.failed_collectors) -join '; '))
    }
    $retryOnly = ([DateTimeOffset]::Now - [DateTimeOffset]::Parse($marker.at)).TotalHours -gt 48
    if ($retryOnly) { Write-Host 'Collection marker is older than 48 hours; retrying previously admitted DOIs without admitting new papers.' }
    Save-ReviewCheckpoint
    git fetch origin main
    if ($LASTEXITCODE -ne 0) { throw 'Git fetch failed.' }
    git rebase origin/main
    if ($LASTEXITCODE -ne 0) { git rebase --abort; throw 'Concurrent update conflict; local checkpoint preserved.' }
    if (!$VerifyOnly) { Assert-JournalPulsePushAccess }
    # Wait for the same official-inventory publication to finish before reviews.
    $deadline = (Get-Date).AddMinutes(20)
    do {
        $runs = gh run list --repo sungsikeom/jacs-journal-alert --workflow daily-update.yml --branch main --limit 10 --json headSha,status,conclusion,createdAt
        if ($LASTEXITCODE -ne 0) { throw 'Cannot verify GitHub Pages publication.' }
        $published = @(Get-VerifiedJournalPublications -Json ($runs -join "`n") -Commit $marker.commit -NotBefore $marker.at -IsDescendant {
            param($ancestor,$candidate)
            git merge-base --is-ancestor $ancestor $candidate 2>$null
            return ($LASTEXITCODE -eq 0)
        })
        if ($published.Count) {
            & $pythonExe scripts/publication_gate.py
            if ($LASTEXITCODE -eq 0) { break }
        }
        if ((Get-Date) -ge $deadline) { throw 'Collection publication has not succeeded; queue retained.' }
        Start-Sleep -Seconds 10
        git fetch origin main
        if ($LASTEXITCODE -ne 0) { throw 'Publication refresh failed.' }
        git rebase origin/main
        if ($LASTEXITCODE -ne 0) { git rebase --abort; throw 'Publication update conflict; checkpoint retained.' }
    } while ($true)
    if ($VerifyOnly) {
        $pythonArgs = @('scripts/review_journals.py', '--plan')
    } else {
        $pythonArgs = @('scripts/review_journals.py', '--limit', [string]$Limit)
    }
    if ($retryOnly) { $pythonArgs += '--retry-only' }
    $previousErrorAction = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $pythonExe @pythonArgs 2>&1 | ForEach-Object { Write-Host $_.ToString() }
        $reviewExit = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previousErrorAction }
    # JCIM general summaries cover the complete published inventory, including
    # records outside the personal review baseline or with an existing comment.
    # The shared outer runner.lock also excludes the one-time backfill runner.
    $summaryArgs = @('scripts/summarize_articles.py', '--journal', 'JCIM', '--all-existing',
        '--limit', '50', '--checkpoint-dir', 'diagnostics/jcim-summaries')
    if ($VerifyOnly) { $summaryArgs += '--plan' }
    $summaryExit = 0
    if ($reviewExit -eq 3) {
        Write-Warning 'Model generation circuit breaker open; skipping JCIM model calls until a later run.'
    } else {
        $previousErrorAction = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            & $pythonExe @summaryArgs 2>&1 | ForEach-Object { Write-Host $_.ToString() }
            $summaryExit = $LASTEXITCODE
        } finally { $ErrorActionPreference = $previousErrorAction }
    }
    Save-ReviewCheckpoint
    Publish-JournalPulseCommit
    if ($reviewExit -ne 0) { throw "Review preflight failed (exit $reviewExit); see persistent queue and log." }
    if ($summaryExit -eq 2) { Write-Output 'Some JCIM summaries remain pending; successful summaries were checkpointed and published.' }
    elseif ($summaryExit -ne 0) { throw "JCIM summary processing failed (exit $summaryExit); checkpoint retained." }
} catch {
    Write-Error -ErrorRecord $_ -ErrorAction Continue
    $exitCode = 1
} finally {
    try { if ($transcriptStarted) { Stop-Transcript -ErrorAction Continue } }
    finally { if ($lock) { $lock.Dispose() } }
}
exit $exitCode
