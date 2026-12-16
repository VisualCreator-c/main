# JarvisAI — архитектура

Версия документа: этап 1 (проектирование). Всё, что помечено «план», ещё не реализовано.

## 1. Принципы

1. **Локально и приватно.** Звук, команды, история и модели не покидают компьютер. Сеть используется только для действий, которые просит пользователь (открыть сайт, поиск), и для скачивания моделей по явному согласию.
2. **Две независимые интеллектуальные системы.** Jarvis Core (исполнитель команд) и Local LLM (чат) не импортируют друг друга, имеют отдельные менеджеры контекста и хранилища истории. Core работает при отсутствии, удалении или падении LLM.
3. **Слабый ПК прежде всего.** Тяжёлое — в отдельных процессах и только по требованию; интерфейс не блокируется.
4. **Никакого произвольного shell.** Любое действие — зарегистрированный инструмент с типизированными параметрами и уровнем риска.
5. **Чистое ядро.** Модули без привязки к Windows (`core`, `security`, `tools.registry`, `settings`, `licensing`, `ipc`, `models.memory_estimator`) тестируются на любой ОС. Windows-специфичный код изолирован в `tools/win_*`, `voice/*`, `system/*`, `ui/*`.

## 2. Технологический стек и обоснование

| Область | Выбор | Почему | Отвергнуто / риски |
|---|---|---|---|
| Язык | Python 3.11 | Богатая экосистема для Win API и аудио; узкие места (Kaldi/Vosk, ONNX, llama.cpp) и так нативные | C++ — в разы дороже в разработке без выигрыша там, где важна скорость |
| GUI | PySide6-Essentials, **QWidgets + QPainter** (не QML) | Меньше зависимостей и размер (без QtQuick/QML-рантайма), предсказуемая отрисовка на CPU без дискретной GPU, полный контроль над частотой кадров | QML богаче по эффектам, но тяжелее на слабых ПК. Риск: все эффекты считает CPU → кэш пиксмапов, 15/30/60 FPS, пауза при скрытом окне |
| Процессы | UI-процесс (+ поток Core) + voice-worker + `llama-server` по запросу | Падение/зависание голоса или LLM не роняет UI; RAM освобождается убийством процесса | Лишние процессы стоят RAM → voice-worker только при включённом голосе |
| IPC | JSON-строки через stdin/stdout, `QProcess` | Работает в замороженной сборке, без потоков в UI, легко отлаживать | multiprocessing — капризен с PyInstaller |
| STT | **Vosk** small ru + en-us (обе модели **Apache-2.0**, сверено) | Потоковое, малая задержка, ~40–45 МБ на диске, только CPU | Whisper точнее на русском, но пакетный и тяжелее → необязательный пакет позже. Риски: (1) по данным вендора малая модель занимает порядка 300 МБ ОЗУ при работе, поэтому в памяти держим **одну** модель, вторую грузим по требованию — замеры в этапе 4; (2) точность на естественной речи (WER малой русской модели у вендора 11,8–32 % в зависимости от набора) → NLU устойчив к ошибкам, оценка на реальных записях |
| Wake-word «Jarvis» | Vosk с узкой грамматикой (`джарвис`, `jarvis`, `[unk]`) за энергетическим VAD | Один движок, оба языка, без дополнительной модели; в простое работает только дешёвый VAD | Ложные срабатывания/пропуски не проверены → этап 4; запасной вариант — openWakeWord или sherpa-onnx KWS |
| TTS | **Windows SAPI5** (системные голоса) — единственный бэкенд на старте | Бесплатно, 0 МБ, офлайн; голоса принадлежат Microsoft и вызываются через API, мы их не распространяем → у нас нет вопроса прав на голос | Русский голос зависит от установленного в Windows (проверка при запуске; если нет — подсказка, как добавить бесплатно). Piper/Silero **отклонены по лицензиям** (см. `THIRD_PARTY_LICENSES.md`). Более естественный голос — позже, только с проверенной лицензией |
| LLM-движок | Готовый **`llama-server`** (llama.cpp) дочерним процессом на `127.0.0.1` с токеном, HTTP+SSE | Не нужна компиляция под Windows; процесс убивается → RAM свободна; изоляция сбоев; флаги `-c`, `--cache-type-k/v`, flash-attention; точный токенизатор | `llama-cpp-python` требует MSVC и живёт внутри процесса. Нужно поставлять варианты бинарника под набор инструкций CPU (AVX2/AVX/без) и выбирать по флагам CPU |
| Управление ПК | `ctypes`/`SendInput`, `RegisterHotKey`, pywin32, `uiautomation`, pycaw, mss, send2trash | Нет хуков уровня keylogger (`keyboard`) и тяжёлых зависимостей (`pyautogui`+Pillow); удаление только в корзину | UIPI: без прав администратора нельзя слать ввод в окна «от администратора» — приложение сознательно не требует админа и честно сообщает об этом |
| NLU Jarvis Core | Гибрид, см. §5 | Компактно, быстро, обучаемо локально | Не LLM — и так и называем |
| Хранение | JSON (настройки), SQLite (история) в `%APPDATA%\JarvisAI` | Атомарно, без сервера, stdlib | — |
| Сборка | PyInstaller **onedir** + установщик **Inno Setup** (на пользователя, без админа) | onedir запускается быстрее и реже ловит антивирус, чем onefile; Inno даёт ярлыки и деинсталлятор | Nuitka — рассмотрим, если будут проблемы со стартом/антивирусом. Подпись кода желательна (SmartScreen) — вне рамок проекта |
| Мониторинг | psutil (CPU/RAM); имя GPU через WMI/DXGI; загрузка GPU через PDH-счётчики Windows (любой производитель), NVML для NVIDIA; FPS интерфейса | Не требует драйверов и прав. **Температура в проект не входит** | Недоступное значение показываем как «Н/Д» |

