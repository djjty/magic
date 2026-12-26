#requires -Version 5.1
<#
    Shared helpers for running processes in a deliberately minimal environment.

    The verification harness uses these helpers to prove that the installed
    commands work without any host Python, conda, uv-managed Python, GCC or
    other toolchain on PATH.  Only System32 and the installed bin directory are
    on PATH, and PYTHON*/CONDA*/VIRTUAL_ENV are absent.
#>

function ConvertTo-QuotedArgument {
    param([AllowEmptyString()][string]$Value)
    if ($Value -notmatch '[\s"]') { return $Value }
    $sb = New-Object System.Text.StringBuilder
    [void]$sb.Append('"')
    $backslashes = 0
    foreach ($ch in $Value.ToCharArray()) {
        if ($ch -eq '\') { $backslashes++; continue }
        if ($ch -eq '"') {
            if ($backslashes -gt 0) { [void]$sb.Append('\' * (2 * $backslashes + 1)) }
            else { [void]$sb.Append('\') }
            [void]$sb.Append('"')
            $backslashes = 0
            continue
        }
        if ($backslashes -gt 0) { [void]$sb.Append('\' * $backslashes); $backslashes = 0 }
        [void]$sb.Append($ch)
    }
    if ($backslashes -gt 0) { [void]$sb.Append('\' * (2 * $backslashes)) }
    [void]$sb.Append('"')
    return $sb.ToString()
}

function Join-ProcessArguments {
    param([string[]]$ArgumentList)
    $parts = @()
    foreach ($a in $ArgumentList) { $parts += (ConvertTo-QuotedArgument -Value $a) }
    return ($parts -join ' ')
}

<#
.SYNOPSIS
    Start a process with a minimal environment and capture stdout/stderr.

    PATH is exactly $PathValue.  No host Python/conda/uv/GCC variables are
    inherited.  USERPROFILE/APPDATA/LOCALAPPDATA/TEMP are redirected to the
    supplied sandbox directories (created if needed).
#>
function Invoke-SanitizedProcess {
    param(
        [Parameter(Mandatory = $true)][string]$FileName,
        [string[]]$ArgumentList = @(),
        [string]$RawArguments = '',
        [Parameter(Mandatory = $true)][string]$WorkingDirectory,
        [Parameter(Mandatory = $true)][string]$PathValue,
        [Parameter(Mandatory = $true)][string]$UserProfile,
        [Parameter(Mandatory = $true)][string]$TempDir,
        [int]$TimeoutMs = 180000,
        [hashtable]$ExtraEnvironment = @{},
        [byte[]]$StandardInputBytes = $null
    )

    foreach ($d in @($WorkingDirectory, $UserProfile, $TempDir)) {
        if (-not (Test-Path -LiteralPath $d)) {
            New-Item -ItemType Directory -Force -Path $d | Out-Null
        }
    }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FileName
    if ($RawArguments) { $psi.Arguments = $RawArguments }
    else { $psi.Arguments = (Join-ProcessArguments -ArgumentList $ArgumentList) }
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.RedirectStandardInput = $true
    $psi.WorkingDirectory = $WorkingDirectory
    $psi.CreateNoWindow = $false

    $psi.EnvironmentVariables.Clear()
    $sysRoot = $env:SystemRoot
    if (-not $sysRoot) { $sysRoot = 'C:\Windows' }
    $envs = @{
        SystemRoot             = $sysRoot
        windir                 = $sysRoot
        SystemDrive            = $env:SystemDrive
        ComSpec                = (Join-Path $sysRoot 'System32\cmd.exe')
        PATH                   = $PathValue
        PATHEXT                = '.COM;.EXE;.BAT;.CMD'
        OS                     = 'Windows_NT'
        NUMBER_OF_PROCESSORS   = '4'
        PROCESSOR_ARCHITECTURE = 'AMD64'
        TEMP                   = $TempDir
        TMP                    = $TempDir
        USERPROFILE            = $UserProfile
        HOME                   = $UserProfile
        HOMEDRIVE              = (Split-Path -Qualifier $UserProfile).TrimEnd(':')
        HOMEPATH               = ($UserProfile -replace '^[A-Za-z]:', '')
        APPDATA                = (Join-Path $UserProfile 'AppData\Roaming')
        LOCALAPPDATA           = (Join-Path $UserProfile 'AppData\Local')
    }
    foreach ($k in $envs.Keys) { $psi.EnvironmentVariables[$k] = [string]$envs[$k] }
    foreach ($k in $ExtraEnvironment.Keys) { $psi.EnvironmentVariables[$k] = [string]$ExtraEnvironment[$k] }

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $proc = [System.Diagnostics.Process]::Start($psi)
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()
    try {
        if ($null -ne $StandardInputBytes -and $StandardInputBytes.Length -gt 0) {
            $proc.StandardInput.BaseStream.Write($StandardInputBytes, 0, $StandardInputBytes.Length)
            $proc.StandardInput.BaseStream.Flush()
        }
    } catch { }
    try { $proc.StandardInput.Close() } catch { }
    if (-not $proc.WaitForExit($TimeoutMs)) {
        try { $proc.Kill() } catch { }
        $sw.Stop()
        return [pscustomobject]@{
            ExitCode   = -999
            StdOut     = ''
            StdErr     = "TIMEOUT after $TimeoutMs ms"
            TimedOut   = $true
            DurationMs = [int]$sw.ElapsedMilliseconds
        }
    }
    $sw.Stop()
    return [pscustomobject]@{
        ExitCode   = $proc.ExitCode
        StdOut     = $outTask.Result
        StdErr     = $errTask.Result
        TimedOut   = $false
        DurationMs = [int]$sw.ElapsedMilliseconds
    }
}
