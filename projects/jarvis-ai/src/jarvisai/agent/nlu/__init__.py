"""NLU Jarvis Core: нормализация → клаузы → классификатор намерений → слоты."""
from __future__ import annotations

import re
from functools import lru_cache

from jarvisai.agent.nlu.browser_phrases import parse_page_command
from jarvisai.agent.nlu.desktop_phrases import normalize_desktop_request, parse_desktop_phrase, parse_window_pair
from jarvisai.agent.nlu.local_commands import parse_local_command
from jarvisai.agent.nlu import slots
from jarvisai.agent.nlu.classifier import IntentClassifier, Prediction
from jarvisai.agent.nlu.integrations import parse_integration_command
from jarvisai.agent.nlu.interaction import parse_interaction
from jarvisai.agent.nlu.normalize import detect_lang, light, normalize, normalize_spoken_utterance
from jarvisai.core.types import Intent
from jarvisai.understanding.filecmd import CREATE_RE, parse_open_with
from jarvisai.understanding.pathcmd import parse_path_command
from jarvisai.understanding.repair import repair_command

UNKNOWN = "unknown"
MIN_CONF = 0.45           # ниже — «не понял»; подбирается scripts/nlu_eval.py
SPLIT_CONF = 0.6          # обе половины фразы должны быть уверенно распознаны, чтобы разрезать по «и»
_STRONG = re.compile(
    r"\s*(?:,\s*)?(?:;|\b(?:(?:а|и)\s+)?(?:затем|потом|после\s+этого)\b|\b(?:and\s+)?(?:then|after\s+that)\b)\s*", re.I)
_WEAK = re.compile(r"\s*(?:,\s*)?\b(?:и|and)\b\s*|\s*,\s*", re.I)
_NO_SPLIT = {"chat.other", UNKNOWN}

_TIME_QUESTION = re.compile(
    r"^(?:(?:скажи|покажи|узнай|подскажи)\s+)?(?:"
    r"сколько(?:\s+сейчас)?\s+времени|который(?:\s+сейчас)?\s+час|"
    r"какое(?:\s+сейчас)?\s+время|какая\s+сейчас\s+время|сколько\s+сейчас\s+часов|"
    r"какое(?:\s+сегодня)?\s+число|какой(?:\s+сегодня)?\s+день(?:\s+недели)?|какая\s+сегодня\s+дата|"
    r"what(?:\s+is|'s)\s+the\s+time|what\s+time\s+is\s+it|tell\s+me\s+the\s+time|"
    r"show\s+me\s+the\s+time|current\s+time|what(?:\s+is|'s)\s+today(?:'s)?\s+date|"
    r"what\s+day\s+is\s+it)$", re.I,
)
_WEATHER_RU = re.compile(
    r"^(?:(?:скажи|покажи|узнай|подскажи)\s+)?"
    r"(?:"
    r"какая(?:\s+(?:сейчас|сегодня))?\s+(?:погод[ауы]|погад[ауы])|"
    r"какая\s+(?:погод[ауы]|погад[ауы])\s+(?:сейчас|сегодня)|"
    r"(?:погод[ауы]|погад[ауы])(?:\s+(?:сейчас|сегодня|на\s+сегодня))?|"
    r"что\s+с\s+погодой"
    r")"
    r"(?:\s+(?:в|во|для)\s+(.+?))?(?:\s+(?:сейчас|сегодня))?$", re.I,
)
_WEATHER_EN = re.compile(
    r"^(?:what(?:\s+is|'s)\s+the\s+weather(?:\s+like)?|weather)"
    r"(?:\s+(?:right\s+now|today|now))?(?:\s+(?:in|for)\s+(.+))?$", re.I,
)

_BASIC_QUESTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^(?:кто ты(?: такой)?|ты кто|как тебя зовут|как тебя называют|как твое имя|твое имя|представься|"
                r"who are you|what is your name|what s your name|tell me your name)$", re.I), "meta.identity"),
    (re.compile(r"^(?:ты (?:ии|искусственный интеллект|нейросеть|робот)|ты ии ли|"
                r"are you (?:an? )?(?:ai|artificial intelligence|robot|bot)|are you real|what are you|"
                r"ты настоящий(?:й)?)$", re.I), "meta.ai"),
    (re.compile(r"^(?:ты (?:человек|живой)|ты живое существо|are you (?:a )?human|are you alive)$", re.I),
     "meta.person"),
    (re.compile(r"^(?:кто тебя (?:создал|разработал|сделал)|кто твой создатель|who (?:made|created|built) you)$", re.I),
     "meta.origin"),
    (re.compile(r"^(?:как дела|как ты|how are you|how s it going)$", re.I), "meta.status"),
    (re.compile(r"^(?:ты помнишь (?:нашу )?историю|что ты помнишь|у тебя есть память|ты запоминаешь (?:наши )?разговоры|"
                r"do you remember (?:our )?history|what do you remember|do you have memory)$", re.I), "meta.memory"),
)
_FILE_SEARCH_START = re.compile(
    r"^(?:найди|найти|поищи|ищи|отыщи|где|find|locate|search(?:\s+for)?|look\s+for|where\s+is|show\s+me)\b",
    re.I,
)
_FILE_MARKER = re.compile(r"\b(?:файл\w*|files?|documents?|документ\w*)\b|\.[a-z0-9]{1,8}\b", re.I)
_FILE_CREATE_START = CREATE_RE
_NEGATED_ACTION = re.compile(
    r"^(?:(?:не\s+)+(?:(?:надо|нужно|стоит)\s+)?"
    r"(?:открывай|открывать|открой|запускай|запускать|запусти|закрывай|закрывать|закрой|"
    r"включай|включать|включи|выключай|выключать|выключи|сворачивай|свернуть|сверни|"
    r"нажимай|нажать|нажми|удаляй|удалить|удали|создавай|создать|создай|ищи|найди)\b|"
    r"(?:do\s+not|don't|dont|never)\s+(?:open|launch|start|close|turn\s+on|turn\s+off|"
    r"minimize|press|click|delete|create|search|find)\b)", re.I,
)


