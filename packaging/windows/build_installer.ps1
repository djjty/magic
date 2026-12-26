#requires -Version 5.1
<#
.SYNOPSIS
    Build the self-contained Magic + mago Windows x64 installer.

.DESCRIPTION
    Stages a relocatable payload under packaging\windows\stage:
      * portable CPython 3.14 runtime (from uv's python-build-standalone build),
      * the canonical magic 0.5.0 package with its stdlib/csrc data,
      * llvmlite 0.48.0 (wheel + its vendored msvcp140 DLL),
      * a trimmed-but-complete MinGW-w64 GCC toolchain (gcc + cc1 + as + ld +
        headers/libs, no C++/Fortran/gdb) for AOT and JIT runtime C code,
      * native launcher executables (magic.exe, mago.exe, magic-lsp.exe,
        magic-dap.exe) built from launcher.c,
      * runner.py, README, licence/third-party notices.
    Then compiles packaging\windows\magic.iss with the pinned Inno Setup 6.0.5
    compiler and writes the installer, docs and SHA-256 manifest to
    dist\installer.

.PARAMETER ProjectRoot
    Canonical Magic checkout root (defaults to two levels above this script).

.PARAMETER PythonDir
    Directory of a relocatable CPython 3.12+ for Windows x64 (uv-managed
    python-build-standalone directory).  Defaults to the newest
    %APPDATA%\uv\python\cpython-3.1[2-4]*-windows-x86_64-none.

.PARAMETER MingwDir
    Root of a MinGW-w64 GCC 8.1.0 x86_64 distribution (default C:\mingw64).

.PARAMETER LlvmliteSitePackages
    site-packages containing llvmlite 0.48.x and llvmlite.libs.  Defaults to
    the project's .pixi\envs\default\Lib\site-packages.

.PARAMETER InnoSetupDir
    Extracted Inno Setup directory containing ISCC.exe (default
    tools\InnoSetup6\app; run fetch_tools.ps1 once to populate it).

.PARAMETER Verify
    After building, run verify_installer.ps1 (silent install into a temp dir,
    sanitized-PATH JIT/AOT/mago checks, relocation, uninstall, cleanup).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File packaging\windows\build_installer.ps1 -Verify
#>
[CmdletBinding()]
param(
    [string]$ProjectRoot = '',
    [string]$PythonDir = '',
    [string]$MingwDir = 'C:\mingw64',
    [string]$LlvmliteSitePackages = '',
    [string]$InnoSetupDir = '',
    [string]$DistDir = '',
    [string]$StageDir = '',
    [switch]$KeepStage,
    [switch]$Verify
)

$ErrorActionPreference = 'Stop'
$ScriptDir = $PSScriptRoot
. (Join-Path $ScriptDir 'sanitized.ps1')

function Write-Step {
    param([string]$Message)
    Write-Host ''
    Write-Host "==> $Message"
}

function Remove-Tree {
    param([string]$Path)
    if (Test-Path -LiteralPath $Path) {
        $full = [System.IO.Path]::GetFullPath($Path)
        & cmd.exe /d /c "rmdir /s /q `"$full`"" | Out-Null
        if (Test-Path -LiteralPath $full) {
            Remove-Item -LiteralPath $full -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

function Invoke-Robocopy {
    param([string]$Source, [string]$Destination, [string[]]$Extra = @(), [string]$Label = 'robocopy', [int]$MaxRetries = 2)
    $args = @($Source, $Destination, '/E', '/NFL', '/NDL', '/NJH', '/NJS', '/NP') + $Extra
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $attempt = 0
        while ($true) {
            $attempt++
            $output = & robocopy.exe @args 2>&1 | Out-String
            $code = $LASTEXITCODE
            if ($code -lt 8) { return }
            if ($attempt -gt $MaxRetries) {
                throw "$Label failed (robocopy exit $code)`n$output"
            }
            Write-Host "robocopy exit $code for $Label; retrying ($attempt/$MaxRetries)..."
            Start-Sleep -Milliseconds 500
        }
    } finally {
        $ErrorActionPreference = $old
    }
}

function Invoke-Native {
    param([string]$FilePath, [string[]]$ArgumentList, [string]$Label)
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $FilePath @ArgumentList 2>&1 | Out-String
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $old
    }
    if ($code -ne 0) {
        throw "$Label failed with exit code $code`n$output"
    }
    return $output
}

