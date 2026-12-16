"""Ответы Jarvis Core: подтверждения действий, ошибки и короткие реплики для диалога."""
from __future__ import annotations

import random
import re
from typing import Mapping

from jarvisai.agent.nlu.slots import APPS
from jarvisai.core.types import Intent, ToolResult

_T: dict[str, dict[str, list[str]]] = {
    "ru": {
        "done": ["Готово", "Так точно", "Задача выполнена"], "greet": ["Слушаю", "Я здесь"],
        "identity": ["Я Джарвис — локальный голосовой помощник JarvisAI."],
        "ai": ["Да, я программный ИИ-помощник. Мои основные команды и распознавание речи работают локально; сложный свободный диалог пока ограничен."],
        "person": ["Нет, я не человек и не живое существо — я программный ИИ-помощник JarvisAI."],
        "origin": ["Я — часть проекта JarvisAI. У меня нет достоверной информации об авторе проекта, поэтому не буду его угадывать."],
        "status": ["Работаю штатно и готов выполнять команды."],
        "memory": ["Я помню контекст текущего запуска. История Core сохраняется локально, но после перезапуска не загружается в мою активную память."],
        "unclear": ["Не понял команду. Повторите, пожалуйста"],
        "unclear_no_model": ["Я пока не распознал это как команду. Переформулируй запрос или установи локальную модель в разделе «ИИ-чат», чтобы я мог отвечать на свободные вопросы."],
        "cancelled": ["Отменено"],
        "chat": ["Я исполняю команды компьютера. Для свободного диалога откройте «ИИ-чат»"],
        "chat_no_model": ["Чтобы отвечать на свободные вопросы здесь, сначала скачай локальную модель в разделе «ИИ-чат». Компьютерные команды я обрабатываю отдельно."],
        "chat_use_ai": ["Для развёрнутого ответа открой «ИИ-чат»."],
        "unavailable": ["Эта команда пока недоступна"], "nothing_confirm": ["Сейчас нечего подтверждать"],
        "nothing_repeat": ["Повторять нечего"], "failed": ["Не удалось выполнить команду"],
        "help": ["Я умею открывать программы и сайты, включая Spotify и Яндекс Музыку; управлять окнами и вкладками "
                 "браузера; вводить текст в адресную строку и активное поле; создавать текстовые файлы и папки, "
                 "искать файлы и открывать папки; менять громкость, прокручивать страницы, нажимать мышью и делать скриншоты"],
        "error": ["Произошла внутренняя ошибка"],
        "confirm_open": ["Ты хочешь открыть {x}?"], "confirm_run": ["Ты хочешь выполнить команду «{x}»?"],
        "app_ambiguous": ["Я нашёл несколько похожих приложений. Какое открыть? {x}"],
        "app_unknown": ["Не нашёл установленное приложение «{x}», поэтому ничего не запускаю."],
        "not_found": ["Не нашёл: {x}"], "denied": ["Нет доступа"], "plan_required": ["Эта функция доступна на более высоком тарифе"], "exists": ["Уже существует"],
        "invalid_args": ["Не удалось выполнить команду"], "not_supported": ["Это пока не поддерживается"],
        "dependency_missing": ["Компонент UI Automation не установлен. Обнови зависимости JarvisAI скриптом dev_setup.ps1."],
        "ui_tree_read_failed": ["Не удалось прочитать элементы окна. Проверь, что приложение не запущено от имени администратора, и повтори попытку."],
        "ui_automation_error": ["Ошибка взаимодействия с интерфейсом. Подробности записаны в журнал."],
    },
    "en": {
        "done": ["Done", "Right away", "Task complete"], "greet": ["Listening", "At your service"],
        "identity": ["I'm Jarvis, the local voice assistant in JarvisAI."],
        "ai": ["Yes. I'm a software AI assistant. My core commands and speech recognition run locally; open-ended conversation is still limited."],
        "person": ["No. I'm not a human or a living being; I'm the JarvisAI software assistant."],
        "origin": ["I'm part of the JarvisAI project. I don't have verified information about the project's author, so I won't guess."],
        "status": ["I'm running normally and ready for commands."],
        "memory": ["I keep context during the current run. Core history is saved locally, but it is not reloaded into active memory after restart."],
        "unclear": ["I didn't catch that command. Please repeat"],
        "unclear_no_model": ["I couldn't identify that as a supported command. Please rephrase it, or install a local model in AI Chat so I can answer open-ended questions."],
        "cancelled": ["Cancelled"],
        "chat": ["I only execute computer commands. For a conversation, open the \"Chat with AI\" tab"],
        "chat_no_model": ["To answer open-ended questions here, first download a local model in AI Chat. Computer commands are handled separately."],
        "chat_use_ai": ["Open AI Chat for a longer answer."],
        "unavailable": ["That command isn't available yet"], "nothing_confirm": ["There is nothing to confirm"],
        "nothing_repeat": ["Nothing to repeat"], "failed": ["The command failed"],
        "help": ["I can open apps and websites, including Spotify and Yandex Music; manage windows and browser tabs; "
                 "type into the browser address bar or focused field; create text files and folders, find files, "
                 "open folders, adjust volume, "
                 "scroll and click, and take screenshots"],
        "error": ["An internal error occurred"],
        "confirm_open": ["Do you want to open {x}?"], "confirm_run": ["Do you want me to run \"{x}\"?"],
        "app_ambiguous": ["I found several similar applications. Which one should I open? {x}"],
        "app_unknown": ["I couldn't find an installed application called \"{x}\", so I'm not launching anything."],
        "not_found": ["Not found: {x}"], "denied": ["Access denied"], "plan_required": ["This feature needs a higher plan"], "exists": ["Already exists"],
        "invalid_args": ["The command failed"], "not_supported": ["That isn't supported yet"],
        "dependency_missing": ["The UI Automation component is not installed. Update JarvisAI dependencies."],
        "ui_tree_read_failed": ["I couldn't read this window's controls. Check application permissions and try again."],
        "ui_automation_error": ["The interface automation failed. Details were written to the log."],
    },
}
_ASK = {
    "ru": {"name": "Как назвать папку?", "file_name": "Как назвать файл?", "text": "Что напечатать?",
           "query": "Что искать?", "app": "Какое приложение?", "level": "Какую громкость установить?",
           "keys": "Какие клавиши нажать?", "site_name": "Какой сайт открыть?"},
    "en": {"name": "What should the folder be called?", "file_name": "What should the file be called?",
           "text": "What should I type?", "query": "What should I search for?", "app": "Which app?",
           "level": "What volume level?", "keys": "Which keys should I press?", "site_name": "Which website?"},
}
_OPEN = {"ru": "Открываю {x}", "en": "Opening {x}"}