def _basic_question(text: str) -> str | None:
    cleaned = normalize(text)
    for pattern, intent in _BASIC_QUESTIONS:
        if pattern.fullmatch(cleaned):
            return intent
    if cleaned in {"что ты умеешь", "что ты можешь", "какие у тебя команды", "чем ты можешь помочь",
                   "что ты делаешь", "what can you do", "what are your commands", "what do you do",
                   "what is your purpose", "how can you help me"}:
        return "meta.help"
    return None


def _is_file_search(text: str) -> bool:
    cleaned = normalize(text)
    return bool(_FILE_SEARCH_START.search(cleaned) and _FILE_MARKER.search(cleaned))


_BROWSER_SHORTCUTS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Close-all is deliberately a separate action: Ctrl+Shift+W closes the active
    # browser window and every tab in that window, not just the selected tab.
    (re.compile(r"^(?:закрой|закрыть|заверши)\s+(?:все\s+)?(?:вкладки|табы)(?:\s+(?:браузера|в\s+браузере))?$|"
                r"^(?:close|quit)\s+(?:all\s+)?(?:browser\s+)?tabs$|^close\s+(?:the\s+)?browser\s+window$", re.I),
     "browser.close_window"),
    # Распознаватели иногда дают неверное окончание: «новое вкладку», «новою вкладку».
    (re.compile(r"^(?:(?:открой|создай|открыть|сделай)\s+)?(?:нов\w*\s+)?(?:вкладк\w*|таб\w*)(?:\s+браузера)?$|^(?:(?:new|open)\s+)?(?:a\s+)?new\s+tab$", re.I), "browser.new_tab"),
    (re.compile(r"^(?:закрой|закрыть)\s+(?:текущ\w*\s+)?вкладк\w*(?:\s+браузера)?$|^close\s+(?:the\s+)?tab$", re.I), "browser.close_tab"),
    (re.compile(r"^(?:верни|восстанови|открой)\s+(?:последнюю\s+)?закрытую\s+вкладку$|^reopen\s+(?:the\s+)?closed\s+tab$", re.I), "browser.reopen_tab"),
    (re.compile(r"^(?:обнови|перезагрузи)\s+(?:страницу|вкладку)?$|^(?:refresh|reload)(?:\s+the\s+page)?$", re.I), "browser.refresh"),
    (re.compile(r"^(?:назад|вернись\s+назад|предыдущая\s+страница)$|^(?:go\s+)?back$", re.I), "browser.back"),
    (re.compile(r"^(?:вперед|вперёд|следующая\s+страница)$|^(?:go\s+)?forward$", re.I), "browser.forward"),
    (re.compile(r"^(?:увеличь|приблизь)\s+(?:масштаб|страницу)$|^zoom\s+in$", re.I), "browser.zoom_in"),
    (re.compile(r"^(?:уменьши|отдалить)\s+(?:масштаб|страницу)$|^zoom\s+out$", re.I), "browser.zoom_out"),
    (re.compile(r"^(?:сбрось|верни)\s+(?:масштаб|стандартный\s+масштаб)$|^reset\s+zoom$", re.I), "browser.zoom_reset"),
)
_BROWSER_SEARCH = re.compile(
    r"^(?:напиши|напечатай|введи|набери|поищи|ищи|search(?:\s+for)?|type|write)\s+(.+?)\s+(?:в|на)\s+"
    r"(?:поисковик(?:е)?(?:\s+браузера)?|поисковой\s+строке(?:\s+браузера)?)$|"
    r"^(?:напиши|напечатай|введи|набери|поищи|ищи)\s+(?:в|на)\s+поисковик(?:е)?(?:\s+браузера)?\s+(.+)$|"
    r"^(?:type|write)\s+(.+?)\s+into\s+(?:the\s+)?(?:browser\s+)?search(?:\s+bar|\s+box)?$",
    re.I,
)
_BROWSER_ADDRESS_REVERSED = re.compile(
    r"^(?:напиши|напечатай|введи|набери)\s+(?:в|на)\s+адресн(?:ой\s+строк\w*|ую\s+строк\w*)"
    r"(?:\s+браузера)?\s+(.+)$|"
    r"^(?:type|write|enter)\s+(?:in|into)\s+(?:the\s+)?address\s+bar\s+(.+)$",
    re.I,
)
_BROWSER_ADDRESS = re.compile(
    r"^(?:введи|впиши|напиши|набери|вставь|type|write|enter)\s+(?:текст\s+)?"
    r"(?:в\s+(?:адресную\s+строку(?:\s+браузера)?|адресной\s+строке(?:\s+браузера)?|"
    r"поисковую\s+строку(?:\s+браузера)?|строку\s+браузера|поле\s+(?:браузера|поиска)|"
    r"поиск\s+браузера|браузер(?:е)?)|"
    r"(?:into\s+(?:the\s+)?(?:browser\s+)?(?:address|search)\s+bar|in\s+(?:the\s+)?browser))\s*[:,-]?\s*(.+)$",
    re.I,
)
_BROWSER_ADDRESS_ALT = re.compile(
    r"^(?:в\s+браузере)\s+(?:введи|впиши|напиши|набери)\s+(.+)$|"
    r"^(?:введи|напиши|набери)\s+(.+?)\s+в\s+(?:адресную\s+строку|поле\s+браузера)$",
    re.I,
)
_BROWSER_SUBMIT = re.compile(r"\s+(?:(?:и|and)\s+)?(?:(?:нажми|press)\s+)?(?:энтер|enter|перейди|открой|go)$", re.I)

