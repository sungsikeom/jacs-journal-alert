param(
    [string]$Since = "",
    [string[]]$Only = @(),
    [switch]$NoVisibleFallback
)
$ErrorActionPreference = "Stop"
Set-Location (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
if ($Since) {
    $parsed = [datetime]::ParseExact($Since, "yyyy-MM-dd", [Globalization.CultureInfo]::InvariantCulture)
    if ($parsed.Date -gt (Get-Date).Date) { throw "Since must not be in the future." }
}
$busy = Get-NetTCPConnection -LocalPort 47821,47822,47823 -State Listen -ErrorAction SilentlyContinue
if ($busy) { throw "A receiver is running. Finish it before rechecking." }
$all = @(
    @{Key="jctc"; File="jctc_articles.json"; Type="acs"},
    @{Key="acs"; File="acs_articles.json"; Type="acs"},
    @{Key="jcim"; File="jcim_articles.json"; Type="acs"},
    @{Key="jpcl"; File="jpcl_articles.json"; Type="acs"},
    @{Key="nature-machine-intelligence"; File="nature_machine_intelligence_articles.json"; Type="nature"},
    @{Key="nature-chemistry"; File="nature_chemistry_articles.json"; Type="nature"},
    @{Key="nature-main"; File="nature_articles.json"; Type="nature"},
    @{Key="nature"; File="nature_communications_articles.json"; Type="nature"},
    @{Key="science"; File="science_articles.json"; Type="science"},
    @{Key="jcc"; File="jcc_articles.json"; Type="publisher"},
    @{Key="angew"; File="angew_articles.json"; Type="publisher"},
    @{Key="chemical-science"; File="chemical_science_articles.json"; Type="rsc"}
)
if ($Only.Count) {
    foreach ($key in $Only) { if ($key -notin @($all | ForEach-Object {$_.Key})) { throw "Unknown journal: $key" } }
    $all = @($all | Where-Object {$_.Key -in $Only})
}
$envNames = @("JOURNAL_RECHECK_SINCE","ACS_CHROME_PROFILE_DIR","SCIENCE_CHROME_PROFILE_DIR","PUBLISHER_CHROME_PROFILE_DIR")
$old = @{}
foreach ($name in $envNames) { $old[$name] = [Environment]::GetEnvironmentVariable($name,"Process") }
if ($Since) { $env:JOURNAL_RECHECK_SINCE = $Since }
foreach ($name in $envNames[1..3]) { if (-not $old[$name]) { [Environment]::SetEnvironmentVariable($name,"Default","Process") } }
New-Item -ItemType Directory -Force diagnostics | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$log = "diagnostics/recheck-$stamp.log"
$report = "diagnostics/recheck-$stamp.json"
$results = @()
function Read-Inventory($file) {
    Get-Content (Join-Path "data" $file) -Raw -Encoding UTF8 | ConvertFrom-Json -ErrorAction Stop
}
# Windows PowerShell 5.1 transcripts do not reliably capture native process output.
# Explicitly stream both stdout and stderr to a per-collector log and the console.
function Invoke-LoggedNative {
    param([string]$Program, [string[]]$Arguments)
    $previousPreference = $ErrorActionPreference
    $script:CollectorTail = @()
    try {
        $ErrorActionPreference = "Continue"
        & $Program @Arguments 2>&1 | ForEach-Object {
            $line = $_.ToString()
            Add-Content -LiteralPath $script:CollectorLog -Value $line -Encoding UTF8 -ErrorAction Stop
            Write-Host $line
            $script:CollectorTail = @($script:CollectorTail + $line | Select-Object -Last 8)
        }
        $script:CollectorExitCode = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previousPreference
    }
}
function Invoke-Visible($key) {
    if ($key -eq "acs") { Invoke-LoggedNative node @("scripts/receive_acs_collection.mjs") }
    elseif ($key -eq "science") { Invoke-LoggedNative node @("scripts/receive_science_collection.mjs") }
    else { Invoke-LoggedNative node @("scripts/receive_publisher_collection.mjs", $key) }
}
Start-Transcript -Path $log
try {
    foreach ($j in $all) {
        $key = $j.Key
        $status = "FAILED"
        $mode = $j.Type
        $note = ""
        $before = $null
        $after = $null
        $script:CollectorLog = "diagnostics/recheck-$stamp-$key.native.log"
        $script:CollectorTail = @()
        $script:CollectorExitCode = $null
        Write-Host "===== $key ====="
        try {
            $before = Read-Inventory $j.File
            if ($j.Type -eq "acs") {
                $mode = "headless"
                Invoke-LoggedNative node @("scripts/collect_acs_headless.mjs", $key, "--merge")
                $code = $script:CollectorExitCode
                if ($code -ne 0 -and -not $NoVisibleFallback) {
                    Write-Warning "Headless not verified; using existing visible collector."
                    $mode = "visible-fallback"
                    Invoke-Visible $key
                    $code = $script:CollectorExitCode
                }
            } elseif ($j.Type -eq "nature") {
                $mode = "headless"
                Invoke-LoggedNative node @("scripts/audit_nature_year.mjs", $key, "--merge", "--daily")
                $code = $script:CollectorExitCode
            } elseif ($j.Type -eq "rsc") {
                $mode = "crossref-supplement"
                Invoke-LoggedNative py @("-3", "scripts/audit_rsc_crossref.py")
                $code = $script:CollectorExitCode
                if ($code -eq 0) {
                    $status = "SUPPLEMENT_ONLY"
                    $note = "RSC official date-plus-three-page filter not validated; Crossref comparison only."
                }
            } else {
                $mode = "visible"
                Invoke-Visible $key
                $code = $script:CollectorExitCode
            }
            if ($code -ne 0) { throw "Collector exit $code." }
            $after = Read-Inventory $j.File
            if ($j.Type -ne "rsc") {
                if ($before.collected_at -eq $after.collected_at) { throw "Inventory timestamp unchanged." }
                $ids = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
                foreach ($a in $after.articles) { if (-not $ids.Add([string]$a.doi)) { throw "Duplicate DOI: $($a.doi)" } }
                if ($ids.Count -ne $after.article_count) { throw "Inventory count mismatch." }
                foreach ($a in $before.articles) { if (-not $ids.Contains([string]$a.doi)) { throw "Existing DOI missing: $($a.doi)" } }
                $status = if ($after.article_count -gt $before.article_count) {"SUCCESS"} else {"NO_UPDATE"}
            }
        } catch {
            $status = "FAILED"
            $note = $_.Exception.Message
            if ($script:CollectorTail.Count) {
                $note += " | Last output: " + ($script:CollectorTail -join " | ")
            }
            try { $after = Read-Inventory $j.File } catch { $after = $null }
            Write-Warning "$key : $note"
        }
        $results += [PSCustomObject]@{Journal=$key; Status=$status; Mode=$mode; Before=$before.article_count; After=$after.article_count; CollectedAt=$after.collected_at; Note=$note; NativeLog=$script:CollectorLog}
        $results | ConvertTo-Json -Depth 4 | Set-Content $report -Encoding UTF8
    }
    $results | Format-Table Journal,Status,Mode,Before,After -AutoSize
    Write-Host "Report: $report; log: $log"
    Write-Host "Local files only. No Git commit or publication."
    if (@($results | Where-Object {$_.Status -in @("FAILED","SUPPLEMENT_ONLY")}).Count) { exit 1 }
} finally {
    foreach ($name in $envNames) { [Environment]::SetEnvironmentVariable($name,$old[$name],"Process") }
    Stop-Transcript
}
