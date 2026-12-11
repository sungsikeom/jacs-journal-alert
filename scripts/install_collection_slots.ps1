[CmdletBinding(SupportsShouldProcess)]
param()
$ErrorActionPreference = 'Stop'
$morning = 'Journal Alert Official Publisher Update'
$evening = 'Journal Alert Angewandte Publisher Update'
$runner = Join-Path $PSScriptRoot 'run_local_acs_update.ps1'
$root = Split-Path $PSScriptRoot -Parent
$original = Export-ScheduledTask -TaskName $morning
if (!$original) { throw 'The existing publisher task definition is required.' }

function New-CollectorSlotXml {
    param([string]$Slot, [int]$Hour, [string]$Name, [string]$Prior)
    [xml]$xml = $original
    $trigger = $xml.Task.Triggers.CalendarTrigger
    $action = $xml.Task.Actions.Exec
    if (@($xml.Task.Triggers.ChildNodes).Count -ne 1 -or @($xml.Task.Actions.ChildNodes).Count -ne 1 -or
        !$trigger -or $trigger.ScheduleByDay.DaysInterval -ne '1' -or !$action -or
        $action.Command -notmatch '(?i)(^|[\\/])powershell(?:\.exe)?$') {
        throw "Unexpected publisher task structure; existing definitions retained."
    }
    if ($action.Arguments -notmatch [regex]::Escape($runner)) { throw "Existing task uses another runner." }
    $action.Arguments = ($action.Arguments -replace '\s+-JournalSlot\s+(Morning|Evening|All)\s*$','') + " -JournalSlot $Slot"
    $xml.Task.RegistrationInfo.URI = "\$Name"
    $now = [DateTimeOffset]::Now.ToOffset([TimeSpan]::FromHours(9))
    $boundary = [DateTimeOffset]::new($now.Year,$now.Month,$now.Day,$Hour,0,0,$now.Offset)
    if ($boundary -le $now) { $boundary = $boundary.AddDays(1) }
    if ($Prior) {
        [xml]$previous = $Prior
        $oldAction = $previous.Task.Actions.Exec
        $previousBoundary = [DateTimeOffset]::Parse([string]$previous.Task.Triggers.CalendarTrigger.StartBoundary)
        if ($oldAction.Arguments -eq $action.Arguments -and $previousBoundary.Offset -eq $now.Offset -and
            $previousBoundary.TimeOfDay -eq [TimeSpan]::FromHours($Hour)) {
            $boundary = $previousBoundary
        }
    }
    $trigger.StartBoundary = $boundary.ToString('yyyy-MM-ddTHH:mm:sszzz')
    return $xml.OuterXml
}

$eveningTask = Get-ScheduledTask -TaskPath '\' | Where-Object TaskName -eq $evening
$priorEvening = if ($eveningTask) { Export-ScheduledTask -TaskName $evening }
if ($priorEvening) {
    [xml]$existing = $priorEvening
    if ($existing.Task.Actions.Exec.Arguments -notmatch ([regex]::Escape($runner) + '"?\s+-JournalSlot Evening$')) {
        throw "An unrelated task already uses the name $evening."
    }
}
$eveningXml = New-CollectorSlotXml -Slot Evening -Hour 20 -Name $evening -Prior $priorEvening
$morningXml = New-CollectorSlotXml -Slot Morning -Hour 5 -Name $morning -Prior $original
if (!$PSCmdlet.ShouldProcess('Desktop01 Journal Pulse daily collectors','Register Morning 05:00 and Evening 20:00 KST')) { return }
if ((Get-ScheduledTask -TaskName $morning).State -eq 'Running' -or ($eveningTask -and $eveningTask.State -eq 'Running')) {
    throw 'A collection task is running. Install after it finishes.'
}
$backup = Join-Path $root ('diagnostics\collection-task-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
New-Item -ItemType Directory -Path $backup | Out-Null
$original | Set-Content -LiteralPath (Join-Path $backup 'morning.xml') -Encoding Unicode
if ($priorEvening) { $priorEvening | Set-Content -LiteralPath (Join-Path $backup 'evening.xml') -Encoding Unicode }
Register-ScheduledTask -TaskName $evening -Xml $eveningXml -Force | Out-Null
try {
    Register-ScheduledTask -TaskName $morning -Xml $morningXml -Force | Out-Null
} catch {
    if ($priorEvening) { Register-ScheduledTask -TaskName $evening -Xml $priorEvening -Force | Out-Null }
    else { Unregister-ScheduledTask -TaskName $evening -Confirm:$false }
    throw
}
Write-Output "Installed 05:00 and 20:00 KST publisher tasks. Previous task definitions: $backup"
