# desktop-automation skill 安装脚本
# 用法：在 PowerShell 中运行 ./install.ps1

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
Copy-Item -Path (Join-Path $SourceDir "SKILL.md") -Destination $TargetDir
Copy-Item -Path (Join-Path $SourceDir "scripts") -Destination $TargetDir -Recurse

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
