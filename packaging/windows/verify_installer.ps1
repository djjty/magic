#requires -Version 5.1
<#
.SYNOPSIS
    End-to-end verification of the built Magic Windows installer.

.DESCRIPTION
    Runs a complete acceptance test against the real installer:
      1. silent per-user install into a fresh temp directory whose path contains spaces,
      2. installed-file / PATH / Start Menu / uninstall-registration checks,
      3. clean-environment execution with PATH limited to System32 + <install>\bin
         (no host Python, conda, uv Python or GCC; PYTHON*/CONDA*/VIRTUAL_ENV scrubbed):
           where magic/gcc/python, magic --version/--help,
           JIT execution that compiles the bundled C runtime (magic_time),
           AOT `magic build` -> native exe -> run with PATH=System32 only,
           mago init/build/run, magic-lsp and magic-dap initialize handshakes,
      4. relocation: copy the whole install tree to a new path and repeat JIT/AOT/mago,
      5. silent uninstall: PATH restored exactly, shortcuts + uninstall registry entry
         removed, install dir removed, relocated copy still works,
      6. temp/relocation cleanup.

    All checks are recorded; the script exits 0 only if every check passed and
    the user's PATH / registry / Start Menu state was left clean.

.PARAMETER InstallerPath
    Path to Magic-<version>-windows-x64-setup.exe.

.PARAMETER InstallDir
    Optional custom install directory (must not exist).  Default:
    %TEMP%\magic-installer-verify-<timestamp>\Magic Install Test

.PARAMETER ReportPath
    Optional transcript file (e.g. dist\installer\VERIFICATION.txt).

.PARAMETER KeepTemp
    Do not delete the temp test tree (useful for debugging failures).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$InstallerPath,
    [string]$InstallDir = '',
    [string]$ReportPath = '',
    [switch]$KeepTemp,
    [int]$CommandTimeoutMs = 240000,
    [int]$UninstallTimeoutSec = 120
)

$ErrorActionPreference = 'Stop'
$ScriptDir = $PSScriptRoot
. (Join-Path $ScriptDir 'sanitized.ps1')

$script:Passed = 0
$script:Failed = 0
$script:Uninstalled = $false
$script:RelocatedDir = ''
$script:BaseDir = ''
$script:InstallDirResolved = ''
$script:BeforePath = $null
$script:TranscriptStarted = $false
$script:GroupExistedBefore = $false

function Write-Section {
    param([string]$Title)
    Write-Host ''
    Write-Host ('=' * 78)
    Write-Host $Title
    Write-Host ('=' * 78)
}

function Check {
    param([string]$Name, [bool]$Condition, [string]$Detail = '')
    if ($Condition) {
        $script:Passed++
        Write-Host "[PASS] $Name"
    } else {
        $script:Failed++
        Write-Host "[FAIL] $Name"
    }
    if ($Detail) {
        foreach ($line in ($Detail -split "`r?`n")) { Write-Host "       $line" }
    }
}

function Show-CommandResult {
    param([string]$Label, $Result, [switch]$Always)
    Write-Host ("  {0} -> exit={1}, {2} ms" -f $Label, $Result.ExitCode, $Result.DurationMs)
    if ($Always -or $Result.StdOut.Trim() -or $Result.StdErr.Trim()) {
        if ($Result.StdOut.Trim()) {
            Write-Host '    stdout:'
            foreach ($line in ($Result.StdOut.TrimEnd() -split "`r?`n")) { Write-Host "      $line" }
        }
        if ($Result.StdErr.Trim()) {
            Write-Host '    stderr:'
            foreach ($line in ($Result.StdErr.TrimEnd() -split "`r?`n")) { Write-Host "      $line" }
        }
    }
}

function Write-Utf8NoBom {
    param([string]$Path, [string]$Text)
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Text, $enc)
}

