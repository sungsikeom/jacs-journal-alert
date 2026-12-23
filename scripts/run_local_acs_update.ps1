param(
    [ValidateSet('All','Morning','Evening')][string]$JournalSlot = 'All',
    [switch]$Preview
)
$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot 'collection_slots.ps1')
$collectionDate = Get-JournalPulseCollectionDate -JournalSlot $JournalSlot
$scheduleDay = [DateTime]::ParseExact($collectionDate, 'yyyy-MM-dd', [Globalization.CultureInfo]::InvariantCulture)
$inventories = @(Get-JournalPulseSlotInventories -JournalSlot $JournalSlot)
if ($Preview) {
    [pscustomobject]@{slot=$JournalSlot; collection_date_kst=$collectionDate; inventories=$inventories} | ConvertTo-Json
    return
}
. (Join-Path $PSScriptRoot "acquire_collection_lock.ps1") -WaitForCollectionLock:($JournalSlot -ne 'All')
try {
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$LogPath = Join-Path $RepoRoot "diagnostics\official-publisher-update.log"
Set-Location $RepoRoot
. (Join-Path $PSScriptRoot 'review_after_collection.ps1')
. (Join-Path $PSScriptRoot 'review_runtime.ps1')
foreach ($name in @("ACS_CHROME_PROFILE_DIR", "SCIENCE_CHROME_PROFILE_DIR", "PUBLISHER_CHROME_PROFILE_DIR")) {
    if (-not [Environment]::GetEnvironmentVariable($name)) { [Environment]::SetEnvironmentVariable($name, "Default") }
}
$Failures = [System.Collections.Generic.List[string]]::new()
$Successes = [System.Collections.Generic.List[string]]::new()

# Weekdays use the four-clean-page overlap scan. Saturday is the weekly
# full audit; Sunday retries only journals without a successful weekend audit.
function Get-NatureCollectorArgs {
    param([string]$Key, [string]$Inventory)
    $now = [DateTimeOffset]::Now.ToOffset([TimeSpan]::FromHours(9)).DateTime
    $day = [int]$scheduleDay.DayOfWeek
    $full = $false
    if ($day -eq 6 -or $day -eq 0) {
        $saturday = $scheduleDay.AddDays($(if ($day -eq 0) { -1 } else { 0 }))
        $payload = Get-Content -LiteralPath (Join-Path $RepoRoot $Inventory) -Raw -Encoding UTF8 | ConvertFrom-Json
        $last = [datetimeoffset]::MinValue
        $parsed = [datetimeoffset]::TryParse([string]$payload.last_full_audit_at, [ref]$last)
        $full = -not ($parsed -and $last.ToOffset([TimeSpan]::FromHours(9)).DateTime -ge $saturday -and $last.ToOffset([TimeSpan]::FromHours(9)).DateTime -le $now)
    }
    if ($full) {
        Write-Host "$Key : weekend full-year audit"
        return @($Key, "--merge")
    }
    Write-Host "$Key : incremental overlap scan"
    return @($Key, "--merge", "--overlap-only")
}

function Invoke-Collector {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string]$Script,
        [string[]]$CollectorArgs = @(),
        [int]$IdleTimeoutMs = 180000
    )

    Write-Host "Collecting $Label from its official publisher page"
    $previousIdleTimeout = $env:PUBLISHER_IDLE_TIMEOUT_MS
    try {
        $Listener = Get-NetTCPConnection -LocalPort 47821,47822,47823 -State Listen -ErrorAction SilentlyContinue
        if ($Listener) { throw "A journal receiver is already running on port $($Listener.LocalPort -join ', ')." }
        $env:PUBLISHER_IDLE_TIMEOUT_MS = [string]$IdleTimeoutMs
        $oldPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            & node $Script @CollectorArgs 2>&1 | ForEach-Object { Write-Host $_.ToString() }
            $collectorExit = $LASTEXITCODE
        } finally { $ErrorActionPreference = $oldPreference }
        if ($collectorExit -ne 0) {
            throw "$Label collector failed with exit code $collectorExit."
        }
        $Successes.Add($Label)
    }
    catch {
        $Failures.Add("$Label : $($_.Exception.Message)")
        Write-Warning "$Label FAILED: $($_.Exception.Message)"
    }
    finally {
        if ($null -eq $previousIdleTimeout) {
            Remove-Item Env:PUBLISHER_IDLE_TIMEOUT_MS -ErrorAction SilentlyContinue
        }
        else {
            $env:PUBLISHER_IDLE_TIMEOUT_MS = $previousIdleTimeout
        }
    }
}

