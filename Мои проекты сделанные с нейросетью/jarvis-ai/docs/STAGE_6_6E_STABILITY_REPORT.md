# JarvisAI Stage 6.6D → Full Stability + Auto-OCR (отчёт)

## 1. Исправления
| # | Проблема | Первопричина | Файлы | Проверка |
|---|----------|--------------|-------|----------|
| 1 | `language_data_missing` при установленных eng/rus | регулярка `^eng$` не совпадает со строками `eng\r\n` | `vision/visible_text.py` (`parse_installed_languages`) | `LanguageParsingTests` (CRLF/LF/CR/BOM/пробелы/битые байты) |
| 2 | OCR возвращал 0 слов без `configs/tsv` | вывод TSV зависел от файла в tessdata | `visible_text.py` (`_tsv_arguments`: при отсутствии файла `-c tessedit_create_tsv=1`), `ocr_setup.py` (создаёт/чинит `configs/tsv`, копия `tsv.bak`) | `TsvTests`, реальный Tesseract без `configs/tsv` |
| 3 | Кавычка в распознанном слове «съедала» строки TSV | `csv` с quotechar | `parse_tsv` (QUOTE_NONE) | `test_parse_tsv_quotes…` |
| 4 | OCR считался исправным по наличию `tesseract.exe` | нет проверки реального распознавания | `ocr_setup.selftest()` (картинка рендерится локально, проверяются формат TSV, слова, загрузка rus) | `RealTesseractTests`, `OcrSetupScenarioTests` |
| 5 | Нет авто-установки OCR | — | `vision/ocr_setup.py`, `ui/ocr_prompt.py`, `app.py` (фоновый поток, одно подтверждение, winget или страница загрузки, модели только с GitHub по HTTPS, проверка размера/загрузки модели, отказ запоминается на 7 дней, офлайн — сообщение без блокировки) | `OcrSetupScenarioTests`, `DownloadSafetyTests`, `BootstrapTests` |
| 6 | Условия: `ui_unconfirmed` вместо ветки `иначе`; UNKNOWN путался с FALSE | двузначная логика | `vision/tristate.py`, `visible_text.observe_visible_text`, `ui_automation/windows.py` (`_state_result`), `workflows/service.py` (`_run_condition`, ≤3 проверок, отменяемо) | `ConditionHarness`, `ObservationTests`, `EvidenceTests` |
| 7 | `CONNECTED` ⊂ `DISCONNECTED`; отрицания | поиск подстроки | `_status_evidence` (границы слов, `not`/`не`/`неподключено`, конфликт → UNKNOWN, near-miss `CONNECTEO` → UNKNOWN) | `EvidenceTests` |
| 8 | Строка «примерное название…» исполнялась как отдельная команда | не было контекста между строками | `workflows/contextual.py`, `service._merge_refinements/_bind_refs`, `fileops/safe.py`, `tools/file_workflow.py` | `FileMacroTests` (ваш макрос целиком) |
| 9 | Нет безопасной распаковки/копирования | — | Zip Slip, ссылки, бомбы, зарезервированные имена, без перезаписи, системные каталоги запрещены, корень диска/вне профиля — подтверждение, права не обходятся | `SafeArchiveTests`, `DestinationPolicyTests`, `TransferTests` |
| 10 | Графическая кнопка Happ без имени | UIA не видит подпись | `ui_automation/visual_buttons.py`, `windows.click_bound/bind_button`, fallback в `ui.click`, команда «привяжи кнопку Отключить в окне Happ [ожидая DISCONNECTED]», `scripts/bind_button.py` | `VisualButtonTests`, `ClickBoundTests` |
| 11 | Python 3.15 + comtypes | не поддерживается зависимостями | `scripts/dev_setup.ps1` (не берёт >3.13 без `-AllowNewPython`, подсказывает `winget install Python.Python.3.12`) | ручная |
| 12 | DPI/несколько мониторов | рамка окна с невидимой тенью | `_window_bounds` (DWM), `_ensure_dpi_awareness` | только Windows |