function Remove-Tree {
    param([string]$Path)
    if ($Path -and (Test-Path -LiteralPath $Path)) {
        $full = [System.IO.Path]::GetFullPath($Path)
        & cmd.exe /d /c "rmdir /s /q `"$full`"" | Out-Null
        if (Test-Path -LiteralPath $full) {
            Remove-Item -LiteralPath $full -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

function Copy-Tree {
    param([string]$Source, [string]$Destination, [string]$Label)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $out = & robocopy.exe $Source $Destination /E /NFL /NDL /NJH /NJS /NP 2>&1 | Out-String
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $old
    }
    if ($code -ge 8) { throw "$Label failed (robocopy exit $code)`n$out" }
}

function Normalize-UserPath {
    param($Value)
    if ($null -eq $Value) { return '' }
    return ([string]$Value).Trim().TrimEnd(';')
}

function Get-UserPathRaw {
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $false)
    if ($null -eq $key) { return @{ Value = $null; Kind = $null } }
    try {
        $names = @($key.GetValueNames())
        if ($names -notcontains 'Path') { return @{ Value = $null; Kind = $null } }
        $val = $key.GetValue('Path', $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $kind = $key.GetValueKind('Path')
        return @{ Value = [string]$val; Kind = $kind }
    } finally {
        $key.Close()
    }
}

function Set-UserPathRaw {
    param($Value, $Kind = $null)
    $key = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment', $true)
    if ($null -eq $key) {
        $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment')
    }
    try {
        if ($null -eq $Value) {
            $key.DeleteValue('Path', $false)
        } else {
            if ($null -eq $Kind) { $Kind = [Microsoft.Win32.RegistryValueKind]::ExpandString }
            $key.SetValue('Path', [string]$Value, $Kind)
        }
    } finally {
        $key.Close()
    }
}

function Test-PathHasDir {
    param([string]$PathValue, [string]$Dir)
    if ($null -eq $PathValue) { return $false }
    $needle = $Dir.Trim().TrimEnd('\').ToLowerInvariant()
    foreach ($item in ($PathValue -split ';')) {
        $clean = $item.Trim().Trim('"').TrimEnd('\').ToLowerInvariant()
        if ($clean -eq $needle) { return $true }
    }
    return $false
}

$sysRoot = $env:SystemRoot
if (-not $sysRoot) { $sysRoot = 'C:\Windows' }
$sys32 = Join-Path $sysRoot 'System32'
$cmdExe = Join-Path $sys32 'cmd.exe'

function Invoke-SanitizedCmd {
    param(
        [Parameter(Mandatory = $true)][string]$CommandLine,
        [Parameter(Mandatory = $true)][string]$PathValue,
        [Parameter(Mandatory = $true)][string]$Cwd,
        [Parameter(Mandatory = $true)][string]$Profile,
        [Parameter(Mandatory = $true)][string]$Tmp,
        [int]$TimeoutMs = $CommandTimeoutMs
    )
    return Invoke-SanitizedProcess -FileName $cmdExe -RawArguments ('/d /s /c "' + $CommandLine + '"') -WorkingDirectory $Cwd -PathValue $PathValue -UserProfile $Profile -TempDir $Tmp -TimeoutMs $TimeoutMs
}

function Invoke-SanitizedExe {
    param(
        [Parameter(Mandatory = $true)][string]$Exe,
        [string[]]$Arguments = @(),
        [Parameter(Mandatory = $true)][string]$PathValue,
        [Parameter(Mandatory = $true)][string]$Cwd,
        [Parameter(Mandatory = $true)][string]$Profile,
        [Parameter(Mandatory = $true)][string]$Tmp,
        [byte[]]$StandardInputBytes = $null,
        [int]$TimeoutMs = $CommandTimeoutMs
    )
    return Invoke-SanitizedProcess -FileName $Exe -ArgumentList $Arguments -WorkingDirectory $Cwd -PathValue $PathValue -UserProfile $Profile -TempDir $Tmp -StandardInputBytes $StandardInputBytes -TimeoutMs $TimeoutMs
}

function Get-JsonRpcRequestBytes {
    param([string]$Json)
    $body = [System.Text.Encoding]::UTF8.GetBytes($Json)
    $header = [System.Text.Encoding]::ASCII.GetBytes("Content-Length: $($body.Length)`r`n`r`n")
    $all = New-Object byte[] ($header.Length + $body.Length)
    [System.Array]::Copy($header, 0, $all, 0, $header.Length)
    [System.Array]::Copy($body, 0, $all, $header.Length, $body.Length)
    return ,$all
}

# ==========================================================================
# Setup / snapshot
# ==========================================================================
try {
    if ($ReportPath) {
        $reportDir = Split-Path -Parent $ReportPath
        if ($reportDir -and -not (Test-Path -LiteralPath $reportDir)) {
            New-Item -ItemType Directory -Force -Path $reportDir | Out-Null
        }
        try {
            Start-Transcript -Path $ReportPath -Force | Out-Null
            $script:TranscriptStarted = $true
        } catch {
            Write-Host "WARN: could not start transcript at $ReportPath : $($_.Exception.Message)"
        }
    }

    $installerFull = (Resolve-Path -LiteralPath $InstallerPath).Path
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $base = Join-Path $env:TEMP ("magic-installer-verify-$stamp")
    if (Test-Path -LiteralPath $base) { Remove-Tree -Path $base }
    New-Item -ItemType Directory -Force -Path $base | Out-Null
    $script:BaseDir = $base

    if (-not $InstallDir) { $installDir = Join-Path $base 'Magic Install Test' }
    $installDir = [System.IO.Path]::GetFullPath($installDir)
    $script:InstallDirResolved = $installDir
    if (Test-Path -LiteralPath $installDir) { throw "InstallDir already exists: $installDir" }

    $relocatedDir = Join-Path $base 'Moved Install\Magic Copy'
    $script:RelocatedDir = $relocatedDir
    $work = Join-Path $base 'work'
    $relocWork = Join-Path $base 'relocated-work'
    $home1 = Join-Path $base 'home1'; $tmp1 = Join-Path $base 'tmp1'
    $home2 = Join-Path $base 'home2'; $tmp2 = Join-Path $base 'tmp2'
    $home3 = Join-Path $base 'home3'; $tmp3 = Join-Path $base 'tmp3'
    foreach ($d in @($work, $relocWork, $home1, $tmp1, $home2, $tmp2, $home3, $tmp3)) {
        New-Item -ItemType Directory -Force -Path $d | Out-Null
    }
    $setupLog = Join-Path $base 'setup.log'
    # NOTE: magic.iss sets DisableProgramGroupPage=yes, which makes Inno Setup
    # ignore the /GROUP command-line parameter; the Start Menu folder is
    # therefore always "Magic" (DefaultGroupName).
    $startMenuGroup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Magic'
    $script:GroupExistedBefore = Test-Path -LiteralPath $startMenuGroup
    $uninstallRegPath = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{D3A8F2C1-7B64-4E95-9A0D-2C5E8F1B7A34}_is1'

    $beforePath = Get-UserPathRaw
    $script:BeforePath = $beforePath
    $beforeKind = if ($null -ne $beforePath.Kind) { [string]$beforePath.Kind } else { '(absent)' }
    $installerItem = Get-Item -LiteralPath $installerFull
    $installerSha = (Get-FileHash -LiteralPath $installerFull -Algorithm SHA256).Hash.ToLowerInvariant()

    # The Inno Setup loader extracts a temp copy of its setup engine and runs
    # it.  In this managed build sandbox, launching the installer directly from
    # the source/build path makes that CreateProcess fail with "Error 5: Access
    # is denied" (the exact same exe launched from a neutral %TEMP% directory
    # works).  Copy the installer to the test temp dir and run the copy; the
    # SHA-256 of the copy is verified against the deliverable.
    $payloadDir = Join-Path $base 'setup-copy'
    New-Item -ItemType Directory -Force -Path $payloadDir | Out-Null
    $installerCopy = Join-Path $payloadDir ([System.IO.Path]::GetFileName($installerFull))
    Copy-Item -LiteralPath $installerFull -Destination $installerCopy -Force
    $installerCopySha = (Get-FileHash -LiteralPath $installerCopy -Algorithm SHA256).Hash.ToLowerInvariant()

    Write-Section 'Magic Windows installer - end-to-end verification'
    Write-Host "Installer    : $installerFull"
    Write-Host ("Installer    : {0:N1} MB, {1} bytes" -f ($installerItem.Length / 1MB), $installerItem.Length)
    Write-Host "SHA-256      : $installerSha"
    Write-Host "Launch copy  : $installerCopy  (neutral temp dir; SHA-256 equal=$($installerCopySha -eq $installerSha))"
    Write-Host "Started      : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
    Write-Host "Install dir  : $installDir"
    Write-Host "Temp root    : $base"
    Write-Host "HKCU PATH    : before install: $(if ($null -eq $beforePath.Value) { '(absent)' } else { "$($beforePath.Value.Length) chars, kind=$beforeKind" })"
    Write-Host "Sanitized env: PATH = %SystemRoot%\System32 + installed bin ONLY; PYTHON*/CONDA*/VIRTUAL_ENV cleared; USERPROFILE/TEMP redirected"
    Write-Host "System       : $([System.Environment]::OSVersion.VersionString); PowerShell $($PSVersionTable.PSVersion)"

    Check 'Precondition: test install bin is not already on user PATH' (-not (Test-PathHasDir -PathValue $beforePath.Value -Dir (Join-Path $installDir 'bin'))) "(install bin = $(Join-Path $installDir 'bin'))"
    Check 'Precondition: Start Menu group "Magic" does not exist before the test' (-not $script:GroupExistedBefore) $startMenuGroup
    if ($script:GroupExistedBefore) { throw 'A pre-existing Start Menu group named Magic would make create/remove checks ambiguous; remove it first.' }
    Check 'Installer copy SHA-256 matches the deliverable' ($installerCopySha -eq $installerSha) "copy=$installerCopySha"

    # ======================================================================
    # 1. Silent install
    # ======================================================================
    Write-Section '1. Silent install (per-user, no elevation)'
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $installArgs = @(
        '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-',
        ('/DIR="' + $installDir + '"'),
        ('/LOG="' + $setupLog + '"')
    )
    Write-Host "  setup.exe $($installArgs -join ' ')"
    $setupProc = Start-Process -FilePath $installerCopy -WorkingDirectory $payloadDir -ArgumentList $installArgs -Wait -PassThru
    $sw.Stop()
    Write-Host ("  setup exit={0}, elapsed={1:N1}s" -f $setupProc.ExitCode, $sw.Elapsed.TotalSeconds)
    Check 'Silent install exits 0' ($setupProc.ExitCode -eq 0) "setup exit=$($setupProc.ExitCode), $([math]::Round($sw.Elapsed.TotalSeconds,1))s"
    Check 'Setup log was written' (Test-Path -LiteralPath $setupLog) $setupLog
    if (Test-Path -LiteralPath $setupLog) {
        $logTail = @(Get-Content -LiteralPath $setupLog -Tail 8)
        Write-Host '  setup.log (tail):'
        foreach ($l in $logTail) { Write-Host "    $l" }
    }

    $magicExe = Join-Path $installDir 'bin\magic.exe'
    $magoExe = Join-Path $installDir 'bin\mago.exe'
    $lspExe = Join-Path $installDir 'bin\magic-lsp.exe'
    $dapExe = Join-Path $installDir 'bin\magic-dap.exe'
    $payloadOk = (Test-Path -LiteralPath $magicExe) -and (Test-Path -LiteralPath $magoExe) -and
                 (Test-Path -LiteralPath $lspExe) -and (Test-Path -LiteralPath $dapExe)
    Check 'Installed launchers exist (magic, mago, magic-lsp, magic-dap)' $payloadOk "bin = $(Join-Path $installDir 'bin')"
    if (-not $payloadOk) {
        if (Test-Path -LiteralPath $base) { Get-ChildItem -LiteralPath $base -Force | ForEach-Object { Write-Host "  base contains: $($_.Name)" } }
        if (Test-Path -LiteralPath $setupLog) { Get-Content -LiteralPath $setupLog -Tail 30 | ForEach-Object { Write-Host "    $_" } }
        throw 'Installation did not produce the expected launchers; aborting remaining checks.'
    }

    $requiredFiles = @(
        'runner.py', 'README_ZH.md', 'THIRD_PARTY_NOTICES.md', 'LICENSE', 'VERSION',
        'bin\magic.exe', 'bin\mago.exe', 'bin\magic-lsp.exe', 'bin\magic-dap.exe', 'bin\magic-env.exe',
        'python\python.exe', 'python\Lib\os.py',
        'python\Lib\site-packages\magic\__init__.py',
        'python\Lib\site-packages\magic\cli.py',
        'python\Lib\site-packages\magic\build.py',
        'python\Lib\site-packages\magic\jit_runner.py',
        'python\Lib\site-packages\magic\csrc\magic_time.c',
        'python\Lib\site-packages\magic\csrc\magic_fs.c',
        'python\Lib\site-packages\magic\stdlib\io.magic',
        'python\Lib\site-packages\magic\mago\cli.py',
        'python\Lib\site-packages\magic\lsp\__main__.py',
        'python\Lib\site-packages\magic\dap\__main__.py',
        'python\Lib\site-packages\llvmlite\binding\llvmlite.dll',
        'python\Lib\site-packages\llvmlite.libs\msvcp140-8f141b4454fa78db34bc1f28c571b4da.dll',
        'mingw64\bin\gcc.exe',
        'mingw64\bin\as.exe',
        'mingw64\bin\ld.exe',
        'mingw64\libexec\gcc\x86_64-w64-mingw32\8.1.0\cc1.exe',
        'mingw64\libexec\gcc\x86_64-w64-mingw32\8.1.0\liblto_plugin-0.dll',
        'mingw64\lib\gcc\x86_64-w64-mingw32\8.1.0\libgcc.a',
        'mingw64\x86_64-w64-mingw32\include\windows.h',
        'mingw64\x86_64-w64-mingw32\include\winsock2.h',
        'mingw64\x86_64-w64-mingw32\lib\libws2_32.a'
    )
    $missing = @()
    foreach ($rel in $requiredFiles) {
        if (-not (Test-Path -LiteralPath (Join-Path $installDir $rel))) { $missing += $rel }
    }
    Check 'Required payload files are installed (runtime, magic data, llvmlite, GCC)' ($missing.Count -eq 0) $(if ($missing.Count -eq 0) { "$($requiredFiles.Count) required paths present" } else { 'missing: ' + ($missing -join ', ') })

    $installedMagicFiles = @(Get-ChildItem -LiteralPath (Join-Path $installDir 'python\Lib\site-packages\magic') -Recurse -File)
    $installedCsrc = @(Get-ChildItem -LiteralPath (Join-Path $installDir 'python\Lib\site-packages\magic\csrc') -Filter '*.c').Count
    $installedStdlib = @(Get-ChildItem -LiteralPath (Join-Path $installDir 'python\Lib\site-packages\magic\stdlib') -Filter '*.magic').Count
    Check 'Installed magic package includes stdlib and csrc data' (($installedCsrc -ge 18) -and ($installedStdlib -ge 28)) "magic files=$($installedMagicFiles.Count), csrc/*.c=$installedCsrc, stdlib/*.magic=$installedStdlib"
    $installedVersion = (Get-Content -LiteralPath (Join-Path $installDir 'VERSION') -TotalCount 1).Trim()
    Check 'Installed VERSION is 0.5.0' ($installedVersion -eq '0.5.0') "VERSION=$installedVersion"
    $installedBytes = (Get-ChildItem -LiteralPath $installDir -Recurse -File | Measure-Object Length -Sum)
    Write-Host ("  installed tree: {0:N1} MB, {1} files" -f ($installedBytes.Sum / 1MB), $installedBytes.Count)

    # --- PATH / Start Menu / uninstall registration ---
    $afterInstallPath = Get-UserPathRaw
    $installBin = Join-Path $installDir 'bin'
    Check 'User PATH now contains <install>\bin' (Test-PathHasDir -PathValue $afterInstallPath.Value -Dir $installBin) "PATH length $($afterInstallPath.Value.Length), kind=$($afterInstallPath.Kind)"
    $kindPreserved = if ($null -eq $beforePath.Kind) { $afterInstallPath.Kind -eq [Microsoft.Win32.RegistryValueKind]::ExpandString } else { $afterInstallPath.Kind -eq $beforePath.Kind }
    Check 'User PATH value type is preserved (REG_EXPAND_SZ stays expandable)' $kindPreserved "before=$(if ($null -eq $beforePath.Kind) { '(absent)' } else { $beforePath.Kind }); after=$($afterInstallPath.Kind)"
    $pathDiffOk = $true
    $beforeItems = @()
    if ($null -ne $beforePath.Value) { $beforeItems = @($beforePath.Value -split ';') }
    $afterItems = @($afterInstallPath.Value -split ';')
    foreach ($item in $beforeItems) { if ($afterItems -notcontains $item) { $pathDiffOk = $false } }
    $addedItems = @($afterItems | Where-Object { $beforeItems -notcontains $_ })
    $ourBinCount = @($afterItems | Where-Object { $_.Trim().Trim('"').TrimEnd('\') -ieq $installBin.TrimEnd('\') }).Count
    # Tolerate unrelated PATH additions made by other processes during the run,
    # but require every pre-install entry to survive and <install>\bin to be
    # present exactly once.
    Check 'Existing PATH entries are preserved; <install>\bin appended exactly once' ($pathDiffOk -and $ourBinCount -eq 1) "added=$($addedItems -join ' | '); our-bin count=$ourBinCount"

    $shortcutFiles = @()
    if (Test-Path -LiteralPath $startMenuGroup) { $shortcutFiles = @(Get-ChildItem -LiteralPath $startMenuGroup -Filter '*.lnk' | Sort-Object Name) }
    $shortcutNames = @($shortcutFiles | ForEach-Object { $_.Name })
    $hasCmdShortcut = @($shortcutNames | Where-Object { $_ -like 'Magic Command Prompt*' }).Count -ge 1
    $hasReadmeShortcut = @($shortcutNames | Where-Object { $_ -like 'Magic README*' }).Count -ge 1
    $hasUninstallShortcut = @($shortcutNames | Where-Object { $_ -like 'Uninstall Magic*' }).Count -ge 1
    Check 'Start Menu group "Magic" with command prompt / README / uninstall shortcuts was created' ($shortcutFiles.Count -ge 3 -and $hasCmdShortcut -and $hasReadmeShortcut -and $hasUninstallShortcut) "group=$startMenuGroup; files=$($shortcutNames -join ', ')"
    $uninstallKeyOk = Test-Path -LiteralPath $uninstallRegPath
    $uninstallMeta = $null
    if ($uninstallKeyOk) { $uninstallMeta = Get-ItemProperty -LiteralPath $uninstallRegPath }
    Check 'Per-user uninstall entry registered in HKCU' ($uninstallKeyOk -and $null -ne $uninstallMeta -and $uninstallMeta.DisplayVersion -eq '0.5.0') $(if ($null -ne $uninstallMeta) { "DisplayName=$($uninstallMeta.DisplayName); DisplayVersion=$($uninstallMeta.DisplayVersion); InstallLocation=$($uninstallMeta.InstallLocation)" } else { 'missing' })

    # --- no links back to the source tree ---
    $reparse = @(Get-ChildItem -LiteralPath $installDir -Recurse -Force -ErrorAction SilentlyContinue | Where-Object { ($_.Attributes -band [System.IO.FileAttributes]::ReparsePoint) -ne 0 })
    Check 'Installed tree contains no symlinks/junctions' ($reparse.Count -eq 0) "reparse points=$($reparse.Count)"
    $scanExt = @('.py', '.txt', '.md', '.json', '.toml', '.pth', '.cmd', '.bat', '.ps1', '.iss', '.cfg', '.ini')
    $scanFiles = @(Get-ChildItem -LiteralPath $installDir -Recurse -File -ErrorAction SilentlyContinue | Where-Object { ($scanExt -contains $_.Extension.ToLowerInvariant()) -and ($_.Length -lt 4MB) })
    $sourceHits = @()
    foreach ($f in $scanFiles) {
        $hit = Select-String -LiteralPath $f.FullName -SimpleMatch -Pattern 'Adoing' -ErrorAction SilentlyContinue
        if ($hit) { $sourceHits += $hit }
    }
    Check 'No installed text file references the source tree (no "Adoing" path)' ($sourceHits.Count -eq 0) $(if ($sourceHits.Count -eq 0) { "scanned $($scanFiles.Count) text files" } else { ($sourceHits | Select-Object -First 5 | ForEach-Object { "$($_.Path):$($_.LineNumber): $($_.Line.Trim())" }) -join '; ' })
    $pthFiles = @(Get-ChildItem -LiteralPath (Join-Path $installDir 'python\Lib\site-packages') -Filter '*.pth' -ErrorAction SilentlyContinue)
    Check 'No editable-install .pth file in bundled site-packages' ($pthFiles.Count -eq 0) "pth files=$($pthFiles.Count)"

    # ======================================================================
    # 2. Clean-environment checks
    # ======================================================================
    Write-Section '2. Clean-environment checks (PATH = System32 + installed bin only)'
    $sanPath = "$sys32;$installBin"
    Write-Host "  sanitized PATH = $sanPath"
    Write-Host "  (host Python/conda/uv/GCC are not on it; PYTHON*/CONDA*/VIRTUAL_ENV are not passed)"

    $r = Invoke-SanitizedCmd -CommandLine 'where magic' -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
    Show-CommandResult 'where magic' $r
    $whereMagic = ($r.StdOut.Trim() -replace "`r", '')
    Check '`where magic` resolves to the installed shim' (($r.ExitCode -eq 0) -and ($whereMagic.ToLowerInvariant() -eq $magicExe.ToLowerInvariant())) "got: $whereMagic"

    foreach ($missingTool in @('gcc', 'python', 'uv', 'conda')) {
        $rt = Invoke-SanitizedCmd -CommandLine "where $missingTool" -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
        Check "Host tool '$missingTool' is NOT visible on sanitized PATH" ($rt.ExitCode -eq 1) "exit=$($rt.ExitCode); $($rt.StdErr.Trim())"
    }

    # --- installed Python sees only installed packages ---
    $inspectCode = 'import magic, llvmlite, sys; print(magic.__file__); print(magic.__version__); print(llvmlite.__version__); print(sys.version.split()[0]); print("|".join(sys.path))'
    $r = Invoke-SanitizedExe -Exe (Join-Path $installDir 'python\python.exe') -Arguments @('-I', '-B', '-c', $inspectCode) -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
    Show-CommandResult 'installed python -I -c "import magic, llvmlite"' $r -Always
    $inspLines = @($r.StdOut.Trim() -split "`r?`n")
    Check 'Installed Python imports magic from the install dir (not editable/source)' (($r.ExitCode -eq 0) -and ($inspLines.Count -ge 5) -and ($inspLines[0].ToLowerInvariant().StartsWith($installDir.ToLowerInvariant() + '\python\'))) "magic.__file__=$($inspLines[0])"
    Check 'Bundled versions: magic 0.5.0, llvmlite 0.48.0, Python 3.14.x' (($inspLines[1] -eq '0.5.0') -and ($inspLines[2] -eq '0.48.0') -and ($inspLines[3] -match '^3\.14\.')) "magic=$($inspLines[1]), llvmlite=$($inspLines[2]), python=$($inspLines[3])"
    $sysPathText = if ($inspLines.Count -ge 5) { $inspLines[4] } else { '' }
    Check 'Installed sys.path contains no source-tree path' (($sysPathText -notmatch 'Adoing') -and ($sysPathText.ToLowerInvariant().Contains($installDir.ToLowerInvariant() + '\python\'))) "sys.path=$sysPathText"

    # --- magic --version / --help ---
    # The very first execution of a freshly installed unsigned launcher can be
    # briefly rejected ("Access is denied") while the OS finishes its scan of
    # the new files. Retry this first command a few times before failing.
    $r = $null
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        $r = Invoke-SanitizedCmd -CommandLine 'magic --version' -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
        if ($r.ExitCode -eq 0 -and $r.StdOut.Trim() -eq 'magic 0.5.0') { break }
        Start-Sleep -Milliseconds 900
    }
    Show-CommandResult 'magic --version' $r -Always
    Check '`magic --version` prints magic 0.5.0' (($r.ExitCode -eq 0) -and ($r.StdOut.Trim() -eq 'magic 0.5.0')) "exit=$($r.ExitCode) stdout='$($r.StdOut.Trim())'"

    $r = Invoke-SanitizedCmd -CommandLine 'magic --help' -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
    Check '`magic --help` works and shows usage: magic' (($r.ExitCode -eq 0) -and ($r.StdOut -match '(?m)^usage: magic ')) "first line: $(($r.StdOut -split "`r?`n")[0])"

    # --- JIT with a C-runtime module (magic_time) - forces bundled GCC ---
    Write-Host ''
    Write-Host '--- JIT execution (print + __time64 -> bundled gcc builds magic_time runtime DLL) ---'
    $jitSource = @'
def main():
    t: int64 = __time64()
    print("Hello from Magic JIT")
    if t > int64(0):
        print(6 * 7)
        print("JIT runtime C module ok")
    return 0
'@
    Write-Utf8NoBom -Path (Join-Path $work 'jit_demo.magic') -Text ($jitSource + "`n")
    $r = Invoke-SanitizedCmd -CommandLine 'magic jit_demo.magic' -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
    Show-CommandResult 'magic jit_demo.magic (JIT)' $r -Always
    $jitOk = ($r.ExitCode -eq 0) -and ($r.StdOut -match 'Hello from Magic JIT') -and ($r.StdOut -match '(?m)^42\r?$') -and ($r.StdOut -match 'JIT runtime C module ok')
    Check 'JIT executes and prints expected output' $jitOk "exit=$($r.ExitCode)"
    $jitRuntime = @(Get-ChildItem -LiteralPath (Join-Path $home1 '.magic\runtime') -Filter 'magic_rt_*.dll' -ErrorAction SilentlyContinue)
    Check 'JIT compiled the C runtime DLL with bundled gcc into isolated home' ($jitRuntime.Count -ge 1) "cache=$(Join-Path $home1 '.magic\runtime'); $((@($jitRuntime | ForEach-Object { "$($_.Name) ($($_.Length) bytes)" })) -join ', ')"

    # --- AOT build -> native exe -> run with PATH=System32 only ---
    Write-Host ''
    Write-Host '--- AOT build (magic build) -> native exe ---'
    $r = Invoke-SanitizedCmd -CommandLine 'magic build jit_demo.magic -o jit_demo_aot.exe' -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
    Show-CommandResult 'magic build jit_demo.magic -o jit_demo_aot.exe' $r -Always
    $aotExe = Join-Path $work 'jit_demo_aot.exe'
    $aotExists = Test-Path -LiteralPath $aotExe
    $aotSize = 0
    if ($aotExists) { $aotSize = (Get-Item -LiteralPath $aotExe).Length }
    Check 'AOT build exits 0 and creates a native .exe' (($r.ExitCode -eq 0) -and $aotExists -and ($aotSize -gt 50000)) "exists=$aotExists size=$aotSize"

    $strictPath = $sys32
    $r = Invoke-SanitizedExe -Exe $aotExe -Arguments @() -PathValue $strictPath -Cwd $work -Profile $home3 -Tmp $tmp3
    Show-CommandResult 'jit_demo_aot.exe (PATH = System32 ONLY)' $r -Always
    $aotOk = ($r.ExitCode -eq 0) -and ($r.StdOut -match 'Hello from Magic JIT') -and ($r.StdOut -match '(?m)^42\r?$') -and ($r.StdOut -match 'JIT runtime C module ok')
    Check 'AOT exe runs with PATH=System32 only (no MinGW/Python on PATH)' $aotOk "exit=$($r.ExitCode)"

    $objdump = Join-Path $installDir 'mingw64\bin\objdump.exe'
    $imports = @()
    if ($aotExists -and (Test-Path -LiteralPath $objdump)) {
        $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
        try {
            $dump = & $objdump -p $aotExe 2>&1 | Out-String
            foreach ($line in ($dump -split "`r?`n")) {
                if ($line -match '^\s*DLL Name:\s*(.+?)\s*$') { $imports += $Matches[1] }
            }
            $ErrorActionPreference = $old
        } catch { $ErrorActionPreference = $old }
    }
    $importsOk = ($imports.Count -ge 1) -and (@($imports | Where-Object { $_ -notin @('KERNEL32.dll', 'msvcrt.dll', 'KERNEL32.DLL', 'MSVCRT.DLL') }).Count -eq 0)
    Check 'AOT exe is statically linked (imports only KERNEL32.dll + msvcrt.dll)' $importsOk "imports=$($imports -join ', ')"

    # --- mago package manager ---
    Write-Host ''
    Write-Host '--- mago package manager ---'
    $r = Invoke-SanitizedCmd -CommandLine 'mago' -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
    Show-CommandResult 'mago (no args)' $r -Always
    Check '`mago` with no args prints its usage and exits 1' (($r.ExitCode -eq 1) -and ($r.StdErr -match 'usage: mago ')) "exit=$($r.ExitCode)"

    $r = Invoke-SanitizedCmd -CommandLine 'mago init demo --path mago-demo' -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
    Show-CommandResult 'mago init demo --path mago-demo' $r -Always
    $magoProj = Join-Path $work 'mago-demo'
    Check '`mago init` creates mago.toml and src/demo.magic' (($r.ExitCode -eq 0) -and (Test-Path -LiteralPath (Join-Path $magoProj 'mago.toml')) -and (Test-Path -LiteralPath (Join-Path $magoProj 'src\demo.magic'))) "project=$magoProj"

    $magoSource = @'
def main():
    print("Hello from mago project")
    print(40 + 2)
    return 0
'@
    Write-Utf8NoBom -Path (Join-Path $magoProj 'src\demo.magic') -Text ($magoSource + "`n")

    $r = Invoke-SanitizedCmd -CommandLine 'mago build --project mago-demo' -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
    Show-CommandResult 'mago build --project mago-demo' $r -Always
    $magoExeOut = Join-Path $magoProj 'src\demo.exe'
    $magoBuilt = Test-Path -LiteralPath $magoExeOut
    Check '`mago build` produces a native project exe' (($r.ExitCode -eq 0) -and $magoBuilt) "exe=$magoExeOut exists=$magoBuilt"

    if ($magoBuilt) {
        $r = Invoke-SanitizedExe -Exe $magoExeOut -Arguments @() -PathValue $strictPath -Cwd $magoProj -Profile $home3 -Tmp $tmp3
        Show-CommandResult 'mago-built demo.exe (PATH = System32 ONLY)' $r -Always
        Check 'mago-built exe runs standalone and prints expected output' (($r.ExitCode -eq 0) -and ($r.StdOut -match 'Hello from mago project') -and ($r.StdOut -match '(?m)^42\r?$')) "exit=$($r.ExitCode)"
    } else {
        Check 'mago-built exe runs standalone and prints expected output' $false 'exe not built'
    }

    $r = Invoke-SanitizedCmd -CommandLine 'mago run --project mago-demo' -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1
    Show-CommandResult 'mago run --project mago-demo' $r -Always
    Check '`mago run` JIT-executes the project' (($r.ExitCode -eq 0) -and ($r.StdOut -match 'Hello from mago project') -and ($r.StdOut -match '(?m)^42\r?$')) "exit=$($r.ExitCode)"

    # --- magic-lsp / magic-dap initialize handshakes over stdio ---
    Write-Host ''
    Write-Host '--- magic-lsp / magic-dap JSON-RPC initialize ---'
    $lspReq = Get-JsonRpcRequestBytes -Json '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"processId":null,"rootUri":null,"capabilities":{}}}'
    $r = Invoke-SanitizedExe -Exe $lspExe -Arguments @() -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1 -StandardInputBytes $lspReq -TimeoutMs 60000
    Write-Host "  magic-lsp initialize -> exit=$($r.ExitCode), $($r.DurationMs) ms"
    if ($r.StdOut.Trim()) { Write-Host "    stdout: $($r.StdOut.Trim())" }
    if ($r.StdErr.Trim()) { Write-Host "    stderr: $($r.StdErr.Trim())" }
    Check '`magic-lsp` answers an initialize request (Content-Length JSON-RPC)' (($r.ExitCode -eq 0) -and ($r.StdOut -match '"id":1') -and ($r.StdOut -match '"capabilities"')) "exit=$($r.ExitCode)"

    $dapReq = Get-JsonRpcRequestBytes -Json '{"seq":1,"type":"request","command":"initialize","arguments":{"adapterID":"magic","clientID":"verify","linesStartAt1":true,"columnsStartAt1":true,"pathFormat":"path"}}'
    $r = Invoke-SanitizedExe -Exe $dapExe -Arguments @() -PathValue $sanPath -Cwd $work -Profile $home1 -Tmp $tmp1 -StandardInputBytes $dapReq -TimeoutMs 60000
    Write-Host "  magic-dap initialize -> exit=$($r.ExitCode), $($r.DurationMs) ms"
    if ($r.StdOut.Trim()) { Write-Host "    stdout: $($r.StdOut.Trim())" }
    if ($r.StdErr.Trim()) { Write-Host "    stderr: $($r.StdErr.Trim())" }
    Check '`magic-dap` answers an initialize request' (($r.ExitCode -eq 0) -and ($r.StdOut -match '"success":true') -and ($r.StdOut -match 'supportsConfigurationDoneRequest')) "exit=$($r.ExitCode)"

    # ======================================================================
    # 3. Relocation
    # ======================================================================
    Write-Section '3. Relocation: copy install tree to a new path and run again'
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $relocatedDir) | Out-Null
    Copy-Tree -Source $installDir -Destination $relocatedDir -Label 'relocation copy'
    $relocBin = Join-Path $relocatedDir 'bin'
    $relocPath = "$sys32;$relocBin"
    Write-Host "  relocated to: $relocatedDir"
    Write-Host "  sanitized PATH = $relocPath"

    $r = Invoke-SanitizedCmd -CommandLine 'magic --version' -PathValue $relocPath -Cwd $relocWork -Profile $home2 -Tmp $tmp2
    Show-CommandResult 'relocated magic --version' $r -Always
    Check 'Relocated magic --version works' (($r.ExitCode -eq 0) -and ($r.StdOut.Trim() -eq 'magic 0.5.0')) "exit=$($r.ExitCode) stdout='$($r.StdOut.Trim())'"

    $r = Invoke-SanitizedExe -Exe (Join-Path $relocatedDir 'python\python.exe') -Arguments @('-I', '-B', '-c', 'import magic; print(magic.__file__)') -PathValue $relocPath -Cwd $relocWork -Profile $home2 -Tmp $tmp2
    Show-CommandResult 'relocated python -I -c "import magic"' $r -Always
    Check 'Relocated Python imports magic from the relocated dir' (($r.ExitCode -eq 0) -and ($r.StdOut.Trim().ToLowerInvariant().StartsWith($relocatedDir.ToLowerInvariant() + '\python\'))) "magic.__file__=$($r.StdOut.Trim())"

    Copy-Item -LiteralPath (Join-Path $work 'jit_demo.magic') -Destination (Join-Path $relocWork 'jit_demo.magic') -Force
    $r = Invoke-SanitizedCmd -CommandLine 'magic jit_demo.magic' -PathValue $relocPath -Cwd $relocWork -Profile $home2 -Tmp $tmp2
    Show-CommandResult 'relocated magic jit_demo.magic (JIT)' $r -Always
    Check 'Relocated JIT runs (bundled runtime + gcc found relative to new location)' (($r.ExitCode -eq 0) -and ($r.StdOut -match 'Hello from Magic JIT') -and ($r.StdOut -match 'JIT runtime C module ok')) "exit=$($r.ExitCode)"
    $relocRuntime = @(Get-ChildItem -LiteralPath (Join-Path $home2 '.magic\runtime') -Filter 'magic_rt_*.dll' -ErrorAction SilentlyContinue)
    Check 'Relocated JIT built its runtime DLL in the fresh isolated home' ($relocRuntime.Count -ge 1) "cache=$((@($relocRuntime | ForEach-Object { $_.Name })) -join ', ')"

    $r = Invoke-SanitizedCmd -CommandLine 'magic build jit_demo.magic -o jit_reloc.exe' -PathValue $relocPath -Cwd $relocWork -Profile $home2 -Tmp $tmp2
    Show-CommandResult 'relocated magic build jit_demo.magic -o jit_reloc.exe' $r -Always
    $relocExe = Join-Path $relocWork 'jit_reloc.exe'
    $relocBuilt = Test-Path -LiteralPath $relocExe
    Check 'Relocated AOT build succeeds' (($r.ExitCode -eq 0) -and $relocBuilt) "exists=$relocBuilt size=$(if ($relocBuilt) { (Get-Item -LiteralPath $relocExe).Length } else { 0 })"
    if ($relocBuilt) {
        $r = Invoke-SanitizedExe -Exe $relocExe -Arguments @() -PathValue $strictPath -Cwd $relocWork -Profile $home3 -Tmp $tmp3
        Show-CommandResult 'relocated jit_reloc.exe (PATH = System32 ONLY)' $r -Always
        Check 'Relocated AOT exe runs with PATH=System32 only' (($r.ExitCode -eq 0) -and ($r.StdOut -match 'Hello from Magic JIT') -and ($r.StdOut -match 'JIT runtime C module ok')) "exit=$($r.ExitCode)"
    }

    $r = Invoke-SanitizedCmd -CommandLine 'mago init rdemo --path rdemo' -PathValue $relocPath -Cwd $relocWork -Profile $home2 -Tmp $tmp2
    Show-CommandResult 'relocated mago init rdemo --path rdemo' $r -Always
    $relocMagoProj = Join-Path $relocWork 'rdemo'
    $relocMagoOk = ($r.ExitCode -eq 0) -and (Test-Path -LiteralPath (Join-Path $relocMagoProj 'src\rdemo.magic'))
    if ($relocMagoOk) {
        $relocMagoSrc = @'
def main():
    print("Hello from relocated mago")
    print(6 * 7)
    return 0
'@
        Write-Utf8NoBom -Path (Join-Path $relocMagoProj 'src\rdemo.magic') -Text ($relocMagoSrc + "`n")
        $r = Invoke-SanitizedCmd -CommandLine 'mago run --project rdemo' -PathValue $relocPath -Cwd $relocWork -Profile $home2 -Tmp $tmp2
        Show-CommandResult 'relocated mago run --project rdemo' $r -Always
        Check 'Relocated `mago run` works' (($r.ExitCode -eq 0) -and ($r.StdOut -match 'Hello from relocated mago') -and ($r.StdOut -match '(?m)^42\r?$')) "exit=$($r.ExitCode)"
        $r = Invoke-SanitizedCmd -CommandLine 'mago build --project rdemo' -PathValue $relocPath -Cwd $relocWork -Profile $home2 -Tmp $tmp2
        $relocMagoExe = Join-Path $relocMagoProj 'src\rdemo.exe'
        $relocMagoBuilt = Test-Path -LiteralPath $relocMagoExe
        Check 'Relocated `mago build` works' (($r.ExitCode -eq 0) -and $relocMagoBuilt) "exit=$($r.ExitCode) exists=$relocMagoBuilt"
    } else {
        Check 'Relocated `mago init` works' $false "exit=$($r.ExitCode)"
        Check 'Relocated `mago run` works' $false 'skipped: init failed'
        Check 'Relocated `mago build` works' $false 'skipped: init failed'
    }

    # ======================================================================
    # 4. Silent uninstall
    # ======================================================================
    Write-Section '4. Silent uninstall + cleanup checks'
    $uninstaller = Join-Path $installDir 'unins000.exe'
    Check 'Uninstaller unins000.exe is present' (Test-Path -LiteralPath $uninstaller) $uninstaller
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $up = Start-Process -FilePath $uninstaller -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART') -Wait -PassThru
    Write-Host "  unins000.exe exit=$($up.ExitCode) (waited $([math]::Round($sw.Elapsed.TotalSeconds,1))s); polling for removal..."
    $deadline = (Get-Date).AddSeconds($UninstallTimeoutSec)
    while ((Test-Path -LiteralPath $installDir) -and ((Get-Date) -lt $deadline)) { Start-Sleep -Milliseconds 500 }
    $sw.Stop()
    $script:Uninstalled = -not (Test-Path -LiteralPath $installDir)
    Write-Host ("  install dir removed={0} after {1:N1}s total" -f $script:Uninstalled, $sw.Elapsed.TotalSeconds)
    Check 'Uninstaller removes the install directory' $script:Uninstalled $(if (-not $script:Uninstalled) { "still exists: $installDir" } else { "removed after $([math]::Round($sw.Elapsed.TotalSeconds,1))s" })
    if (-not $script:Uninstalled -and (Test-Path -LiteralPath $installDir)) {
        Get-ChildItem -LiteralPath $installDir -Force | ForEach-Object { Write-Host "    leftover: $($_.Name)" }
    }

    $afterUninstallPath = Get-UserPathRaw
    $restored = ((Normalize-UserPath $afterUninstallPath.Value) -ieq (Normalize-UserPath $beforePath.Value))
    Check 'HKCU PATH restored to its pre-install value after uninstall' $restored "before=$($beforePath.Value.Length) chars, after=$(if ($null -eq $afterUninstallPath.Value) { '(absent)' } else { "$($afterUninstallPath.Value.Length) chars" })"
    Check 'Test bin entry is gone from user PATH' (-not (Test-PathHasDir -PathValue $afterUninstallPath.Value -Dir $installBin)) "PATH still contains install bin=$([bool](Test-PathHasDir -PathValue $afterUninstallPath.Value -Dir $installBin))"
    Check 'Uninstall registry entry was removed' (-not (Test-Path -LiteralPath $uninstallRegPath)) $uninstallRegPath
    $groupRemains = Test-Path -LiteralPath $startMenuGroup
    Check 'Start Menu test group was removed' (-not $groupRemains) $startMenuGroup
    if ($groupRemains) {
        Get-ChildItem -LiteralPath $startMenuGroup -Force -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "    leftover: $($_.Name)" }
    }

    $r = Invoke-SanitizedCmd -CommandLine 'where magic' -PathValue "$sys32;$installBin" -Cwd $work -Profile $home1 -Tmp $tmp1
    Check 'After uninstall, `magic` no longer resolves on System32 + old install bin' ($r.ExitCode -eq 1) "exit=$($r.ExitCode); $($r.StdErr.Trim())"

    # The relocated copy must still work after the original install was removed.
    $r = Invoke-SanitizedCmd -CommandLine 'magic --version' -PathValue $relocPath -Cwd $relocWork -Profile $home2 -Tmp $tmp2
    Show-CommandResult 'relocated magic --version (after original uninstall)' $r -Always
    Check 'Relocated copy still works after original uninstall' (($r.ExitCode -eq 0) -and ($r.StdOut.Trim() -eq 'magic 0.5.0')) "exit=$($r.ExitCode) stdout='$($r.StdOut.Trim())'"

    $r = Invoke-SanitizedCmd -CommandLine 'magic jit_demo.magic' -PathValue $relocPath -Cwd $relocWork -Profile $home2 -Tmp $tmp2
    Check 'Relocated JIT still works after original uninstall' (($r.ExitCode -eq 0) -and ($r.StdOut -match 'Hello from Magic JIT')) "exit=$($r.ExitCode)"
}
catch {
    $script:Failed++
    Write-Host ''
    Write-Host "[FAIL] Verification aborted by exception: $($_.Exception.Message)"
    Write-Host $_.ScriptStackTrace
}
finally {
    Write-Section '5. Cleanup (restore HKCU PATH, remove temp trees)'
    $installDir = $script:InstallDirResolved
    # If a previous step failed before uninstall, try to uninstall cleanly.
    if ($installDir -and -not $script:Uninstalled) {
        $unins = Join-Path $installDir 'unins000.exe'
        if (Test-Path -LiteralPath $unins) {
            Write-Host '  running silent uninstall as cleanup...'
            try {
                Start-Process -FilePath $unins -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART') -Wait -PassThru | Out-Null
            } catch { Write-Host "  cleanup uninstall failed: $($_.Exception.Message)" }
            $deadline = (Get-Date).AddSeconds(60)
            while ((Test-Path -LiteralPath $installDir) -and ((Get-Date) -lt $deadline)) { Start-Sleep -Milliseconds 500 }
        }
    }
    $cur = Get-UserPathRaw
    $before = $script:BeforePath
    $same = $false
    if ($null -eq $before) { $same = $true }
    else {
        $same = ((Normalize-UserPath $cur.Value) -ieq (Normalize-UserPath $before.Value))
        if ($null -eq $before.Value -and $cur.Value -eq '') { $same = $true }
    }
    if (-not $same) {
        Write-Host "  HKCU PATH differs from snapshot; restoring pre-test value ($(if ($null -eq $before.Value) { 'absent' } else { "$($before.Value.Length) chars" }))"
        try {
            Set-UserPathRaw -Value $before.Value -Kind $before.Kind
            $afterRestore = Get-UserPathRaw
            if ((Normalize-UserPath $afterRestore.Value) -ieq (Normalize-UserPath $before.Value)) {
                Write-Host '  HKCU PATH restored.'
            } else {
                Write-Host '  WARNING: HKCU PATH restore verification failed.'
            }
        } catch {
            Write-Host "  ERROR restoring HKCU PATH: $($_.Exception.Message)"
        }
    } elseif ($null -eq $before.Value -and $null -ne $cur.Value -and $cur.Value -eq '') {
        # Pre-test state had no Path value at all; remove the empty value left by uninstall.
        try { Set-UserPathRaw -Value $null } catch { }
    } else {
        Write-Host '  HKCU PATH already matches pre-test snapshot.'
    }
    $startMenuGroup = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Magic'
    if (-not $script:GroupExistedBefore -and (Test-Path -LiteralPath $startMenuGroup)) { Remove-Tree -Path $startMenuGroup }
    $reloc = $script:RelocatedDir
    if ($reloc -and (Test-Path -LiteralPath $reloc)) {
        $relocParent = Split-Path -Parent $reloc
        Remove-Tree -Path $relocParent
    }
    $base = $script:BaseDir
    if (-not $KeepTemp -and $base -and (Test-Path -LiteralPath $base)) {
        Remove-Tree -Path $base
    } elseif ($KeepTemp -and $base) {
        Write-Host "  temp tree kept for inspection: $base"
    }
    $leftovers = @()
    if ($installDir -and (Test-Path -LiteralPath $installDir)) { $leftovers += $installDir }
    if (-not $KeepTemp -and $base -and (Test-Path -LiteralPath $base)) { $leftovers += $base }
    if (Test-Path -LiteralPath $startMenuGroup) { $leftovers += $startMenuGroup }
    $finalPath = Get-UserPathRaw
    $pathClean = $false
    if ($null -eq $script:BeforePath.Value) { $pathClean = ($null -eq $finalPath.Value -or $finalPath.Value -eq '') }
    else { $pathClean = ((Normalize-UserPath $finalPath.Value) -ieq (Normalize-UserPath $script:BeforePath.Value)) }
    $cleanupOk = ($leftovers.Count -eq 0) -and $pathClean
    Check 'Cleanup: no temp/install leftovers, HKCU PATH matches pre-test snapshot' $cleanupOk $(if ($cleanupOk) { "PATH clean (len=$($finalPath.Value.Length)); temp removed=$(if ($KeepTemp) { 'no (KeepTemp)' } else { 'yes' }); start menu group absent=$(-not (Test-Path -LiteralPath $startMenuGroup))" } else { "leftovers=$($leftovers -join '; '); pathClean=$pathClean" })

    Write-Section 'Result'
    Write-Host "Checks passed: $($script:Passed)"
    Write-Host "Checks failed: $($script:Failed)"
    if ($script:Failed -eq 0) { Write-Host 'RESULT: PASS' } else { Write-Host 'RESULT: FAIL' }
    Write-Host "Finished: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
    if ($script:TranscriptStarted) {
        try { Stop-Transcript | Out-Null } catch { }
    }
}

if ($script:Failed -eq 0 -and $script:Passed -gt 0) { exit 0 } else { exit 1 }
