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

# Integrate only the collector runner. Other recovering inventories and scripts
# remain in place and are never added to this deployment's commit.
$runner = Join-Path $CollectionRepo 'scripts\run_local_acs_update.ps1'
$before = [IO.File]::ReadAllText($runner)
$backup = Join-Path $logDir "collector-runner-before-$stamp.ps1"
[IO.File]::WriteAllText($backup, $before, [Text.UTF8Encoding]::new($false))
$beforeHash = (Get-FileHash -LiteralPath $runner -Algorithm SHA256).Hash
git -C $CollectionRepo diff --cached --quiet
if ($LASTEXITCODE -ne 0) { throw 'Existing staged collector changes are preserved; install stopped.' }
git -C $CollectionRepo fetch origin main
if ($LASTEXITCODE -ne 0) { throw 'Collector fetch failed.' }
if ((Get-FileHash -LiteralPath $runner -Algorithm SHA256).Hash -ne $beforeHash) { throw 'Collector runner changed concurrently; install stopped.' }
$stash = $null
git -C $CollectionRepo diff --quiet -- scripts/run_local_acs_update.ps1
if ($LASTEXITCODE -eq 1) {
    git -C $CollectionRepo stash push -m "Preserve collector runner for AI review integration $stamp" -- scripts/run_local_acs_update.ps1
    if ($LASTEXITCODE -ne 0) { throw 'Collector runner checkpoint failed.' }
    $stash = git -C $CollectionRepo rev-parse refs/stash
} elseif ($LASTEXITCODE -ne 0) { throw 'Collector runner comparison failed.' }
git -C $CollectionRepo merge --ff-only origin/main
if ($LASTEXITCODE -ne 0) { if ($stash) { git -C $CollectionRepo stash apply $stash }; throw 'Collector update failed; checkpoint retained.' }
if ($stash) { git -C $CollectionRepo stash apply $stash }
if ($stash -and $LASTEXITCODE -ne 0) {
    $conflicts = @(git -C $CollectionRepo diff --name-only --diff-filter=U)
    if ($conflicts.Count -ne 1 -or $conflicts[0] -ne 'scripts/run_local_acs_update.ps1') { throw 'Unexpected merge conflict; checkpoint and backups retained.' }
}
# Apply the small hook to the exact original custom runner, preserving all of
# its recovery locks and weekday/weekend collection choices.
$after = $before
if (!$after.Contains('review_after_collection.ps1')) {
    $needle = 'Set-Location $RepoRoot'
    if (([regex]::Matches($after,[regex]::Escape($needle))).Count -ne 1) { throw 'Unexpected collector runner layout.' }
    $after = $after.Replace($needle, $needle + "`r`n. (Join-Path `$PSScriptRoot 'review_after_collection.ps1')")
    $failure = 'if ($Failures.Count) { throw ("Collectors failed: " + ($Failures -join "; ")) }'
    if (([regex]::Matches($after,[regex]::Escape($failure))).Count -ne 2) { throw 'Cannot identify both successful collection paths.' }
    $after = $after.Replace($failure, $failure + "`r`n    Invoke-JournalPulseReviewAfterCollection -RepoRoot `$RepoRoot")
}
if ($after.Contains('if (git diff --cached --quiet) {')) {
    $after = $after.Replace('if (git diff --cached --quiet) {', "git diff --cached --quiet`r`n    `$inventoryDiff = `$LASTEXITCODE`r`n    if (`$inventoryDiff -eq 0) {")
}
$tokens=$null;$errors=$null
[Management.Automation.Language.Parser]::ParseInput($after,[ref]$tokens,[ref]$errors) | Out-Null
if ($errors.Count) { throw 'Patched collector runner failed syntax validation; original backup retained.' }
[IO.File]::WriteAllText($runner,$after,[Text.UTF8Encoding]::new($false))
git -C $CollectionRepo restore --staged -- scripts/run_local_acs_update.ps1
if ($LASTEXITCODE -ne 0) { throw 'Could not restore collector index after the scoped merge.' }

$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + (Join-Path $ReviewRepo 'scripts\run_ai_reviews.ps1') + '" -Limit 0') -WorkingDirectory $ReviewRepo
Set-ScheduledTask -TaskName $taskName -Action $action | Out-Null
$settings = (Get-ScheduledTask -TaskName $taskName).Settings
$settings.StartWhenAvailable = $true
$settings.ExecutionTimeLimit = 'PT4H'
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
Write-Output "Installed existing task and collection hook. Original runner checkpoint: $stash"
