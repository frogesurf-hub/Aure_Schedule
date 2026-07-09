# Aure Schedule v1.0 打包脚本（Windows PowerShell）。
# 使用项目自带 venv；产物输出到项目根目录 dist/（已在 .gitignore 中）。
# 用法：在项目根目录执行  .\packaging\build.ps1

$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $projectRoot ".venv\Scripts\python.exe"
$specFile = Join-Path $PSScriptRoot "Aure_Schedule.spec"

if (-not (Test-Path $venvPython)) {
    Write-Error "找不到项目 venv：$venvPython（请勿使用系统全局 Python）"
}

# 确保 venv 内有 PyInstaller（只装到 venv，不动全局环境）
& $venvPython -m PyInstaller --version 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "venv 中未安装 PyInstaller，正在安装……"
    & $venvPython -m pip install "pyinstaller>=6.0,<7.0"
    if ($LASTEXITCODE -ne 0) { Write-Error "PyInstaller 安装失败" }
}

Write-Host "开始打包 Aure Schedule……"
& $venvPython -m PyInstaller `
    --noconfirm `
    --distpath (Join-Path $projectRoot "dist") `
    --workpath (Join-Path $projectRoot "build") `
    $specFile
if ($LASTEXITCODE -ne 0) { Write-Error "打包失败，请查看上方输出" }

Write-Host ""
Write-Host "打包完成：$projectRoot\dist\Aure Schedule\"
Write-Host "注意：用户数据仍保存在 %APPDATA%\Aure_Schedule\，与打包产物无关。"