function Get-Sha256 {
    param([string]$Path)
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Write-Utf8NoBom {
    param([string]$Path, [string]$Text)
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Text, $enc)
}

# --------------------------------------------------------------------------
# Resolve and validate inputs
# --------------------------------------------------------------------------
if (-not $ProjectRoot) {
    $ProjectRoot = Split-Path -Parent (Split-Path -Parent $ScriptDir)
}
if (-not (Test-Path -LiteralPath (Join-Path $ProjectRoot 'magic\_version.py'))) {
    throw "ProjectRoot '$ProjectRoot' does not contain magic\_version.py. Pass -ProjectRoot D:\Adoing\magic."
}
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
if (-not $DistDir) { $DistDir = Join-Path $ProjectRoot 'dist\installer' }
if (-not $StageDir) { $StageDir = Join-Path $ScriptDir 'stage' }
if (-not $LlvmliteSitePackages) { $LlvmliteSitePackages = Join-Path $ProjectRoot '.pixi\envs\default\Lib\site-packages' }
if (-not $InnoSetupDir) { $InnoSetupDir = Join-Path $ScriptDir 'tools\InnoSetup6\app' }

$versionFile = Join-Path $ProjectRoot 'magic\_version.py'
$versionText = [System.IO.File]::ReadAllText($versionFile)
if ($versionText -notmatch '__version__\s*=\s*"([^"]+)"') {
    throw "Could not read __version__ from $versionFile"
}
$Version = $Matches[1]

# --- portable Python -------------------------------------------------------
if (-not $PythonDir) {
    $uvRoot = Join-Path $env:APPDATA 'uv\python'
    if (Test-Path -LiteralPath $uvRoot) {
        $candidates = @(Get-ChildItem -LiteralPath $uvRoot -Directory |
            Where-Object { $_.Name -match '^cpython-3\.(1[2-4])(\..*)?-windows-x86_64-none$' } |
            Sort-Object Name -Descending)
        if ($candidates.Count -gt 0) { $PythonDir = $candidates[0].FullName }
    }
}
if (-not $PythonDir -or -not (Test-Path -LiteralPath (Join-Path $PythonDir 'python.exe'))) {
    throw "No portable CPython 3.12+ found. Install one (e.g. 'uv python install 3.14.3') and pass -PythonDir <dir>."
}
$PythonDir = (Resolve-Path -LiteralPath $PythonDir).Path
$pyVersionLine = (& (Join-Path $PythonDir 'python.exe') -I -c "import sys; print(sys.version.split()[0]); print(sys.version)" 2>&1 | Out-String).Trim()
if ($LASTEXITCODE -ne 0) { throw "Portable Python at $PythonDir failed to run: $pyVersionLine" }
$PythonVersion = ($pyVersionLine -split "`r?`n")[0].Trim()

# --- llvmlite --------------------------------------------------------------
if (-not (Test-Path -LiteralPath (Join-Path $LlvmliteSitePackages 'llvmlite')) -or
    -not (Test-Path -LiteralPath (Join-Path $LlvmliteSitePackages 'llvmlite.libs'))) {
    throw "llvmlite / llvmlite.libs not found under '$LlvmliteSitePackages'. Pass -LlvmliteSitePackages."
}
$llvDist = @(Get-ChildItem -LiteralPath $LlvmliteSitePackages -Directory -Filter 'llvmlite-*.dist-info' | Sort-Object Name -Descending)
if ($llvDist.Count -eq 0) { throw "No llvmlite-*.dist-info found under $LlvmliteSitePackages" }
$llvDist = $llvDist[0]
if ($llvDist.Name -notmatch '^llvmlite-(0\.48\.[0-9]+)\.dist-info$') {
    throw "Expected llvmlite 0.48.x, found $($llvDist.Name) (pyproject requires llvmlite>=0.48.0,<0.49)."
}
$LlvmliteVersion = $Matches[1]

