#requires -Version 5.1
<#
.SYNOPSIS
    Fetch the pinned installer-builder tools into packaging\windows\tools.

.DESCRIPTION
    The build machine used for this delivery is a non-admin Windows account, so
    the Inno Setup installer cannot be run (it requests elevation).  Instead we
    download the official Inno Setup 6.0.5 installer plus innoextract 1.9,
    extract it with innoextract, and call the extracted ISCC.exe compiler
    directly.  No system installation or admin rights are needed.

    Pinned downloads (SHA-256 verified):
      innosetup-6.0.5.exe             AE6823B5...4B98ACB
      innoextract-1.9-windows.zip     6989342C...C993065

    Why 6.0.5?  It is the newest Inno Setup release supported by innoextract
    1.9.  The generated installer still targets modern Windows 10/11 x64 and
    supports per-user installation, silent mode, Start Menu entries and an
    uninstaller.

.NOTES
    Run from an ordinary PowerShell window:
        powershell -ExecutionPolicy Bypass -File packaging\windows\fetch_tools.ps1
#>
[CmdletBinding()]
param(
    [string]$ToolsDir = (Join-Path $PSScriptRoot 'tools')
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$InnoVersion = '6.0.5'
$InnoExeName = "innosetup-$InnoVersion.exe"
$InnoUrl = "https://github.com/jrsoftware/issrc/releases/download/is-6_0_5/innosetup-$InnoVersion.exe"
$InnoSha256 = 'AE6823B523DF87E9441789E51845434E4E0E70AAC0B88AFE80F94F20F4B98ACB'

$ExtractZipName = 'innoextract-1.9-windows.zip'
$ExtractUrl = 'https://github.com/dscharrer/innoextract/releases/download/1.9/innoextract-1.9-windows.zip'
$ExtractSha256 = '6989342C9B026A00A72A38F23B62A8E6A22CC5DE69805CF47D68AC2FEC993065'

function Get-PinnedFile {
    param([string]$Url, [string]$Destination, [string]$Sha256)
    if (Test-Path -LiteralPath $Destination) {
        $actual = (Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash
        if ($actual -ieq $Sha256) {
            Write-Host "ok (cached)  $(Split-Path -Leaf $Destination)"
            return
        }
        Write-Host "hash mismatch for cached $(Split-Path -Leaf $Destination); re-downloading"
        Remove-Item -LiteralPath $Destination -Force
    }
    Write-Host "downloading  $Url"
    Invoke-WebRequest -Uri $Url -OutFile $Destination -MaximumRedirection 5 -TimeoutSec 300 -UseBasicParsing
    $actual = (Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash
    if ($actual -ine $Sha256) {
        throw "SHA-256 mismatch for $Destination`n  expected $Sha256`n  actual   $actual"
    }
    Write-Host "ok            $(Split-Path -Leaf $Destination)"
}

New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null

$innoExe = Join-Path $ToolsDir $InnoExeName
$extractZip = Join-Path $ToolsDir $ExtractZipName
$extractDir = Join-Path $ToolsDir 'innoextract'
$innoDir = Join-Path $ToolsDir 'InnoSetup6'
$iscc = Join-Path $innoDir 'app\ISCC.exe'

Get-PinnedFile -Url $InnoUrl -Destination $innoExe -Sha256 $InnoSha256
Get-PinnedFile -Url $ExtractUrl -Destination $extractZip -Sha256 $ExtractSha256

if (-not (Test-Path -LiteralPath (Join-Path $extractDir 'innoextract.exe'))) {
    Write-Host 'extracting innoextract...'
    New-Item -ItemType Directory -Force -Path $extractDir | Out-Null
    Expand-Archive -LiteralPath $extractZip -DestinationPath $extractDir -Force
}

if (-not (Test-Path -LiteralPath $iscc)) {
    Write-Host "extracting Inno Setup $InnoVersion into $innoDir ..."
    if (Test-Path -LiteralPath $innoDir) {
        Remove-Item -LiteralPath $innoDir -Recurse -Force
    }
    $innoextract = Join-Path $extractDir 'innoextract.exe'
    # innoextract writes warnings to stderr; do not let Windows PowerShell treat
    # them as terminating errors.
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $innoextract -e -d $innoDir $innoExe 2>&1 | ForEach-Object { Write-Host $_ }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $old
    }
    if ($code -ne 0 -or -not (Test-Path -LiteralPath $iscc)) {
        throw "innoextract failed (exit $code); ISCC.exe not found under $innoDir"
    }
}

Write-Host ''
Write-Host "Inno Setup compiler : $iscc"
Write-Host "innoextract         : $(Join-Path $extractDir 'innoextract.exe')"
Write-Host 'Tools are ready. Next: packaging\windows\build_installer.ps1'