_UI_INSPECT = re.compile(
    r"^(?:посмотри|осмотри|проанализируй|исследуй|покажи)\s+(?:(?:текущий|текущее|активное)\s+)?(?:интерфейс|окно|элементы\s+окна)$|"
    r"^(?:что\s+(?:(?:есть|находится)\s+)?)?(?:в\s+)?(?:этом\s+)?(?:окне|интерфейсе)$|"
    r"^(?:inspect|analyze|show)\s+(?:the\s+)?(?:current\s+)?(?:ui|interface|window)$|"
    r"^what(?:'s|\s+is)\s+in\s+(?:the\s+)?(?:current\s+)?window$", re.I)
_UI_INSPECT_TARGET = re.compile(
    r"^(?:посмотри|осмотри|проанализируй|исследуй|покажи)\s+(?:интерфейс|окно|элементы\s+окна)\s+"
    r"(?:приложения\s+)?(.+)$|"
    r"^(?:inspect|analyze|show)\s+(?:the\s+)?(?:ui|interface|window)\s+(.+)$|"
    r"^(?:что\s+(?:есть|находится)\s+)?(?:в\s+окне|в\s+приложении|in\s+(?:the\s+)?window|in\s+app)\s+(.+)$", re.I)
_UI_INVOKE = re.compile(
    r"^(?:нажми|кликни|активируй|click|press|activate)\s+"
    r"(?:(?:на|по|в)\s+)?"
    r"(?:(кнопку|кнопка|кнопке|элемент(?:\s+интерфейса)?|пункт\s+меню|"
    r"вкладку|вкладке|button|element|menu\s+item|tab)\s+)?"
    r"(?:(?:на|по|в)\s+)?(.+?)(?:\s+(?:в\s+(?:окне|приложении)\s+|в\s+|in\s+(?:window|app)\s+)(.+))?$", re.I)
_KEY_COMMAND = re.compile(
    r"^(?:нажми|нажать|нажмите|press|hit|push)\s+(?:клавишу\s+|(?:сочетание|комбинацию)\s+клавиш\s+|"
    r"(?:the\s+)?key\s+|(?=(?:ctrl|control|alt|shift|win|контрол|альт|шифт)(?:\s|\+)))", re.I)
_MOUSE_COMMAND = re.compile(
    r"^(?:(?:нажми|кликни|щёлкни|щелкни)(?:\s+мышью)?\s+(?:левой|правой)\s+кнопкой(?:\s+мыши)?|"
    r"(?:левый|правый|двойной)\s+клик|(?:left|right|double)[- ]click)$", re.I)

_JARVIS_COMMAND_CHAT = re.compile(
    r"^(?:открой|покажи|перейди\s+(?:в|на)|open|show|go\s+to)\s+"
    r"(?:чат\s+|chat\s+|commands?\s+|команд(?:ы|ный\s+чат)\s+)?jarvis(?:ai)?"
    r"(?:\s+(?:чат|chat|commands?))?$", re.I)
_JARVIS_NAV_INFIX = re.compile(
    r"^(?:открой|покажи|перейди(?:\s+(?:в|на))?|open|show|go\s+to)\s+"
    r"(?:в|во|in)\s+jarvis(?:ai)?\s+(?:раздел\s+|вкладку\s+|page\s+)?"
    r"(главн\w*|домой|home|команд(?:ы|ный\s+чат)?|чат\s+jarvis|jarvis\s+чат|jarvis|"
    r"общение(?:\s+с\s+ии)?|ии-чат|ai\s+chat|llm|чат|chat|settings|настройк\w*)$", re.I)
_UI_WINDOW = re.compile(r"\s+(?:в\s+(?:окне|приложении)|in\s+(?:window|app))\s+(.+)$", re.I)
_UI_FIND = re.compile(
    r"^(?:найди\s+(?:элемент|кнопку|вкладку)|(?:проверь|убедись),?\s+что\s+(?:есть|исчез(?:ла|ло)?)(?:\s+(?:элемент|кнопка|вкладка))?"
    r"|find\s+(?:the\s+)?(?:element|button|tab)|check\s+(?:that\s+)?(?:there\s+is\s+no|there\s+is))\s+(.+)$", re.I)
_WINDOW_TILE = re.compile(
    r"^(?:размести|перемести|поставь)\s+окно\s+(.+?)\s+(слева|справа|на\s+левую\s+половину|"
    r"на\s+правую\s+половину)(?:\s+экрана)?$|"
    r"^(?:tile|snap)\s+(?:the\s+)?window\s+(.+?)\s+(left|right)$", re.I)
_UI_FOCUS = re.compile(
    r"^(?:переведи\s+фокус\s+на|поставь\s+курсор\s+в|focus\s+(?:element|field))\s+(?:элемент\s+|поле\s+|field\s+)?(.+)$", re.I)
_UI_SCROLL = re.compile(
    r"^(?:прокрути|пролистай|scroll)\s+(?:элемент\s+|список\s+|панель\s+)?(.+?)\s+"
    r"(вверх|вниз|влево|вправо|up|down|left|right)$", re.I)
_AGENT_GOAL = re.compile(
    r"^(?:выполни|реши)\s+(?:задачу|цель)[: ,]+(.+)$|^(?:complete|perform)\s+(?:the\s+)?task[: ,]+(.+)$", re.I)