# --- MinGW -----------------------------------------------------------------
$MingwDir = (Resolve-Path -LiteralPath $MingwDir).Path
foreach ($rel in @('bin\gcc.exe', 'libexec\gcc\x86_64-w64-mingw32\8.1.0\cc1.exe', 'x86_64-w64-mingw32\include\stdio.h', 'x86_64-w64-mingw32\lib\libws2_32.a', 'lib\gcc\x86_64-w64-mingw32\8.1.0\libgcc.a')) {
    if (-not (Test-Path -LiteralPath (Join-Path $MingwDir $rel))) {
        throw "MinGW-w64 toolchain at '$MingwDir' is missing $rel"
    }
}
$gccVersionOut = (& (Join-Path $MingwDir 'bin\gcc.exe') --version 2>&1 | Out-String)
$GccVersion = (($gccVersionOut -split "`r?`n")[0]).Trim()
if ($LASTEXITCODE -ne 0) { throw "gcc at $MingwDir failed to run: $gccVersionOut" }

# --- Inno Setup ------------------------------------------------------------
$iscc = Join-Path $InnoSetupDir 'ISCC.exe'
if (-not (Test-Path -LiteralPath $iscc)) {
    throw "ISCC.exe not found at '$iscc'. Run packaging\windows\fetch_tools.ps1 first (or pass -InnoSetupDir)."
}

New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
$DistDir = (Resolve-Path -LiteralPath $DistDir).Path

Write-Host "Magic Windows installer build"
Write-Host "  project root : $ProjectRoot"
Write-Host "  version      : $Version"
Write-Host "  python       : $PythonVersion  ($PythonDir)"
Write-Host "  llvmlite     : $LlvmliteVersion"
Write-Host "  mingw gcc    : $GccVersion"
Write-Host "  inno setup   : 6.0.5  ($iscc)"
Write-Host "  stage        : $StageDir"
Write-Host "  output       : $DistDir"

# --------------------------------------------------------------------------
# Fresh stage
# --------------------------------------------------------------------------
if (Test-Path -LiteralPath $StageDir) { Remove-Tree -Path $StageDir }
$stagePython = Join-Path $StageDir 'python'
$stageSite = Join-Path $stagePython 'Lib\site-packages'
$stageMingw = Join-Path $StageDir 'mingw64'
$stageBin = Join-Path $StageDir 'bin'
foreach ($d in @($StageDir, $stageBin)) { New-Item -ItemType Directory -Force -Path $d | Out-Null }

# --------------------------------------------------------------------------
# 1. Portable CPython runtime
# --------------------------------------------------------------------------
Write-Step '1/7 Copying portable CPython runtime'
Invoke-Robocopy -Source $PythonDir -Destination $stagePython -Label 'python copy'
# Drop pieces that a compiler/CLI runtime does not need (pip, tkinter/idle,
# dev headers, ctypes .lib import libraries).  The runtime itself is untouched.
$prune = @(
    'Scripts', 'tcl', 'include', 'libs',
    'Lib\tkinter', 'Lib\idlelib', 'Lib\ensurepip', 'Lib\test',
    'Lib\site-packages\pip'
)
foreach ($rel in $prune) {
    $p = Join-Path $stagePython $rel
    if (Test-Path -LiteralPath $p) { Remove-Tree -Path $p }
}
foreach ($dll in @(Get-ChildItem -LiteralPath (Join-Path $stagePython 'DLLs') -ErrorAction SilentlyContinue)) {
    if ($dll.Name -match '^(tcl|tk)\d+|^_tkinter') { Remove-Item -LiteralPath $dll.FullName -Force }
}
foreach ($pi in @(Get-ChildItem -LiteralPath $stageSite -Directory -Filter 'pip-*.dist-info' -ErrorAction SilentlyContinue)) {
    Remove-Tree -Path $pi.FullName
}
if (-not (Test-Path -LiteralPath (Join-Path $stagePython 'Lib\os.py'))) { throw 'Python runtime staging failed: Lib\os.py missing' }

