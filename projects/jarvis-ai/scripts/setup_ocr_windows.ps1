# Подготовка локального OCR (Tesseract + модели eng/rus + configs/tsv) с самопроверкой.
# Скрипт ничего не ставит скрытно: показывает план и спрашивает подтверждение.
# Скриншоты никуда не отправляются. Обычно запускать его не нужно: JarvisAI делает то же при старте.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$python = '.\.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    Write-Host 'Сначала выполните scripts\dev_setup.ps1' -ForegroundColor Yellow
    exit 1
}
$env:PYTHONPATH = 'src'
& $python -W 'ignore::FutureWarning' -m jarvisai.vision.ocr_setup --repair
exit $LASTEXITCODE
