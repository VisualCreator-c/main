# Запуск JarvisAI из исходников.
#   scripts\run.ps1                              обычный запуск
#   scripts\run.ps1 -Perf                        печатает в консоль замеры: FPS, мс на кадр, качество
#   scripts\run.ps1 -FakeVoice                   голосовой модуль на заглушках (без микрофона/Vosk/SAPI): проверка интерфейса и IPC
#   scripts\run.ps1 -Demo                        демо: кнопка микрофона перебирает состояния сферы
#   scripts\run.ps1 -Demo -State listening        демо, сразу в выбранном состоянии
#   scripts\run.ps1 -Screenshot shot.png -State listening     снимок интерфейса без показа окна
param(
    [switch]$Demo,
    [switch]$Perf,
    [switch]$FakeVoice,
    [string]$Screenshot = "",
    [ValidateSet("idle", "listening", "thinking", "acting", "speaking", "error")]
    [string]$State = "idle"
)
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
$py = Join-Path (Get-Location).Path ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "Сначала выполните:  powershell -ExecutionPolicy Bypass -File scripts\dev_setup.ps1" -ForegroundColor Red
    exit 1
}
# UI Automation впервые появилась как отдельная зависимость в Stage 4.9.
# Старое .venv не обновляется простым копированием исходников — предупредить до запуска.
if ($env:OS -eq "Windows_NT") {
    # Проверяем наличие пакетов без импорта: comtypes на Python 3.15 может
    # выводить FutureWarning в stderr, который PowerShell трактует как ошибку.
    & $py -c "import importlib.util,sys; names=('uiautomation','comtypes'); sys.exit(0 if all(importlib.util.find_spec(n) is not None for n in names) else 1)"
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Не найдена зависимость UI Automation. Команды работы с интерфейсом будут недоступны."
        Write-Host "Один раз выполни: .venv\Scripts\python.exe -m pip install -r requirements.txt" -ForegroundColor Yellow
    }
}
$env:PYTHONPATH = "src"
if ($Demo) { $env:JARVISAI_UI_DEMO = "1" } else { Remove-Item Env:JARVISAI_UI_DEMO -ErrorAction SilentlyContinue }
if ($Demo -and $PSBoundParameters.ContainsKey("State")) { $env:JARVISAI_UI_STATE = $State } else { Remove-Item Env:JARVISAI_UI_STATE -ErrorAction SilentlyContinue }
if ($FakeVoice) { $env:JARVISAI_VOICE_FAKE = "1" } else { Remove-Item Env:JARVISAI_VOICE_FAKE -ErrorAction SilentlyContinue }
if ($Perf) { $env:JARVISAI_PERF = "1" } else { Remove-Item Env:JARVISAI_PERF -ErrorAction SilentlyContinue }
if ($Screenshot) {
    & $py -W "ignore::FutureWarning" scripts\ui_screenshot.py --state $State --out $Screenshot
} else {
    & $py -W "ignore::FutureWarning" -m jarvisai
}
exit $LASTEXITCODE