def fast_reply_phrases(lang: str) -> tuple[str, ...]:
    """Fixed Core confirmations that benefit from pre-rendered audio."""
    return (*_T[lang]["done"], _OPEN[lang].format(x=display_app("browser", lang)))


_INTEGRATION_ERRORS = {
    "happ_profile_unavailable": (
        "В Happ не нашёл доступный для выбора сервер «{profile}». Проверь название и список серверов.",
        "I couldn't select a server named “{profile}” in Happ. Check the name and server list.",
    ),
    "happ_profile_ambiguous": (
        "В Happ несколько серверов с именем «{profile}». У них должны быть разные имена.",
        "Happ has multiple servers named “{profile}”. Give them distinct names.",
    ),
    "happ_controls_unavailable": (
        "Не удалось выбрать сервер или найти кнопку подключения в окне Happ.",
        "I couldn't select the server or locate the connection button in Happ.",
    ),
    "happ_window_unavailable": ("Не удалось открыть окно Happ.", "I couldn't open the Happ window."),
    "happ_window_ambiguous": (
        "Открыто несколько окон Happ. Оставь одно окно и повтори команду.",
        "Several Happ windows are open. Leave one open and try again.",
    ),
    "happ_connection_unconfirmed": (
        "Happ не подтвердил подключение к серверу «{profile}».",
        "Happ did not confirm the connection to “{profile}”.",
    ),
    "media_result_unavailable": (
        "Открыл поиск на YouTube. Браузер не показал доступные для запуска ролики.",
        "I opened YouTube search. The browser didn't expose any playable results.",
    ),
    "media_open_unconfirmed": (
        "Нашёл ролик на YouTube. Открытие страницы подтвердить не удалось.",
        "I found a YouTube video, but couldn't confirm that it opened.",
    ),
    "media_play_unconfirmed": (
        "Открыл ролик на YouTube. Запуск воспроизведения подтвердить не удалось.",
        "I opened the YouTube video, but couldn't confirm that it started playing.",
    ),
    "integration_windows_required": (
        "Для этой команды нужен Windows.", "This command requires Windows.",
    ),
}


