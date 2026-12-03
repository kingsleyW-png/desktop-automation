# desktop-automation skill installer
# Usage: run ./install.ps1 [-Force] [-TargetDir <path>] in PowerShell
#
# Repository layout: the .py scripts live flat in the GitHub repo root.
# They are copied as-is into the install target's root (no subdirectories),
# so the installed layout matches the command paths in the skill docs.
#
# Safety: if the target directory already exists, installation is refused
# by default (to avoid deleting an existing skill or virtual environment).
# Only with an explicit -Force is the existing directory first backed up
# to <target>.bak-<yyyyMMdd-HHmmss> and then replaced.
#
# The default target is the WorkBuddy skills directory. Pass -TargetDir
# to install somewhere else, e.g. a Claude Code / Cursor skill directory.

param(
    [switch]$Force,
    [string]$TargetDir = (Join-Path $env:USERPROFILE ".workbuddy\skills\desktop-automation")
)

$ErrorActionPreference = "Stop"
$SkillName = "desktop-automation"
$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "Installing $SkillName to $TargetDir" -ForegroundColor Cyan

# Python version check: requires >= 3.10
try {
    $PythonVersionOutput = python --version 2>&1
} catch {
    throw "python was not found: please install Python 3.10 or later, then run this script again."
}
if ($PythonVersionOutput -notmatch 'Python\s+(\d+)\.(\d+)') {
    throw "Could not parse the Python version (output: $PythonVersionOutput). Please confirm Python 3.10 or later is installed."
}
$PyMajor = [int]$Matches[1]
$PyMinor = [int]$Matches[2]
if ($PyMajor -lt 3 -or ($PyMajor -eq 3 -and $PyMinor -lt 10)) {
    throw "Python version too old: current version is $PyMajor.$PyMinor, Python >= 3.10 is required. Please upgrade Python and run this script again."
}
Write-Host "Python version check passed: $PythonVersionOutput" -ForegroundColor Green

if (Test-Path $TargetDir) {
    if (-not $Force) {
        throw "Target directory already exists: $TargetDir. Refusing to overwrite it to protect the existing installation. Back it up first, or run ./install.ps1 -Force (the existing directory will first be backed up as <target>.bak-<yyyyMMdd-HHmmss>)."
    }
    $BackupDir = "$TargetDir.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    Write-Host "Target directory already exists; backing it up to $BackupDir" -ForegroundColor Yellow
    Move-Item -Path $TargetDir -Destination $BackupDir
    Write-Host "Existing installation backed up to $BackupDir" -ForegroundColor Yellow
}

New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null

# Copy all docs, not just SKILL.md
$DocFiles = @(
    "SKILL.md",
    "README.md",
    "TEST_REPORT.md",
    "CHANGELOG.md",
    "CONTRIBUTING.md"
)
foreach ($f in $DocFiles) {
    $src = Join-Path $SourceDir $f
    if (-not (Test-Path $src)) {
        throw "Missing documentation file: $src"
    }
    Copy-Item -Path $src -Destination $TargetDir
}

# Scripts in the repo root -> install target root
$ScriptFiles = @(
    "desktop_automation.py",
    "mouse_controller.py",
    "keyboard_input.py",
    "ui_detect.py",
    "uia_inspector.py",
    "detached_launcher.py",
    "dpi_utils.py",
    "config.py",
    "mcp_server.py",
    "send_message.py",
    "resident_cache.py",
    "wechat_send.py"
)
foreach ($f in $ScriptFiles) {
    $src = Join-Path $SourceDir $f
    if (-not (Test-Path $src)) {
        throw "Missing script file: $src"
    }
    Copy-Item -Path $src -Destination $TargetDir -Force
}

# Data files used by the skill / MCP server
$DataFiles = @(
    "tools.json",
    "config.example.json",
    "mcp.example.json",
    "requirements.txt",
    "pyproject.toml"
)
foreach ($f in $DataFiles) {
    $src = Join-Path $SourceDir $f
    if (Test-Path $src) {
        Copy-Item -Path $src -Destination $TargetDir -Force
    }
}

# Reference docs linked from SKILL.md
$ReferencesDir = Join-Path $SourceDir "references"
if (Test-Path $ReferencesDir) {
    Copy-Item -Path $ReferencesDir -Destination (Join-Path $TargetDir "references") -Recurse -Force
}

Write-Host "Skill files copied" -ForegroundColor Green

# Install Python dependencies into a virtual environment inside the skill directory
$VenvDir = Join-Path $TargetDir ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "Creating virtual environment..." -ForegroundColor Cyan
    python -m venv $VenvDir
}

$PythonExe = Join-Path $VenvDir "Scripts\python.exe"
Write-Host "Installing dependencies..." -ForegroundColor Cyan
& $PythonExe -m pip install --quiet --upgrade pip
& $PythonExe -m pip install --quiet -r (Join-Path $SourceDir "requirements.txt")

Write-Host "Installation complete" -ForegroundColor Green
Write-Host "Skill location: $TargetDir" -ForegroundColor Green
Write-Host "You can now ask your agent to operate the computer, e.g. 'operate my computer'." -ForegroundColor Green
