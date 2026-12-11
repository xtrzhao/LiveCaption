param([switch]$Gpu, [switch]$Force)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if ((Test-Path ".venv") -and -not $Force) {
    Write-Host "已有 .venv，跳过创建（需要重建请加 -Force）。"
} else {
    if ($Force -and (Test-Path ".venv")) { Remove-Item ".venv" -Recurse -Force }
    $python = Get-Command python -ErrorAction SilentlyContinue
    if (-not $python) {
        $py = Get-Command py -ErrorAction SilentlyContinue
        if (-not $py) {
            throw "找不到 Python。请安装 Python 3.10 - 3.12 并勾选 Add to PATH。"
        }
        & py -3.12 -m venv ".venv"
    } else {
        & python -m venv ".venv"
    }
}

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
& $venvPython -m pip install --upgrade pip
if ($Gpu) {
    & $venvPython -m pip install -r "requirements-gpu.txt"
} else {
    & $venvPython -m pip install -r "requirements.txt"
}
Write-Host ""
Write-Host "完成。双击 启动字幕.bat 即可运行。"
if (-not $Gpu) { Write-Host "如需 NVIDIA GPU 加速：.\安装环境.ps1 -Gpu" }