class Responder:
    _WAKE_ACKS = {
        "ru": ("Да, сэр?", "Я тут, сэр.", "Я тут.", "Слушаю вас.", "К вашим услугам.",
               "Я на связи.", "Говорите, я слушаю.", "Всегда к вашим услугам.", "Я здесь, слушаю вас."),
        "en": ("Yes, sir?", "I'm here, sir.", "I'm here.", "Listening.", "At your service.",
               "I'm listening.", "Go ahead.", "Ready when you are.", "I'm here, listening."),
    }

    def __init__(self, rng: random.Random | None = None) -> None:
        self._rng = rng or random.Random()
        self._last_wake_ack: dict[str, str] = {}

    def say(self, key: str, lang: str, **fmt: str) -> str:
        return self._rng.choice(_T.get(lang, _T["ru"])[key]).format(**fmt)

    def acknowledge(self, lang: str) -> str:
        """Return a varied wake-only acknowledgement, avoiding immediate repetition."""
        language = lang if lang in self._WAKE_ACKS else "ru"
        choices = self._WAKE_ACKS[language]
        previous = self._last_wake_ack.get(language)
        short = tuple(item for item in choices if len(item) <= 16)
        available = tuple(item for item in short if item != previous) or short or choices
        selected = self._rng.choice(available)
        self._last_wake_ack[language] = selected
        return selected

    def ask(self, slot: str, lang: str, intent: str = "") -> str:
        if intent == "files.open_with" and slot == "file_name":
            return "Какой файл открыть?" if lang == "ru" else "Which file should I open?"
        return _ASK.get(lang, _ASK["ru"]).get(slot, _ASK["ru"]["query"] if lang == "ru" else _ASK["en"]["query"])

    @staticmethod
    def episode(episode, source: str, lang: str) -> str:
        if lang == "ru":
            position = (f"сезон {episode.season}, " if episode.season else "") + f"{episode.number}-я серия"
            detail = f"«{episode.title}», {position}."
            messages = {"requested": "Ты просил открыть. Воспроизведение не подтверждено.",
                        "played": "Это последняя серия, запуск которой удалось подтвердить.",
                        "saved": "Ты просил сохранить эту серию.", "saved_now": "Запомнил."}
        else:
            position = (f"season {episode.season}, " if episode.season else "") + f"episode {episode.number}"
            detail = f"“{episode.title}”, {position}."
            messages = {"requested": "You asked to open it. Playback is unverified.",
                        "played": "This is the last episode whose playback I verified.",
                        "saved": "You asked me to save this episode.", "saved_now": "Saved."}
        return f"{detail} {messages[source]}"

    @staticmethod
    def _web_list(data: Mapping, lang: str) -> str:
        rows = data.get("entries", ())
        label = "Сайты из выдачи DuckDuckGo" if lang == "ru" else "DuckDuckGo results"
        return label + "\n" + "\n".join(
            f"{i}. {row['title']} ({row['host']})" for i, row in enumerate(rows, 1))

    def success(self, intent: Intent, results: list[ToolResult], lang: str) -> str:
        data: Mapping = results[-1].data if results else {}
        name = intent.name
        if name in {"system.set_timer", "system.cancel_timer", "system.timer_status"}:
            label = f'«{data["name"]}»' if data.get("name") else f'№{data["number"]}'
            seconds = data.get("seconds", 0)
            hours, rest = divmod(seconds, 3600)
            minutes, seconds = divmod(rest, 60)
            duration = f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"
            if name == "system.set_timer":
                return f"Таймер {label} на {duration} запущен." if lang == "ru" else f"Timer {label} started for {duration}."
            if name == "system.cancel_timer":
                return f"Таймер {label} отменён." if lang == "ru" else f"Timer {label} cancelled."
            return f"На таймере {label} осталось {duration}." if lang == "ru" else f"Timer {label} has {duration} left."
        local_text = {
            "system.get_clipboard": ("В буфере {chars} симв. Текст в чате Jarvis.", "The clipboard has {chars} characters. See the Jarvis chat."),
            "system.set_clipboard": ("Текст скопирован в буфер.", "Text copied to the clipboard."),
            "files.read_file": ("В файле {chars} симв. Превью в чате Jarvis.", "The file has {chars} characters. See the preview in Jarvis chat."),
            "files.write_file": ("Новый файл записан и проверен.", "The new file was written and verified."),
        }
        if name in local_text:
            return local_text[name][lang == "en"].format(chars=data.get("chars", 0))
        if name == "browser.site_task":
            title = data.get("title", "")
            host = data.get("site", "")
            if data.get("playback_verified"):
                return (f"Воспроизведение «{title}» на {host} подтверждено." if lang == "ru"
                        else f"Playback of “{title}” on {host} is confirmed.")
            if data.get("search_verified"):
                return (f"Нашёл «{title}» в поиске на {host}." if lang == "ru"
                        else f"Found “{title}” in the search results on {host}.")
            return (f"Открыл «{title}» на {host}." if lang == "ru"
                    else f"I opened “{title}” on {host}.")
        if name == "web.search_results":
            return self._web_list(data, lang)
        if name in {"web.lookup_site", "web.follow_result"}:
            host = data.get("host", "")
            if data.get("address_verified"):
                return (f"Адрес {host} появился в браузере." if lang == "ru"
                        else f"The browser shows {host} in its address bar.")
            return (f"Передал браузеру адрес {host}. Загрузку страницы не проверил."
                    if lang == "ru" else f"Sent {host} to the browser. Page loading is unverified.")
        if name == "ui.read_region":
            values = [str(item) for item in data.get("values", ())]
            if not values:
                return self.failure(ToolResult.failure("screen_unreadable"), lang)
            if data.get("numbers") and len(values) > 1:
                listing = ", ".join(values)
                return (f"В этой части окна вижу несколько чисел: {listing}."
                        if lang == "ru" else f"I can read several numbers in that part of the window: {listing}.")
            return ("Вижу: " if lang == "ru" else "I can read: ") + ", ".join(values)
        if name == "ui.ordinal":
            if intent.slots.get("read"):
                return str(data.get("name") or "")
            element = data.get("element") or results[0].data.get("name", "")
            return (f"Передал нажатие элементу «{element}». Результат нажатия не проверен."
                    if lang == "ru" else f"Sent activation to “{element}”. Its effect is unverified.")
        if name == "media.episode":
            if data.get("verified") is True:
                if title := data.get("video_title"):
                    return (f"Включил ролик с совпадающим названием и номером серии: «{title}»."
                            if lang == "ru" else f"Playback verified for the matching result “{title}”.")
                return "Воспроизведение подтверждено." if lang == "ru" else "Playback verified."
            return ("Воспроизведение серии не удалось подтвердить."
                    if lang == "ru" else "Episode playback could not be verified.")
        if name == "browser.page_search":
            if data.get("results_verified"):
                return ("Поиск отправлен, открылась страница результатов." if lang == "ru"
                        else "I submitted the search and the results page loaded.")
            if data.get("submitted"):
                return ("Ввёл текст в поле поиска и нажал Enter." if lang == "ru"
                        else "I entered the text in the search field and pressed Enter.")
            return "Ввёл текст в поле поиска." if lang == "ru" else "I entered the text in the search field."
        if name == "media.control" and not data.get("browser_player"):
            action = str(intent.slots.get("action", ""))
            ru = {"play": "включения музыки", "pause": "паузы", "stop": "остановки музыки",
                  "next": "следующего трека", "previous": "предыдущего трека", "toggle": "переключения воспроизведения"}
            en = {"play": "play", "pause": "pause", "stop": "stop", "next": "next track",
                  "previous": "previous track", "toggle": "play/pause toggle"}
            return (f"Отправил команду {ru.get(action, 'медиа')} в Windows. Состояние плеера не проверено."
                    if lang == "ru" else f"Sent the {en.get(action, 'media')} key. Player state is unverified.")
        if name == "browser.video_control" or data.get("browser_player"):
            if data.get("verified") is True:
                responses = {
                    "play": ("Плеер воспроизводит.", "The player is playing."),
                    "pause": ("Плеер на паузе.", "The player is paused."),
                    "next": ("Плеер переключился на следующий материал.", "The player moved to the next item."),
                    "previous": ("Плеер переключился на предыдущий материал.", "The player moved to the previous item."),
                    "mute": ("Звук плеера выключен.", "Player audio is muted."),
                    "unmute": ("Звук плеера включён.", "Player audio is unmuted."),
                    "fullscreen": ("Включён полноэкранный режим плеера.", "The player entered fullscreen."),
                    "exit_fullscreen": ("Плеер вышел из полноэкранного режима.", "The player left fullscreen."),
                }
                if words := responses.get(data.get("action")):
                    return words[lang == "en"]
            if data.get("page_verified") and data.get("source") == "search_results":
                return ("Открыл соседний ролик из результатов поиска. Воспроизведение пока не подтверждено."
                        if lang == "ru" else "Opened the adjacent search result; playback is unverified.")
            if data.get("page_verified") and data.get("source") == "playlist":
                return ("Перешёл к соседнему ролику того же плейлиста. Воспроизведение не подтверждено."
                        if lang == "ru" else "Moved to the adjacent playlist video; playback is unverified.")
            if data.get("page_verified"):
                return ("Подтвердил переход к соседнему материалу." if lang == "ru" else "The player opened the adjacent item.")
            return ("Передал команду плееру. Его состояние пока не подтверждено."
                    if lang == "ru" else "I sent the command to the player. Its state is still unverified.")
        if name in {"browser.open_url", "browser.youtube_search_in"}:
            if data.get("verified") is True:
                return "Страница открылась в выбранном браузере." if lang == "ru" else "The page loaded in the selected browser."
            return ("Отправил ссылку выбранному браузеру. Загрузка страницы не проверена."
                    if lang == "ru" else "Sent the URL to the selected browser; page loading is unverified.")
        if name == "workflow.play_first_result":
            return ("Воспроизведение первого ролика подтверждено." if lang == "ru"
                    else "First video playback confirmed.")
        if name == "app.happ_connect":
            profile = data["profile"]
            if data.get("already"):
                return f"Сервер «{profile}» уже подключён." if lang == "ru" else f"“{profile}” is already connected."
            return f"Подключился к серверу «{profile}» в Happ." if lang == "ru" else f"Connected to “{profile}” in Happ."
        if name == "web.play_media":
            return "Включил на YouTube." if lang == "ru" else "Playing on YouTube."
        if name == "files.open_path":
            verb = "Запуск" if data.get("mode") == "run" else "Открытие"
            if lang == "ru":
                return f"{verb} файла запрошен у Windows. Результат работы файла не проверен."
            return "Requested file execution from Windows; completion unverified." if data.get("mode") == "run" else (
                "Requested file opening from Windows; completion unverified.")
        if name == "app.open" and intent.slots.get("app"):
            app_line = _OPEN[lang].format(x=display_app(str(intent.slots["app"]), lang))
            if bool(data.get("elevated")):
                return (f"{app_line}. Запуск запрошен с правами администратора." if lang == "ru"
                        else f"{app_line}. Administrator launch requested.")
            return app_line
        if name == "window.minimize_all":
            outcome = results[-1].message if results else ""
            if outcome == "already_minimized":
                return "Открытых несвёрнутых окон нет." if lang == "ru" else "There are no open windows to minimize."
            if outcome == "minimize_requests_sent":
                return ("Отправил команду сворачивания. Состояние окон не удалось проверить." if lang == "ru"
                        else "I sent the minimize command. I could not verify the window state.")
            return "Свернул все окна." if lang == "ru" else "Minimized all windows."
        if name in {"window.tile_left", "window.tile_right"}:
            left = name.endswith("_left")
            return (("Разместил окно слева." if left else "Разместил окно справа.") if lang == "ru"
                    else ("Placed the window on the left." if left else "Placed the window on the right."))
        if name == "window.list":
            rows = data.get("windows") or []
            if not rows:
                return "Открытых окон не нашёл." if lang == "ru" else "No open windows found."
            titles = ", ".join(str(r.get("title", ""))[:40] for r in rows[:4])
            return (f"Открыто окон: {len(rows)}. {titles}" if lang == "ru" else f"{len(rows)} windows open: {titles}")
        if name.startswith("window.") and data.get("target") and data.get("action"):
            app = display_app(str(data["target"]), lang)
            key = (str(data["action"]), str(data.get("outcome", "ok")))
            ru = {("minimize", "ok"): "Свернул {x}", ("minimize", "already"): "{x} уже свёрнуто",
                  ("maximize", "ok"): "Развернул {x}", ("maximize", "already"): "{x} уже развёрнуто",
                  ("restore", "ok"): "Восстановил {x}", ("restore", "already"): "{x} уже в обычном состоянии",
                  ("focus", "ok"): "Переключился на {x}", ("focus", "already"): "{x} уже на переднем плане",
                  ("close", "closed"): "Закрыл окно {x}", ("close", "pending"): "Отправил запрос на закрытие окна {x}"}
            en = {("minimize", "ok"): "Minimized {x}", ("minimize", "already"): "{x} is already minimized",
                  ("maximize", "ok"): "Maximized {x}", ("maximize", "already"): "{x} is already maximized",
                  ("restore", "ok"): "Restored {x}", ("restore", "already"): "{x} is already restored",
                  ("focus", "ok"): "Switched to {x}", ("focus", "already"): "{x} is already in front",
                  ("close", "closed"): "Closed the {x} window", ("close", "pending"): "Sent a close request to the {x} window"}
            table = ru if lang == "ru" else en
            if key in table:
                return table[key].format(x=app)
        if name.startswith("power.") or name == "power.action":
            action = str(data.get("action") or name.rsplit(".", 1)[-1])
            if action in {"shutdown", "restart"}:
                seconds = int(data.get("delay_seconds", 15) or 15)
                if action == "shutdown":
                    return (f"Выключение компьютера запланировано через {seconds} секунд. "
                            "Для отмены выполни команду shutdown /a.") if lang == "ru" else (
                            f"Computer shutdown is scheduled in {seconds} seconds. "
                            "Run shutdown /a to cancel it.")
                return (f"Перезагрузка компьютера запланирована через {seconds} секунд. "
                        "Для отмены выполни команду shutdown /a.") if lang == "ru" else (
                        f"Computer restart is scheduled in {seconds} seconds. "
                        "Run shutdown /a to cancel it.")
            if action == "sleep":
                return "Перевожу компьютер в спящий режим." if lang == "ru" else "Putting the computer to sleep."
            if action == "lock":
                return "Блокирую компьютер." if lang == "ru" else "Locking the computer."
        if name == "browser.close_window":
            return ("Закрыл активное окно браузера вместе со всеми его вкладками."
                    if lang == "ru" else "Closed the active browser window and all its tabs.")
        if name == "web.open_site":
            query = data.get("query")
            if query:
                return (f"Точный адрес не распознал. Открыл поиск сайта: {query}" if lang == "ru"
                        else f"I couldn't resolve the exact address. Opened a search for: {query}")
            url = data.get("url")
            if url:
                if data.get("verified") is True:
                    return f"Страница открылась: {url}" if lang == "ru" else f"The page loaded: {url}"
                return (f"Передал адрес браузеру: {url}" if lang == "ru" else f"Sent the address to the browser: {url}")
        if name == "files.create_file" and data.get("path"):
            filename = str(data.get("name") or data["path"]).replace("\\", "/").rsplit("/", 1)[-1]
            size = int(data.get("size_bytes", 0) or 0)
            if lang == "ru":
                return f"Создал файл {filename}. Размер: {size} байт."
            return f"Created {filename}. Size: {size} bytes."
        if name == "files.find" and data.get("paths"):
            n = len(data["paths"])
            first_name = str(data["paths"][0]).replace("\\", "/").rsplit("/", 1)[-1]
            return (f"Нашёл файлов: {n}. Первый: {first_name}" if lang == "ru"
                    else f"Found {n} files. First: {first_name}")
        if name == "system.screenshot":
            path = data.get("path")
            if path:
                filename = str(path).replace("\\", "/").rsplit("/", 1)[-1]
                return (f"Скриншот сохранён: {filename}" if lang == "ru"
                        else f"Screenshot saved: {filename}")
            # Real screenshot handlers always return a verified path. Do not say «готово»
            # for an adapter that reports success without a concrete saved file.
            return ("Система не подтвердила сохранение скриншота" if lang == "ru"
                    else "The screenshot file could not be verified")
        if name == "workflow.check_app" and "exists" in data:
            app = display_app(str(intent.slots["app"]), lang)
            if data["exists"]:
                return f"«{app}» запущено." if lang == "ru" else f"“{app}” is running."
            return f"Не вижу запущенного приложения «{app}»." if lang == "ru" else f"I did not find “{app}” running."
        if name == "window.active_info" and data.get("title"):
            title = str(data["title"])[:180]
            return f"Активное окно — {title}." if lang == "ru" else f"The active window is {title}."
        if name == "system.info" and "battery_percent" in data:
            percent = data["battery_percent"]
            ru = lang == "ru"
            info = f"Заряд батареи {percent}%." if ru else f"Battery is at {percent}%."
            if data.get("power_plugged") is True:
                info += " Питание подключено." if ru else " External power is connected."
            return info
        if name == "system.info" and data:
            return _sysinfo_text(data, lang)
        if name == "system.time" and data:
            source = intent.source_text.casefold().replace("ё", "е")
            asks_date = bool(re.search(r"\b(число|день|дата|date|day)\b", source))
            if asks_date:
                weekday = data.get("weekday_ru" if lang == "ru" else "weekday_en", "")
                date = data.get("date_ru" if lang == "ru" else "date_en", data.get("date", ""))
                if date:
                    return (f"Сегодня {weekday}, {date}." if lang == "ru"
                            else f"Today is {weekday}, {date}.")
            current = str(data.get("time", ""))
            if current:
                current = current[:5]
                return (f"Сейчас {current}." if lang == "ru" else f"It's {current}.")
            return ("Не удалось определить местное время компьютера." if lang == "ru"
                    else "I couldn't read the computer's local time.")
        if name == "web.weather" and data:
            return _weather_text(data, lang)
        if name == "system.performance":
            return ("Открыл диспетчер задач. Раздел «Производительность» находится слева." if lang == "ru"
                    else "Task Manager is open. Select Performance in the left pane.")
        if name == "agent.run":
            steps = data.get("steps", 0)
            submitted = data.get("unconfirmed", 0)
            if submitted:
                return (f"Выполнено шагов: {steps}. Эффект не подтверждён для {submitted} из них."
                        if lang == "ru" else f"Ran {steps} steps. The effect is unverified for {submitted}.")
            return (f"План выполнен. Проверено действий: {steps}." if lang == "ru"
                    else f"Task complete. Verified steps: {steps}.")
        if name == "ui.find":
            label = data.get("element", "")
            if data.get("present"):
                return f"Вижу элемент «{label}»." if lang == "ru" else f"I can see “{label}”."
            return f"Элемент «{label}» сейчас не виден." if lang == "ru" else f"“{label}” is not visible now."
        if name == "ui.focus":
            return "Фокус установлен." if lang == "ru" else "Focus set."
        if name == "ui.scroll":
            if results and results[-1].message == "ui_scroll_boundary":
                return "Достигнут край области прокрутки." if lang == "ru" else "Reached the scroll boundary."
            return "Прокрутил." if lang == "ru" else "Scrolled."
        if name == "ui.inspect":
            controls = data.get("elements", [])
            title = str(data.get("window", ""))
            labels = [str(item.get("name", "")) for item in controls[:5] if item.get("name")]
            if not controls:
                return (f"В окне {title} не нашёл доступных элементов управления." if lang == "ru"
                        else f"No accessible controls found in {title}.")
            sample = ", ".join(labels)
            return (f"В окне {title} доступно элементов управления: {len(controls)}. Например: {sample}."
                    if lang == "ru" else
                    f"Found {len(controls)} controls in {title}. For example: {sample}.")
        if name == "ui.click":
            return (f"Передал нажатие элементу «{data.get('element', '')}»." if lang == "ru"
                    else f"Sent activation to “{data.get('element', '')}”.")
        if name == "ui.set_value":
            return ("Поле заполнено." if lang == "ru" else "Field filled.")
        if name == "ui.select":
            return (f"Выбрал: {data.get('selection', 'готово')}" if lang == "ru"
                    else f"Selected: {data.get('selection', 'done')}")
        if name == "ui.toggle":
            return ("Переключатель изменён." if lang == "ru" else "Toggle changed.")
        if name == "ui.expand":
            state = bool(data.get("expanded", True))
            return (("Элемент интерфейса раскрыт." if state else "Элемент интерфейса свёрнут.")
                    if lang == "ru" else ("Interface item expanded." if state else "Interface item collapsed."))
        if name == "jarvis.ui.navigate":
            page = data.get("page", "")
            labels = {"home": "главную", "jarvis": "чат команд Jarvis", "chat": "ИИ-чат", "settings": "настройки"}
            labels_en = {"home": "home", "jarvis": "Jarvis command chat", "chat": "AI chat", "settings": "settings"}
            return (f"Открыл {labels.get(page, 'раздел')} JarvisAI." if lang == "ru"
                    else f"Opened the JarvisAI {labels_en.get(page, 'section')}.")
        if name == "jarvis.ui.window":
            action = data.get("action", "")
            phrases = {"show": "Показал окно JarvisAI.", "minimize": "Свернул JarvisAI.",
                       "maximize": "Развернул JarvisAI.", "restore": "Восстановил окно JarvisAI."}
            en = {"show": "Showing JarvisAI.", "minimize": "Minimized JarvisAI.",
                  "maximize": "Maximized JarvisAI.", "restore": "Restored JarvisAI."}
            return phrases.get(action, "Готово") if lang == "ru" else en.get(action, "Done")
        if name == "jarvis.ui.voice":
            enabled = bool(data.get("enabled", False))
            return (("Голосовое управление JarvisAI включено." if enabled else
                     "Голосовое управление JarvisAI отключено.") if lang == "ru" else
                    ("JarvisAI voice control is enabled." if enabled else "JarvisAI voice control is disabled."))
        return self.say("done", lang)

    def failure(self, result: ToolResult, lang: str) -> str:
        code = result.error_code or "failed"
        table = _T.get(lang, _T["ru"])
        if code == "timer_ambiguous":
            listing = ", ".join(f"№{number}" + (f" «{name}»" if name else "")
                                for number, name in result.data.get("timers", ()))
            return (f"Укажи название или номер таймера. Активны {listing}." if lang == "ru"
                    else f"Say a timer name or number. Active timers are {listing}.")
        if code == "partial_minimize":
            minimized = result.data.get("windows_minimized", 0)
            remaining = result.data.get("windows_remaining", 0)
            return (f"Свёрнуто {minimized} из {minimized + remaining} окон. Осталось {remaining}." if lang == "ru"
                    else f"Minimized {minimized} of {minimized + remaining} windows. {remaining} still open.")
        if code == "drive_unavailable":
            drive = result.data.get("drive")
            if lang == "ru":
                return f"Диск {drive} недоступен." if drive else "Не удалось прочитать системный диск."
            return f"Drive {drive} is unavailable." if drive else "Could not read the system drive."
        explanations = {
            "battery_unavailable": ("Windows не сообщила уровень заряда батареи.",
                                    "The system did not report a battery level."),
            "active_window_unknown": ("Не удалось определить название активного окна.",
                                      "I could not identify the active window title."),
            "timer_invalid": ("Укажи время таймера от 1 секунды до 7 суток и короткое название.",
                              "Use a duration from 1 second to 7 days and a short name."),
            "timer_limit": ("Достигнут предел активных таймеров (32).", "There are already 32 active timers."),
            "timer_duplicate": ("Таймер с таким именем уже идёт.", "A timer with that name is already running."),
            "timer_missing": ("Подходящего активного таймера нет.", "No matching active timer."),
            "clipboard_invalid": ("Укажи текст до 100 000 символов.", "Provide text up to 100,000 characters."),
            "clipboard_empty": ("Буфер обмена пуст.", "The clipboard is empty."),
            "clipboard_not_text": ("В буфере обмена нет обычного текста.", "The clipboard contains no plain text."),
            "clipboard_unverified": ("Не удалось подтвердить запись в буфер.", "Clipboard write could not be verified."),
            "file_path_invalid": ("Укажи абсолютный путь к текстовому файлу.", "Enter an absolute path to a text file."),
            "file_path_denied": ("Доступ только к файлам в домашней или рабочей папке без ссылок.",
                                 "Use a file in your home or working folder without symbolic links."),
            "file_missing": ("Файл не найден.", "The file was not found."),
            "file_not_text": ("Файл не распознан как обычный текст.", "The file could not be decoded as plain text."),
            "file_too_large": ("Размер текста превышает 1 МБ.", "The text exceeds 1 MB."),
            "file_exists": ("Такой файл уже существует. Укажи другое имя.", "That file already exists. Use a different name."),
            "file_io": ("Не удалось завершить операцию с файлом.", "The file operation could not be completed."),
            "browser_context_changed": ("Во время команды сменилось окно или вкладка браузера.",
                                        "The browser window or tab changed during the action."),
            "browser_page_unconfirmed": ("Не удалось прочитать адрес активной страницы браузера.",
                                         "I could not read the address of the active browser page."),
            "browser_site_mismatch": ("В активной вкладке открыт другой сайт.",
                                      "The active tab shows a different site."),
            "browser_search_field_missing": ("На странице не удалось найти доступное поле поиска.",
                                             "I could not find an accessible search field on this page."),
            "browser_search_ambiguous": ("На странице несколько полей поиска. Поставь курсор в нужное поле.",
                                         "The page has multiple search fields. Focus the one you want."),
            "browser_search_input_failed": ("Не удалось ввести текст в поле поиска.",
                                            "I could not enter the text into the search field."),
            "browser_search_input_unconfirmed": ("Поле поиска не подтвердило введённый текст.",
                                                 "I could not verify the entered text."),
            "browser_search_submit_failed": ("Текст введён, но отправка поиска не удалась.",
                                             "The text was entered, but the search could not be submitted."),
            "browser_player_ambiguous": ("На странице несколько подходящих элементов плеера.",
                                         "The page has multiple matching player controls."),
            "browser_media_control_missing": ("На этой странице плеер не предоставляет нужную кнопку.",
                                              "The player on this page does not expose that control."),
            "site_task_engine": ("Не удалось подтвердить выдачу указанного поисковика.",
                                 "I couldn't verify the requested search engine's results."),
            "site_task_website": ("Не удалось однозначно найти и открыть нужный сайт в выдаче.",
                                  "I couldn't identify and open the requested site from the results."),
            "site_task_order_unavailable": ("Браузер не показал результат с указанным номером.",
                                             "The browser did not expose the requested result number."),
            "site_task_order_mismatch": ("Результат с указанным номером не совпадает с названным сайтом.",
                                          "The numbered result does not match the requested website."),
            "site_task_open": ("Адрес выбран, но загрузку сайта в этой вкладке подтвердить не удалось.",
                               "I found the address, but couldn't verify that it opened in this tab."),
            "site_task_field": ("Сайт открыт. Не удалось найти его поле поиска или ввести запрос.",
                                "The website is open. I couldn't find its search field or enter the query."),
            "site_task_result": ("В поиске сайта не подтвердилось одно точное совпадение с названием.",
                                 "The site's search did not yield a unique matching title."),
            "site_task_title": ("Не удалось подтвердить открытие страницы с нужным названием.",
                                "I couldn't verify that the matching title's page opened."),
            "site_task_access": ("Страница найдена. Сайт просит войти или оформить доступ для просмотра.",
                                 "I found the page. The site asks for sign-in or access to watch."),
            "site_task_play": ("Страница найдена. Воспроизведение не удалось подтвердить.",
                               "I found the page, but couldn't verify playback."),
            "site_task_focus": ("Задача остановилась: активная вкладка браузера сменилась.",
                                "The task stopped because the active browser tab changed."),
            "web_results_unavailable": ("Поисковик не дал доступ к результатам. Можешь назвать адрес сайта.",
                                        "Search results were unavailable. You can provide the website address."),
            "web_results_empty": ("Не нашёл подходящих ссылок.", "No suitable links were found."),
            "screen_unreadable": ("Не удалось прочитать эту часть активного окна.",
                                  "I couldn't read that part of the active window."),
            "ordinal_unconfirmed": ("Не удалось однозначно определить элемент. Уточни его название или тип.",
                                    "I couldn't identify that element reliably. Specify its name or type."),
            "episode_not_verified": ("Не нашёл ролик, в заголовке которого подтверждаются название и номер серии.",
                                     "I couldn't verify the title and episode number in a search result."),
        }
        if code in explanations:
            return explanations[code][lang == "en"]
        if code == "web_site_ambiguous":
            prompt = ("Не смог однозначно определить адрес. Назови номер сайта или продиктуй адрес."
                      if lang == "ru" else "I couldn't identify a unique website. Say a number or provide its address.")
            return prompt + "\n" + self._web_list(result.data, lang)
        if code == "ordinal_missing":
            count = result.data.get("count", 0)
            return (f"Подходящих видимых элементов: {count}." if lang == "ru"
                    else f"There are {count} matching visible controls.")
        if code == "plan_required" and result.data.get("required_plan"):
            plan = str(result.data["required_plan"]).upper()
            return f"Эта команда доступна на {plan}." if lang == "ru" else f"This command requires {plan}."
        if code == "agent_plan_unavailable":
            if completed := result.data.get("completed"):
                return (f"Выполнено шагов: {completed}. Продолжение плана не удалось проверить."
                        if lang == "ru" else f"Ran {completed} steps. I couldn't validate the rest of the plan.")
            return ("Не удалось составить проверяемый план. Уточни название окна, действие и ожидаемый результат."
                    if lang == "ru" else "I couldn't validate a plan. Specify the window, action and expected result.")
        if code == "agent_time_limit":
            completed = result.data.get("completed", 0)
            return (f"Достигнут предел задачи. Выполнено шагов: {completed}."
                    if lang == "ru" else f"The task reached its limit after {completed} steps.")
        if result.data.get("step") and code != "cancelled":
            step = result.data["step"]
            reason = result.data.get("action") or result.message
            return (f"Остановился на шаге {step}. Не удалось подтвердить действие «{reason}»."
                    if lang == "ru" else f"Stopped at step {step}. I couldn't verify “{reason}”.")
        if code in {"ui_unconfirmed", "agent_unconfirmed"}:
            return ("Не удалось подтвердить изменение в окне." if lang == "ru"
                    else "I couldn't verify the change in the window.")
        if code in _INTEGRATION_ERRORS:
            return _INTEGRATION_ERRORS[code][lang == "en"].format(profile=result.data.get("profile", ""))
        if code == "cancelled":
            if completed := result.data.get("completed"):
                return (f"Задача остановлена после {completed} шагов."
                        if lang == "ru" else f"The task stopped after {completed} steps.")
            return self.say("cancelled", lang)
        if code in ("unknown_tool",):
            return self.say("unavailable", lang)
        if code == "ambiguous":
            names = [str(x) for x in (result.data.get("candidates") or [])][:5]
            if not names:
                return "Уточните, какое именно?" if lang == "ru" else "Which one do you mean?"
            choices = "; ".join(f"{index}. {name}" for index, name in enumerate(names, 1))
            return (f"Уточните номер или название: {choices}" if lang == "ru"
                    else f"Choose a number or name: {choices}")
        if code == "not_found" and result.data.get("action"):
            target = display_app(str(result.data.get("target") or result.message), lang)
            return f"Не нашёл окно: {target}" if lang == "ru" else f"No window found for: {target}"
        if code == "not_found":
            return self.say("not_found", lang, x=result.message)
        if code == "close_not_confirmed":
            return ("Окно ещё открыто. Возможно, оно ожидает подтверждения или сохранения изменений." if lang == "ru"
                    else "The window is still open. It may be waiting for confirmation or for changes to be saved.")
        if code == "focus_denied":
            return ("Windows не дала переключиться на это окно" if lang == "ru"
                    else "Windows would not let me switch to that window")
        if code == "access_denied":
            return ("Нет доступа к окну: возможно, оно запущено от имени администратора" if lang == "ru"
                    else "No access to that window; it may be running as administrator")
        if code == "launch_failed":
            return "Не удалось запустить приложение" if lang == "ru" else "The application did not start"
        if code == "location_required":
            return ("Город не указан. Скажи, например, «какая погода в Курске», или задай город по умолчанию в настройках."
                    if lang == "ru" else
                    "No city was specified. Say, for example, 'weather in London', or set a default city in Settings.")
        if code == "location_not_found":
            return (f"Не удалось найти такой город. {result.message}" if lang == "ru"
                    else f"I couldn't find that city. {result.message}")
        if code == "network_unavailable":
            return ("Не удалось получить погоду: проверь подключение к интернету или попробуй позже."
                    if lang == "ru" else
                    "I couldn't retrieve the weather. Check your internet connection or try again later.")
        if code in table:
            return self.say(code, lang)
        return self.say("failed", lang)


