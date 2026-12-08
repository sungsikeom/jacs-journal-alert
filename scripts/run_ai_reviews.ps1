param([int]$Limit = 20)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$env:GIT_TERMINAL_PROMPT = "0"
$env:PYTHONUTF8 = "1"
$logDir = Join-Path $HOME "journal-pulse-review-logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
Start-Transcript -Path (Join-Path $logDir ("review-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".log"))
try {
    if (git status --porcelain) { throw "Working tree is not clean; refusing automatic mutation." }
    git fetch origin main
    if ($LASTEXITCODE -ne 0) { throw "Git fetch failed." }
    git merge --ff-only origin/main
    if ($LASTEXITCODE -ne 0) { throw "Git update failed; local commits preserved." }
    python scripts/review_journals.py --limit $Limit
    $reviewExit = $LASTEXITCODE
    if (!(Test-Path data/review-state.json)) { throw "Review state missing." }
    git add -- data/ai_reviews.json data/review-state.json
    if ($LASTEXITCODE -ne 0) { throw "Review staging failed." }
    git diff --cached --quiet
    if ($LASTEXITCODE -eq 1) {
        git commit -m "Update independent AI journal reviews"
        if ($LASTEXITCODE -ne 0) { throw "Review commit failed." }
    } elseif ($LASTEXITCODE -ne 0) { throw "Git diff failed." }
    git -c credential.interactive=never push origin HEAD:main
    if ($LASTEXITCODE -ne 0) { throw "Review push failed; local commit retained." }
    if ($reviewExit -ne 0) { throw "Review verification failed (see log and feed)." }
} finally {
    Stop-Transcript
}
