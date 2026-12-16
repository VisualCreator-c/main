"""Единый каталог инструментов JarvisAI.

Каталог — единственное место, где описаны метаданные всех инструментов: реализованных
(40 штук из `register_builtin`) и запланированных по ТЗ Stage 5. Запланированные имеют
`Availability.PLANNED`: их контракт зафиксирован, но выполнить их нельзя — в реестре нет handler'а.
Это сделано специально, чтобы не изображать возможности, которых ещё нет.

Соглашение об именах репозитория — `семейство.действие` (`app.open`, `volume.set`). Идентификаторы
из примеров ТЗ (`apps.open_app`, `desktop.type_text` ...) сохранены как алиасы существующих
инструментов: «один смысл — один контракт». Алиас разрешается в канонический ID в `resolve()`.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

from jarvisai.licensing.tiers import Tier
from jarvisai.tools.manifest import (Availability as A, ErrorRules, Permission as P, RiskClass as R,
                                     ToolManifest, input_schema_from_params)
from jarvisai.tools.registry import ToolRegistry

F, PRO, MAX = Tier.FREE, Tier.PRO, Tier.MAX
IMPL, PLAN = A.IMPLEMENTED, A.PLANNED


def _obj(props: Mapping[str, Any] | None = None, required: Iterable[str] = ()) -> dict[str, Any]:
    return {"type": "object", "properties": dict(props or {}), "required": list(required),
            "additionalProperties": False}


def _impl(tool_id: str, name: str, desc: str, perms: tuple[P, ...], risk: R, timeout: float,
          aliases: tuple[str, ...] = (), notes: str = "", *, tier: Tier = F) -> ToolManifest:
    return ToolManifest(tool_id, name, desc, perms, tier, timeout, risk, IMPL,
                        aliases=aliases, notes=notes)


def _plan(tool_id: str, name: str, desc: str, perms: tuple[P, ...], plan: Tier, risk: R,
          timeout: float, schema: dict[str, Any], aliases: tuple[str, ...] = (),
          features: tuple[str, ...] = (), notes: str = "") -> ToolManifest:
    return ToolManifest(tool_id, name, desc, perms, plan, timeout, risk, PLAN, input_schema=schema,
                        aliases=aliases, required_features=features, notes=notes,
                        error_rules=ErrorRules(retry_safe=False))


# ---- Реализованные инструменты --------------------------------------------------------------
_IMPLEMENTED: tuple[ToolManifest, ...] = (
    _impl("system.set_timer", "Поставить таймер", "Именованный таймер на время сеанса", (P.SYSTEM_CONTROL,), R.LOW, 3),
    _impl("system.cancel_timer", "Отменить таймер", "Отменить один таймер по имени или номеру", (P.SYSTEM_CONTROL,), R.LOW, 3),
    _impl("system.timer_status", "Проверить таймер", "Узнать оставшееся время", (P.SYSTEM_READ,), R.LOW, 3),
    _impl("system.get_clipboard", "Прочитать буфер", "Показать текст по явной команде", (P.CLIPBOARD,), R.MEDIUM, 5),
    _impl("system.set_clipboard", "Скопировать текст", "Записать и проверить текст буфера", (P.CLIPBOARD,), R.MEDIUM, 5),
    _impl("files.read_file", "Прочитать файл", "Превью локального текстового файла", (P.FILES_READ,), R.LOW, 10),
    _impl("files.write_file", "Записать файл", "Создать новый текстовый файл без перезаписи", (P.FILES_WRITE,), R.MEDIUM, 10),
    _impl("app.open", "Открыть приложение", "Запуск установленного приложения Windows",
          (P.APP_LAUNCH,), R.MEDIUM, 15, ("apps.open_app",)),
    _impl("app.close", "Закрыть приложение", "Штатное закрытие приложения или активного окна",
          (P.PROCESS_CONTROL, P.WINDOW_CONTROL), R.MEDIUM, 10,
          notes="Без принудительного завершения процессов."),
    _impl("app.happ_connect", "Подключить сервер Happ", "Подключиться к сохранённому серверу Happ по имени",
          (P.APP_LAUNCH, P.WINDOW_CONTROL, P.NETWORK), R.MEDIUM, 25, tier=PRO),
    _impl("web.play_media", "Воспроизвести песню или видео", "Открыть первый доступный ролик YouTube и включить его",
          (P.BROWSER, P.WINDOW_CONTROL, P.NETWORK), R.MEDIUM, 24, tier=PRO),
    _impl("workflow.play_first_result", "Воспроизвести первый ролик в выбранном браузере",
          "Включить первый подтверждённый результат текущего поиска на YouTube",
          (P.BROWSER, P.WINDOW_CONTROL, P.NETWORK, P.INPUT_SYNTHESIS), R.MEDIUM, 24, tier=PRO),
    _impl("web.open_url", "Открыть ссылку", "Открыть http(s)-ссылку в браузере по умолчанию",
          (P.BROWSER, P.NETWORK), R.MEDIUM, 10, ("apps.open_url",)),
    _impl("web.search", "Поиск в браузере", "Открыть поиск в браузере (результаты не возвращаются)",
          (P.BROWSER, P.NETWORK), R.MEDIUM, 10,
          notes="Возвращающий результаты поиск — отдельный инструмент web.search_results."),
    _impl("web.search_results", "Результаты поиска", "Получить упорядоченные ссылки и заголовки",
          (P.NETWORK,), R.LOW, 8, tier=PRO),
    _impl("web.lookup_site", "Найти адрес сайта", "Открыть однозначно найденный адрес сайта",
          (P.NETWORK, P.BROWSER), R.LOW, 8, tier=PRO),
    _impl("web.follow_result", "Открыть результат поиска", "Передать выбранный адрес браузеру",
          (P.BROWSER,), R.LOW, 5, tier=PRO),
    _impl("web.active_results", "Прочитать выдачу браузера", "Получить видимые результаты активной вкладки",
          (P.BROWSER, P.SCREEN_READ), R.LOW, 8, tier=PRO),
    _impl("media.episode", "Открыть серию", "Найти и проверить воспроизведение указанного эпизода",
          (P.BROWSER, P.WINDOW_CONTROL, P.NETWORK), R.MEDIUM, 30, tier=PRO),
    _impl("browser.open_url", "Открыть сайт в выбранном браузере",
          "Открыть http(s)-адрес в явно названном установленном браузере",
          (P.BROWSER, P.APP_LAUNCH, P.NETWORK), R.MEDIUM, 12,
          notes="Никогда не переключается молча на браузер по умолчанию."),
    _impl("browser.navigate_url", "Перейти на сайт в текущей вкладке",
          "Открыть http(s)-адрес в уже выбранной вкладке указанного браузера",
          (P.BROWSER, P.WINDOW_CONTROL, P.INPUT_SYNTHESIS, P.NETWORK), R.MEDIUM, 25,
          notes="Проверяет переход в текущей вкладке. Для YouTube вводит запрос в поле на странице.", tier=PRO),
    _impl("media.control", "Управление музыкой", "Мультимедийные клавиши Play/Pause/Next/Previous/Stop Windows",
          (P.INPUT_SYNTHESIS,), R.LOW, 5,
          notes="Play/Pause использует общий переключатель Windows; состояние плеера не гарантируется."),
    _impl("browser.video_control", "Управление медиа в браузере",
          "Управлять доступными кнопками плеера в подтверждённой вкладке",
          (P.BROWSER, P.INPUT_SYNTHESIS, P.WINDOW_CONTROL), R.MEDIUM, 12, tier=PRO),
    _impl("browser.page_search", "Ввести в поиск сайта",
          "Заполнить доступное поле поиска и по команде отправить запрос",
          (P.BROWSER, P.SCREEN_READ, P.INPUT_SYNTHESIS, P.NETWORK), R.MEDIUM, 32, tier=PRO),
    _impl("browser.address", "Ввод в адресную строку", "Ввести текст в адресную строку браузера",
          (P.BROWSER, P.INPUT_SYNTHESIS), R.MEDIUM, 10, tier=PRO),
    _impl("browser.site_task", "Выполнить поиск на найденном сайте",
          "Выбрать сайт в поисковике, найти на нём материал и проверить открытие или запуск",
          (P.BROWSER, P.SCREEN_READ, P.INPUT_SYNTHESIS, P.NETWORK), R.MEDIUM, 55, tier=PRO),
    _impl("browser.search", "Поиск в активном браузере", "Выполнить поиск в уже открытом браузере",
          (P.BROWSER, P.INPUT_SYNTHESIS), R.MEDIUM, 10, tier=PRO),
    _impl("browser.close_window", "Закрыть окно браузера", "Закрыть активное окно браузера вместе со всеми его вкладками",
          (P.BROWSER, P.WINDOW_CONTROL), R.MEDIUM, 5,
          notes="Закрывает только активное окно браузера; остальные окна и профили не завершаются."),
    _impl("keyboard.type", "Печать текста", "Напечатать текст в активном поле",
          (P.INPUT_SYNTHESIS,), R.MEDIUM, 15, ("desktop.type_text",), tier=PRO),
    _impl("keyboard.press", "Нажатие клавиш", "Нажать разрешённую клавишу или сочетание",
          (P.INPUT_SYNTHESIS,), R.MEDIUM, 5, ("desktop.press_key",), tier=PRO),
    _impl("mouse.click", "Щелчок мышью", "Щелчок в текущей позиции курсора",
          (P.INPUT_SYNTHESIS,), R.MEDIUM, 5, tier=PRO),
    _impl("mouse.scroll", "Прокрутка", "Прокрутить колесо мыши",
          (P.INPUT_SYNTHESIS,), R.LOW, 5, ("desktop.scroll_screen",), tier=PRO),
    ToolManifest("workflow.check_app", "Проверить процесс", "Проверить, запущено ли приложение",
                 (P.SYSTEM_READ,), Tier.PRO, 5, R.LOW, IMPL),
    ToolManifest("workflow.check_folder", "Проверить папку", "Проверить существование папки",
                 (P.FILES_READ,), Tier.PRO, 5, R.LOW, IMPL),
    ToolManifest("workflow.open_project", "Открыть проект", "Открыть папку проекта в VS Code",
                 (P.FILES_READ, P.APP_LAUNCH), Tier.PRO, 10, R.MEDIUM, IMPL),
    _impl("files.find_recent", "Найти новейший файл", "Найти самый новый по дате файл, архив или папку в известной папке",
          (P.FILES_READ,), R.LOW, 10),
    _impl("files.extract_archive", "Распаковать архив", "Безопасно распаковать ZIP/TAR в новую папку (без перезаписи, защита от Zip Slip)",
          (P.FILES_READ, P.FILES_WRITE), R.MEDIUM, 120,
          notes="Never executes extracted files. Targets outside the user profile or in a drive root need UI confirmation."),
    _impl("files.stage", "Выбрать объект", "Выбрать файл или папку для последующей вставки", (P.FILES_READ,), R.LOW, 5),
    _impl("files.paste", "Вставить объект", "Скопировать или переместить выбранный объект без перезаписи",
          (P.FILES_READ, P.FILES_WRITE), R.MEDIUM, 120,
          notes="System folders are denied; drive roots and places outside the profile need UI confirmation; never overwrites."),
    ToolManifest("workflow.refine_find", "Уточнение поиска", "Уточнить название предыдущего поиска",
                 (P.FILES_READ,), Tier.PRO, 1, R.LOW, IMPL),
    _impl("files.create_folder", "Создать папку", "Создать папку в разрешённом расположении",
          (P.FILES_WRITE,), R.MEDIUM, 5),
    _impl("files.create_file", "Создать файл", "Создать UTF-8 текстовый файл без перезаписи в разрешённом каталоге",
          (P.FILES_WRITE,), R.MEDIUM, 10,
          notes="Creates one direct child file in the configured working folder or a known user folder. Never overwrites existing files; maximum content 512 KiB."),
    _impl("files.open_path", "Открыть файл по полному пути", "Открыть существующий файл Windows; запуск скрипта требует подтверждения через интерфейс",
          (P.FILES_READ, P.APP_LAUNCH), R.MEDIUM, 10,
          notes="Полный локальный путь. 'run' запускает только поддерживаемые исполняемые типы после STRICT UI-confirmation."),
    _impl("files.open_with", "Открыть файл в редакторе", "Открыть существующий файл пользователя в текстовом редакторе",
          (P.FILES_READ, P.APP_LAUNCH), R.LOW, 5,
          notes="Файл ищется только непосредственно в рабочей папке, на рабочем столе, в документах и загрузках; ничего не создаётся."),
    _impl("files.find", "Найти файл", "Поиск файла по имени", (P.FILES_READ,), R.LOW, 15),
    _impl("files.open_folder", "Открыть папку", "Открыть папку пользователя в проводнике",
          (P.FILES_READ, P.APP_LAUNCH), R.LOW, 5),
    _impl("system.open_settings", "Настройки Windows", "Открыть раздел настроек Windows",
          (P.APP_LAUNCH,), R.MEDIUM, 5),
    _impl("system.screenshot", "Скриншот", "Снимок экрана или активного окна",
          (P.SCREEN_READ,), R.MEDIUM, 10, ("desktop.screenshot",)),
    _impl("window.foreground_title", "Активное окно", "Прочитать заголовок окна на переднем плане",
          (P.SCREEN_READ,), R.LOW, 5),
    _impl("system.info", "Сведения о ПК", "Процессор, память, видеокарта, диск, ОС и батарея",
          (P.SYSTEM_READ,), R.LOW, 10, ("system.get_system_info",)),
    _impl("system.time", "Текущее время", "Локальное время, дата и часовой пояс компьютера",
          (P.SYSTEM_READ,), R.LOW, 2, ("system.get_time",)),
    _impl("power.action", "Питание компьютера", "Выключение, перезагрузка, сон или блокировка с обязательным строгим подтверждением",
          (P.POWER,), R.HIGH, 8, notes="Shutdown/restart use a 15-second cancellable countdown; the UI must confirm the action."),
    _impl("web.weather", "Текущая погода", "Текущая погода по городу через настроенного погодного провайдера",
          (P.NETWORK,), R.LOW, 12, ("web.get_weather",),
          notes="Open-Meteo public endpoint is non-commercial only; configure its licensed customer endpoint/API key for commercial distribution."),
    _impl("system.performance", "Диспетчер задач", "Открыть диспетчер задач для просмотра производительности",
          (P.APP_LAUNCH,), R.LOW, 5),
    _impl("volume.set", "Установить громкость", "Установить системную громкость 0–100%",
          (P.SYSTEM_CONTROL,), R.LOW, 5, ("system.set_volume",)),
    _impl("volume.change", "Изменить громкость", "Увеличить или уменьшить громкость",
          (P.SYSTEM_CONTROL,), R.LOW, 5),
    _impl("volume.mute", "Звук вкл/выкл", "Включить или отключить звук",
          (P.SYSTEM_CONTROL,), R.LOW, 5),
    _impl("window.minimize_all", "Свернуть все окна", "Свернуть все окна",
          (P.WINDOW_CONTROL,), R.LOW, 10),
    _impl("window.minimize", "Свернуть окно", "Свернуть окно приложения по имени (без имени — активное)",
          (P.WINDOW_CONTROL,), R.LOW, 5),
    _impl("window.maximize", "Развернуть окно", "Развернуть окно приложения по имени (без имени — активное)",
          (P.WINDOW_CONTROL,), R.LOW, 5),
    _impl("window.restore", "Восстановить окно", "Восстановить окно приложения по имени (без имени — активное)",
          (P.WINDOW_CONTROL,), R.LOW, 5),
    _impl("window.close", "Закрыть окно", "Штатно закрыть окно приложения по имени (без имени — активное)",
          (P.WINDOW_CONTROL,), R.MEDIUM, 10,
          notes="Только запрос WM_CLOSE конкретному окну; процесс не завершается."),
    _impl("window.list", "Список окон", "Открытые окна верхнего уровня (по имени приложения или все)",
          (P.WINDOW_CONTROL,), R.LOW, 5),
    _impl("window.switch", "Переключить окно", "Перейти к окну по названию",
          (P.WINDOW_CONTROL,), R.LOW, 5, ("desktop.focus_window",),
          notes="Фокус окна по приложению/заголовку/процессу (Stage 6.4E)."),
    _impl("window.tile_left", "Окно слева", "Разместить указанное окно на левой половине экрана",
          (P.WINDOW_CONTROL,), R.LOW, 5, tier=PRO),
    _impl("window.tile_right", "Окно справа", "Разместить указанное окно на правой половине экрана",
          (P.WINDOW_CONTROL,), R.LOW, 5, tier=PRO),
    _impl("ui.inspect", "Осмотреть окно", "Список доступных элементов интерфейса окна (UI Automation)",
          (P.SCREEN_READ,), R.LOW, 20),
    _impl("ui.read_region", "Прочитать угол окна", "Прочитать текст или число в углу активного окна",
          (P.SCREEN_READ,), R.LOW, 8),
    _impl("ui.ordinal_item", "Найти элемент по номеру", "Прочитать имя видимого элемента по порядку",
          (P.SCREEN_READ,), R.LOW, 10, tier=PRO),
    _impl("ui.ordinal_invoke", "Активировать элемент по номеру", "Повторно проверить и активировать выбранный элемент",
          (P.INPUT_SYNTHESIS,), R.HIGH, 10, tier=MAX),
    _impl("ui.click", "Нажать элемент", "Нажать элемент интерфейса по имени (UI Automation)",
          (P.INPUT_SYNTHESIS,), R.MEDIUM, 15,
          notes="Динамический риск: потенциально разрушительные кнопки требуют подтверждения.", tier=PRO),
    _impl("ui.set_value", "Заполнить поле", "Записать значение в поле ввода", (P.INPUT_SYNTHESIS,), R.MEDIUM, 15, tier=PRO),
    _impl("ui.select", "Выбрать вариант", "Выбрать элемент списка или вкладку", (P.INPUT_SYNTHESIS,), R.MEDIUM, 15, tier=PRO),
    _impl("ui.toggle", "Переключатель", "Включить или выключить флаг", (P.INPUT_SYNTHESIS,), R.MEDIUM, 15, tier=PRO),
    _impl("ui.expand", "Раскрыть элемент", "Раскрыть или свернуть меню/узел", (P.INPUT_SYNTHESIS,), R.MEDIUM, 15, tier=PRO),
    _impl("ui.bind_button", "Привязать графическую кнопку", "Запомнить кнопку без имени под курсором для последующих нажатий",
          (P.SCREEN_READ,), R.MEDIUM, 30, tier=PRO,
          notes="Local screenshot of the target window only; stores a picture hash and relative position, never the image."),
    _impl("ui.element_state", "Состояние элемента окна", "Проверить достоверно видимый элемент для условий сценария",
          (P.SCREEN_READ,), R.LOW, 10, tier=PRO),
    _impl("ui.find", "Проверить элемент", "Проверить наличие или исчезновение доступного элемента окна",
          (P.SCREEN_READ,), R.LOW, 10),
    _impl("ui.focus", "Фокус элемента", "Перевести фокус ввода на доступный элемент окна",
          (P.INPUT_SYNTHESIS,), R.MEDIUM, 10, tier=PRO),
    _impl("ui.scroll", "Прокрутить элемент", "Прокрутить доступный список или панель в указанном направлении",
          (P.INPUT_SYNTHESIS,), R.MEDIUM, 10, tier=PRO),
    ToolManifest("agent.run", "Выполнить задачу", "Составить, согласовать и выполнить план управления Windows",
                 (P.AGENT,), MAX, 180, R.MEDIUM, IMPL, required_features=("agent.advanced",)),
    _impl("jarvis.ui.navigate", "Раздел Jarvis", "Перейти в раздел окна JarvisAI", (P.SELF_UI,), R.LOW, 5),
    _impl("jarvis.ui.window", "Окно Jarvis", "Управлять окном JarvisAI", (P.SELF_UI,), R.LOW, 5),
    _impl("jarvis.ui.voice", "Голос Jarvis", "Включить или отключить голосовое управление", (P.SELF_UI,), R.LOW, 5),
)

_B = {"type": "boolean"}
_S = {"type": "string"}
_I = {"type": "integer"}

# ---- Запланированные инструменты Stage 5: контракт есть, реализации нет -----------------------
_PLANNED: tuple[ToolManifest, ...] = (
    _plan("desktop.read_screen", "Прочитать экран", "Видимый текст с координатами (UIA, затем OCR)",
          (P.SCREEN_READ,), F, R.LOW, 15,
          _obj({"monitor": _I, "window": _S, "source": {"type": "string", "enum": ["auto", "uia", "ocr"]}}),
          notes="OCR-резерв — Tesseract (rus+eng), feature vision.ocr; интерфейс провайдера в vision/."),
    _plan("desktop.find_on_screen", "Найти на экране", "Поиск текста или элемента с координатами и уверенностью",
          (P.SCREEN_READ,), F, R.LOW, 15,
          _obj({"text": _S, "role": _S, "window": _S, "monitor": _I}, ["text"])),
    _plan("desktop.click_at", "Щелчок по координатам", "Щелчок с проверкой, что цель на месте",
          (P.INPUT_SYNTHESIS,), F, R.MEDIUM, 10,
          _obj({"x": _I, "y": _I, "button": {"type": "string", "enum": ["left", "right"]}, "double": _B,
                "expected_text": _S}, ["x", "y"])),
    _plan("desktop.move_mouse", "Переместить курсор", "Переместить курсор в точку или к элементу",
          (P.INPUT_SYNTHESIS,), F, R.MEDIUM, 5, _obj({"x": _I, "y": _I, "element": _S})),
    _plan("desktop.get_open_windows", "Открытые окна", "Видимые окна: заголовок, процесс, PID, handle, состояние",
          (P.WINDOW_CONTROL, P.SYSTEM_READ), F, R.LOW, 5, _obj({"include_minimized": _B})),
    _plan("desktop.media_control", "Управление медиа", "Play/pause/next/prev/mute/unmute",
          (P.INPUT_SYNTHESIS,), F, R.LOW, 5,
          _obj({"action": {"type": "string", "enum": ["play", "pause", "toggle", "next", "previous", "mute",
                                                      "unmute"]}}, ["action"])),
    _plan("app.kill_process", "Завершить процесс", "Штатное закрытие; принудительное — только с подтверждением",
          (P.PROCESS_CONTROL,), F, R.HIGH, 15,
          _obj({"name": _S, "pid": _I, "force": _B}), ("apps.kill_process",),
          notes="Защищённые процессы Windows не завершаются никогда; force = STRICT-подтверждение."),
    _plan("web.fetch_page", "Загрузить страницу", "Читаемый текст страницы; защита от SSRF",
          (P.NETWORK,), PRO, R.MEDIUM, 20, _obj({"url": _S}, ["url"]),
          notes="Решение по умолчанию: PRO («расширенные браузерные инструменты»); ТЗ прямо не указывает."),
    _plan("system.get_volume", "Текущая громкость", "Прочитать громкость и состояние mute",
          (P.SYSTEM_READ,), F, R.LOW, 5, _obj()),
    _plan("system.set_brightness", "Яркость", "Яркость там, где её поддерживает дисплей",
          (P.SYSTEM_CONTROL,), F, R.LOW, 5, _obj({"level": _I}, ["level"])),


    _plan("system.show_notification", "Уведомление", "Нативное уведомление Windows",
          (P.SYSTEM_CONTROL,), F, R.LOW, 3, _obj({"title": _S, "text": _S}, ["text"])),


    _plan("system.lock_screen", "Заблокировать экран", "Только по явной просьбе",
          (P.SYSTEM_CONTROL,), F, R.MEDIUM, 3, _obj()),
    _plan("system.power_command", "Питание", "Выключение, перезагрузка, сон; требует подтверждения",
          (P.POWER,), F, R.HIGH, 5,
          _obj({"action": {"type": "string", "enum": ["shutdown", "restart", "sleep"]}}, ["action"]),
          notes="STRICT: подтверждение только кнопкой в UI; неоднозначные команды не исполняются."),


    _plan("files.list_files", "Список файлов", "Каталог с фильтрами и метаданными",
          (P.FILES_READ,), F, R.LOW, 10,
          _obj({"path": _S, "recursive": _B, "extension": _S, "name_filter": _S}, [])),
    _plan("code.run_python", "Python в песочнице", "Изолированное выполнение кода",
          (P.CODE_EXEC,), PRO, R.HIGH, 10, _obj({"code": _S, "timeout_s": {"type": "number"}}, ["code"]),
          notes="Остаётся отключённым, пока ОС-изоляция (Job Object + AppContainer/Sandbox) "
                "не реализована и не проверена на Windows. Подпроцесс с таймаутом — не песочница."),
    _plan("llm.delegate_task", "Делегировать модели", "Подзадача локальной LLM без прав управления ПК",
          (P.LLM_DELEGATE,), F, R.MEDIUM, 60,
          _obj({"task": _S, "context": _S, "model": _S, "timeout_s": {"type": "number"}}, ["task"]),
          notes="FREE: одна компактная модель. Параллельные подзадачи — feature llm.parallel_delegation."),

)


class CatalogError(ValueError):
    pass


class ToolCatalog:
    def __init__(self, manifests: Iterable[ToolManifest]) -> None:
        self._by_id: dict[str, ToolManifest] = {}
        self._aliases: dict[str, str] = {}
        for m in manifests:
            if m.tool_id in self._by_id or m.tool_id in self._aliases:
                raise CatalogError(f"duplicate tool id: {m.tool_id}")
            self._by_id[m.tool_id] = m
        for m in self._by_id.values():
            for a in m.aliases:
                if a in self._by_id or a in self._aliases:
                    raise CatalogError(f"alias collides with another id: {a}")
                self._aliases[a] = m.tool_id

    def resolve(self, tool_id: str) -> str | None:
        """Канонический ID по ID или алиасу; None, если инструмента нет в каталоге."""
        if tool_id in self._by_id:
            return tool_id
        return self._aliases.get(tool_id)

    def get(self, tool_id: str) -> ToolManifest | None:
        cid = self.resolve(tool_id)
        return self._by_id[cid] if cid else None

    def ids(self) -> list[str]:
        return sorted(self._by_id)

    def manifests(self) -> list[ToolManifest]:
        return [self._by_id[i] for i in self.ids()]

    def aliases(self) -> dict[str, str]:
        return dict(self._aliases)

    def describe(self, tool_id: str, registry: ToolRegistry | None = None) -> dict[str, Any] | None:
        """Полное описание инструмента (для диагностики и будущего агента)."""
        m = self.get(tool_id)
        if m is None:
            return None
        schema = m.input_schema
        if schema is None and registry is not None and (spec := registry.get(m.tool_id)) is not None:
            schema = input_schema_from_params(spec.params)
        return {
            "tool_id": m.tool_id, "display_name": m.display_name, "description": m.description,
            "input_schema": schema, "data_schema": dict(m.data_schema),
            "permissions": [p.value for p in m.permissions], "min_plan": m.min_plan.value,
            "timeout_s": m.timeout_s, "risk_class": m.risk_class.value,
            "availability": m.availability.value, "aliases": list(m.aliases),
            "required_features": list(m.required_features), "notes": m.notes,
            "error_rules": {"codes": list(m.error_rules.codes), "verify_result": m.error_rules.verify_result,
                            "retry_safe": m.error_rules.retry_safe},
        }

    def audit(self, registry: ToolRegistry) -> list[str]:
        """Расхождения между каталогом и реестром. Пустой список — всё согласовано."""
        problems: list[str] = []
        registered = set(registry.names())
        for name in sorted(registered):
            if name not in self._by_id:
                problems.append(f"зарегистрирован без манифеста: {name}")
        for m in self._by_id.values():
            has = m.tool_id in registered
            if m.availability is A.PLANNED and has:
                problems.append(f"помечен planned, но зарегистрирован: {m.tool_id}")
            if m.availability is not A.PLANNED and not has:
                problems.append(f"помечен реализованным, но не зарегистрирован: {m.tool_id}")
            if has and m.risk_class is R.HIGH:
                from jarvisai.core.types import Risk
                if registry.get(m.tool_id).risk < Risk.CONFIRM:  # type: ignore[union-attr]
                    problems.append(f"HIGH-риск без подтверждения в реестре: {m.tool_id}")
        return problems


def default_catalog() -> ToolCatalog:
    return ToolCatalog(_IMPLEMENTED + _PLANNED)