Сохранено без изменений: `lambda _checked=False: self.run(start_line=1)` (`ui/pages/macros_page.py`), `type(start_line) is int` (bool не принимается), лимиты PRO 8/5 строк и 20 симв., MAX 25/20 и 35 симв. (тест `test_subscription_limits_are_unchanged`), внешний вид UI, тарифы.

Абсолютное отсутствие надписи (FALSE без «противоположного» слова) выводится только если ≥2 независимых прохода OCR (оригинал, ×2, инверсия) прочитали каждый ≥3 уверенных слов и нет похожих (near-miss) слов. Режим строгий: `JARVIS_OCR_ABSENCE=strict` — отсутствие никогда не выводится.

## 2. Тестирование
Среда: Linux, Python 3.12, Tesseract 5.3.4 (только eng), **без PySide6 и без Windows**.
* Было: 2127 тестов (8 FAIL, 5 ERROR, 56 skipped). Стало: **2205 тестов**, те же 13 FAIL/ERROR, 56 skipped, **новых падений 0**, добавлено 78 тестов (все проходят).
* 13 прежних сбоев не связаны с изменениями: 5 — подставной Qt (`setPlainText`), остальные — устаревшие проверки текста исходников UI (например, число `QPushButton()` после добавления кнопки диктовки) и тест лимита контекста. Я их не менял, чтобы не трогать чат/дизайн.
* Реально проверено: распознавание настоящим Tesseract (с/без `configs/tsv`, тёмная тема), вывод `--list-langs`, самопроверка.
* **Не проверено (нужна Windows):** winget-установка, окно подтверждения Qt, захват окна mss/DWM/DPI/несколько мониторов, реальный клик по кнопке Happ, UIA-дерево, голос, реальный PySide6-интерфейс, скачивание rus.traineddata (сеть отключена). Эти части покрыты имитациями и логическими тестами, но не запускались.

## 3. Инструкция для Windows
1. Распаковать ZIP в путь без OneDrive и без кириллицы, например `C:\JarvisAI`.
2. Python 3.12 (рекомендуется): `winget install -e --id Python.Python.3.12`, затем заново открыть PowerShell.
3. `powershell -ExecutionPolicy Bypass -File scripts\dev_setup.ps1` (создаёт `.venv`, ставит зависимости, запускает тесты).
4. Запуск: `powershell -ExecutionPolicy Bypass -File scripts\run.ps1`. Ярлык: `scripts\create_shortcut.ps1`.
5. OCR: при старте JarvisAI проверит Tesseract, eng/rus, `configs/tsv`, выполнит самопроверку и предложит установить недостающее одним окном подтверждения (winget может показать запрос UAC — подтверждаете вы сами). Вручную: `scripts\setup_ocr_windows.ps1` или `.venv\Scripts\python.exe -m jarvisai.vision.ocr_setup --check|--repair`. Отчёт: `%APPDATA%`-папка данных JarvisAI → `ocr\diagnostics.json`. Пропуск: переменная `JARVISAI_SKIP_OCR_SETUP=1`.
6. Макрос «Создание джарвиса»: строки из задания работают как есть. Распаковка идёт в новую папку `Загрузки\<имя архива>`; каталог `JarvisAI` копируется в `C:\` только после подтверждения; существующий `C:\JarvisAI` не перезаписывается (сначала переименуйте/удалите его сами).
7. Happ: откройте окно Happ, запустите `.venv\Scripts\python.exe scripts\bind_button.py --label "Отключить" --window Happ --expect DISCONNECTED`, за 6 секунд наведите курсор на круглую кнопку. Затем «нажми Отключить» кликает по привязке, проверяя изменение окна/текст DISCONNECTED. То же командой в чате: «привяжи кнопку Отключить в окне Happ ожидая DISCONNECTED» (5 секунд на наведение).
8. Диагностика: `scripts\ocr_selftest.py`, журнал приложения, `ocr\diagnostics.json`.
9. Обновление без потери данных: пользовательские данные лежат в папке данных, а не в папке проекта — распакуйте новую версию рядом, перенесите `.venv` или выполните `dev_setup.ps1`, затем замените старую папку.