_UI_SET_VALUE = re.compile(
    r"^(?:введи|впиши|напиши|заполни|enter|type|fill)\s+(.+?)\s+в\s+(?:текстовое\s+)?поле\s+(.+)$|"
    r"^(?:в\s+поле|into\s+(?:the\s+)?field)\s+(.+?)\s+(?:введи|впиши|напиши|enter|type)\s+(.+)$|"
    r"^(?:enter|type|fill)\s+(.+?)\s+into\s+(?:the\s+)?field\s+(.+)$", re.I)
_UI_SELECT = re.compile(
    r"^(?:выбери|установи|select|choose)\s+(.+?)\s+(?:в\s+списке|в\s+комбобоксе|in\s+(?:the\s+)?list)\s+(.+)$", re.I)
_UI_TOGGLE = re.compile(
    r"^(включи|выключи|enable|disable|turn\s+on|turn\s+off)\s+(?:переключатель|флажок|чекбокс|checkbox|toggle)\s+(.+)$", re.I)
_UI_EXPAND = re.compile(
    r"^(раскрой|разверни|открой|сверни|закрой|expand|collapse)\s+"
    r"(?:меню|список|раздел|дерево|папку|menu|list|section|tree)\s+(.+)$", re.I)
_JARVIS_VOICE = re.compile(
    r"^(включи|запусти|активируй|отключи|выключи|останови|enable|disable|turn\s+on|turn\s+off)\s+"
    r"(?:голос(?:овое\s+управление)?|голосовое|микрофон|voice(?:\s+control)?|microphone)"
    r"(?:\s+(?:(?:в|во|in)\s+)?jarvis(?:ai)?)?$|"
    r"^(enable|disable|turn\s+on|turn\s+off)\s+jarvis(?:ai)?\s+voice(?:\s+control)?$", re.I)
_JARVIS_NAV = re.compile(
    r"^(?:открой|перейди\s+(?:в|на)|покажи|open|go\s+to|show)\s+(?:раздел\s+|вкладку\s+|page\s+)?"
    r"(главн\w*|домой|home|команд(?:ы|ный\s+чат)?|чат\s+jarvis|jarvis\s+чат|jarvis|"
    r"общение(?:\s+с\s+ии)?|ии-чат|ai\s+chat|llm|чат|chat|settings|настройк\w*)"
    r"(?:\s+(?:в|в\s+приложении|in)\s+)?\s*(?:jarvis(?:ai)?)?$", re.I)
_JARVIS_WINDOW = re.compile(r"^(сверни|minimize)\s+jarvis(?:ai)?$|^(покажи|разверни|восстанови|show|maximize|restore)\s+jarvis(?:ai)?$", re.I)


from jarvisai.agent.nlu.windowcmd import parse_window_command  # noqa: E402

_WINDOW_VERB_COMMA = re.compile(
    r"(?i)\b(сверни|свернуть|разверни|развернуть|восстанови|переключись|закрой|покажи|minimize|maximize|restore|focus)"
    r"\s*,+\s*(?:(?:пожалуйста|please)\s*,*\s*)?")


