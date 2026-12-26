param([string]$Python = "python")

$ErrorActionPreference = "Stop"
# Read native exit codes ourselves (the JIT deliberately returns 42).
$PSNativeCommandUseErrorActionPreference = $false
$root = Split-Path -Parent $PSScriptRoot
$project = Join-Path ([System.IO.Path]::GetTempPath()) ("magic e2e " + [guid]::NewGuid().ToString("N"))
$oldPythonPath = $env:PYTHONPATH
$exitCode = 0

function Invoke-Checked {
    param([string]$Command, [string[]]$Arguments, [int]$ExpectedExit = 0)
    $output = @(& $Command @Arguments)
    if ($LASTEXITCODE -ne $ExpectedExit) {
        throw "$Command $Arguments exited with $LASTEXITCODE (expected $ExpectedExit)`n$($output -join "`n")"
    }
    return $output
}

function Assert-SmokeOutput {
    param([string]$Step, [string[]]$Output, [switch]$Jit)
    $expected = @("Hello from Magic", "42")
    if ($Jit) { $expected = @("42") }
    if (($Output -join "`n") -cne ($expected -join "`n")) {
        throw "$Step produced unexpected output:`n$($Output -join "`n")"
    }
    Write-Host "$Step passed"
}

try {
    $env:PYTHONPATH = $root
    if ($oldPythonPath) {
        $env:PYTHONPATH += [System.IO.Path]::PathSeparator + $oldPythonPath
    }
    Invoke-Checked $Python @("-m", "magic", "mago", "init", "smoke", "--path", $project) | Out-Host
    $entry = Join-Path $project "src/smoke.magic"
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "e2e.magic") -Destination $entry
    # Windows JIT isolates native runtimes in a subprocess. Assert the CLI's
    # own output (the entry's return value), not the worker's stdout.
    Assert-SmokeOutput "JIT" (Invoke-Checked $Python @("-m", "magic", $entry, "--fn", "smoke_value") 42) -Jit

    $suffix = if ($env:OS -eq "Windows_NT") { ".exe" } else { "" }
    $native = Join-Path $project "smoke-magic$suffix"
    $managed = Join-Path $project "smoke-mago$suffix"
    Invoke-Checked $Python @("-m", "magic", "build", $entry, "-o", $native) | Out-Host
    Assert-SmokeOutput "magic build" (Invoke-Checked $native @())
    Invoke-Checked $Python @("-m", "magic", "mago", "build", "--project", $project, "-o", $managed) | Out-Host
    Assert-SmokeOutput "mago build" (Invoke-Checked $managed @())
} catch {
    [Console]::Error.WriteLine($_)
    $exitCode = 1
} finally {
    $env:PYTHONPATH = $oldPythonPath
    if (Test-Path -LiteralPath $project) {
        try {
            Remove-Item -LiteralPath $project -Recurse -Force
        } catch {
            Start-Sleep -Seconds 2
            Remove-Item -LiteralPath $project -Recurse -Force
        }
    }
}
exit $exitCode
