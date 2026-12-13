# make_shortcut.ps1 —— 在桌面生成「光伏项目收益测算器」快捷方式
# 用法： powershell -ExecutionPolicy Bypass -File .\make_shortcut.ps1
# 换机 / 重装后可重复执行，覆盖旧快捷方式。
$ErrorActionPreference = "Stop"

$root    = Split-Path -Parent $MyInvocation.MyCommand.Path
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
$entry   = Join-Path $root "src\main_window.py"
$workdir = Join-Path $root "src"
$icon    = Join-Path $root "assets\pv-calc.ico"
$linkName = "光伏项目收益测算器.lnk"

foreach ($p in @($pythonw, $entry)) {
    if (-not (Test-Path $p)) {
        Write-Host "缺少必需文件：$p" -ForegroundColor Red
        Write-Host "请先创建虚拟环境并安装依赖（见 README 或 requirements-lock.txt）" -ForegroundColor Red
        exit 1
    }
}

$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop $linkName

$shell = New-Object -ComObject WScript.Shell
try {
    $s = $shell.CreateShortcut($lnkPath)
    $s.TargetPath       = $pythonw
    $s.Arguments        = '"' + $entry + '"'
    $s.WorkingDirectory = $workdir
    $s.Description      = "光伏项目收益测算器 v2.0"
    $s.WindowStyle      = 1
    if (Test-Path $icon) { $s.IconLocation = "$icon,0" }
    $s.Save()
} finally {
    [Runtime.InteropServices.Marshal]::ReleaseComObject($shell) | Out-Null
}

Write-Host "已创建桌面快捷方式：" -ForegroundColor Green
Write-Host "  $lnkPath"
Write-Host "  目标：$pythonw"
Write-Host "  图标：$(if (Test-Path $icon) { $icon } else { '（未找到，将使用 Python 默认图标）' })"