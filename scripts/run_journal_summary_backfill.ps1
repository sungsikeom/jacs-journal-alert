param(
    [string]$Journal = 'JCIM',
    [ValidateRange(1, 50)][int]$BatchSize = 50,
    [ValidateSet(1, 2)][int]$Workers = 2,
    [ValidateRange(1, 100)][int]$MaxWaves = 40,
    [string]$CacheImport,
    [string]$ImportResults,
    [string]$ScheduledTaskName,
    [switch]$PrepareSources,
    [switch]$RetryNow
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
Set-Location $repo
. (Join-Path $PSScriptRoot 'review_runtime.ps1')
$env:GIT_TERMINAL_PROMPT = '0'
$env:PYTHONUTF8 = '1'
$env:PYTHONUNBUFFERED = '1'
$logDir = Join-Path $HOME 'journal-pulse-review-logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$lock = $null
try { $lock = [IO.File]::Open((Join-Path $logDir 'runner.lock'), 'OpenOrCreate', 'ReadWrite', 'None') }
catch { Write-Output 'Another review runner is active; backfill retained for retry.'; exit 75 }
$exitCode = 1
$transcriptStarted = $false
try {
    Start-Transcript -Path (Join-Path $logDir ('summary-backfill-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.log'))
    $transcriptStarted = $true
    $pythonExe = (Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    Initialize-JournalPulseRuntime -RequireCodex -PythonExecutable $pythonExe
    $pythonArgs = @('scripts/journal_summary_backfill.py', '--journal', $Journal,
        '--batch-size', [string]$BatchSize, '--workers', [string]$Workers, '--max-waves', [string]$MaxWaves)
    if ($PrepareSources) { $pythonArgs += '--prepare-sources' }
    if ($CacheImport) { $pythonArgs += @('--cache-import', $CacheImport) }
    if ($ImportResults) { $pythonArgs += @('--import-results', $ImportResults) }
    if ($RetryNow) { $pythonArgs += '--retry-now' }
    $previousErrorAction = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $pythonExe @pythonArgs 2>&1 | ForEach-Object { Write-Host $_.ToString() }
        $exitCode = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previousErrorAction }
    if ($exitCode -eq 0 -and $ScheduledTaskName) {
        # A one-time backfill may have a logon trigger solely for power-loss
        # recovery. Disable that task once this finite pass has finished.
        if ($ScheduledTaskName -ne 'Journal Pulse JCIM Summary Backfill' -or $Journal -ne 'JCIM') {
            throw 'Refusing to disable an unrelated scheduled task.'
        }
        Disable-ScheduledTask -TaskName $ScheduledTaskName | Out-Null
    }
} catch {
    Write-Error -ErrorRecord $_ -ErrorAction Continue
    $exitCode = 1
} finally {
    try { if ($transcriptStarted) { Stop-Transcript -ErrorAction Continue } }
    finally { if ($lock) { $lock.Dispose() } }
}
exit $exitCode
