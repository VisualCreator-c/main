# Создаёт ярлык JarvisAI на рабочем столе (запуск без окна консоли).
# Проверка/восстановление OCR выполняется при каждом запуске приложения, в том числе через ярлык.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) { Write-Host 'Сначала выполните scripts\dev_setup.ps1' -ForegroundColor Yellow; exit 1 }
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'JarvisAI.lnk'))
$link.TargetPath = $pythonw
$link.Arguments = '-W ignore::FutureWarning -c "import sys,runpy; sys.path.insert(0,\'src\'); runpy.run_module(\'jarvisai\', run_name=\'__main__\')"'
$link.WorkingDirectory = $root
$link.Description = 'JarvisAI'
$link.Save()
Write-Host 'Ярлык создан на рабочем столе.' -ForegroundColor Green
