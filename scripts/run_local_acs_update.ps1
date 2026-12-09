$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "acquire_collection_lock.ps1")
try {
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$LogPath = Join-Path $RepoRoot "diagnostics\official-publisher-update.log"
Set-Location $RepoRoot
. (Join-Path $PSScriptRoot 'review_after_collection.ps1')
foreach ($name in @("ACS_CHROME_PROFILE_DIR", "SCIENCE_CHROME_PROFILE_DIR", "PUBLISHER_CHROME_PROFILE_DIR")) {
    if (-not [Environment]::GetEnvironmentVariable($name)) { [Environment]::SetEnvironmentVariable($name, "Default") }
}
$Failures = [System.Collections.Generic.List[string]]::new()

# Weekdays use the four-clean-page overlap scan. Saturday is the weekly
# full audit; Sunday retries only journals without a successful weekend audit.
function Get-NatureCollectorArgs {
    param([string]$Key, [string]$Inventory)
    $now = Get-Date
    $day = [int]$now.DayOfWeek
    $full = $false
    if ($day -eq 6 -or $day -eq 0) {
        $saturday = $now.Date.AddDays($(if ($day -eq 0) { -1 } else { 0 }))
        $payload = Get-Content -LiteralPath (Join-Path $RepoRoot $Inventory) -Raw -Encoding UTF8 | ConvertFrom-Json
        $last = [datetimeoffset]::MinValue
        $parsed = [datetimeoffset]::TryParse([string]$payload.last_full_audit_at, [ref]$last)
        $full = -not ($parsed -and $last.LocalDateTime -ge $saturday -and $last.LocalDateTime -le $now)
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
    Write-Host "[1/15] Updating the local repository"
    $env:GIT_TERMINAL_PROMPT = "0"
    git diff --cached --quiet
    if ($LASTEXITCODE -ne 0) { throw "Existing staged changes; refusing automatic commit." }
    gh auth status
    if ($LASTEXITCODE -ne 0) { throw "GitHub authentication required." }
    git pull --ff-only
    if ($LASTEXITCODE -ne 0) { throw "Git pull failed." }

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
    Invoke-Collector -Label "Journal of Computational Chemistry" -Script "scripts/receive_publisher_collection.mjs" -CollectorArgs @("jcc") -IdleTimeoutMs 60000

    Write-Host "[12/15] Angewandte"
    Invoke-Collector -Label "Angewandte" -Script "scripts/receive_publisher_collection.mjs" -CollectorArgs @("angew")

    Write-Host "[13/15] Chemical Science"
    Invoke-Collector -Label "Chemical Science" -Script "scripts/audit_rsc_issues.mjs" -CollectorArgs @("--merge")

    $expansionArgs = @("--merge")
    if ((Get-Date).DayOfWeek -eq "Saturday") { $expansionArgs += "--full" }
    Invoke-Collector -Label "2026 expansion journals" -Script "scripts/collect_expansion_publishers.mjs" -CollectorArgs $expansionArgs

    Write-Host "[14/15] Preparing official inventories (GitHub Actions builds site data)"
    git add data/acs_articles.json data/science_articles.json data/nature_communications_articles.json data/nature_articles.json data/nature_machine_intelligence_articles.json data/nature_chemistry_articles.json `
        data/jctc_articles.json data/jcim_articles.json data/jpcl_articles.json data/jcc_articles.json data/angew_articles.json data/chemical_science_articles.json
    if ($LASTEXITCODE -ne 0) { throw "Inventory staging failed." }
    if (Test-Path "data/expansion_publisher_articles.json") {
        git add data/expansion_publisher_articles.json
        if ($LASTEXITCODE -ne 0) { throw "Expansion inventory staging failed." }
    }
    Write-Host "[15/15] Publishing changed inventories"
    git diff --cached --quiet
    $inventoryDiff = $LASTEXITCODE
    if ($inventoryDiff -eq 0) {
        Write-Host "No publisher metadata changes were found."
        if ($Failures.Count) { throw ("Collectors failed: " + ($Failures -join "; ")) }
        Invoke-JournalPulseReviewAfterCollection -RepoRoot $RepoRoot
        exit 0
    }
    if ($inventoryDiff -ne 1) { throw 'Inventory comparison failed.' }

    $Date = Get-Date -Format "yyyy-MM-dd"
    git commit -m "Update official publisher inventories ($Date)"
    if ($LASTEXITCODE -ne 0) { throw "Git commit failed." }
    git -c credential.interactive=never push
    if ($LASTEXITCODE -ne 0) { throw "Git push failed; local commit retained." }
    if ($Failures.Count) { throw ("Collectors failed: " + ($Failures -join "; ")) }
    Invoke-JournalPulseReviewAfterCollection -RepoRoot $RepoRoot
}
finally {
    Stop-Transcript
}

} finally { if ($script:CollectionLock) { $script:CollectionLock.Dispose() } }
