<#
.SYNOPSIS
  Installs jobpilot (with the local web UI) for the current Windows user—no admin required.

.DESCRIPTION
  1. Installs uv (Astral's Python package/tool manager) if it is not already on PATH.
  2. Runs `uv tool install` for `jobpilot[ui]` (uv downloads Python 3.12 automatically).
  3. Creates Desktop and Start Menu shortcuts for `jobpilot ui`.
  4. Launches `jobpilot ui`, opening the local dashboard in your browser.
#>

$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "=== jobpilot installer ===" -ForegroundColor Cyan
Write-Host "This script will:"
Write-Host "  1. Install 'uv' (if missing) without administrator rights"
Write-Host "  2. Install jobpilot[ui] (uv will fetch Python 3.12 if needed)"
Write-Host "  3. Create Desktop and Start Menu shortcuts for 'jobpilot ui'"
Write-Host "  4. Launch the local web UI in your browser"
Write-Host ""

function Add-ToSessionPath {
    param([string]$Dir)
    if ($Dir -and (Test-Path $Dir) -and ($env:Path -split ';' -notcontains $Dir)) {
        $env:Path = "$Dir;$env:Path"
    }
}

$localBin = Join-Path $env:USERPROFILE ".local\bin"
Add-ToSessionPath $localBin

$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uvCmd) {
    Write-Host "[1/4] Installing uv..." -ForegroundColor Yellow
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    Add-ToSessionPath $localBin
    Add-ToSessionPath (Join-Path $env:USERPROFILE ".cargo\bin")
    $uvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $uvCmd) {
        throw "uv was installed but could not be found on PATH. Open a new PowerShell window and run this script again."
    }
} else {
    Write-Host "[1/4] uv is already installed ($($uvCmd.Source))." -ForegroundColor Green
}

Write-Host "[2/4] Installing jobpilot[ui]..." -ForegroundColor Yellow
& $uvCmd.Source tool install --upgrade "jobpilot[ui] @ git+https://github.com/Rahfath/jobpilot.git"
if ($LASTEXITCODE -ne 0) {
    throw "uv tool install failed with exit code $LASTEXITCODE."
}

$jobpilotExe = $null
$cmd = Get-Command jobpilot -ErrorAction SilentlyContinue
if ($cmd) {
    $jobpilotExe = $cmd.Source
} else {
    $candidate = Join-Path $localBin "jobpilot.exe"
    if (Test-Path $candidate) {
        $jobpilotExe = $candidate
    }
}

Write-Host "[3/4] Creating shortcuts..." -ForegroundColor Yellow
$appHome = Join-Path $env:LOCALAPPDATA "jobpilot"
New-Item -ItemType Directory -Path $appHome -Force | Out-Null

if ($jobpilotExe) {
    $targetPath = $jobpilotExe
    $targetArgs = "ui"
} else {
    $targetPath = $uvCmd.Source
    $targetArgs = "tool run --from `"jobpilot[ui] @ git+https://github.com/Rahfath/jobpilot.git`" jobpilot ui"
}

$wsh = New-Object -ComObject WScript.Shell
$shortcutLocations = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "jobpilot.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "jobpilot.lnk")
)

foreach ($lnkPath in $shortcutLocations) {
    $lnkDir = Split-Path $lnkPath -Parent
    if (-not (Test-Path $lnkDir)) {
        New-Item -ItemType Directory -Path $lnkDir -Force | Out-Null
    }
    $shortcut = $wsh.CreateShortcut($lnkPath)
    $shortcut.TargetPath = $targetPath
    $shortcut.Arguments = $targetArgs
    $shortcut.WorkingDirectory = $appHome
    $shortcut.Description = "Open jobpilot local web dashboard"
    $shortcut.Save()
    Write-Host "  Created: $lnkPath" -ForegroundColor DarkGray
}

Write-Host "[4/4] Launching jobpilot ui..." -ForegroundColor Green
if ($jobpilotExe) {
    & $jobpilotExe ui
} else {
    & $uvCmd.Source tool run --from "jobpilot[ui] @ git+https://github.com/Rahfath/jobpilot.git" jobpilot ui
}
