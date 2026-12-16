# Stage 6.4H — отчёт (Windows-фиксы установки моделей, прогресс Qt, индикатор «думает», голос)

Среда проверки: Linux, Python 3.12.3, PySide6 НЕ установлен. Реальная Windows, микрофон, Vosk, SAPI5 и живые
виджеты PySide6 не проверялись.

## Исправления
1. **OverflowError прогресса** — `Signal(str, int, int)` / `Signal(object, str, int, int)` в `chat_page.py` заменены на `object`
   (int32 переполнялся на 2 497 280 640 байт — размер файла Jarvis Pro). Процент считается целочисленно (`chat/progress.py`).
2. **Установка Jarvis Pro** — тот же OverflowError вылетал из колбэка прогресса внутри `_download_once` и прерывал установку.
   Колбэк прогресса теперь не может оборвать загрузку (`local_models.py`), `emit` в воркере обёрнут.
3. **«effective max 0» для jarvis-lite** — означает «данных о модели нет» (файл не установлен / GGUF не прочитан), а не лимит памяти.
   Поведение не менялось (используется 4096 по умолчанию), лог теперь называет причину.
4. **Индикатор** «<Модель> думает.» → «..» → «...» (`chat/thinking.py`, один QTimer 500 мс), останавливается при успехе/ошибке/очистке/закрытии.
5. **Лог «sustained sound»** — сообщение «treated as background noise» больше не пишется, если в сегменте найдено wake-word.
   Логика обработки не менялась.

## Голос (выводы по логам, без изменения алгоритмов)
- `no_speech` после wake: окно команды `start_timeout = 8 с`; после одиночного «Джарвис» воспроизводится подтверждение,
  затем открывается новое окно, которое закрывается по тишине — это штатное поведение. Если пользователь говорил, а система
  не услышала — нужны логи с `wake_debug` (см. ниже).
- `input overflow`: события №1–3 логируются всегда, далее каждое сотое; в логе пользователя только №1 и №2 ⇒ вероятно разовый
  стартовый всплеск. Подтвердить на длинной сессии.
- Речь во время воспроизведения подтверждения не записывается (захват остановлен `VOICE_STOP` против эха) — это сделано намеренно.

## Команды PowerShell для следующего захвата логов
```powershell
cd C:\JarvisAI
Get-ChildItem -Recurse -Filter *.log | Sort-Object LastWriteTime -Descending | Select-Object -First 5 FullName,Length,LastWriteTime
Get-Content (Get-ChildItem -Recurse -Filter *.log | Sort-Object LastWriteTime -Descending | Select-Object -First 1).FullName -Tail 300
Get-ChildItem "$env:APPDATA\JarvisAI","$env:LOCALAPPDATA\JarvisAI" -Recurse -Include *.part,model.gguf -ErrorAction SilentlyContinue | Select-Object FullName,Length
```
Для голоса: включить `wake_debug`, сказать «Джарвис» + команду 10 раз, сохранить лог; отдельно — 30 минут простоя и счёт `audio input status`.

## Статус дорожной карты (по файлам репозитория)
| Этап | Статус | Основание |
|---|---|---|
| 6.5A Runtime & Hardware | Реализовано, не проверено на Windows | runtime-манифесты/целостность, `context_testing` (GGUF-метаданные, железо, планировщик), тесты `test_stage1_runtime_*`, `test_dev_context_testing` |
| 6.5B Local Model Integration | Частично | каталог, установка, чат, тарифы есть; в каталоге Qwen3-0.6B Q4_0 / Qwen3-1.7B Q4_K_M / Qwen3-4B Q4_K_M — НЕ целевые Qwen3.5-0.8B Q8_0 / MiniCPM5-1B Q8_0 / Gemma 3 4B Q4_K_M; докачки загрузки нет |
| 6.5C Intelligence/Benchmarking | Не реализовано | в `src`/`tests` нет benchmark/quality-кода |
| 6.6A Unified UI & Premium Design | Частично (6.4G заимствовала часть) | единое рабочее пространство и анимации есть, визуально на Windows не проверено; `PROJECT_STATUS.md` прямо отмечает этап незавершённым |
| 6.6B Voice Chat, Timers, Notifications | Частично / в основном план | `system.set_timer`/`cancel_timer` лишь манифесты со статусом PLAN; голос/ответы не пишутся в транскрипт чата |
| 6.6C Appearance & Premium Voice Library | Частично | есть `AppearanceSettings` и выбор `tts_voice`; библиотеки премиум-голосов нет |