# --------------------------------------------------------------------------
# 2. Canonical magic package (source is copied, never linked/editable)
# --------------------------------------------------------------------------
Write-Step '2/7 Copying magic package + stdlib/csrc data'
$srcMagic = Join-Path $ProjectRoot 'magic'
$dstMagic = Join-Path $stageSite 'magic'
New-Item -ItemType Directory -Force -Path $dstMagic | Out-Null
Copy-Item -Path (Join-Path $srcMagic '*.py') -Destination $dstMagic -Force
foreach ($sub in @('csrc', 'stdlib', 'dap', 'formatter', 'linter', 'lsp', 'mago')) {
    $srcSub = Join-Path $srcMagic $sub
    if (-not (Test-Path -LiteralPath $srcSub)) { throw "Canonical package is missing magic\$sub" }
    Copy-Item -LiteralPath $srcSub -Destination (Join-Path $dstMagic $sub) -Recurse -Force
}
if (Test-Path -LiteralPath (Join-Path $srcMagic 'LICENSE')) {
    Copy-Item -LiteralPath (Join-Path $srcMagic 'LICENSE') -Destination (Join-Path $dstMagic 'LICENSE') -Force
}
# Remove caches and any stale nested package copy that may have been picked up.
Get-ChildItem -LiteralPath $dstMagic -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue | ForEach-Object { Remove-Tree -Path $_.FullName }
# NB: Windows PowerShell 5.1's -Include with -LiteralPath matches every file, so
# filter by extension explicitly instead of using -Include.
Get-ChildItem -LiteralPath $dstMagic -Recurse -File -ErrorAction SilentlyContinue | Where-Object { $_.Extension -eq '.pyc' -or $_.Extension -eq '.pyo' } | ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }

$csrcCount = @(Get-ChildItem -LiteralPath (Join-Path $dstMagic 'csrc') -Filter '*.c').Count
$stdlibCount = @(Get-ChildItem -LiteralPath (Join-Path $dstMagic 'stdlib') -Filter '*.magic').Count
foreach ($required in @('cli.py', '__main__.py', '_version.py', 'build.py', 'jit_runner.py', 'runtime.py', 'csrc\magic_time.c', 'csrc\magic_fs.c', 'stdlib\io.magic', 'mago\cli.py', 'lsp\__main__.py', 'dap\__main__.py', 'dap\server.py')) {
    if (-not (Test-Path -LiteralPath (Join-Path $dstMagic $required))) {
        throw "Staged magic package is missing $required"
    }
}
if ($csrcCount -lt 18 -or $stdlibCount -lt 28) {
    throw "Staged magic package looks incomplete: csrc=$csrcCount stdlib=$stdlibCount"
}
$stagedVersionText = [System.IO.File]::ReadAllText((Join-Path $dstMagic '_version.py'))
if ($stagedVersionText -notmatch [regex]::Escape('"' + $Version + '"')) {
    throw "Staged magic/_version.py does not match $Version"
}
Write-Host "  magic package: $((Get-ChildItem -LiteralPath $dstMagic -Recurse -File | Measure-Object Length -Sum).Count) files, csrc=$csrcCount, stdlib=$stdlibCount"

# Minimal dist-info so tools that inspect installed distributions see magic-lang.
$magicDist = Join-Path $stageSite ("magic_lang-{0}.dist-info" -f $Version)
New-Item -ItemType Directory -Force -Path $magicDist | Out-Null
Write-Utf8NoBom -Path (Join-Path $magicDist 'METADATA') -Text @"
Metadata-Version: 2.1
Name: magic-lang
Version: $Version
Summary: Magic language compiler with LLVM JIT backend
License: MIT
Requires-Python: >=3.12
Requires-Dist: llvmlite>=0.48.0,<0.49
"@
Write-Utf8NoBom -Path (Join-Path $magicDist 'WHEEL') -Text @"
Wheel-Version: 1.0
Generator: magic-windows-installer
Root-Is-Purelib: true
Tag: py3-none-any
"@
Write-Utf8NoBom -Path (Join-Path $magicDist 'entry_points.txt') -Text @"
[console_scripts]
magic = magic.cli:main
mago = magic.mago.cli:main
magic-lsp = magic.lsp.__main__:main
magic-dap = magic.dap.__main__:main
"@
Write-Utf8NoBom -Path (Join-Path $magicDist 'INSTALLER') -Text "magic-windows-installer`n"
Write-Utf8NoBom -Path (Join-Path $magicDist 'top_level.txt') -Text "magic`n"

