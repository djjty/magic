#requires -Version 5.1
param(
    [string]$Python = "3.14",
    [string]$OutputDirectory = ""
)

# Windows PowerShell 5.1 turns native stderr (including uv's benign progress
# banner) into a terminating error when ErrorActionPreference is Stop.  Keep
# Continue and check $LASTEXITCODE explicitly after every native command.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
if (-not $OutputDirectory) { $OutputDirectory = $root }

$venv = Join-Path $env:TEMP "a3d-build-venv"
$work = Join-Path $env:TEMP "a3d-pyinstaller-work"
$spec = Join-Path $env:TEMP "a3d-pyinstaller-spec"

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv is required to build a3d.exe. Install it from https://docs.astral.sh/uv/ and re-run this script."
}

if (-not (Test-Path -LiteralPath (Join-Path $venv "Scripts\python.exe"))) {
    & uv venv --python $Python $venv
    if ($LASTEXITCODE -ne 0) { throw "uv venv failed" }
}
& uv pip install --python (Join-Path $venv "Scripts\python.exe") pyinstaller
if ($LASTEXITCODE -ne 0) { throw "installing PyInstaller failed" }

New-Item -ItemType Directory -Force -Path $OutputDirectory, $work, $spec | Out-Null
Push-Location $root
try {
    & (Join-Path $venv "Scripts\python.exe") -m PyInstaller `
        --onefile `
        --console `
        --clean `
        --noconfirm `
        --name a3d `
        --paths $root `
        --distpath $OutputDirectory `
        --workpath $work `
        --specpath $spec `
        (Join-Path $root "packaging\a3d_entry.py")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
}
finally {
    Pop-Location
}

$exe = Join-Path $OutputDirectory "a3d.exe"
if (-not (Test-Path -LiteralPath $exe)) { throw "build did not produce $exe" }
& $exe --version
if ($LASTEXITCODE -ne 0) { throw "built executable failed --version" }
Write-Host "Built: $exe"