def display_app(app: str, lang: str) -> str:
    """Канонический id приложения → название для речи («browser» → «браузер»); неизвестное — как есть."""
    for alias in APPS.get(app, ()):
        if alias.isascii() != (lang == "ru"):
            return alias
    return app


def _weather_text(d: Mapping, lang: str) -> str:
    """Короткий естественный голосовой ответ; источник и полные данные остаются в data."""
    ru = lang == "ru"
    place = str(d.get("location") or "")
    if d.get("country"):
        place = f"{place}, {d['country']}" if place else str(d["country"])
    condition = str(d.get("condition_ru" if ru else "condition_en") or "")
    temp = _weather_number(d.get("temperature_c"))
    feels = _weather_number(d.get("feels_like_c"))
    wind = _weather_number(d.get("wind_speed_kmh"))
    humidity = _weather_number(d.get("humidity_percent"))
    precipitation = _weather_number(d.get("precipitation_mm"))
    if ru:
        lead = f"Сейчас в {place}" if place else "Сейчас"
        if condition:
            lead += f" {condition}"
        if temp is not None:
            lead += f", {_signed(temp)} °C"
        parts = [lead + "."]
        if feels is not None:
            parts.append(f"Ощущается как {_signed(feels)} °C.")
        details = []
        if wind is not None:
            details.append(f"ветер {wind:g} км/ч")
        if humidity is not None:
            details.append(f"влажность {humidity:g}%")
        if precipitation is not None and precipitation > 0:
            details.append(f"осадки {precipitation:g} мм")
        if details:
            parts.append(", ".join(details).capitalize() + ".")
        observed = str(d.get("observed_at") or "")
        stamp = observed.rsplit("T", 1)[-1][:5] if "T" in observed else observed[:5]
        if stamp:
            parts.append(f"Данные на {stamp} по местному времени.")
        return " ".join(parts)

    lead = f"Currently in {place}" if place else "Currently"
    if condition:
        lead += f": {condition}"
    if temp is not None:
        lead += f", {_signed(temp)} °C"
    parts = [lead + "."]
    if feels is not None:
        parts.append(f"Feels like {_signed(feels)} °C.")
    details = []
    if wind is not None:
        details.append(f"wind {wind:g} km/h")
    if humidity is not None:
        details.append(f"humidity {humidity:g}%")
    if precipitation is not None and precipitation > 0:
        details.append(f"precipitation {precipitation:g} mm")
    if details:
        parts.append(", ".join(details).capitalize() + ".")
    observed = str(d.get("observed_at") or "")
    stamp = observed.rsplit("T", 1)[-1][:5] if "T" in observed else observed[:5]
    if stamp:
        parts.append(f"Data time: {stamp} local.")
    return " ".join(parts)