# --------------------------------------------------------------------------
# 3. llvmlite + vendored MSVC runtime
# --------------------------------------------------------------------------
Write-Step "3/7 Copying llvmlite $LlvmliteVersion"
Copy-Item -LiteralPath (Join-Path $LlvmliteSitePackages 'llvmlite') -Destination (Join-Path $stageSite 'llvmlite') -Recurse -Force
Copy-Item -LiteralPath (Join-Path $LlvmliteSitePackages 'llvmlite.libs') -Destination (Join-Path $stageSite 'llvmlite.libs') -Recurse -Force
Copy-Item -LiteralPath $llvDist.FullName -Destination (Join-Path $stageSite $llvDist.Name) -Recurse -Force
# Drop llvmlite's own test suite and bytecode caches.
$llvTests = Join-Path $stageSite 'llvmlite\tests'
if (Test-Path -LiteralPath $llvTests) { Remove-Tree -Path $llvTests }
foreach ($pkg in @('llvmlite', 'llvmlite.libs', $llvDist.Name)) {
    Get-ChildItem -LiteralPath (Join-Path $stageSite $pkg) -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue | ForEach-Object { Remove-Tree -Path $_.FullName }
}
if (-not (Test-Path -LiteralPath (Join-Path $stageSite 'llvmlite\binding\llvmlite.dll'))) { throw 'llvmlite.dll missing from staged llvmlite' }
if (@(Get-ChildItem -LiteralPath (Join-Path $stageSite 'llvmlite.libs') -Filter 'msvcp140-*.dll').Count -eq 0) { throw 'llvmlite.libs vendored msvcp140 DLL missing' }
$llvmDllMb = [math]::Round((Get-Item -LiteralPath (Join-Path $stageSite 'llvmlite\binding\llvmlite.dll')).Length / 1MB, 1)
Write-Host "  llvmlite: $llvmDllMb MB binding DLL"