def _direct_command(text: str) -> Intent | None:
    """Детерминированные команды, где ошибка классификатора особенно неприятна."""
    if page := parse_page_command(text, detect_lang(text)):
        return page
    interactive = parse_interaction(text)
    if interactive is not None and interactive.name != "browser.unknown_browser":
        return interactive
    integration = parse_integration_command(text)
    if integration:
        return integration
    clean = light(text)
    # ASR sometimes inserts a pause comma between an imperative and its object.
    clean = re.sub(
        r"(?i)\b(открой|открыть|запусти|запустить|включи|включить|open|launch|start|run)\s*,+\s*",
        r"\1 ", clean,
    )
    low = normalize(clean)
    first = low.split(maxsplit=1)[0] if low else ""
    ru_leads = {"открой", "открыть", "запусти", "запустить", "включи", "включить", "введи", "впиши",
                "напиши", "набери", "вставь", "поищи", "ищи", "создай", "сделай", "закрой", "закрыть", "верни", "восстанови",
                "обнови", "перезагрузи", "назад", "вперед", "вперед", "увеличь", "приблизь", "уменьши", "отдалить",
                "сбрось", "в", "поиск", "нажми", "кликни", "активируй", "выбери", "заполни",
                "переключи", "посмотри", "проанализируй", "покажи", "перейди", "сверни", "разверни"}
    en_leads = {"open", "launch", "start", "run", "type", "write", "enter", "new", "close", "reopen",
                "refresh", "reload", "back", "forward", "zoom", "reset", "click", "press", "activate",
                "select", "choose", "fill", "inspect", "analyze", "show", "go", "minimize", "maximize"}
    direct_lang = "ru" if first in ru_leads else "en" if first in en_leads else detect_lang(clean)
    # Absolute paths must be routed BEFORE website/app/media matching. A folder may
    # contain words such as 'youtube' which are not a request to open that site.
    by_path = parse_path_command(clean)
    if by_path is not None:
        return Intent("files.open_path", {"path": by_path.path, "mode": by_path.mode}, 1.0, direct_lang, clean)
    # «открой заметки в вижуал студио код»: файл + текстовый редактор. Редактор должен быть уверенно распознан,
    # иначе фраза идёт обычным путём («открой youtube в chrome» — это сайт, а не файл).
    opened = parse_open_with(clean)
    if opened is not None:
        slots_out: dict = {"app": opened.editor}
        if not opened.file_missing:
            slots_out.update({"file_name": opened.file_name, "file_stem": opened.file_stem,
                              "explicit_extension": opened.explicit_extension})
        return Intent("files.open_with", slots_out, 0.97, direct_lang, clean)
    if interactive is not None:
        return interactive
    if re.fullmatch(r"(?:открой|откройте|открыть)\s+папку\s+.+|open\s+(?:the\s+)?folder\s+.+", clean, re.I):
        return Intent("files.open_folder", slots.extract("files.open_folder", clean), 1.0, direct_lang, clean)
    if not _JARVIS_WINDOW.match(clean):
        window_intent = parse_window_command(clean, detect_lang(clean) if direct_lang == "en" and not clean.isascii() else direct_lang)
        if window_intent is not None:
            return window_intent
    # Explicit file creation is routed deterministically so filenames, extensions and file
    # content are not lost to the statistical classifier or mistaken for a folder command.
    if _FILE_CREATE_START.match(clean):
        # Keep the original body so multiline file content is not flattened by light().
        raw_start = re.search(CREATE_RE.pattern + r".*$", text, re.I | re.S)
        file_source = text[raw_start.start():] if raw_start else clean
        return Intent("files.create_file", slots.extract("files.create_file", file_source),
                      1.0, direct_lang, clean)
    # Time and weather are explicit information questions. Route them before the statistical
    # classifier so words such as «сколько» can never turn a clock question into PC specs.
    question = clean.strip().rstrip(" ?!.;,")
    if _TIME_QUESTION.fullmatch(question):
        return Intent("system.time", {}, 1.0, direct_lang, clean)
    weather_match = _WEATHER_RU.fullmatch(question) or _WEATHER_EN.fullmatch(question)
    if weather_match:
        location = next((g for g in weather_match.groups() if g), "").strip().strip('"\'«»“”')
        return Intent("web.weather", {"location": location}, 1.0, direct_lang, clean)
    # Собственный интерфейс JarvisAI управляется через безопасный внутренний API,
    # а не через координаты или автоматизацию самого процесса.
    if _JARVIS_COMMAND_CHAT.fullmatch(str(text or "").strip()):
        return Intent("jarvis.ui.navigate", {"page": "jarvis"}, 1.0, direct_lang, clean)
    m = _JARVIS_NAV.fullmatch(clean) or _JARVIS_NAV_INFIX.fullmatch(clean)
    if m:
        raw_target = str(m.group(1) or "").casefold()
        target = normalize(m.group(1))
        page = ("home" if target.startswith(("главн", "домой", "home")) else
                "jarvis" if ("jarvis" in raw_target or target.startswith("команд")) else
                "chat" if target.startswith(("общение", "ии-чат", "ai chat", "llm", "чат", "chat")) else
                "settings")
        return Intent("jarvis.ui.navigate", {"page": page}, 1.0, direct_lang, clean)
    m = _JARVIS_WINDOW.fullmatch(clean)
    if m:
        action_text = normalize(next((g for g in m.groups() if g), ""))
        action = ("minimize" if action_text in {"сверни", "minimize"} else
                  "maximize" if action_text in {"разверни", "maximize"} else
                  "restore" if action_text in {"восстанови", "restore"} else "show")
        return Intent("jarvis.ui.window", {"action": action}, 1.0, direct_lang, clean)
    # Explicit window-management phrases bypass the statistical classifier. This
    # prevents «сверни все окна» from being routed to an unrelated generic action.
    if re.fullmatch(r"(?:сверни|свернуть|скрой|скрыть|убери)\s+(?:мне\s+)?(?:все\s+)?окна|"
                    r"покажи\s+рабочий\s+стол|(?:minimize|hide)\s+(?:all\s+)?windows|show\s+desktop", clean, re.I):
        return Intent("window.minimize_all", {}, 1.0, direct_lang, clean)
    tile = _WINDOW_TILE.fullmatch(clean)
    if tile:
        name, side = (tile[1], tile[2]) if tile[1] is not None else (tile[3], tile[4])
        app = name.strip(' "«»')
        action = "window.tile_left" if side.casefold() in {"слева", "на левую половину", "left"} else "window.tile_right"
        return Intent(action, {"app": app}, 1.0, direct_lang, clean)
    scope = _UI_WINDOW.search(clean)
    target_slots = {"window": scope[1].strip(' "«»')} if scope else {}
    ui_text = clean[:scope.start()] if scope else clean
    check = _UI_FIND.fullmatch(ui_text)
    if check:
        present = not re.search(r"\b(?:исчез(?:ла|ло)?|no)\b", ui_text[:check.start(1)], re.I)
        return Intent("ui.find", {"element": check[1].strip(' "«»'), "present": present, **target_slots},
                      1.0, direct_lang, clean)
    action = _UI_FOCUS.fullmatch(ui_text)
    if action:
        return Intent("ui.focus", {"element": action[1].strip(' "«»'), **target_slots}, 1.0, direct_lang, clean)
    action = _UI_SCROLL.fullmatch(ui_text)
    if action:
        direction = {"вверх": "up", "вниз": "down", "влево": "left", "вправо": "right"}
        word = action[2].casefold()
        return Intent("ui.scroll", {"element": action[1].strip(' "«»'), "direction": direction.get(word, word),
                                    **target_slots}, 1.0, direct_lang, clean)
    if _UI_INSPECT.fullmatch(clean):
        return Intent("ui.inspect", {}, 1.0, direct_lang, clean)
    m = _UI_INSPECT_TARGET.fullmatch(clean)
    if m:
        target = (m.group(1) or m.group(2) or m.group(3) or "").strip()
        if target:
            return Intent("ui.inspect", {"window": target}, 1.0, direct_lang, clean)
    key_command = _KEY_COMMAND.match(clean)
    if key_command:
        keys = slots.extract("keyboard.press", "press " + clean[key_command.end():])
        if keys:
            return Intent("keyboard.press", keys, 1.0, direct_lang, clean)
    if _MOUSE_COMMAND.fullmatch(clean):
        return Intent("mouse.click", slots.extract("mouse.click", clean), 1.0, direct_lang, clean)
    m = _UI_INVOKE.fullmatch(clean)
    if m:
        type_map = {"кнопку": "button", "кнопка": "button", "кнопке": "button",
                    "элемент": "", "элемент интерфейса": "", "пункт меню": "menuitem",
                    "вкладку": "tabitem", "вкладке": "tabitem", "button": "button",
                    "element": "", "menu item": "menuitem", "tab": "tabitem"}
        spoken_type = normalize(m.group(1) or "")
        # Without an explicit type, search all accessible control types. In Qt/UWP apps
        # a navigation item may be exposed as Button, TabItem, or MenuItem depending on toolkit.
        control_type = type_map.get(spoken_type, "")
        return Intent("ui.click", {"control_type": control_type,
                                    "element": m.group(2).strip(' "«»'), "window": (m.group(3) or "").strip(' "«»')},
                      1.0, direct_lang, clean)
    m = _UI_SET_VALUE.fullmatch(ui_text)
    if m:
        if m.group(1) is not None:
            value, element = m.group(1), m.group(2)
        elif m.group(3) is not None:
            element, value = m.group(3), m.group(4)
        else:
            value, element = m.group(5), m.group(6)
        return Intent("ui.set_value", {"element": element.strip(), "text": value.strip(), **target_slots},
                      1.0, direct_lang, clean)
    m = _UI_SELECT.fullmatch(ui_text)
    if m:
        return Intent("ui.select", {"value": m.group(1).strip(), "element": m.group(2).strip(), **target_slots},
                      1.0, direct_lang, clean)
    m = _UI_TOGGLE.fullmatch(ui_text)
    if m:
        action_word = normalize(m.group(1))
        state = "on" if action_word in {"включи", "enable", "turn on"} else "off"
        return Intent("ui.toggle", {"state": state, "element": m.group(2).strip(), **target_slots},
                      1.0, direct_lang, clean)
    m = _UI_EXPAND.fullmatch(ui_text)
    if m:
        action_word = normalize(m.group(1))
        expanded = action_word not in {"сверни", "закрой", "collapse"}
        return Intent("ui.expand", {"element": m.group(2).strip(), "expanded": expanded, **target_slots},
                      1.0, direct_lang, clean)
    m = _JARVIS_VOICE.fullmatch(clean)
    if m:
        action_word = normalize(next(group for group in m.groups() if group is not None))
        enabled = action_word in {"включи", "запусти", "активируй", "enable", "turn on"}
        return Intent("jarvis.ui.voice", {"enabled": enabled}, 1.0, direct_lang, clean)
    # Browser tab/navigation commands must be checked before generic «open <target>».
    for pattern, intent in _BROWSER_SHORTCUTS:
        if pattern.fullmatch(clean):
            return Intent(intent, {}, 1.0, direct_lang, clean)
    # Resolve installed-app aliases before generic website routing. An explicit
    # admin suffix is preserved as a separate boolean; it is never shell text.
    m = re.match(r"^(?:открой|открыть|запусти|запустить|включи|включить|open|launch|start|run)\s+(.+)$", clean, re.I)
    if m:
        target, elevated = slots.split_admin_suffix(m.group(1).strip().strip('\\\"\'«»“”'))
        app = slots.resolve_app(target)
        if app in slots.APPS:
            return Intent("app.open", {"app": app, **({"elevated": True} if elevated else {})},
                          1.0, direct_lang, clean)
    # A spoken hostname is a website, not an application name.
    m = re.match(r"^(?:открой|открыть|запусти|запустить|перейди\s+на|зайди\s+на|open|launch|go\s+to)\s+(.+)$", clean, re.I)
    if m:
        target = m.group(1).strip().strip('\"\'«»“”')
        explicit_site = re.match(r"^(?:сайт|ссылку|website|web\s*site|site)\s+(.+)$", target, re.I)
        if explicit_site:
            target = explicit_site.group(1).strip()
            if qualified := parse_interaction("открой " + target if direct_lang == "ru" else "open " + target):
                if qualified.name in {"browser.open_url", "browser.unknown_site", "browser.unknown_browser"}:
                    return qualified
            url = slots.site_url(target)
            return Intent("web.open_site", {"url": url} if url else {"site_name": target},
                          1.0, direct_lang, clean)
        else:
            from jarvisai.web_address import browser_url
            if url := browser_url(target.strip("<>\"'«»")):
                return Intent("web.open_site", {"url": url}, 1.0, direct_lang, clean)
    # Known application aliases take priority (e.g. plain «Яндекс» means the installed
    # Yandex Browser), while other bare site names such as «reddit» open as websites.
    m = re.match(r"^(?:открой|открыть|запусти|запустить|включи|включить|open|launch|start|run)\s+(.+)$", clean, re.I)
    if m:
        target = m.group(1).strip()
        app = slots.resolve_app(target)
        if app in slots.APPS:
            return Intent("app.open", {"app": app}, 1.0, direct_lang, clean)
        known_site = slots._site_in(target)
        if known_site:
            return Intent("web.open_site", {"url": slots.SITES[known_site][0], "site": known_site},
                          1.0, direct_lang, clean)
    m = _BROWSER_SEARCH.search(clean)
    if m:
        raw = next((part for part in m.groups() if part), "").strip().strip('"\'«»“”')
        if raw:
            return Intent("browser.search", {"query": raw}, 1.0, direct_lang, clean)
    m = _BROWSER_ADDRESS_REVERSED.search(clean)
    if m:
        raw = next((part for part in m.groups() if part), "").strip().strip('"\'«»“”')
        if raw:
            return Intent("browser.address", {"text": raw, "submit": False}, 1.0, direct_lang, clean)
    m = _BROWSER_ADDRESS.search(clean)
    if m:
        raw = m.group(1).strip().strip('"\'«»“”')
        submit = bool(_BROWSER_SUBMIT.search(raw))
        if submit:
            raw = _BROWSER_SUBMIT.sub("", raw).strip()
        if raw:
            return Intent("browser.address", {"text": raw, "submit": submit}, 1.0, direct_lang, clean)
    m = _BROWSER_ADDRESS_ALT.search(clean)
    if m:
        raw = (m.group(1) or m.group(2) or "").strip().strip('"\'«»“”')
        submit = bool(_BROWSER_SUBMIT.search(raw))
        if submit:
            raw = _BROWSER_SUBMIT.sub("", raw).strip()
        if raw:
            return Intent("browser.address", {"text": raw, "submit": submit}, 1.0, direct_lang, clean)
    return None


