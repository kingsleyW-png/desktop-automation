# desktop-automation skill 安装脚本
# 用法：在 PowerShell 中运行 ./install.ps1 [-Force]
#
# 仓库结构说明：GitHub 仓库中的 .py 脚本平铺在根目录，
# 安装时原样复制到安装目标的根目录（不再归入子目录），
# 保证安装后的目录结构与技能文档中的命令一致。
#
# 安全规则：目标目录已存在时，默认拒绝覆盖（避免误删已有技能
# 与虚拟环境）；只有显式加 -Force 时才先备份再覆盖。

param(
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$SkillName = "desktop-automation"
$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$TargetDir = Join-Path $env:USERPROFILE ".workbuddy\skills\$SkillName"

Write-Host "安装 $SkillName 到 $TargetDir" -ForegroundColor Cyan

# Python 版本检查：要求 >= 3.10
try {
    $PythonVersionOutput = python --version 2>&1
} catch {
    throw "未找到 python：请先安装 Python 3.10 或更高版本，再运行本脚本。"
}
if ($PythonVersionOutput -notmatch 'Python\s+(\d+)\.(\d+)') {
    throw "无法解析 Python 版本（输出：$PythonVersionOutput），请确认已安装 Python 3.10 或更高版本。"
}
$PyMajor = [int]$Matches[1]
$PyMinor = [int]$Matches[2]
if ($PyMajor -lt 3 -or ($PyMajor -eq 3 -and $PyMinor -lt 10)) {
    throw "Python 版本过低：当前为 $PyMajor.$PyMinor，要求 Python >= 3.10。请升级 Python 后再运行本脚本。"
}
Write-Host "Python 版本检查通过：$PythonVersionOutput" -ForegroundColor Green

if (Test-Path $TargetDir) {
    if (-not $Force) {
        throw "目标目录已存在：$TargetDir。已拒绝覆盖以保护现有安装。如确认要覆盖，请先备份，或使用 ./install.ps1 -Force（将先把现有目录备份为 <目标>.bak-<yyyyMMdd-HHmmss> 再安装）。"
    }
    $BackupDir = "$TargetDir.bak-$(Get-Date -Format 'yyyyMMdd-HHmmss')"
    Write-Host "目标目录已存在，先备份到 $BackupDir" -ForegroundColor Yellow
    Move-Item -Path $TargetDir -Destination $BackupDir
    Write-Host "已备份现有安装到 $BackupDir" -ForegroundColor Yellow
}

New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null

# 复制全部文档，不只是 SKILL.md
$DocFiles = @(
    "SKILL.md",
    "README.md",
    "TEST_REPORT.md"
)
foreach ($f in $DocFiles) {
    $src = Join-Path $SourceDir $f
    if (-not (Test-Path $src)) {
        throw "缺少文档文件：$src"
    }
    Copy-Item -Path $src -Destination $TargetDir
}

# 仓库根目录平铺的脚本 -> 安装目标根目录
$ScriptFiles = @(
    "desktop_automation.py",
    "mouse_controller.py",
    "keyboard_input.py",
    "ui_detect.py",
    "detached_launcher.py"
)
foreach ($f in $ScriptFiles) {
    $src = Join-Path $SourceDir $f
    if (-not (Test-Path $src)) {
        throw "缺少脚本文件：$src"
    }
    Copy-Item -Path $src -Destination $TargetDir -Force
}

Write-Host "技能文件已复制" -ForegroundColor Green

# 安装 Python 依赖到技能目录内的虚拟环境
$VenvDir = Join-Path $TargetDir ".venv"
if (-not (Test-Path $VenvDir)) {
    Write-Host "创建虚拟环境..." -ForegroundColor Cyan
    python -m venv $VenvDir
}

$PythonExe = Join-Path $VenvDir "Scripts\python.exe"
Write-Host "安装依赖..." -ForegroundColor Cyan
& $PythonExe -m pip install --quiet --upgrade pip
& $PythonExe -m pip install --quiet -r (Join-Path $SourceDir "requirements.txt")

Write-Host "安装完成" -ForegroundColor Green
Write-Host "技能位置：$TargetDir" -ForegroundColor Green
Write-Host "现在可以直接说'你来操作'来触发此技能。" -ForegroundColor Green