# --------------------------------------------------------------------------
# 4. MinGW-w64 GCC toolchain (trimmed: C compiler only, no C++/Fortran/gdb)
# --------------------------------------------------------------------------
Write-Step '4/7 Copying trimmed MinGW-w64 GCC toolchain'
$mingwXd = @('opt', 'lib32', 'share', 'etc', '32')
$mingwXf = @(
    'c++.exe', 'g++.exe', 'x86_64-w64-mingw32-c++.exe', 'x86_64-w64-mingw32-g++.exe',
    'gfortran.exe', 'x86_64-w64-mingw32-gfortran.exe',
    'gdb.exe', 'gdborig.exe', 'gdbserver.exe', 'dwp.exe', 'ld.gold.exe',
    'gcov.exe', 'gcov-dump.exe', 'gcov-tool.exe', 'gprof.exe',
    'cc1plus.exe', 'f951.exe', 'lto1.exe', 'lto-wrapper.exe', 'liblto_plugin.dll.a',
    'libstdc++.a', 'libstdc++.dll.a', 'libstdc++.dll.a-gdb.py', 'libsupc++.a',
    'libgfortran.a', 'libquadmath.a', 'libquadmath.dll.a', 'libgomp.a', 'libgomp.dll.a',
    'libcaf_single.a', 'libatomic.a', 'libatomic.dll.a',
    'libssp.a', 'libssp.dll.a', 'libssp_nonshared.a'
)
$rcArgs = @('/XD') + $mingwXd + @('/XF') + $mingwXf
Invoke-Robocopy -Source $MingwDir -Destination $stageMingw -Extra $rcArgs -Label 'mingw copy'
foreach ($rel in @(
    'bin\gcc.exe', 'bin\as.exe', 'bin\ld.exe', 'bin\libwinpthread-1.dll',
    'libexec\gcc\x86_64-w64-mingw32\8.1.0\cc1.exe',
    'libexec\gcc\x86_64-w64-mingw32\8.1.0\collect2.exe',
    'libexec\gcc\x86_64-w64-mingw32\8.1.0\liblto_plugin-0.dll',
    'lib\gcc\x86_64-w64-mingw32\8.1.0\libgcc.a',
    'lib\gcc\x86_64-w64-mingw32\8.1.0\crtbegin.o',
    'x86_64-w64-mingw32\include\stdio.h',
    'x86_64-w64-mingw32\include\windows.h',
    'x86_64-w64-mingw32\include\winsock2.h',
    'x86_64-w64-mingw32\lib\libws2_32.a',
    'x86_64-w64-mingw32\lib\crt2.o',
    'x86_64-w64-mingw32\bin\as.exe',
    'x86_64-w64-mingw32\bin\ld.exe'
)) {
    if (-not (Test-Path -LiteralPath (Join-Path $stageMingw $rel))) {
        throw "Trimmed MinGW copy is missing $rel (adjust the trim list in build_installer.ps1)"
    }
}
$mingwSize = (Get-ChildItem -LiteralPath $stageMingw -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host ("  mingw64: {0:N1} MB after trimming C++/Fortran/gdb/32-bit/opt" -f ($mingwSize / 1MB))

# --------------------------------------------------------------------------
# 5. Native launchers + runner.py + bundled docs
# --------------------------------------------------------------------------
Write-Step '5/7 Compiling native launchers (magic.exe, mago.exe, magic-lsp.exe, magic-dap.exe)'
$stageGcc = Join-Path $stageMingw 'bin\gcc.exe'
$launcherSource = Join-Path $ScriptDir 'launcher.c'
$launcherRc = Join-Path $ScriptDir 'launcher.rc'
$launcherRes = Join-Path $StageDir '_launcher_res.o'
$windres = Join-Path $MingwDir 'bin\windres.exe'
$logoIco = Join-Path $ProjectRoot 'assets\magic-logo.ico'
if (-not (Test-Path -LiteralPath $windres)) { throw "windres.exe not found under $MingwDir\bin" }
if (-not (Test-Path -LiteralPath $logoIco)) { throw "Brand icon not found: $logoIco" }
$resOut = Invoke-Native -FilePath $windres -ArgumentList @('-I', (Join-Path $ProjectRoot 'assets'), '-i', $launcherRc, '-o', $launcherRes) -Label 'launcher icon resource'
$launcherExe = Join-Path $stageBin 'magic.exe'
$compileOut = Invoke-Native -FilePath $stageGcc -ArgumentList @('-Os', '-s', '-static', '-Wall', '-Wextra', '-o', $launcherExe, $launcherSource, $launcherRes) -Label 'launcher compile'
Remove-Item -LiteralPath $launcherRes -Force -ErrorAction SilentlyContinue
foreach ($name in @('mago', 'magic-lsp', 'magic-dap')) {
    Copy-Item -LiteralPath $launcherExe -Destination (Join-Path $stageBin "$name.exe") -Force
}
# Native PATH helper used by [Run] / [UninstallRun]: exact-preserving Unicode
# registry update (see envpath.c for why this is not done in Pascal Script).
$envHelperExe = Join-Path $stageBin 'magic-env.exe'
$envHelperOut = Invoke-Native -FilePath $stageGcc -ArgumentList @('-Os', '-s', '-static', '-Wall', '-Wextra', '-municode', '-o', $envHelperExe, (Join-Path $ScriptDir 'envpath.c')) -Label 'envpath compile'
if (-not (Test-Path -LiteralPath $envHelperExe)) { throw 'magic-env.exe was not produced' }
Copy-Item -LiteralPath (Join-Path $ScriptDir 'runner.py') -Destination (Join-Path $StageDir 'runner.py') -Force
Copy-Item -LiteralPath (Join-Path $ScriptDir 'installer_README_ZH.md') -Destination (Join-Path $StageDir 'README_ZH.md') -Force
Copy-Item -LiteralPath (Join-Path $ScriptDir 'THIRD_PARTY_NOTICES.md') -Destination (Join-Path $StageDir 'THIRD_PARTY_NOTICES.md') -Force
Copy-Item -LiteralPath $logoIco -Destination (Join-Path $StageDir 'magic.ico') -Force
Copy-Item -LiteralPath (Join-Path $ProjectRoot 'LICENSE') -Destination (Join-Path $StageDir 'LICENSE') -Force
Write-Utf8NoBom -Path (Join-Path $StageDir 'VERSION') -Text "$Version`n"
Write-Host "  launcher size: $((Get-Item -LiteralPath $launcherExe).Length) bytes (static, no MinGW runtime DLL needed)"
Write-Host "  PATH helper  : $((Get-Item -LiteralPath $envHelperExe).Length) bytes (magic-env.exe, static)"

# Stage smoke test: the launchers must run in a minimal environment before we
# spend minutes compressing them into the installer.
$smoke = Join-Path $ScriptDir '_smoke'
if (Test-Path -LiteralPath $smoke) { Remove-Tree -Path $smoke }
New-Item -ItemType Directory -Force -Path (Join-Path $smoke 'work') | Out-Null
$smokePath = "$env:SystemRoot\System32;$stageBin"
Start-Sleep -Milliseconds 1200
$r = $null
for ($attempt = 1; $attempt -le 3; $attempt++) {
    if (-not (Test-Path -LiteralPath $launcherExe)) {
        Copy-Item -LiteralPath (Join-Path $stageBin 'mago.exe') -Destination $launcherExe -Force
        Start-Sleep -Milliseconds 500
    }
    try {
        $r = Invoke-SanitizedProcess -FileName (Join-Path $stageBin 'magic.exe') -ArgumentList @('--version') -WorkingDirectory (Join-Path $smoke 'work') -PathValue $smokePath -UserProfile (Join-Path $smoke 'home') -TempDir (Join-Path $smoke 'tmp') -TimeoutMs 120000
    } catch {
        $r = [pscustomobject]@{ ExitCode = -999; StdOut = ''; StdErr = $_.Exception.Message }
    }
    if ($r.ExitCode -eq 0 -and $r.StdOut.Trim() -eq "magic $Version") { break }
    Start-Sleep -Milliseconds 800
}
if ($r.ExitCode -ne 0 -or $r.StdOut.Trim() -ne "magic $Version") {
    throw "Stage smoke test failed: magic --version exit=$($r.ExitCode) out='$($r.StdOut.Trim())' err='$($r.StdErr.Trim())'"
}
# Guard against a transient file-system filter removing the freshly written
# launcher during the smoke run: the copies are byte-identical, so restore it.
if (-not (Test-Path -LiteralPath $launcherExe)) {
    Copy-Item -LiteralPath (Join-Path $stageBin 'mago.exe') -Destination $launcherExe -Force
}
$magoExe = Join-Path $stageBin 'mago.exe'
$r2 = $null
for ($attempt = 1; $attempt -le 3; $attempt++) {
    if (-not (Test-Path -LiteralPath $magoExe)) {
        Copy-Item -LiteralPath $launcherExe -Destination $magoExe -Force
        Start-Sleep -Milliseconds 500
    }
    try {
        $r2 = Invoke-SanitizedProcess -FileName $magoExe -WorkingDirectory (Join-Path $smoke 'work') -PathValue $smokePath -UserProfile (Join-Path $smoke 'home') -TempDir (Join-Path $smoke 'tmp') -TimeoutMs 120000
    } catch {
        $r2 = [pscustomobject]@{ ExitCode = -999; StdOut = ''; StdErr = $_.Exception.Message }
    }
    if ($r2.ExitCode -eq 1 -and $r2.StdErr -match 'usage: mago') { break }
    Start-Sleep -Milliseconds 800
}
if ($r2.ExitCode -ne 1 -or $r2.StdErr -notmatch 'usage: mago') {
    throw "Stage smoke test failed: mago exit=$($r2.ExitCode) err='$($r2.StdErr.Trim())'"
}
if (-not (Test-Path -LiteralPath $magoExe)) {
    Copy-Item -LiteralPath $launcherExe -Destination $magoExe -Force
}
Remove-Tree -Path $smoke
Write-Host "  stage smoke test OK: magic --version -> 'magic $Version'; mago (no args) -> usage + exit 1"

# --------------------------------------------------------------------------
# 6. Compile installer with Inno Setup
# --------------------------------------------------------------------------
Write-Step '6/7 Compiling installer with Inno Setup 6.0.5 (LZMA2/max solid; this can take a few minutes)'
$iss = Join-Path $ScriptDir 'magic.iss'
$swInno = [System.Diagnostics.Stopwatch]::StartNew()
$isccOut = Invoke-Native -FilePath $iscc -ArgumentList @("/DMyAppVersion=$Version", "/O$DistDir", '/Qp', $iss) -Label 'ISCC compile'
$swInno.Stop()
Write-Host $isccOut.TrimEnd()
$installerName = "Magic-$Version-windows-x64-setup.exe"
$installerPath = Join-Path $DistDir $installerName
if (-not (Test-Path -LiteralPath $installerPath)) { throw "ISCC finished but $installerPath was not produced" }
$installerSize = (Get-Item -LiteralPath $installerPath).Length
$installerSha = Get-Sha256 -Path $installerPath
Write-Host ("  built {0}  ({1:N1} MB, {2} bytes) in {3:N1}s" -f $installerName, ($installerSize / 1MB), $installerSize, $swInno.Elapsed.TotalSeconds)
Write-Host "  SHA-256: $installerSha"

# --------------------------------------------------------------------------
# 7. Docs, build info, manifest
# --------------------------------------------------------------------------
Write-Step '7/7 Writing docs, build info and SHA-256 manifest'
Copy-Item -LiteralPath (Join-Path $ScriptDir 'installer_README_ZH.md') -Destination (Join-Path $DistDir 'README_ZH.md') -Force
Copy-Item -LiteralPath (Join-Path $ScriptDir 'THIRD_PARTY_NOTICES.md') -Destination (Join-Path $DistDir 'THIRD_PARTY_NOTICES.md') -Force
$docsZh = Join-Path $ProjectRoot 'docs_zh'
if (Test-Path -LiteralPath $docsZh) {
    Copy-Item -LiteralPath (Join-Path $ScriptDir 'installer_README_ZH.md') -Destination (Join-Path $docsZh 'installer.md') -Force
}

$gitCommit = ''
try {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    $gitCommit = (& git -C $ProjectRoot rev-parse HEAD 2>$null | Out-String).Trim()
    $ErrorActionPreference = $old
} catch { }

$stageSize = (Get-ChildItem -LiteralPath $StageDir -Recurse -File | Measure-Object Length -Sum).Sum
$buildInfo = [ordered]@{
    product           = 'Magic'
    version           = $Version
    installer         = $installerName
    installerBytes    = $installerSize
    installerSha256   = $installerSha
    builtAtUtc        = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
    python            = $PythonVersion
    pythonSource      = $PythonDir
    llvmlite          = $LlvmliteVersion
    mingwGcc          = $GccVersion
    mingwSource       = $MingwDir
    innoSetup         = '6.0.5'
    compression       = 'lzma2/max + solid'
    payloadUncompressedBytes = [int64]$stageSize
    projectRoot       = $ProjectRoot
    gitCommit         = $gitCommit
    buildScript       = 'packaging/windows/build_installer.ps1'
    innoScript        = 'packaging/windows/magic.iss'
    launcherSource    = 'packaging/windows/launcher.c'
    launcherIcon      = 'assets/magic-logo.ico'
    launcherResource  = 'packaging/windows/launcher.rc'
}
$buildInfoJson = $buildInfo | ConvertTo-Json -Depth 4
Write-Utf8NoBom -Path (Join-Path $DistDir 'build-info.json') -Text ($buildInfoJson + "`n")

if ($Verify) {
    Write-Step 'Running verify_installer.ps1 (silent install, sanitized PATH, relocation, uninstall)'
    $verifyScript = Join-Path $ScriptDir 'verify_installer.ps1'
    $reportPath = Join-Path $DistDir 'VERIFICATION.txt'
    & $verifyScript -InstallerPath $installerPath -ReportPath $reportPath
    if ($LASTEXITCODE -ne 0) { throw "verify_installer.ps1 reported failures (exit $LASTEXITCODE). See $reportPath" }
}

$manifestLines = @()
$manifestFiles = @($installerName, 'README_ZH.md', 'THIRD_PARTY_NOTICES.md', 'build-info.json')
if (Test-Path -LiteralPath (Join-Path $DistDir 'VERIFICATION.txt')) { $manifestFiles += 'VERIFICATION.txt' }
foreach ($name in $manifestFiles) {
    $p = Join-Path $DistDir $name
    $manifestLines += ("{0}  {1}" -f (Get-Sha256 -Path $p), $name)
}
Write-Utf8NoBom -Path (Join-Path $DistDir 'SHA256SUMS.txt') -Text (($manifestLines -join "`n") + "`n")

if (-not $KeepStage) {
    Remove-Tree -Path $StageDir
}

Write-Host ''
Write-Host 'Build complete.'
Write-Host "  installer : $installerPath"
Write-Host "  size      : $installerSize bytes"
Write-Host "  sha256    : $installerSha"
Write-Host "  manifest  : $(Join-Path $DistDir 'SHA256SUMS.txt')"
Write-Host "  docs      : $(Join-Path $DistDir 'README_ZH.md')"
if ($Verify) { Write-Host "  verify    : $(Join-Path $DistDir 'VERIFICATION.txt')" }
