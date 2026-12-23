param(
    [string]$CollectionRepo = 'C:\Users\user\jacs-journal-alert',
    [string]$ReviewRepo = 'C:\Users\user\journal-pulse-review-work'
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'review_schedule_policy.ps1')
$logDir = Join-Path $HOME 'journal-pulse-review-logs'
New-Item -ItemType Directory -Force $logDir | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$taskName = 'Journal Pulse AI Review'
Export-ScheduledTask -TaskName $taskName | Set-Content -LiteralPath (Join-Path $logDir "task-before-$stamp.xml") -Encoding UTF8
if (@(git -C $ReviewRepo status --porcelain).Count) { throw 'Review checkout has changes; preserved without replacement.' }
git -C $ReviewRepo pull --ff-only
if ($LASTEXITCODE -ne 0) { throw 'Review checkout update failed.' }

# Install the versioned collector and review hook together. A legacy text
# injection cannot supply per-collector evidence and must not certify success.
$runner = Join-Path $CollectionRepo 'scripts/run_local_acs_update.ps1'
$backup = Join-Path $logDir "collector-runner-before-$stamp.ps1"
Copy-Item -LiteralPath $runner -Destination $backup
git -C $CollectionRepo diff --quiet -- scripts/run_local_acs_update.ps1 scripts/review_after_collection.ps1
if ($LASTEXITCODE -ne 0) { throw 'Custom collector changes preserved; merge the versioned resiliency hook manually.' }
git -C $CollectionRepo diff --cached --quiet
if ($LASTEXITCODE -ne 0) { throw 'Existing staged collector changes preserved.' }
git -C $CollectionRepo fetch origin main
if ($LASTEXITCODE -ne 0) { throw 'Collector fetch failed.' }
git -C $CollectionRepo merge --ff-only origin/main
if ($LASTEXITCODE -ne 0) { throw 'Collector update failed; backup retained.' }
$after = [IO.File]::ReadAllText($runner)
if (!$after.Contains('Get-JournalPulseReviewDisposition') -or !$after.Contains('-SuccessfulCollectors')) {
    throw 'Collector lacks per-collector review evidence; installation stopped.'
}
$tokens=$null;$errors=$null
[Management.Automation.Language.Parser]::ParseInput($after,[ref]$tokens,[ref]$errors) | Out-Null
if ($errors.Count) { throw 'Collector syntax validation failed; backup retained.' }

$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + (Join-Path $ReviewRepo 'scripts\run_ai_reviews.ps1') + '" -Limit 0') -WorkingDirectory $ReviewRepo
Set-ScheduledTask -TaskName $taskName -Action $action | Out-Null
$settings = (Get-ScheduledTask -TaskName $taskName).Settings
$settings.StartWhenAvailable = $true
$settings.ExecutionTimeLimit = 'PT4H'
# Bounded retry for configuration/transport outages, not overlapping work.
$settings.RestartCount = 2
$settings.RestartInterval = 'PT15M'
Set-ScheduledTask -TaskName $taskName -Settings $settings | Out-Null
$cache = Join-Path (Split-Path $PSScriptRoot -Parent) 'data\abstract_cache.json'
$targetCache = Join-Path $ReviewRepo 'data\abstract_cache.json'
if ((Test-Path -LiteralPath $cache) -and !(Test-Path -LiteralPath $targetCache)) { Copy-Item -LiteralPath $cache -Destination $targetCache }

# Bootstrap only from an actually successful collector and published workflow.
$collector = Get-ScheduledTaskInfo -TaskName 'Journal Alert Official Publisher Update'
if ($collector.LastTaskResult -ne 0) { throw 'Collector last result was not successful; bootstrap marker not written.' }
$runs = gh run list --repo sungsikeom/jacs-journal-alert --workflow daily-update.yml --branch main --limit 10 --json databaseId,headSha,status,conclusion,createdAt
if ($LASTEXITCODE -ne 0) { throw 'Publication verification failed.' }
$verified = @(Get-VerifiedJournalPublications -Json ($runs -join "`n"))
if (!$verified.Count) { throw 'No successful published workflow; bootstrap marker not written.' }
$published = $verified[0]
$marker = @{success=$true;at=$published.createdAt;commit=$published.headSha;workflow_run=$published.databaseId;mode='verified-existing-publication';collection_last_success_at=$collector.LastRunTime.ToUniversalTime().ToString('o')}
$marker | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $logDir 'collection-success.json') -Encoding UTF8
Write-Output "Installed existing task and collection hook. Original runner backup: $backup"
