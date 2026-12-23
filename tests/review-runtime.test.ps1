$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path $PSScriptRoot -Parent) 'scripts/review_runtime.ps1')

# Mock only Git: do not alter a real checkout, global config or remote.
$script:origin = 'https://github.com/sungsikeom/jacs-journal-alert.git'
$script:branch = 'main'
$script:settings = @{}
$script:commands = [Collections.Generic.List[string]]::new()
$script:pushFailures = 0
$script:rebaseFails = $false
function git {
    $invocation = $args -join ' '
    $script:commands.Add($invocation)
    $global:LASTEXITCODE = 0
    switch -Regex ($invocation) {
        '^remote get-url origin$' { $script:origin; return }
        '^branch --show-current$' { $script:branch; return }
        '^config --get (.+)$' {
            $key = $Matches[1]
            if ($script:settings.ContainsKey($key)) { $script:settings[$key] }
            else { $global:LASTEXITCODE = 1 }
            return
        }
        '^config --local (\S+) (.+)$' { $script:settings[$Matches[1]] = $Matches[2]; return }
        '^var GIT_(AUTHOR|COMMITTER)_IDENT$' { 'fixture'; return }
        '^fetch origin main$' { return }
        '^rebase origin/main$' { if ($script:rebaseFails) { $global:LASTEXITCODE=1 }; return }
        '^rebase --abort$' { return }
        '^-c credential.interactive=never push --dry-run origin HEAD:main$' {
            if ($script:pushFailures -gt 0) { $script:pushFailures--; $global:LASTEXITCODE=1 }
            return
        }
        '^-c credential.interactive=never push origin HEAD:main$' {
            if ($script:pushFailures -gt 0) { $script:pushFailures--; $global:LASTEXITCODE=1 }
            return
        }
        default { throw "Unexpected fixture Git command: $invocation" }
    }
}

Initialize-JournalPulseGitIdentity
if ($script:settings['user.name'] -ne 'Journal Pulse Review Bot' -or !$script:settings['user.email']) { throw 'Missing identity not initialized.' }
if (@($script:commands | Where-Object { $_ -like 'config --local *' }).Count -ne 2) { throw 'Expected precisely two local identity writes.' }

$script:settings['user.name']='Preserved local identity'
$script:settings['user.email']='existing@example.invalid'
$script:commands.Clear()
Initialize-JournalPulseGitIdentity
if ($script:settings['user.name'] -ne 'Preserved local identity' -or $script:settings['user.email'] -ne 'existing@example.invalid' -or @($script:commands | Where-Object {$_ -like 'config --local *'}).Count) { throw 'Existing identity was modified.' }

$script:origin='https://github.com/other/repo.git'
$failed = $false
try { Initialize-JournalPulseGitIdentity } catch { $failed = $_.Exception.Message -like '*Unexpected Git origin*' }
if (!$failed) { throw 'Unexpected origin accepted.' }
$script:origin='https://github.com/sungsikeom/jacs-journal-alert.git'
$script:branch='feature'
$failed=$false
try { Initialize-JournalPulseGitIdentity } catch { $failed=$_.Exception.Message -like '*main branch*' }
if (!$failed) { throw 'Unexpected branch accepted.' }
$script:branch='main'

$script:commands.Clear()
$script:pushFailures=1
Publish-JournalPulseCommit -RetryDelaySeconds 0
if (@($script:commands | Where-Object {$_ -like '*push origin HEAD:main'}).Count -ne 2 -or @($script:commands | Where-Object {$_ -eq 'fetch origin main'}).Count -ne 2) { throw 'Push retry did not refresh main.' }

$script:commands.Clear()
$script:pushFailures=3
$failed=$false
try { Publish-JournalPulseCommit -RetryDelaySeconds 0 } catch { $failed=$_.Exception.Message -like '*bounded retries*' }
if (!$failed -or @($script:commands | Where-Object {$_ -like '*push origin HEAD:main'}).Count -ne 3) { throw 'Retry was not bounded.' }

$script:commands.Clear()
$script:pushFailures=1
Assert-JournalPulsePushAccess
if (@($script:commands | Where-Object {$_ -like '*push --dry-run origin HEAD:main'}).Count -ne 2 -or @($script:commands | Where-Object {$_ -eq 'fetch origin main'}).Count -ne 1) { throw 'Push preflight must refresh once after a race.' }
if (@($script:commands | Where-Object {$_ -like '*push origin HEAD:main'}).Count) { throw 'Preflight performed a real push.' }

$script:commands.Clear()
$script:rebaseFails=$true
$failed=$false
try { Publish-JournalPulseCommit -RetryDelaySeconds 0 } catch { $failed=$_.Exception.Message -like '*checkpoint retained*' }
if (!$failed -or 'rebase --abort' -notin $script:commands -or @($script:commands | Where-Object {$_ -like '*push origin HEAD:main'}).Count) { throw 'Rebase conflict did not fail closed.' }
if (@($script:commands | Where-Object {$_ -match '--force|--global|reset --hard'}).Count) { throw 'Unsafe Git operation called.' }
Write-Host 'Runtime identity, checkout guard, bounded retries, and rebase checkpoint preservation verified.'
