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

. (Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts/review_after_collection.ps1')
$partial = Get-JournalPulseReviewDisposition -SuccessfulCollectors @('JCIM','JACS') -FailedCollectors @('Chemical Science timed out')
if (!$partial.reviewable -or $partial.complete -or $partial.mode -ne 'partial-official-collection') { throw 'Partial success incorrectly blocked or certified complete.' }
$complete = Get-JournalPulseReviewDisposition -SuccessfulCollectors @('Angewandte')
if (!$complete.reviewable -or !$complete.complete) { throw 'Independent evening slot incorrectly blocked.' }
$failed = Get-JournalPulseReviewDisposition -FailedCollectors @('All failed')
if ($failed.reviewable -or $failed.complete) { throw 'Total failure incorrectly accepted.' }
$successJson = '[{"status":"completed","conclusion":"success","headSha":"unrelated","createdAt":"2026-12-24T10:00:00Z"},{"status":"completed","conclusion":"success","headSha":"descendant","createdAt":"2026-12-24T08:00:00Z"}]'
$desc = @(Get-VerifiedJournalPublications -Json $successJson -Commit 'collector' -NotBefore '2026-12-24T09:00:00Z' -IsDescendant { param($a,$b) $a -eq 'collector' -and $b -eq 'descendant' })
if ($desc.Count -ne 1 -or $desc[0].headSha -ne 'descendant') { throw 'Publication ancestry verification failed.' }
Write-Output 'Independent partial/full collection, total failure and publication ancestry verified.'