## 3. Топология процессов

```
┌──────────────────── JarvisAI.exe (UI-процесс) ────────────────────┐
│ Главный поток Qt: ui/, ui/animations/, system/ (опрос ~1 Гц)       │
│ Поток Core (QThread): agent/ → core/executor → tools/ → security/  │
│   NLU → диалог → планировщик → исполнитель → верификатор → ответ   │
└──────┬─────────────────────────────────────┬──────────────────────┘
       │ JSON-строки (QProcess)              │ HTTP 127.0.0.1 + токен
┌──────▼───────────────┐             ┌───────▼───────────────────────┐
│ voice-worker          │             │ llama-server (по запросу)     │
│ микрофон→VAD→wake→STT │             │ GGUF, свой контекст и KV-кэш  │
│ TTS                   │             │ убивается при выгрузке модели │
└───────────────────────┘             └───────────────────────────────┘
```

Известный риск: зависший вызов UI Automation блокирует поток Core. Меры (этап 5): таймауты, а потенциально блокирующие инструменты — в короткоживущем подпроцессе, который можно убить.

## 4. Модули

Зависимости направлены вниз по списку; `ui` никто не импортирует.

| Пакет | Ответственность | Статус |
|---|---|---|
| `core/` | типы (`Intent`, `Plan`, `ToolResult`, `Risk`), `ContextManager`, `Executor` | **этап 1: реализовано и протестировано** |
| `security/` | каналы подтверждения, `PathPolicy` | **этап 1** |
| `tools/` | `ToolRegistry`; позже `win_windows.py`, `win_input.py`, `files.py`, `browser.py`, … | реестр — этап 1; инструменты — этап 5 |
| `settings/` | схема, атомарное сохранение, пути | **этап 1** |
| `licensing/` + `entitlements/` + `subscription/` | Подписанные токены, LicenseManager, общий EntitlementService, тарифы и UI подписки | Stage 5.0/5.2; общий lifecycle интегрирован в Stage 6.2 |
| `ipc/` | формат сообщений UI↔воркеры | **этап 1** |
| `models/` | `memory_estimator` (веса + KV-кэш); позже каталог, загрузчик, запуск llama-server | оценка — этап 1; остальное — этап 6 |
| `agent/`, `agent/nlu/` | Jarvis Core: `core.py` (JarvisCore), `runner.py` (поток Core, этап 4), `dialogue.py`, `planner.py` (+ контракт инструментов Windows), `responder.py`; `nlu/`: нормализация, классификатор, слоты, генератор данных, модель `model/intent_v1.npz` | **этап 3: реализовано и протестировано** |
| `voice/` | `audio_in` (захват), `vad`, `wake`, `stt` (Vosk), `pipeline`, `tts` (SAPI5), `worker` (процесс), `client` (запуск/перезапуск), `controller` (связка с Core и UI), `hotkey` (RegisterHotKey), `fakes` (заглушки для тестов) | **этап 4: реализовано; на реальной Windows не проверено** |
| `chat/` | Fixed local GGUF catalogue, managed llama.cpp runtime, separate Core/AI chat histories, restricted Python runner | **Stage 6.2: separate chats and branded models** |
| `chat/code_recognition/` | Code detection, language identification, exact extraction, intent classification, syntax-validation interfaces, optional validated LLM assistance, execution policy (detection only; never executes) | **Stage 6.4A** |
| `storage/` | SQLite: журнал действий Core, чаты | этапы 3, 6 |
| `system/` | мониторинг ресурсов | этап 2 |
| `i18n/` | словари ru/en | этапы 2–3 |
| `ui/`, `ui/animations/` | окно, сфера, фон, панели, чат, настройки | этап 2 |

