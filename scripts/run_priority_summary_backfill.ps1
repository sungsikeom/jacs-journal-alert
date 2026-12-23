param(
    [string]$Repo = (Split-Path $PSScriptRoot -Parent),
    [string]$LegacySuccessLog,
    [ValidateRange(1,50)][int]$BatchSize=25,
    [ValidateRange(1,20)][int]$MaxRounds=10,
    [ValidateRange(1,5)][int]$MaxConsecutiveFailures=3,
    [string]$ScheduledTaskName
)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'review_runtime.ps1')
if ($ScheduledTaskName -and $ScheduledTaskName -ne 'Journal Pulse Priority Summary Recovery') {
    throw 'Refusing to alter an unrelated scheduled task.'
}
$dir=Join-Path $HOME 'journal-pulse-review-logs'
New-Item -ItemType Directory -Force $dir | Out-Null
$lock=$null
try {
    $lock=[IO.File]::Open((Join-Path $dir 'runner.lock'),'OpenOrCreate','ReadWrite','None')
} catch {
    Write-Output 'A review/summary runner already holds the shared lock; no duplicate work started.'
    exit 0
}
$env:PYTHONUTF8='1'
$env:PYTHONUNBUFFERED='1'
$env:GIT_TERMINAL_PROMPT='0'
$statePath=Join-Path $dir 'priority-summary-recovery.json'
$previousFailures=0
$exitCode=1
$transcriptStarted=$false
$complete=$false
$state=@{version=1;state='starting';repo=$Repo;failures=0;started_at=[DateTimeOffset]::Now.ToString('o')}
function Save-State([string]$Mode) {
    $state.state=$Mode
    $state.updated_at=[DateTimeOffset]::Now.ToString('o')
    $tmp=$statePath+'.tmp'
    $state | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $tmp -Encoding UTF8
    Move-Item -LiteralPath $tmp -Destination $statePath -Force
}
function Save-PriorityCheckpoint {
    foreach($line in @(git status --porcelain)) {
        if($line.Length -lt 4 -or $line.Substring(3).Trim('"') -ne 'data/paper_summaries.json') {
            throw "Unexpected working-tree change retained: $line"
        }
    }
    if (!(Test-Path -LiteralPath 'data/paper_summaries.json')) { throw 'Public summary checkpoint file missing.' }
    # Validate the entire document before committing an interrupted write.
    & $pythonExe -c "import json; from pathlib import Path; s=json.loads(Path('data/paper_summaries.json').read_text(encoding='utf-8')); assert s.get('version') == 1 and isinstance(s.get('items'),dict)"
    if($LASTEXITCODE -ne 0){throw 'Summary checkpoint is not valid JSON; preserved.'}
    git add -- data/paper_summaries.json
    if($LASTEXITCODE -ne 0){throw 'Summary staging failed.'}
    git diff --cached --quiet
    $difference=$LASTEXITCODE
    if($difference -eq 1) {
        git commit -m 'Checkpoint verified priority Nature journal summaries [skip journal notification]'
        if($LASTEXITCODE -ne 0){throw 'Summary checkpoint commit failed.'}
    } elseif ($difference -ne 0) {throw 'Summary checkpoint comparison failed.'}
}
function Get-PriorityPlan($Journal) {
    $argsList=@('scripts/summarize_articles.py','--journal',$Journal.Name,'--all-existing','--limit',[string]$BatchSize,'--checkpoint-dir',$Journal.Checkpoint,'--plan')
    $raw=& $pythonExe @argsList
    if($LASTEXITCODE -ne 0){throw "Priority plan failed: $($Journal.Name)"}
    return (($raw -join "`n") | ConvertFrom-Json)
}
try {
    Start-Transcript -Path (Join-Path $dir ('priority-recovery-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'.log'))
    $transcriptStarted=$true
    if(Test-Path -LiteralPath $statePath) {
        $previous=Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 | ConvertFrom-Json
        if($previous.repo -eq $Repo) {
            if($previous.state -eq 'completed' -and $ScheduledTaskName) {
                $complete=$true
            } else {
                $previousFailures=[int]$previous.failures
            }
        }
    }
    # The legacy worker is allowed to finish without an interruption. Its
    # success message is written only after all priority passes have ended.
    if($LegacySuccessLog -and (Test-Path -LiteralPath $LegacySuccessLog)) {
        $legacyComplete = Select-String -LiteralPath $LegacySuccessLog -Pattern 'Ordinary full-queue review resumed after priority passes\.' -Quiet
        if($legacyComplete) { $complete=$true }
    }
    if($complete) {
        Write-Host 'Priority passes already completed; no duplicate recovery needed.'
        $state.failures=0
        Save-State 'completed'
        $exitCode=0
    } elseif($previousFailures -ge $MaxConsecutiveFailures) {
        $state.failures=$previousFailures
        Save-State 'needs_manual_attention'
        Write-Warning 'Repeated recovery failures; automatic retries suspended with checkpoints retained.'
    } else {
        Set-Location -LiteralPath $Repo
        $pythonExe=(Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
        Initialize-JournalPulseRuntime -RequireCodex -PythonExecutable $pythonExe
        $state.failures=$previousFailures
        Save-State 'recovering_checkpoint'
        Save-PriorityCheckpoint
        Publish-JournalPulseCommit
        $deadline=(Get-Date).AddMinutes(5)
        do {
            & $pythonExe scripts/publication_gate.py
            if($LASTEXITCODE -eq 0){break}
            if((Get-Date) -ge $deadline){throw 'Live inventory verification timed out; checkpoint retained.'}
            Start-Sleep -Seconds 10
            Sync-JournalPulseMain
        } while($true)
        Assert-JournalPulsePushAccess
        # Push preflight may have refreshed main: re-check the exact inventory.
        & $pythonExe scripts/publication_gate.py
        if($LASTEXITCODE -ne 0){throw 'Live inventory changed during preflight; retry later.'}
        $journals=@(
            @{Name='Nature Computational Science';Checkpoint='diagnostics/nature-computational-science-summaries'},
            @{Name='Nature Machine Intelligence';Checkpoint='diagnostics/nature-machine-intelligence-summaries'}
        )
        for($round=1;$round -le $MaxRounds;$round++) {
            $attempted=$false
            foreach($j in $journals) {
                $plan=Get-PriorityPlan $j
                if($plan.actionable -eq 0){continue}
                $attempted=$true
                $state.journal=$j.Name
                $state.round=$round
                $state.actionable=$plan.actionable
                Save-State 'generating'
                $argsList=@('scripts/summarize_articles.py','--journal',$j.Name,'--all-existing','--limit',[string]$BatchSize,'--checkpoint-dir',$j.Checkpoint)
                $old=$ErrorActionPreference
                try {
                    $ErrorActionPreference='Continue'
                    & $pythonExe @argsList 2>&1 | ForEach-Object {Write-Host $_.ToString()}
                    $code=$LASTEXITCODE
                } finally {$ErrorActionPreference=$old}
                Save-PriorityCheckpoint
                Publish-JournalPulseCommit
                $after=Get-PriorityPlan $j
                $state.available=$after.already_available
                $state.deferred=$after.deferred
                $state.actionable=$after.actionable
                Save-State 'wave_published'
                if($code -notin @(0,2)){throw "Summary generation failed for $($j.Name) (exit $code); checkpoint retained."}
                # If everything in the wave failed, don't hammer a broken model
                # service. Resume after the scheduled retry/backoff.
                if($after.already_available -le $plan.already_available -and $after.actionable -gt 0) {
                    throw "No summaries completed in the wave for $($j.Name); checkpoint retained."
                }
                $previousFailures=0
                $state.failures=0
                Save-State 'wave_published'
            }
            if(!$attempted){break}
        }
        $final=@()
        foreach($j in $journals) {
            $p=Get-PriorityPlan $j
            $final+=@{journal=$j.Name;available=$p.already_available;remaining=$p.remaining;actionable=$p.actionable;deferred=$p.deferred}
        }
        $state.journals=$final
        if(@($final | Where-Object {$_.actionable -gt 0}).Count) {
            Save-State 'pending_more_waves'
            # A finite scheduled pass can be continued by the next trigger.
            $exitCode=0
        } else {
            Save-State 'completed'
            $complete=$true
            $exitCode=0
        }
    }
} catch {
    $state.failures=$previousFailures+1
    $state.error=$_.Exception.Message
    if($state.failures -ge $MaxConsecutiveFailures){Save-State 'needs_manual_attention'}else{Save-State 'retry_pending'}
    Write-Error -ErrorRecord $_ -ErrorAction Continue
    $exitCode=1
} finally {
    try { if($transcriptStarted){Stop-Transcript -ErrorAction Continue} }
    finally {if($lock){$lock.Dispose()}}
}
if($ScheduledTaskName -and ($complete -or $state.failures -ge $MaxConsecutiveFailures)) {
    Disable-ScheduledTask -TaskName $ScheduledTaskName | Out-Null
}
if($complete -and !$LegacySuccessLog -or ($complete -and $LegacySuccessLog -and !$legacyComplete)) {
    # Release the shared lock before starting the existing ordinary task.
    if((Get-ScheduledTask -TaskName 'Journal Pulse AI Review').State -ne 'Running') {
        Start-ScheduledTask -TaskName 'Journal Pulse AI Review'
    }
}
exit $exitCode
