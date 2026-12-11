function Get-JournalPulseSlotInventories {
    param([ValidateSet('All','Morning','Evening')][string]$JournalSlot)
    if ($JournalSlot -ne 'Evening') {
        foreach ($name in @('acs','science','nature_communications','nature','nature_machine_intelligence',
            'nature_chemistry','jctc','jcim','jpcl','jcc','chemical_science','expansion_publisher')) {
            "data/${name}_articles.json"
        }
    }
    if ($JournalSlot -ne 'Morning') { 'data/angew_articles.json' }
}

function Get-JournalPulseCollectionDate {
    param([ValidateSet('All','Morning','Evening')][string]$JournalSlot, [DateTimeOffset]$Now = [DateTimeOffset]::Now)
    $kst = $Now.ToOffset([TimeSpan]::FromHours(9))
    # A scheduler catch-up before today's slot belongs to the previous daily trigger.
    if (($JournalSlot -eq 'Morning' -and $kst.Hour -lt 5) -or
        ($JournalSlot -eq 'Evening' -and $kst.Hour -lt 20)) { $kst = $kst.AddDays(-1) }
    $kst.ToString('yyyy-MM-dd')
}

function Read-JournalPulseSlotState {
    param([string]$Path, [string]$Date)
    if (Test-Path -LiteralPath $Path) {
        $state = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($state.date -ne $Date -or $state.Morning -isnot [bool] -or $state.Evening -isnot [bool]) {
            throw "Invalid collector slot state: $Path"
        }
        return $state
    }
    [pscustomobject]@{date=$Date; Morning=$false; Evening=$false; notifiedCommit=''}
}

function Set-JournalPulseSlotResult {
    param($State, [ValidateSet('All','Morning','Evening')][string]$JournalSlot, [bool]$Success)
    if ($JournalSlot -ne 'Evening') { $State.Morning = $Success }
    if ($JournalSlot -ne 'Morning') { $State.Evening = $Success }
}

function Save-JournalPulseSlotState {
    param($State, [string]$Path)
    # The shared collection lock serializes all readers and writers.
    $temp = "$Path.tmp"
    [IO.File]::WriteAllText($temp, ($State | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    if ([IO.File]::Exists($Path)) { [IO.File]::Replace($temp, $Path, [NullString]::Value) }
    else { [IO.File]::Move($temp, $Path) }
}