Лицензии компонентов и правила включения в сборку — `THIRD_PARTY_LICENSES.md`, проверка в коде — `licensing/third_party.py`.

Отличия от структуры в ТЗ: `build/` → `packaging/` (имя `build/` занято PyInstaller и в `.gitignore`); добавлены `ipc/`, `licensing/`, `i18n/`; `models/` — это менеджер **LLM**, а модель понимания команд Core живёт в `agent/nlu/`.

### Интерфейс (этап 2)

Логика отделена от отрисовки. `ui/animations/engine.py` (без Qt) раз в кадр считает всё состояние: положение яркой области фона (сглаживание не зависит от FPS), частицы, дождь, параметры сферы. Виджеты Qt (`background.py`, `sphere_widget.py`) только рисуют `FrameState`. Один таймер на окно; он останавливается при сворачивании, в неактивном окне работает на 15 FPS, при интенсивности 0 не запускается вовсе. Регулятор качества по реальному времени отрисовки сокращает число частиц и потоков дождя, если кадры не укладываются в бюджет. Окно безрамочное, перемещение и изменение размера делегируются системе. Все видимые тексты — в `i18n/strings.py`, смена языка применяется сразу. Температуры нет.

## 5. Jarvis Core (этап 3: реализовано)

Jarvis Core **не является LLM** и не обучается как фундаментальная модель. Это гибридный локальный движок:

```
текст от STT/ввода
 → нормализация (регистр, ё→е, числительные, пунктуация) и язык (ru/en)
 → разбиение на клаузы («открой браузер и найди …», «затем», «and then»)
 → классификатор намерений: хэшированные символьные n-граммы + слова → линейная
   модель (веса в .npz; в рантайме только numpy); выдаёт top-k с уверенностью
 → слоты: правила + словари + нечёткое сопоставление (приложения из «Пуск»,
   заголовки окон, файлы, числа, свободный текст после триггера)
 → диалоговое состояние: «закрой его», «ещё громче», уточняющие вопросы
 → планировщик: намерение → последовательность `PlanStep` с пред/пост-условиями
 → Executor: валидация → риск → подтверждение → вызов → журнал
 → верификатор: проверка постусловия (окно появилось, файл создан)
 → ответчик: короткие фразы («Готово», «Так точно», «Требуется подтверждение»)
```

**Реализация (этап 3).** Классификатор — 39 намерений (в т.ч. `chat.other` для болтовни и `meta.*` для «да/нет/отмена/повтори/помощь/привет»), хэшированные признаки 2¹³, линейная модель (547 КБ). Фраза режется на клаузы по «затем/потом/;» сразу и по «и/and/,» только если обе половины уверенно распознаются как команды («создай папку Мама и папа» не режется). Ниже порога уверенности (0,45) команда не выполняется — Core переспрашивает. Планировщик не знает про Windows: он выдаёт шаги с именами инструментов; если инструмент не зарегистрирован, Core честно отвечает «Эта команда пока недоступна». Контракт имён, параметров и рисков Windows-инструментов — `agent/planner.py: CONTRACT`; тест проверяет, что любой план проходит валидацию по нему. Шаг может ссылаться на результат предыдущего (`{"$ref": "0.title"}` — так «найди информацию об этой программе» берёт заголовок активного окна). Подтверждение запрашивает `Executor` (колбэк UI), диалог его не подменяет. Верификатор постусловий (окно действительно появилось) — этап 5: для него нужно состояние Windows; сейчас проверкой служит результат инструмента.

Собственный формат намерений — `core.types.Intent` (`to_dict`/`from_dict`, он же формат обучающего набора). Данные: сидовые примеры + генератор шаблонов и парафраз для ru/en + **отдельный вручную написанный проверочный набор** — иначе метрики на синтетике будут завышены. Скрипты: `scripts/nlu_gen_data.py`, `nlu_train.py`, `nlu_eval.py`, `nlu_export.py`; обучение использует scikit-learn только на машине разработчика.

**Что такое «токен» для Core.** Core не LLM, поэтому его «контекст» в тарифах — внутренняя единица учёта рабочей памяти (реплики, планы, результаты инструментов, найденные сущности), считаемая `ApproxTokenCounter`. Менеджер, лимиты, сжатие и показ «использовано/максимум» устроены так же, как у LLM.

### Создание пользовательских файлов через Core

