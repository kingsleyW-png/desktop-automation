# desktop-automation skill 卸载脚本
# 用法：在 PowerShell 中运行 ./uninstall.ps1

$ErrorActionPreference = "Stop"
$SkillName = "desktop-automation"
$TargetDir = Join-Path $env:USERPROFILE ".workbuddy\skills\$SkillName"

if (-not (Test-Path $TargetDir)) {
    Write-Host "技能未安装：$TargetDir" -ForegroundColor Yellow
    exit 0
}

Write-Host "卸载 $SkillName" -ForegroundColor Cyan
Write-Host "将删除：$TargetDir" -ForegroundColor Yellow
$Confirm = Read-Host "确认卸载？(y/N)"
if ($Confirm -eq "y" -or $Confirm -eq "Y") {
    Remove-Item -Path $TargetDir -Recurse -Force -Confirm:$false
    Write-Host "已卸载" -ForegroundColor Green
} else {
    Write-Host "已取消" -ForegroundColor Yellow
}
