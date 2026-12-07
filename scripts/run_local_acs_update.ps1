$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$LogPath = Join-Path $RepoRoot "diagnostics\official-publisher-update.log"
Set-Location $RepoRoot
foreach ($name in @("ACS_CHROME_PROFILE_DIR", "SCIENCE_CHROME_PROFILE_DIR", "PUBLISHER_CHROME_PROFILE_DIR")) {
    if (-not [Environment]::GetEnvironmentVariable($name)) { [Environment]::SetEnvironmentVariable($name, "Default") }
}
$Failures = [System.Collections.Generic.List[string]]::new()

function Invoke-Collector {
    param(
        [Parameter(Mandatory = $true)][string]$Label,
        [Parameter(Mandatory = $true)][string]$Script,
        [string[]]$CollectorArgs = @(),
        [int]$IdleTimeoutMs = 180000
    )

    $Listener = Get-NetTCPConnection -LocalPort 47821,47822,47823 -State Listen -ErrorAction SilentlyContinue
    if ($Listener) {
        throw "A journal receiver is already running on port $($Listener.LocalPort -join ', ')."
    }

    Write-Host "Collecting $Label from its official publisher page"
    $previousIdleTimeout = $env:PUBLISHER_IDLE_TIMEOUT_MS
    try {
        $env:PUBLISHER_IDLE_TIMEOUT_MS = [string]$IdleTimeoutMs
        & node $Script @CollectorArgs
        if ($LASTEXITCODE -ne 0) {
            throw "$Label collector failed with exit code $LASTEXITCODE."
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
    git pull --ff-only
    if ($LASTEXITCODE -ne 0) { throw "Git pull failed." }

    Write-Host "[2/15] JACS"
    Invoke-Collector -Label "JACS" -Script "scripts/receive_acs_collection.mjs"

    Write-Host "[3/15] Science"
    Invoke-Collector -Label "Science Research Articles" -Script "scripts/receive_science_collection.mjs"

    Write-Host "[4/15] Nature Communications"
    Invoke-Collector -Label "Nature Communications" -Script "scripts/audit_nature_year.mjs" -CollectorArgs @("nature", "--merge", "--daily")

    Write-Host "[5/15] Nature"
    Invoke-Collector -Label "Nature" -Script "scripts/audit_nature_year.mjs" -CollectorArgs @("nature-main", "--merge", "--daily")

    Write-Host "[6/15] Nature Machine Intelligence"
    Invoke-Collector -Label "Nature Machine Intelligence" -Script "scripts/audit_nature_year.mjs" -CollectorArgs @("nature-machine-intelligence", "--merge", "--daily")

    Write-Host "[7/15] Nature Chemistry"
    Invoke-Collector -Label "Nature Chemistry" -Script "scripts/audit_nature_year.mjs" -CollectorArgs @("nature-chemistry", "--merge", "--daily")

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
    Invoke-Collector -Label "Chemical Science" -Script "scripts/receive_publisher_collection.mjs" -CollectorArgs @("chemical-science") -IdleTimeoutMs 60000

    Write-Host "[14/15] Building publisher-only site data"
    & py -3 scripts/update_journals.py `
        --acs-file data/acs_articles.json `
        --science-file data/science_articles.json `
        --nature-file data/nature_communications_articles.json `
        --nature-main-file data/nature_articles.json `
        --nature-machine-intelligence-file data/nature_machine_intelligence_articles.json `
        --nature-chemistry-file data/nature_chemistry_articles.json `
        --jctc-file data/jctc_articles.json `
        --jcim-file data/jcim_articles.json `
        --jpcl-file data/jpcl_articles.json `
        --jcc-file data/jcc_articles.json `
        --angew-file data/angew_articles.json `
        --chemical-science-file data/chemical_science_articles.json
    if ($LASTEXITCODE -ne 0) { throw "Publisher inventory merge failed." }

    Write-Host "[15/15] Publishing changed inventories"
    git add data/acs_articles.json data/science_articles.json data/nature_communications_articles.json data/nature_articles.json data/nature_machine_intelligence_articles.json data/nature_chemistry_articles.json `
        data/jctc_articles.json data/jcim_articles.json data/jpcl_articles.json data/jcc_articles.json data/angew_articles.json data/chemical_science_articles.json `
        data/articles.json data/seen_dois.json
    if (git diff --cached --quiet) {
        Write-Host "No publisher metadata changes were found."
        if ($Failures.Count) { throw ("Collectors failed: " + ($Failures -join "; ")) }
        exit 0
    }

    $Date = Get-Date -Format "yyyy-MM-dd"
    git commit -m "Update official publisher inventories ($Date)"
    if ($LASTEXITCODE -ne 0) { throw "Git commit failed." }
    git push
    if ($LASTEXITCODE -ne 0) { throw "Git push failed; local commit retained." }
    if ($Failures.Count) { throw ("Collectors failed: " + ($Failures -join "; ")) }
}
finally {
    Stop-Transcript
}