`files.create_file` — типизированный инструмент Jarvis Core для создания одного UTF-8 текстового файла в настроенной рабочей папке или одном из известных каталогов профиля пользователя. NLU извлекает имя, содержимое (включая переносы строк) и место назначения; Planner запрашивает имя, если оно отсутствует. Tool ограничивает имя одним безопасным компонентом пути, ограничивает содержимое 512 КиБ в UTF-8, проверяет `PathPolicy` и использует эксклюзивное создание `O_EXCL`, поэтому существующий файл/символическая ссылка не перезаписываются. Защищённые каталоги запрещены, внешняя пользовательской папке рабочая директория требует подтверждения. Содержимое файла не попадает в журнал аргументов инструмента. Это создание текстовых файлов, а не универсальный генератор бинарных документов; записанный код не исполняется автоматически.

## 5a. Голосовая система (этап 4)

```
микрофон ─► MicCapture (sounddevice, 16 кГц mono, ресемплинг при необходимости)
         ─► усиление (чувствительность) ─► VAD (энергия + полоса 300–3400 Гц, шум-пол, гистерезис)
         ─► [ожидание] wake-распознаватель получает звук ТОЛЬКО во время речи (грамматика или нечёткий поиск)
         ─► [команда]  Vosk (основной язык, частичные результаты) ─► при низкой уверенности — второй язык
         ─► VOICE_FINAL ──IPC──► VoiceController ─► CoreRunner ─► JarvisCore.handle (то же, что для текста)
         ◄─ TTS_SPEAK ◄──IPC── ответ ◄── Executor ◄── TaskPlanner ◄── DialogueManager ◄── ContextManager
                         TTS_DONE ─► ожидание
```

**Процессы и потоки.** `voice-worker` — `python -m jarvisai --worker voice` (в сборке — `JarvisAI.exe --worker voice`),
запускается `QProcess` (`ui/voice_bridge.py`), только если включено «Голосовое управление». В нём: основной
поток (команды + аудио; при закрытом микрофоне спит на очереди), поток чтения stdin, поток TTS (COM STA).
В приложении: главный поток Qt, поток Core (`agent/runner.py`), поток горячей клавиши (`RegisterHotKey` +
цикл сообщений). Из потоков в главный всё переправляется одним сигналом (`MainThreadPoster`).

**IPC** — JSON-строки (`ipc/protocol.py`). Использованы готовые `VOICE_START/STOP/WAKE/PARTIAL/FINAL/LEVEL`,
`TTS_SPEAK/DONE`, `WORKER_READY/ERROR/SHUTDOWN`. Добавлены (формат и кадрирование не менялись):
`VOICE_CONFIG`, `VOICE_STATE`, `VOICE_DEVICES`, `VOICE_LIST_DEVICES`, `VOICE_TEST_MIC`, `TTS_STOP`.
`VOICE_FINAL` с пустым `text` и полем `reason` (`no_speech`, `empty`, `mic_error`, `stt_missing`, `level_only`)
означает «ничего не распознано»; `purpose` (`command` | `confirm` | `test`) возвращается из `VOICE_START`.
Сообщение `debug.say` существует только при `JARVISAI_VOICE_FAKE=1`.

**Жизненный цикл.** `WorkerClient` (без Qt): `starting → ready`, сообщения до `WORKER_READY` ставятся в очередь;
при падении — перезапуск через 1/2/5 с (счётчик сбрасывается после 60 с стабильной работы), затем фатальная
ошибка; остановка — `worker.shutdown`, закрытие stdin (воркер выходит по EOF), добивание по таймеру.
Воркер завершается через `os._exit` (поток stdin блокируется в `readline`).

**Wake-word.** Микрофон открыт, только пока включена активация (или идёт команда/тест). В ожидании на кадр
20 мс — numpy-VAD (≈0,2 % ядра в этой среде без учёта Vosk); распознаватель получает звук от начала речи до
паузы 0,5 с (или 4 с). Слово должно стоять в начале фразы (после не более двух вводных слов, включая короткое начало заикания), уверенность выше
порога из настроек. Поддерживаются дефисные и отдельные короткие повторы wake-word (например, `дж-джарвис`). После срабатывания/команды — пауза 1,5 с; во время озвучивания и 0,5 с после микрофон
глушится (иначе ассистент слышит себя). Режим `grammar` (слово есть в словаре модели по `words.txt`) или `free`
(полный словарь + нечёткое сравнение). Фраза «Джарвис, открой браузер» одним предложением поддержана: хвост после
слова пересчитывается распознавателем команды.

**Нормализация речевых запинок (Stage 4.9.4).** Перед NLU отдельная копия ASR-текста консервативно очищается от
повторов, дефисных/раздельных обрывов слов, звуков заминки и простых самокоррекций; исходная транскрипция сохраняется.
Для завершённых команд без свободного текстового аргумента может отбрасываться ограниченный набор известных
маркеров постороннего хвоста. Поиск, имена файлов, URL и текст для ввода такой обрезке не подвергаются.
Отрицательные повелительные команды не превращаются в положительные действия. Это текстовая эвристика, а не
акустическая диаризация: произвольную речь второго человека она не распознаёт надёжно и не должна удалять неизвестный неоднозначный хвост.

