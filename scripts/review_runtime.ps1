# Shared fail-closed preflight for Journal Pulse's Windows automation.
# Never change global Git configuration, credentials, or unrelated checkouts.
function Assert-JournalPulseCheckout {
    $origin = [string](git remote get-url origin)
    if ($LASTEXITCODE -ne 0 -or $origin.TrimEnd('/') -notin @(
        'https://github.com/sungsikeom/jacs-journal-alert.git',
        'https://github.com/sungsikeom/jacs-journal-alert')) {
        throw 'Unexpected Git origin; use a dedicated Journal Pulse checkout.'
    }
    $branch = [string](git branch --show-current)
    if ($LASTEXITCODE -ne 0 -or $branch -ne 'main') {
        throw 'Journal Pulse automation requires the main branch.'
    }
}

function Initialize-JournalPulseGitIdentity {
    Assert-JournalPulseCheckout
    $identity = @{
        'user.name' = 'Journal Pulse Review Bot'
        'user.email' = '41898282+github-actions[bot]@users.noreply.github.com'
    }
    foreach ($key in @('user.name','user.email')) {
        $value = [string](git config --get $key)
        $result = $LASTEXITCODE
        if ($result -eq 1 -or ($result -eq 0 -and [string]::IsNullOrWhiteSpace($value))) {
            git config --local $key $identity[$key]
            if ($LASTEXITCODE -ne 0) { throw "Cannot initialize repository-local Git setting: $key" }
            Write-Host "Initialized repository-local Git setting: $key"
        } elseif ($result -ne 0) { throw "Cannot read Git setting: $key" }
    }
    # Validate both identities without logging personal information.
    foreach ($kind in @('GIT_AUTHOR_IDENT','GIT_COMMITTER_IDENT')) {
        git var $kind | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Git identity validation failed: $kind" }
    }
}

function Assert-JournalPulseCommand {
    param([string[]]$Names)
    foreach ($name in $Names) {
        $app = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($app) { return [string]$app.Source }
    }
    throw ('Required executable missing: ' + ($Names -join ' / '))
}

function Assert-JournalPulseAuth {
    param([string]$Executable, [string[]]$Arguments, [string]$Label)
    $oldPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $Executable @Arguments *> $null
        $status = $LASTEXITCODE
    } finally { $ErrorActionPreference = $oldPreference }
    if ($status -ne 0) { throw "$Label authentication/status check failed; no processing started (exit $status)." }
}

function Initialize-JournalPulseRuntime {
    param([switch]$RequireCodex,[switch]$RequireNode,[string]$PythonExecutable)
    [void](Assert-JournalPulseCommand -Names @('git'))
    $gh = Assert-JournalPulseCommand -Names @('gh')
    Initialize-JournalPulseGitIdentity
    if ($PythonExecutable) {
        & $PythonExecutable -c 'import sys; assert sys.version_info >= (3, 10), "Python 3.10+ required"'
        if ($LASTEXITCODE -ne 0) { throw 'Python executable/version validation failed.' }
    }
    if ($RequireNode) { [void](Assert-JournalPulseCommand -Names @('node')) }
    Assert-JournalPulseAuth -Executable $gh -Arguments @('auth','status','--hostname','github.com') -Label 'GitHub CLI'
    if ($RequireCodex) {
        $codex = Assert-JournalPulseCommand -Names @('codex.cmd','codex')
        Assert-JournalPulseAuth -Executable $codex -Arguments @('login','status') -Label 'Codex CLI'
    }
    $env:GIT_TERMINAL_PROMPT = '0'
    Write-Host 'Journal Pulse runtime preflight passed.'
}

function Sync-JournalPulseMain {
    git fetch origin main
    if ($LASTEXITCODE -ne 0) { throw 'Git fetch failed; local checkpoint retained.' }
    git rebase origin/main
    if ($LASTEXITCODE -ne 0) {
        git rebase --abort *> $null
        throw 'Git rebase failed; local checkpoint retained. No force push or reset was attempted.'
    }
}

function Publish-JournalPulseCommit {
    param([ValidateRange(1,5)][int]$Attempts=3,[ValidateRange(0,60)][int]$RetryDelaySeconds=5)
    Assert-JournalPulseCheckout
    for ($attempt=1; $attempt -le $Attempts; $attempt++) {
        Sync-JournalPulseMain
        git -c credential.interactive=never push origin HEAD:main
        if ($LASTEXITCODE -eq 0) { return }
        if ($attempt -lt $Attempts) {
            Write-Warning "Git push attempt $attempt declined; refreshing main before retry."
            if ($RetryDelaySeconds) { Start-Sleep -Seconds $RetryDelaySeconds }
        }
    }
    throw 'Git push failed after bounded retries; local checkpoint retained.'
}

function Assert-JournalPulsePushAccess {
    # A dry run checks the actual Git transport without updating remote refs.
    for ($attempt=1; $attempt -le 2; $attempt++) {
        $oldPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            git -c credential.interactive=never push --dry-run origin HEAD:main *> $null
            $result = $LASTEXITCODE
        } finally { $ErrorActionPreference = $oldPreference }
        if ($result -eq 0) { return }
        # A metadata workflow can advance main even between fetch and a dry run.
        # Refresh once before declaring a configuration/transport failure.
        if ($attempt -eq 1) { Sync-JournalPulseMain }
    }
    throw 'Git push preflight failed after a refresh; no model/collection work started. Check Git credentials or branch permission.'
}

function Open-JournalPulseRunnerLock {
    param([Parameter(Mandatory=$true)][string]$Path)
    try { return [IO.File]::Open($Path,'OpenOrCreate','ReadWrite','None') }
    catch {
        $cause=$_.Exception
        while($cause.InnerException){$cause=$cause.InnerException}
        # Windows sharing/lock violations alone mean another worker owns it.
        # Access denied, missing directories, disk errors etc. must fail loudly.
        if($cause -is [IO.IOException] -and (($cause.HResult -band 65535) -in @(32,33))) { return $null }
        throw "Cannot open the Journal Pulse runner lock: $($cause.GetType().Name): $($cause.Message)"
    }
}
