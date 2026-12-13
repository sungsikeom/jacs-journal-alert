param(
    [string]$RepositoryPath = (Split-Path $PSScriptRoot -Parent),
    [string]$PythonExecutable
)
$ErrorActionPreference = 'Stop'
if (!$PythonExecutable) {
    $PythonExecutable = (Microsoft.PowerShell.Core\Get-Command python -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
}
if (!(Test-Path -LiteralPath $PythonExecutable -PathType Leaf)) {
    throw 'A real Python executable is required for the harmless --version probe.'
}

function Invoke-ResolutionFixture {
    param([scriptblock]$Assignment, [string]$CandidatePath, [switch]$Missing)
    # Execute only the parsed assignment in a child scope. Neither runner,
    # transcript, scheduler operation, model, nor publication code is invoked.
    & {
        param($FixtureAssignment, $FirstCandidate, $NoCandidate)
        function Get-Command {
            [CmdletBinding()]
            param([string]$Name, [string]$CommandType)
            if ($Name -ne 'python' -or $CommandType -ne 'Application') {
                throw 'Unexpected executable resolution in the fixture.'
            }
            if ($NoCandidate) { throw 'Fixture: Python application is unavailable.' }
            [pscustomobject]@{ Source = $FirstCandidate }
            [pscustomobject]@{ Source = 'C:\UnusedWindowsAppsAliasFixture\python.exe' }
        }
        . $FixtureAssignment
        $pythonExe
    } $Assignment $CandidatePath $Missing.IsPresent
}

$checks = @()
$resolvedForProbe = $null
foreach ($name in @('run_journal_summary_backfill.ps1', 'run_ai_reviews.ps1')) {
    $file = Join-Path (Join-Path $RepositoryPath 'scripts') $name
    $tokens = $null
    $parseErrors = $null
    $ast = [Management.Automation.Language.Parser]::ParseFile($file, [ref]$tokens, [ref]$parseErrors)
    if (@($parseErrors).Count) { throw "$name has PowerShell syntax errors." }
    $assignments = @($ast.FindAll({
        param($node)
        $node -is [Management.Automation.Language.AssignmentStatementAst] -and
        $node.Left -is [Management.Automation.Language.VariableExpressionAst] -and
        $node.Left.VariablePath.UserPath -eq 'pythonExe'
    }, $true))
    if ($assignments.Count -ne 1) { throw "$name must have one explicit Python executable resolver." }
    $assignment = [scriptblock]::Create($assignments[0].Extent.Text)
    $resolved = Invoke-ResolutionFixture -Assignment $assignment -CandidatePath $PythonExecutable
    if ($resolved -isnot [string] -or $resolved -ne $PythonExecutable) {
        throw "$name did not resolve two applications to the first executable string."
    }
    $resolvedForProbe = $resolved
    $missingFailed = $false
    try {
        $unused = Invoke-ResolutionFixture -Assignment $assignment -CandidatePath $PythonExecutable -Missing
    } catch {
        if ($_.Exception.Message -notlike '*Fixture: Python application is unavailable.*') { throw }
        $missingFailed = $true
    }
    if (!$missingFailed) { throw "$name allowed a missing executable to proceed." }
    $checks += [pscustomobject]@{
        script = $name
        syntax_errors = 0
        multiple_candidates_first_string = $true
        missing_executable_stops = $true
        sha256 = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash
    }
}

# This is the only launched program. It does not import project code or run jobs.
$version = & $resolvedForProbe --version
$probeExit = $LASTEXITCODE
if ($probeExit -ne 0) { throw "Resolved Python --version failed with exit $probeExit." }
[pscustomobject]@{
    checks = $checks
    probe_exit = $probeExit
    python_version = ($version | Out-String).Trim()
    runners_executed = $false
} | ConvertTo-Json -Depth 5 -Compress