**Язык.** `auto`: основная модель — последний распознанный язык (изначально язык интерфейса); если уверенность
< 0,8, звук команды пересчитывается второй моделью (она грузится по требованию и выгружается после 90 с
простоя), выбирается лучший результат. `ru`/`en` — только своя модель.

**Подтверждения.** `ConfirmationBroker` блокирует поток Core до ответа (30 с): CONFIRM принимается кнопкой в окне
или голосом («да»/«нет», короткая фраза, отказ приоритетнее; неясный ответ переспрашивается один раз),
STRICT — только `Channel.UI` (голос игнорируется, ассистент просит нажать кнопку; голосом STRICT можно лишь
отменить). Решение Executor по каналу остаётся окончательным.

**Состояния UI.** Контроллер ведёт `AssistantState`: LISTENING по `VOICE_STATE`, THINKING/ACTING — из колбэка
Core, SPEAKING на время `TTS_SPEAK`, ERROR при неуспешном ответе (пока звучит фраза), затем IDLE. Итоговые
IDLE/ERROR от самого Core контроллер не пропускает, чтобы звуки «успех/ошибка» не дублировались.

**TTS.** Только SAPI5 (`pywin32`). Голос выбирается по языку ответа (автовыбор; ручной выбор действует для своего
языка); нет голоса для языка — реплика не озвучивается, показывается сообщение. Скорость 0,5–2,0 → Rate −10…+10
(логарифмически). Громкость = `tts_volume × master_volume`. Прерывание — флаг, который проверяет сам поток TTS.

## 6. Безопасность

- `Risk.SAFE` — сразу; `Risk.CONFIRM` — подтверждение голосом или кнопкой; `Risk.STRICT` — **только кнопкой в UI** (голос из видео/ТВ не выключит ПК).
- Риск инструмента может быть повышен динамически по аргументам (`risk_fn`), понизить его нельзя.
- `PathPolicy`: запись/удаление в `Windows`, `Program Files`, `ProgramData` запрещены полностью; удаление и изменение вне этого — `CONFIRM`; пути нормализуются (`..`, симлинки, похожие префиксы вроде `sys2` не считаются защищённым `sys`).
- Любой вызов инструмента проходит через `Executor`; сбой инструмента не роняет ядро; ведётся журнал действий.
- Приложение работает без прав администратора. Пароли не хранятся; телеметрии нет.

## 7. Контексты и тарифы

Два независимых экземпляра `ContextManager` (Core и LLM) со своими лимитами. Активный контекст ≠ полная история: каждая запись сразу уходит в `history_sink` (SQLite), а при заполнении старое сворачивается в краткую сводку (ограничена 15 % окна), закреплённые записи не сжимаются, последняя реплика не вытесняется. Накладные расходы (системные инструкции, описания инструментов) и резерв под ответ вычитаются из бюджета и видны в интерфейсе.

| | Free | Pro |
|---|---|---|
| Контекст Core | 28 000, фиксирован | 32 000 или 48 000 |
| Контекст LLM | 32 000, фиксирован | 32 000 / 48 000 / 64 000 / 98 000 |
| Установленных LLM | 1 (предвыбранная) | без ограничений |
| Каталог моделей | нет | полный |

Реально применяемое окно = максимальный разрешённый вариант, не превышающий запрошенный и поддерживаемый моделью (`licensing.tiers.resolve_context`).

**Память LLM.** KV-кэш = `2 · слои · KV-головы · head_dim · контекст · байт/элемент` (f16 = 2; q8_0 ≈ 1,06; q4_0 ≈ 0,56). Параметры читаются из метаданных GGUF. Ориентиры (по формуле, архитектуры уточнятся из реальных файлов): модель класса 1,5B с 2 KV-головами — ≈ 28 КБ/токен → ≈ 0,9 ГиБ при 32k; модель класса 8B с 8 KV-головами — 128 КБ/токен → ≈ 12 ГиБ при 98k (f16). Поэтому контекст 98k на слабом ПК будет сопровождаться предупреждением, а квантование KV-кэша предлагаться как способ сократить расход. Коэффициент буферов в оценке — эвристика, будет откалиброван замерами.

## 8. Данные на диске

