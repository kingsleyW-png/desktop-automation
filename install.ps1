# desktop-automation skill 安装脚本
# 用法：在 PowerShell 中运行 ./install.ps1
#
# 仓库结构说明：GitHub 仓库中的 .py 脚本平铺在根目录，
# 而 SKILL.md 与本地技能使用 scripts/ 子目录。安装时统一归入 scripts/，
# 保证安装后的目录结构与技能文档中的命令一致（含新增的 ui_detect.py）。

$ErrorActionPreference = "Stop"
$SkillName = "desktop-automation"
$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$TargetDir = Join-Path $env:USERPROFILE ".workbuddy\skills\$SkillName"

Write-Host "安装 $SkillName 到 $TargetDir" -ForegroundColor Cyan

if (Test-Path $TargetDir) {
    Write-Host "目标目录已存在，将被覆盖" -ForegroundColor Yellow
    Remove-Item -Path $TargetDir -Recurse -Force -Confirm:$false
}

New-Item -ItemType Directory -Path $TargetDir -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $TargetDir "scripts") -Force | Out-Null
Copy-Item -Path (Join-Path $SourceDir "SKILL.md") -Destination $TargetDir

# 仓库根目录平铺的脚本 -> 安装后的 scripts\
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
    Copy-Item -Path $src -Destination (Join-Path $TargetDir "scripts") -Force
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
