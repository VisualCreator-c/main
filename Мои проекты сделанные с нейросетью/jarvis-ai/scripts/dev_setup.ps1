# Подготовка окружения JarvisAI (Windows PowerShell 5.1 и новее).
# Запуск:  powershell -ExecutionPolicy Bypass -File scripts\dev_setup.ps1
param([switch]$AllowNewPython)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$root = (Get-Location).Path

if ($root -match "OneDrive" -or $root -match "[^\x00-\x7F]") {
    Write-Warning "Проект лежит в OneDrive или в пути с не-ASCII символами: $root"
    Write-Warning "Рекомендуется перенести папку, например, в C:\JarvisAI и запустить скрипт оттуда."
}

function Test-Python([string]$exe, [string[]]$pyArgs) {
    try {
        $out = & $exe @pyArgs -c "import sys; print(sys.version_info[0]*100+sys.version_info[1])" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $false }
        $v = [int]($out | Select-Object -First 1)
        return ($v -ge 311)
    } catch { return $false }
}

$python = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    # сначала проверенные версии, затем любая более новая (-3 — самая свежая из установленных)
    foreach ($v in @("-3.12", "-3.13", "-3.11")) {
        if (Test-Python "py" @($v)) { $python = @("py", $v); break }
    }
}
if (-not $python -and (Get-Command python -ErrorAction SilentlyContinue)) {
    if (Test-Python "python" @()) { $python = @("python") }
}
if (-not $python) {
    Write-Host ""
    Write-Host "Не найден подходящий Python (нужен 3.11 или новее)." -ForegroundColor Red
    Write-Host "Установите одним из способов, затем ЗАКРОЙТЕ и снова откройте PowerShell:"
    Write-Host "  1) winget install -e --id Python.Python.3.12"
    Write-Host "  2) https://www.python.org/downloads/  (на первом экране отметьте 'Add python.exe to PATH')"
    Write-Host "Что уже установлено, показывает команда:  py -0p"
    exit 1
}
$exe = $python[0]
$pyArgs = @()
if ($python.Count -gt 1) { $pyArgs = $python[1..($python.Count - 1)] }
$ver = (& $exe @pyArgs -c "import sys; print('%d.%d' % sys.version_info[:2])").Trim()
Write-Host "Используется Python $ver ($($python -join ' '))" -ForegroundColor Cyan
if ([version]$ver -gt [version]"3.13") {
    Write-Warning "Python $ver новее версий, на которых проект задуман (3.12-3.13). Библиотеки могут выдавать предупреждения. Для итоговой сборки рекомендуется 3.12."
}

function Step([string]$title, [scriptblock]$action) {
    Write-Host ""
    Write-Host "== $title ==" -ForegroundColor Cyan
    & $action
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Шаг завершился с ошибкой (код $LASTEXITCODE): $title" -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Step "Создание виртуального окружения" { & $exe @pyArgs -m venv .venv }
}
Step "Обновление pip" { & $venvPy -m pip install --upgrade pip }
Step "Установка зависимостей (несколько минут)" { & $venvPy -m pip install -r requirements-dev.txt }
$env:PYTHONPATH = "src"
Step "Проверка окружения" { & $venvPy scripts\check_env.py }
Step "Тесты" { & $venvPy -m pytest -q }

Write-Host ""
Write-Host "Готово. Запуск приложения:  powershell -ExecutionPolicy Bypass -File scripts\run.ps1" -ForegroundColor Green
Write-Host "Демо состояний сферы:       ... scripts\run.ps1 -Demo"
Write-Host "Снимок интерфейса:          ... scripts\run.ps1 -Screenshot shot.png -State listening"