New-Item -ItemType Directory -Force (Split-Path $LogPath) | Out-Null
Start-Transcript -Path $LogPath -Append
try {
    Write-Host "Collector slot $JournalSlot for $collectionDate (KST)"
    $statePath = Join-Path $RepoRoot "diagnostics\collection-slots-$collectionDate.json"
    $state = Read-JournalPulseSlotState -Path $statePath -Date $collectionDate
    Set-JournalPulseSlotResult -State $state -JournalSlot $JournalSlot -Success $false
    Save-JournalPulseSlotState -State $state -Path $statePath
    Write-Host "[1/15] Updating the local repository"
    $env:GIT_TERMINAL_PROMPT = "0"
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) { throw "Existing staged changes; refusing automatic commit." }
    Initialize-JournalPulseRuntime -RequireNode
    git fetch origin main
    if ($LASTEXITCODE -ne 0) { throw 'Cannot fetch the publication branch.' }
    $ahead = @(git rev-list 'origin/main..HEAD')
    if ($LASTEXITCODE -ne 0) { throw 'Cannot check the publication branch.' }
    $publisherPaths = @(Get-JournalPulseSlotInventories -JournalSlot All)
    foreach ($sha in $ahead) {
        $aheadPaths = @(git diff-tree --no-commit-id --name-only -r -m $sha)
        if ($LASTEXITCODE -ne 0 -or @($aheadPaths | Where-Object { $_ -notin $publisherPaths }).Count) {
            throw "Unpublished changes outside the official publisher inventories; local commits retained."
        }
    }

    # Only commits whose paths were checked above may be replayed after a
    # failed previous push. A conflict is preserved; never overwrite inventory.
    if ($ahead.Count) {
        Sync-JournalPulseMain
    } else {
        git merge --ff-only origin/main
        if ($LASTEXITCODE -ne 0) { throw 'Collector fast-forward failed; local changes preserved.' }
    }
    Assert-JournalPulsePushAccess
    if ($JournalSlot -ne 'Evening') {
        Write-Host "[2/15] JACS"
        Invoke-Collector -Label "JACS" -Script "scripts/receive_acs_collection.mjs"

        Write-Host "[3/15] Science"
        Invoke-Collector -Label "Science Research Articles" -Script "scripts/receive_science_collection.mjs"

        Write-Host "[4/15] Nature Communications"
        Invoke-Collector -Label "Nature Communications" -Script "scripts/audit_nature_year.mjs" -CollectorArgs (Get-NatureCollectorArgs -Key "nature" -Inventory "data/nature_communications_articles.json")

        Write-Host "[5/15] Nature"
        Invoke-Collector -Label "Nature" -Script "scripts/audit_nature_year.mjs" -CollectorArgs (Get-NatureCollectorArgs -Key "nature-main" -Inventory "data/nature_articles.json")

        Write-Host "[6/15] Nature Machine Intelligence"
        Invoke-Collector -Label "Nature Machine Intelligence" -Script "scripts/audit_nature_year.mjs" -CollectorArgs (Get-NatureCollectorArgs -Key "nature-machine-intelligence" -Inventory "data/nature_machine_intelligence_articles.json")

        Write-Host "[7/15] Nature Chemistry"
        Invoke-Collector -Label "Nature Chemistry" -Script "scripts/audit_nature_year.mjs" -CollectorArgs (Get-NatureCollectorArgs -Key "nature-chemistry" -Inventory "data/nature_chemistry_articles.json")

        Write-Host "[8/15] JCTC"
        Invoke-Collector -Label "JCTC" -Script "scripts/receive_publisher_collection.mjs" -CollectorArgs @("jctc")

        Write-Host "[9/15] JCIM"
        Invoke-Collector -Label "JCIM" -Script "scripts/receive_publisher_collection.mjs" -CollectorArgs @("jcim")

        Write-Host "[10/15] JPCL"
        Invoke-Collector -Label "The Journal of Physical Chemistry Letters" -Script "scripts/receive_publisher_collection.mjs" -CollectorArgs @("jpcl")

        Write-Host "[11/15] Journal of Computational Chemistry"
        Invoke-Collector -Label "Journal of Computational Chemistry" -Script "scripts/receive_publisher_collection.mjs" -CollectorArgs @("jcc") -IdleTimeoutMs 150000

    }
    if ($JournalSlot -ne 'Morning') {
        Write-Host "[12/15] Angewandte"
        Invoke-Collector -Label "Angewandte" -Script "scripts/receive_publisher_collection.mjs" -CollectorArgs @("angew")
    }
    if ($JournalSlot -ne 'Evening') {
        Write-Host "[13/15] Chemical Science"
        $beforeRsc = $Failures.Count
        Invoke-Collector -Label "Chemical Science" -Script "scripts/audit_rsc_issues.mjs" -CollectorArgs @("--merge")
        # Retry only the failed RSC collector once; successful scans are retained.
        if ($Failures.Count -gt $beforeRsc) {
            Write-Warning 'Retrying Chemical Science only after a brief cooldown.'
            $Failures.RemoveAt($beforeRsc)
            Start-Sleep -Seconds 15
            Invoke-Collector -Label "Chemical Science" -Script "scripts/audit_rsc_issues.mjs" -CollectorArgs @("--merge")
        }

        $expansionArgs = @("--merge")
        if ($scheduleDay.DayOfWeek -eq "Saturday") { $expansionArgs += "--full" }
        Invoke-Collector -Label "2026 expansion journals" -Script "scripts/collect_expansion_publishers.mjs" -CollectorArgs $expansionArgs
    }

    Write-Host "[14/15] Preparing official inventories (GitHub Actions builds site data)"
    $selected = @($inventories | Where-Object { $_ -ne 'data/expansion_publisher_articles.json' -or (Test-Path -LiteralPath $_) })
    git add -- @selected
    if ($LASTEXITCODE -ne 0) { throw "Inventory staging failed." }
    Write-Host "[15/15] Publishing changed inventories"
    git diff --cached --quiet
    $inventoryDiff = $LASTEXITCODE
    if ($inventoryDiff -eq 0) {
        Write-Host "No publisher metadata changes were found."
    } elseif ($inventoryDiff -eq 1) {
        git commit -m "Update official publisher inventories ($collectionDate $JournalSlot)"
        if ($LASTEXITCODE -ne 0) { throw "Git commit failed." }
    } else { throw 'Inventory comparison failed.' }
    # A previous interrupted or failed push may have left an inventory commit ahead of main.
    # Confirm publication even on a no-change rerun before certifying this slot.
    if ($inventoryDiff -eq 1 -or $ahead.Count) {
        Publish-JournalPulseCommit
    }
    # Keep the slot's full-coverage status truthful, independently of review readiness.
    Set-JournalPulseSlotResult -State $state -JournalSlot $JournalSlot -Success ($Failures.Count -eq 0)
    Save-JournalPulseSlotState -State $state -Path $statePath
    $disposition = Get-JournalPulseReviewDisposition -SuccessfulCollectors @($Successes.ToArray()) -FailedCollectors @($Failures.ToArray())
    if ($disposition.reviewable) {
        # A no-change scan still needs a publication run for its current commit;
        # otherwise the review gate can wait forever for a nonexistent push event.
        if ($inventoryDiff -eq 0 -and $ahead.Count -eq 0) {
            gh workflow run daily-update.yml --repo sungsikeom/jacs-journal-alert --ref main
            if ($LASTEXITCODE -ne 0) { throw 'Cannot request verification publication for unchanged inventories.' }
        }
        Invoke-JournalPulseReviewAfterCollection -RepoRoot $RepoRoot -JournalSlot $JournalSlot -CollectionDate $collectionDate -SuccessfulCollectors @($Successes.ToArray()) -FailedCollectors @($Failures.ToArray())
        $state.notifiedCommit = [string](git rev-parse HEAD)
        Save-JournalPulseSlotState -State $state -Path $statePath
    }
    if ($Failures.Count) { throw ("Collectors failed (verified successful inventories remain eligible for review): " + ($Failures -join "; ")) }
}
finally {
    Stop-Transcript
}

} finally { if ($script:CollectionLock) { $script:CollectionLock.Dispose() } }