def _site_or_app(name: str, found: dict) -> tuple[str, dict]:
    """"Open the browser" is lexically close to "open <site>": the classifier can pick web.open_site.
    If the target is a known application alias (and not a URL/site) it is an application launch."""
    if name != "web.open_site" or found.get("url"):
        return name, found
    target = found.get("site_name")
    if target:
        app = slots.resolve_app(str(target))
        if app in slots.APPS:
            return "app.open", {"app": app}
    return name, found


class NLU:
    def __init__(self, classifier: IntentClassifier | None = None) -> None:
        self._clf = classifier or IntentClassifier.load()

    def predict(self, text: str) -> Prediction:
        return self._clf.predict(normalize(text))

    def parse_clause(self, text: str, lang: str | None = None) -> Intent:
        """Одна клауза → намерение. Командный скелет предварительно чинится (``understanding.repair``): «создай фал»
        → «создай файл». Аргументы пользователя (имена, пути, числа, текст файла) при этом не меняются."""
        from jarvisai.agent.task_phrases import task_intent
        if special := task_intent(text, lang or detect_lang(text)):
            return special
        source = str(text or "")
        repaired = repair_command(source.strip())
        intent = self._parse_clause(source if not repaired.changed else repaired.text, lang)
        if repaired.changed:
            from dataclasses import replace
            intent = replace(intent, repairs=tuple(f"{e.kind}:{e.old}->{e.new}" for e in repaired.edits))
        return intent

    def _parse_clause(self, text: str, lang: str | None = None) -> Intent:
        raw_input = str(text or "")
        if local := parse_local_command(text, lang):
            return local
        raw_text = raw_input.strip()
        # Keep exact path case, backslashes and spaces; skip ASR word correction.
        by_path = parse_path_command(light(raw_text))
        if by_path is not None:
            return Intent("files.open_path", {"path": by_path.path, "mode": by_path.mode},
                          1.0, lang or detect_lang(raw_text), raw_text)
        # Preserve the exact file body (including a final newline) for explicit file
        # creation commands. The normal speech normalizer intentionally trims/joins it.
        if _FILE_CREATE_START.match(light(raw_text)):
            direct = _direct_command(raw_input.lstrip())
            if direct is not None:
                return direct
        speech_text = normalize_spoken_utterance(raw_text)
        text = light(speech_text)
        language = lang or detect_lang(text)
        # A negative imperative must never become a positive action through fuzzy NLU.
        # Return UNKNOWN so Core asks the user to rephrase instead of executing it.
        if _NEGATED_ACTION.match(normalize_spoken_utterance(text)):
            return Intent(UNKNOWN, {}, 1.0, language, text)
        if desktop := parse_desktop_phrase(text, language):
            return desktop
        # Keep the original phrase for first-party UI navigation: generic token cleanup
        # intentionally removes filler words such as the product name "Jarvis".
        explicit = _direct_command(raw_text)
        if explicit:
            return explicit
        if raw_text != text:
            explicit = _direct_command(text)
            if explicit:
                return explicit
        direct = _basic_question(text)
        if direct:
            return Intent(direct, {}, 1.0, language, text)
        # Имена файлов часто состоят из английских слов/расширений даже в русской команде.
        # Для явной команды поиска файла не даём общему классификатору увести её в web.search/chat.
        if _is_file_search(text):
            found = slots.extract("files.find", text)
            return Intent("files.find", found, 1.0, language, text)
        if re.match(r"look\s+up\s+", text, re.I) and normalize(text) not in {
            "look up this app", "look up this application", "look up this program",
        }:
            found = slots.extract("web.search", text)
            if found.get("query"):
                return Intent("web.search", found, 1.0, "en", text)
        pred = self.predict(text)
        name = pred.label if pred.confidence >= MIN_CONF else UNKNOWN
        found = slots.extract(name, text)
        name, found = _site_or_app(name, found)
        return Intent(name, found, pred.confidence, language, text)

    def clauses(self, text: str) -> list[str]:
        parts: list[str] = []
        # ASR/пунктуация: «сверни, пожалуйста, телеграм» — одна команда, а не три клаузы.
        joined = _WINDOW_VERB_COMMA.sub(r"\1 ", light(text))
        for strong in _STRONG.split(joined):
            parts.extend(self._weak_split(strong))
        return [p for p in parts if p]

    def _weak_split(self, part: str) -> list[str]:
        for m in _WEAK.finditer(part):
            left, right = part[:m.start()].strip(), part[m.end():].strip()
            if len(left) < 3 or len(right) < 3:
                continue
            pl, pr = self.predict(left), self.predict(right)
            if (min(pl.confidence, pr.confidence) >= SPLIT_CONF
                    and pl.label not in _NO_SPLIT and pr.label not in _NO_SPLIT
                    and not pl.label.startswith("meta.") and not pr.label.startswith("meta.")):
                return [left] + self._weak_split(right)
        return [part]

    @staticmethod
    def _is_action_candidate(intent: Intent) -> bool:
        # Tail recovery is intentionally limited to commands with no free-form text
        # argument. Otherwise a legitimate query/file/name ending in ``mom`` or
        # another interruption-like word could be truncated.
        safe_intents = {
            "app.open", "app.close", "window.minimize_all", "window.minimize",
            "window.maximize", "window.restore", "window.close", "jarvis.ui.window",
            "browser.close_window", "browser.close_tab", "browser.new_tab", "browser.reopen_tab",
            "browser.refresh", "browser.back", "browser.forward", "browser.zoom_in",
            "browser.zoom_out", "browser.zoom_reset", "system.time", "system.screenshot",
        }
        return intent.name in safe_intents and intent.confidence >= 0.72

    def _trim_trailing_background(self, text: str, lang: str) -> str:
        """Remove a clearly unrelated trailing interruption only after a complete command.

        This is deliberately conservative: a prefix must already resolve to a high-confidence
        actionable intent, and the tail must begin with a known interruption marker. We never
        trim arbitrary words from a search query, filename, URL or command slot.
        """
        pattern = re.compile(
            r"(?i)(?:[,;.!?]\s+|\s+)(?P<tail>(?:"
            r"да\s+что|да\s+мам(?:а|е|у|ой|ы)?|а\s+мам(?:а|е|у|ой|ы)?|"
            r"и\s+мам(?:а|е|у|ой|ы)?|мам(?:а|е|у|ой|ы)|пап(?:а|е|у|ой|ы)|"
            r"ну\s+что|слушай|кстати|короче|пожалуйста|плиз|"
            r"uh+|um+|erm|hmm|well|yeah|yep|my\s+mom|my\s+mum|mom|mum|dad|sorry|wait|"
            r"by\s+the\s+way)\b.*)$"
        )
        match = pattern.search(text)
        if not match:
            return text
        prefix = text[:match.start("tail")].rstrip(" ,;.!?")
        if not prefix:
            return text
        candidate = self.parse_clause(prefix, lang)
        if self._is_action_candidate(candidate):
            return prefix
        return text

    def parse(self, text: str) -> list[Intent]:
        """Phrase → ordered intents, with conservative recovery of spoken disfluencies.

        The raw utterance remains in Jarvis Core's conversation context. This method works
        on a cleaned copy so repeated syllables, fillers and obvious background tails do not
        prevent an otherwise complete command from reaching the deterministic Core.
        """
        raw_input = str(text or "")
        if local := parse_local_command(raw_input):
            return [local]
        raw = raw_input.strip()
        lang = detect_lang(raw)
        if page := parse_page_command(raw, lang):
            return [page]
        prepared = normalize_desktop_request(normalize_spoken_utterance(raw))
        if not _STRONG.search(prepared):
            if pair := parse_window_pair(prepared, lang):
                return pair
            if desktop := parse_desktop_phrase(prepared, lang):
                return [desktop]
        # «сверни, пожалуйста, телеграм»: вежливое слово после глагола окна не должно отрезать цель.
        prepared = _WINDOW_VERB_COMMA.sub(r"\1 ", prepared)
        prepared = self._trim_trailing_background(prepared, lang)
        # Full Windows paths must not be split at commas, 'and' or other words in filenames.
        if parse_path_command(light(raw)) is not None:
            return [self.parse_clause(raw, lang)]
        # File bodies may be multiline. Route these utterances before clause splitting,
        # because the generic speech normalizer intentionally collapses whitespace.
        if _FILE_CREATE_START.match(light(prepared)):
            return [self.parse_clause(raw_input.lstrip(), lang)]
        goal = _AGENT_GOAL.fullmatch(light(prepared))
        if goal:
            return [Intent("agent.run", {"goal": next(g for g in goal.groups() if g)}, 1.0, lang, raw)]
        # Media transport commands must precede generic "play video <query>" rules:
        # "поставь видео на паузу" is not a YouTube search for "на паузу".
        interactive = parse_interaction(raw) or parse_interaction(prepared)
        if interactive:
            if interactive.name == "browser.unknown_browser" and parse_open_with(raw):
                return [self.parse_clause(raw, lang)]
            return [interactive]
        from jarvisai.agent.task_phrases import task_intent
        if not _STRONG.search(prepared) and (special := task_intent(prepared, lang)):
            return [special]
        integration = parse_integration_command(raw) or parse_integration_command(prepared)
        if integration:
            return [integration]
        # `light()` removes the product name as a filler token; preserve it for the
        # explicit "open Jarvis chat" navigation variants before clause splitting.
        if _JARVIS_COMMAND_CHAT.fullmatch(prepared):
            direct = _direct_command(prepared)
            if direct is not None:
                return [direct]
        check = _direct_command(prepared) if _UI_FIND.match(light(prepared)) else None
        if check is not None and check.name == "ui.find" and not _STRONG.search(prepared):
            return [check]
        return [self.parse_clause(c, lang) for c in self.clauses(prepared)]


@lru_cache(maxsize=1)
def default_nlu() -> NLU:
    return NLU()
