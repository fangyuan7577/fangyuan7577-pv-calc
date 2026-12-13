# run.ps1 —— 用项目自带 venv 启动光伏测算器（开发用）
# 用法： .\run.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = Join-Path $root ".venv\Scripts\python.exe"

if (-not (Test-Path $py)) {
    Write-Host "未找到虚拟环境，请先执行：python -m venv .venv 并安装 requirements-lock.txt" -ForegroundColor Red
    exit 1
}

Push-Location (Join-Path $root "src")
try {
    & $py main_window.py
} finally {
    Pop-Location
}