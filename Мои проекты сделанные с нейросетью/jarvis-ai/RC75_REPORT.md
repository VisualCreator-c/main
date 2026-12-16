# JarvisAI Stage 6.7C RC75

В новом профиле JarvisAI запускается с новогодним оформлением. В «Настройки → Оформление → Внешний вид» можно выбрать «Обычное». Обновление сохраняет оформление действующего профиля. Старый профиль с настройками внешнего вида, созданный до появления переключателя, открывается в обычной теме.

## Обновление с RC74

Закрой JarvisAI, распакуй ZIP отдельно и открой PowerShell в распакованной папке `JarvisAI`.

```powershell
& "C:\JarvisAI\.venv\Scripts\python.exe" .\scripts\install_rc75.py "C:\JarvisAI"
```

Чтобы обновить свой однофайловый EXE, после установки пересобери его на Windows.

```powershell
Set-Location "C:\JarvisAI"
& ".\.venv\Scripts\python.exe" ".\scripts\build_exe.py"
```