`%APPDATA%\JarvisAI\`: `settings.json`, `history.db` (журнал Core и чаты LLM), `logs\`, `license.key`; модели и голоса — в каталоге, который выбирает пользователь (по умолчанию внутри `%APPDATA%\JarvisAI\models`, `voices`). Каталог моделей хранит `sha256` и источник; загрузка — только по согласию, с проверкой контрольной суммы. Контрольные суммы в каталог добавляются скриптом при наличии сети — вручную и по памяти не вписываются.

## 9. Бюджеты производительности (цели, **не измерены**)

Простой: загрузка CPU < 2 %, без LLM в памяти, анимации приостановлены при свёрнутом окне, опрос ресурсов ~1 Гц, голос — только дешёвый VAD до обнаружения речи. Фактические цифры появятся после замеров на Windows. Измерено в этапе 4 (Linux, numpy, без Vosk): VAD+конвейер ≈ 43 мкс на кадр 20 мс в тишине (≈ 0,2 % ядра) и ≈ 80 мкс при речи; стоимость Vosk и всего процесса на Windows не измерена.

## 10. План этапов

| Этап | Результат | Критерий завершения |
|---|---|---|
| 1 | Архитектура, контракты, окружение | Контракты покрыты тестами (**выполнено**) |
| 2 | GUI: сфера, фон, панели, вкладки | Окно запускается на Windows, эффекты отключаются, FPS ограничивается. **Нужны два изображения** |
| 3 | Core: NLU, диалог, планировщик, журнал | Метрики на ручном проверочном наборе ru/en |
| 4 | Голос: STT, wake-word, TTS, горячая клавиша | Код и тесты на заглушках — **выполнено**; замеры задержки и ложных срабатываний на Windows — `docs/WINDOWS_VOICE_CHECK.md` |
| 5 | Windows Control Engine | Каждая функция проверена отдельно на Windows |
| 6 | Менеджер локальных моделей и два чата | Stage 6.1/6.2: встроенный runtime, независимые чаты, проверка моделей и запуск кода |
| 7 | Подписка, лицензии, оптимизация | Stage 5.0/5.2: страница подписки и общий gate реализованы; нужны боевой ключ, платежи и проверки на Windows |
| 8 | Тесты, `.exe`, установщик | Установка/удаление проверены на чистой Windows |


## UI Automation — Stage 4.9

Внешние окна Windows доступны через `jarvisai.ui_automation.WindowsUIAutomation`, который использует UI Automation control tree и patterns, а не экранные координаты. Поддерживаемые действия: inspect, invoke, set value, select, toggle, expand/collapse. Инспекция не читает `Value` полей и текстовое содержимое документов. Разрушительные названия кнопок повышают риск действия до `CONFIRM`.

Для окна JarvisAI используется `JarvisUIBridge`: Core-поток отправляет разрешённые действия в Qt main thread через `MainThreadPoster`, затем получает `ToolResult`. `MainWindow.assistant_action` реализует whitelist навигации, управления окном и включения/отключения голосового управления. Произвольного доступа к Python-объектам виджетов через IPC/API нет.


### UI Automation thread ownership (Stage 4.9.1)

`CoreRunner` executes tool handlers on its dedicated worker thread. Each `WindowsUIAutomation` public operation therefore creates and consumes all UIA Control/Pattern objects inside `uiautomation.UIAutomationInitializerInThread()` on that same worker thread. No Control or Pattern crosses thread boundaries. UI tree enumeration errors are retained and surfaced as structured results instead of silently becoming empty child lists.


## Windows window-control reliability (Stage 4.9.3)

Закрытие окна — только штатный запрос, не `TerminateProcess`: `WM_CLOSE` с ограниченным ожиданием, затем `WM_SYSCOMMAND/SC_CLOSE`; для именованного окна допускается попытка вывести его на передний план через `AttachThreadInput` (с обязательным detach) и отправить Alt+F4. Результат проверяется по существованию/видимости HWND; при отказе приложения возвращается ошибка, поскольку возможны модальные диалоги сохранения или ограничения integrity level.

`app.close` использует curated process aliases и точное совпадение EXE-имени только для явно заданного неизвестного приложения. Minecraft Launcher имеет отдельную проверку пути/командной строки: одно лишь имя `Minecraft.exe` не означает, что найден launcher.

Сворачивание окон выполняется поэтапно: `SW_MINIMIZE` → `SC_MINIMIZE`/`ShowWindow` → `SW_FORCEMINIMIZE` → Win+M. Последний шаг и промежуточные действия не завершают процессы. Если отдельные окна не приняли состояние minimized, инструмент возвращает `partial_minimize` и число оставшихся HWND.

UI Automation выбирает наиболее конкретный actionable control и при необходимости связывает текстовую метку с родительской кнопкой. UIA patterns предпочтительнее физических координат; click fallback применяется только к уже найденному и однозначному элементу.

После `VOICE_WAKE` контроллер немедленно отражает состояние `LISTENING`: worker уже переключает pipeline на command capture. Диагностика разделяет этапы wake, command final/timeout, NLU route и результат инструмента; raw-текст команды не записывается в общий лог.


## Stage 5.0 — каталог инструментов и лицензирование

Поток проверки: NLU → Planner → `Executor.run_step` → **gate (EntitlementService)** → валидация → подтверждение риска → handler. Лицензионной логики внутри инструментов нет.

    LicenseStore ── LicenseManager ── LicenseStatus ──► EntitlementService ──► Executor(gate)
       (файлы)     (активация/отзыв)   (evaluate())          ▲
                                                       ToolCatalog (min_plan, features)
                                                       PlanConfig (переопределения)

* `licensing/tokens.py` — формат и проверка подписи; `evaluator.py` — чистая функция состояния; `manager.py` — единственная точка изменения лицензии; `issuer.py` — сторона издателя (ключей не содержит).
* Лимиты контекста по-прежнему только в `licensing/tiers.py`.
* Совместимость оборудования с моделями не смешивается с правом на функцию.
* Подробности и ограничения — раздел Stage 5.0 в `PROJECT_STATUS.md`.


## Stage 6.2 — независимый чат Jarvis и ИИ-чат

- Навигация содержит две отдельные страницы: `JarvisChatPage` для команд в `CoreRunner` и `ChatPage` только для локального ИИ и Python runner. Их обработчики отправки не пересекаются.
- Хранилище использует `jarvis_chat_messages` для командного чата и `chat_messages` для ИИ-чата. Старые записи Stage 6.1 сохраняются в `chat_messages`; очистка каждого потока независима.
- UI показывает только бренды моделей Jarvis Nano (FREE/PRO/MAX), Jarvis Lite (PRO/MAX) и Jarvis Pro (MAX). Технические имена upstream-моделей используются только для загрузки и лицензионного учёта. Доступ проверяется `LocalModelManager` по `Tier`.
- Визуально страницы различаются: у Jarvis — статус Core, quick actions и командный composer; у ИИ-чата — селектор модели, локальный welcome state, диалог и блок запуска Python.

## Stage 6.1 — встроенные локальные модели, чат и запуск кода

- `chat/local_models.py` владеет фиксированным каталогом и `llama.cpp` runtime: загружает runtime и GGUF-веса в `%APPDATA%\JarvisAI\models`, проверяет ZIP path traversal/symlink, минимальный размер, GGUF magic и SHA-256, запускает управляемый CPU-процесс на `127.0.0.1` и завершает его при выходе. Ollama/LM Studio как пользовательские приложения не нужны; после первичной загрузки чат работает офлайн.
- Технический каталог (см. `local_models.py`) содержит закреплённые upstream GGUF файлы; публичные интерфейсные имена и тарифный доступ определены Stage 6.2: Nano (FREE/PRO/MAX), Lite (PRO/MAX), Pro (MAX). FREE видит только Nano; PRO видит Nano и Lite; MAX — все три варианта. Plan gate enforced на уровне менеджера, не только UI.
- `ui/pages/chat_page.py` отвечает только за локальный ИИ-чат и Python; `ui/pages/jarvis_chat_page.py` отдельно передаёт команды в тот же сериализованный `CoreRunner`, что использует голос.
- Переписки хранятся в SQLite раздельно: `chat_messages` — ИИ-чат, `jarvis_chat_messages` — текстовый чат Jarvis Core; обе таблицы независимы от `core_entries` и журнала действий.
- `chat/code_runner.py` запускает пользовательский Python в дочернем процессе `-I -S`; AST allowlist ограничивает импорты/атрибуты, `open()` работает только в `code_workspace`, вывод/код ограничены, есть wall-timeout и лимит памяти. Запуск требует явного действия и отдельного подтверждения. Это ограниченный исполнитель, **не доказанная ОС-песочница**.
- `power.action` регистрируется как `STRICT`: shutdown/restart — через системную `shutdown.exe` с 15-секундной задержкой; sleep/lock — через WinAPI; подтверждение — только кнопкой в UI.

## Stage 5.0.2 — app discovery, UAC, wake sensitivity and browser closing

- Application launch keeps a canonical app ID and resolves the installed application at runtime via Start Menu shortcuts, Windows App Paths, `Get-StartApps`/AppsFolder and uninstall metadata. Spoken names are never passed as shell command strings.
- CMD/PowerShell use persistent new consoles (`/K` and `-NoExit`). Explicit elevated requests use ShellExecute `runas`, preserving the native UAC consent path.
- Wake-word VAD tuning is applied only in the waiting state; command capture restores the stricter command floor. Matching remains confidence- and position-gated.
- `window.minimize_all` treats successful Win+M fallback dispatch as success instead of reporting a false negative based on stale/special-window `IsIconic` results.
- `browser.close_window` closes the foreground browser window and its tabs, not all browser processes or profiles.

## Stage 5.0.1 — локальные часы и погодный провайдер

- `system.time` — локальные время/дата/день недели/часовой пояс; отдельное прямое NLU-намерение, не смешивается с `system.info`.
- `web.weather` — текущая погода по названию города; поддерживает город по умолчанию из `settings.general.weather_default_location`.
- Провайдерский контракт `system.weather.WeatherProvider` отделяет NLU/Core от Open-Meteo; провайдер можно заменить без изменения tool ID.
- HTTP ограничен тайм-аутом и размером ответа; геокодер пробует исходную форму города и распространённые русские падежные варианты; кэш на 10 минут.
- Open-Meteo public endpoint нельзя использовать для коммерческого распространения JarvisAI с платными подписками. Нужна коммерческая лицензия/customer endpoint или другой поставщик; API key не хранить в исходниках/EXE/ZIP.


## Combined Stage 6.2 + Subscription UI (Stage 5.2)

`app.py::_build_licensing()` constructs the single production `LicenseManager`, `EntitlementService` and
`SubscriptionService`. The same `EntitlementService` is injected into `JarvisCore` and the subscription
page. The page emits `plan_changed`; `MainWindow` updates the title badge, upgrade card and local model
catalogue through `ChatPage.set_tier()` / `LocalModelManager.set_tier()`. Voice/Core no longer constructs a
second manager or reads a separate license instance.

The sidebar order is Home → Jarvis command chat → AI chat → Settings → Subscription. On license subsystem
startup failure the application uses an isolated FREE preview service and continues to start; no paid plan
is inferred or enabled by fallback. Feature implementation metadata is authoritative in
`subscription/features.py`; `entitlements/feature_info.py` is a compatibility projection. Required plans
remain authoritative only in `entitlements/plans.py`.

## Conversational fallback and wake acknowledgements (Stage 4.9.5)

Jarvis Core optionally routes only `UNKNOWN` and `chat.other` utterances to `LocalConversationFallback`. The callback uses the already-selected installed model from the same entitlement-aware `LocalModelManager` used by AI Chat. It receives text only and is not passed the tool registry, planner, executor, system-control APIs or a tool-calling interface. If the model is not installed/visible/available, Core gives a clear local-model hint. Recognized computer actions continue through the deterministic NLU → planner → entitlement gate → executor path.

Wake acknowledgements are intentionally deferred until the wake-triggered command capture ends empty. This prevents “Yes, sir?” from speaking over a command that follows the wake word in the same utterance. A wake-only event receives a varied RU/EN acknowledgement and command listening resumes after TTS; manual empty listens do not receive one.

## Conversational fallback and wake acknowledgements (Stage 4.9.5)

Jarvis Core optionally routes only `UNKNOWN` and `chat.other` utterances to `LocalConversationFallback`. The callback uses the already-selected installed model from the same entitlement-aware `LocalModelManager` used by AI Chat. It receives text only and is not passed the tool registry, planner, executor, system-control APIs or a tool-calling interface. If the model is not installed/visible/available, Core gives a clear local-model hint. Recognized computer actions continue through the deterministic NLU → planner → entitlement gate → executor path.

Wake acknowledgements are intentionally deferred until the wake-triggered command capture ends empty. This prevents “Yes, sir?” from speaking over a command that follows the wake word in the same utterance. A wake-only event receives a varied RU/EN acknowledgement and command listening resumes after TTS; manual empty listens and worker errors do not produce a stale acknowledgement. TTS language for a fallback reply is selected from the user's original utterance.


## Stage 6.4G — фазы голоса и единое рабочее пространство

* `voice/phase.py`: `VoicePhase` (STANDBY, WAKE_ACK_PROCESSING, ACK_SPEAKING, COMMAND_LISTENING, COMMAND_PROCESSING,
  RESPONSE_SPEAKING, ERROR). Единственный источник — `VoiceController._compute_phase()`, выведенный из ActivationMachine, id озвучивания и
  состояния Core; UI получает фазу через необязательный `UiPort.set_voice_phase`.
* `voice/activation.py`: решение `queue` и `release_queued()` — команда, услышанная во время подтверждения, выполняется после TTS_DONE.
* `ui/voice_visuals.py` (без Qt): таблица «фаза → анимация кнопки» и «фаза → состояние сферы». Кадры анимации — только от общего
  таймера `MainWindow._tick`; у кнопки собственных таймеров нет.
* `ui/pages/workspace_page.py`: компоновка `HomePage` + `JarvisChatPage` (страница 0). Страниц четыре: рабочее пространство, ИИ-чат,
  настройки, подписка. ИИ-чат на локальной LLM остаётся отдельной страницей и отдельным подсистемой.
