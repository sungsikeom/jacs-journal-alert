function Get-VerifiedJournalPublications {
    param([Parameter(Mandatory=$true)][string]$Json, [string]$Commit = '', [string]$NotBefore = '', [scriptblock]$IsDescendant)
    # Assign before enumeration: Windows PowerShell 5.1 can emit the complete
    # ConvertFrom-Json array as one pipeline object.
    $rows = ConvertFrom-Json -InputObject $Json
    foreach ($row in $rows) {
        if ($row.status -ne 'completed' -or $row.conclusion -ne 'success') { continue }
        # PowerShell 7 may deserialize ISO timestamps as DateTime, unlike 5.1.
        # Normalize the field for consistent marker and policy behavior.
        if ($row.createdAt -is [datetime]) { $row.createdAt = $row.createdAt.ToUniversalTime().ToString('o') }
        elseif ($row.createdAt -is [datetimeoffset]) { $row.createdAt = $row.createdAt.ToString('o') }
        $accepted = (!$Commit -and !$NotBefore) -or ($Commit -and $row.headSha -eq $Commit)
        if (!$accepted -and $Commit -and $IsDescendant) {
            # The build may be from a newer commit, but must include the collector commit.
            $accepted = [bool](& $IsDescendant $Commit ([string]$row.headSha))
        } elseif (!$accepted -and !$Commit -and $NotBefore) {
            $accepted = [DateTimeOffset]::Parse([string]$row.createdAt) -ge [DateTimeOffset]::Parse($NotBefore)
        }
        if ($accepted) { Write-Output $row }
    }
}
