function Get-VerifiedJournalPublications {
    param([Parameter(Mandatory=$true)][string]$Json, [string]$Commit = '', [string]$NotBefore = '')
    # Assign before enumeration: Windows PowerShell 5.1 can emit the complete
    # ConvertFrom-Json array as one pipeline object.
    $rows = ConvertFrom-Json -InputObject $Json
    foreach ($row in $rows) {
        if ($row.status -ne 'completed' -or $row.conclusion -ne 'success') { continue }
        $accepted = (!$Commit -and !$NotBefore) -or ($Commit -and $row.headSha -eq $Commit)
        if (!$accepted -and $NotBefore) {
            $accepted = [DateTimeOffset]::Parse([string]$row.createdAt) -ge [DateTimeOffset]::Parse($NotBefore)
        }
        if ($accepted) { Write-Output $row }
    }
}