def _weather_number(value):
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _signed(value: float) -> str:
    number = round(value, 1)
    return f"+{number:g}" if number > 0 else f"{number:g}"


def _sysinfo_text(d: Mapping, lang: str) -> str:
    ru = lang == "ru"
    parts = []
    if d.get("cpu_model"):
        parts.append((f"Процессор: {d['cpu_model']}" if ru else f"CPU: {d['cpu_model']}"))
    if "cpu_physical_cores" in d or "cpu_logical_cores" in d:
        physical = d.get("cpu_physical_cores", "?")
        logical = d.get("cpu_logical_cores", "?")
        parts.append((f"Ядра: {physical}, потоков: {logical}" if ru else f"Cores: {physical}, threads: {logical}"))
    if "cpu_percent" in d:
        parts.append((f"Загрузка процессора {d['cpu_percent']:.0f} %" if ru else f"CPU load {d['cpu_percent']:.0f}%"))
    if "ram_used_gb" in d:
        parts.append((f"ОЗУ: {d['ram_used_gb']} из {d['ram_total_gb']} ГБ" if ru
                      else f"RAM: {d['ram_used_gb']} of {d['ram_total_gb']} GB"))
    if d.get("gpu_name"):
        gpu = f"Видеокарта: {d['gpu_name']}" if ru else f"GPU: {d['gpu_name']}"
        if d.get("gpu_vram_gb"):
            gpu += (f", видеопамять {d['gpu_vram_gb']} ГБ" if ru else f", VRAM {d['gpu_vram_gb']} GB")
        parts.append(gpu)
    if "disk_free_gb" in d:
        drive = d.get("drive")
        if ru:
            label = f"на диске {drive}" if drive else "на системном диске"
            parts.append(f"Свободно {label} {d['disk_free_gb']} ГБ")
        else:
            label = f"Drive {drive}" if drive else "System disk"
            parts.append(f"{label} free {d['disk_free_gb']} GB")
    if d.get("os_name"):
        parts.append((f"Система: {d['os_name']} {d.get('os_version', '')}" if ru
                      else f"OS: {d['os_name']} {d.get('os_version', '')}"))
    return ". ".join(parts)
