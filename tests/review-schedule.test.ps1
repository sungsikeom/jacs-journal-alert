$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts\review_schedule_policy.ps1')
$json = '[{"status":"completed","conclusion":"failure","headSha":"bad","createdAt":"2026-12-08T09:00:00Z"},{"status":"completed","conclusion":"success","headSha":"published","createdAt":"2026-12-08T08:00:00Z"},{"status":"in_progress","conclusion":"","headSha":"new","createdAt":"2026-12-08T10:00:00Z"}]'
$all = @(Get-VerifiedJournalPublications -Json $json)
if ($all.Count -ne 1 -or $all[0].headSha -ne 'published') { throw 'Failed or in-progress runs incorrectly counted as published.' }
$exact = @(Get-VerifiedJournalPublications -Json $json -Commit 'published' -NotBefore '2026-12-08T09:30:00Z')
if ($exact.Count -ne 1 -or $exact[0].createdAt -isnot [string]) { throw 'Commit match or scalar publication date verification failed.' }
$newer = @(Get-VerifiedJournalPublications -Json $json -Commit 'absent' -NotBefore '2026-12-08T09:30:00Z')
if ($newer.Count) { throw 'An unpublished collection was accepted.' }
Write-Output 'Publication gating and scalar JSON fields verified.'
