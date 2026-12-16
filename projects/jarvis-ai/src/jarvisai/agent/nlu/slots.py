"""Извлечение слотов правилами и словарями. Работает по «светлому» тексту (регистр сохранён)."""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Any

from jarvisai.agent.nlu.normalize import parse_number

_I = re.I
OPEN_V = r"(?:открой|открыть|запусти|запустить|включи|включить|стартани|загрузи|open|launch|start|run|bring\s+up|fire\s+up)"
CLOSE_V = r"(?:закрой|закрыть|заверши|завершить|выключи|убери|close|quit|exit|kill|shut)"

APPS: dict[str, tuple[str, ...]] = {
    "browser": ("браузер", "browser", "web browser", "интернет"),
    # «Яндекс» без слова «сайт» трактуем как установленный Яндекс Браузер.
    # Для сайта пользователь может сказать «открой сайт Яндекс» или «открой ya.ru».
    "yandex_browser": ("яндекс", "яндекс браузер", "яндекс браузерр", "yandex", "yandex browser", "браузер яндекс"),
    "chrome": ("гугл хром", "google chrome", "хром", "chrome"),
    "firefox": ("фаерфокс", "файрфокс", "мозилла", "firefox"),
    "edge": ("microsoft edge", "эдж", "edge"),
    "explorer": ("проводник", "файловый менеджер", "file explorer", "explorer"),
    "calculator": ("калькулятор", "calculator", "calc"),
    "notepad": ("блокнот", "notepad"),
    "paint": ("пейнт", "paint"),
    "cmd": ("cmd", "cmd exe", "командную строку", "командная строка", "командной строке",
            "командную строку windows", "command prompt", "command line"),
    "powershell": ("powershell", "powershell 7", "pwsh", "powershell exe", "power shell", "пауэршелл", "паурсшелл",
                   "павершелл", "пауэр шелл", "windows powershell"),
    "terminal": ("терминал", "terminal", "windows terminal", "виндовс терминал"),
    "taskmgr": ("диспетчер задач", "task manager"),
    "discord": ("дискорд", "discord"),
    "chatgpt": ("chatgpt", "chatgpt desktop", "chatgpt app", "chat gpt", "chat gpt desktop",
                "чат джипити", "чатгпт", "чат gpt", "чат джпт"),
    "claude": ("claude", "claude desktop", "claude ai", "anthropic claude", "клод", "клауд", "клод десктоп", "клауд аи"),
    "happ": ("happ", "happ app", "happ proxy", "happ vpn", "хапп", "хэпп", "хап", "хэп"),
    "cloudflare": ("cloudflare", "cloudflare warp", "cloudflair", "cloudeflare", "cloud flaire",
                   "клаудфлер", "клаудфлеер", "клаудфлэр", "клоудфлер", "клауд флер", "клоуд флер",
                   "cloudflare warp app", "warp", "ворп"),
    "telegram": ("телеграмм", "телеграм", "telegram"),
    "spotify": ("спотифай", "споти фай", "spotify", "spotify app"),
    "yandex_music": ("яндекс музыка", "яндекс музыку", "яндекс мьюзик", "яндекс мюзик",
                     "yandex music", "yandex music app", "музыка яндекса", "музыку", "музыка", "music"),
    "steam": ("стим", "с тим", "стиим", "стимм", "steam"),
    "word": ("ворд", "word"),
    "excel": ("эксель", "excel"),
    "powerpoint": ("повер поинт", "powerpoint"),
    "vscode": ("visual studio code", "vs code", "вс код", "vscode"),
    "notepadpp": ("notepad++", "notepad plus plus", "ноутпад плюс плюс", "нотпад плюс плюс", "блокнот плюс плюс"),
    "sublime": ("sublime text", "sublime", "саблайм текст", "саблайм"),
    "pycharm": ("pycharm", "пайчарм", "пучарм", "пай чарм"),
    "obs": ("obs", "obs studio"),
    "photoshop": ("фотошоп", "адоб фотошоп", "adobe photoshop", "photoshop"),
    "minecraft": ("майнкрафт", "minecraft", "minecraft for windows", "майнкрафт для windows"),
    "minecraft_launcher": ("майнкрафт лаунчер", "майнкрафт лаунчэр", "minecraft launcher",
                           "launcher minecraft", "лаунчер майнкрафт", "minecraft launcher"),
    "blender": ("блендер", "blender"),
    "zoom": ("зум", "zoom"),
    "skype": ("скайп", "skype"),
    "whatsapp": ("ватсап", "whatsapp"),
    "slack": ("слак", "slack"),
    "max": ("max", "макс", "мессенджер макс", "макс мессенджер"),
    "teams": ("microsoft teams", "teams", "тимс", "тимз"),
    "epicgames": ("epic games", "эпик геймс", "эпик геймс лаунчер"),
    "notion": ("notion", "ноушн"),
    "figma": ("figma", "фигма"),
    "battlenet": ("battle.net", "батл нет", "близзард"),
    "riot": ("riot client", "riot", "райот клиент"),
    "opera": ("opera", "опера"),
    "brave": ("brave", "браве"),
    "vivaldi": ("vivaldi", "вивальди"),
    "rockstar": ("rockstar launcher", "rockstar games launcher", "рокстар лаунчер"),
    "ea": ("ea app", "ea games", "ea", "еа апп"),
}
SITES: dict[str, tuple[str, tuple[str, ...]]] = {
    "ivi": ("https://www.ivi.ru", ("ivi", "иви", "ivi.ru")),
    "youtube": ("https://www.youtube.com", ("youtube", "ютуб", "ютьюб", "ютубе")),
    "google": ("https://www.google.com", ("google", "гугл")),
    "github": ("https://github.com", ("github", "гитхаб")),
    "vk": ("https://vk.com", ("вконтакте", "vk", "вк")),
    "wikipedia": ("https://www.wikipedia.org", ("wikipedia", "википедия", "википедию")),
    "yandex": ("https://ya.ru", ("yandex", "яндекс")),
    "twitch": ("https://www.twitch.tv", ("twitch", "твич")),
    "reddit": ("https://www.reddit.com", ("reddit", "реддит")),
    "stackoverflow": ("https://stackoverflow.com", ("stackoverflow", "stack overflow", "стек оверфлоу")),
    "openai": ("https://openai.com", ("openai", "open ai", "опенэйай")),
    "chatgpt": ("https://chatgpt.com", ("chatgpt", "chat gpt", "чат джипити", "чатгпт")),
    "roblox": ("https://www.roblox.com", ("roblox", "роблокс")),
    "amazon": ("https://www.amazon.com", ("amazon", "амазон")),
    "notion": ("https://www.notion.so", ("notion", "ноушн")),
    "figma": ("https://www.figma.com", ("figma", "фигма")),
    "discord": ("https://discord.com", ("discord", "дискорд")),
    "spotify": ("https://open.spotify.com", ("spotify", "спотифай")),
    "mail": ("https://mail.google.com", ("gmail", "гмейл", "почта gmail")),
    "outlook": ("https://outlook.live.com", ("outlook", "аутлук")),
    "x": ("https://x.com", ("twitter", "твиттер")),
    "ozon": ("https://www.ozon.ru", ("ozon", "озон")),
    "wildberries": ("https://www.wildberries.ru", ("wildberries", "вайлдберриз", "вб")),
    "amazon": ("https://www.amazon.com", ("amazon", "амазон")),
}
LOCATIONS: dict[str, tuple[str, ...]] = {
    "desktop": ("рабочем столе", "рабочий стол", "рабочего стола", "desktop"),
    "documents": ("документах", "документы", "документов", "documents"),
    "downloads": ("загрузках", "загрузки", "загрузок", "downloads"),
    "pictures": ("изображениях", "изображения", "картинках", "картинки", "pictures"),
    "music": ("музыке", "музыка", "музыку", "music"),
    "videos": ("видео", "videos"),
}
SETTINGS: dict[str, tuple[str, ...]] = {
    "sound": ("звук", "sound", "audio"), "network": ("сеть", "сети", "интернет", "wifi", "wi-fi", "вай-фай", "network"),
    "bluetooth": ("bluetooth", "блютуз"), "display": ("экран", "дисплей", "display", "screen"),
    "update": ("обновлени", "update"), "apps": ("приложени", "apps"), "power": ("батаре", "питани", "battery", "power"),
    "printers": ("принтер", "printer"), "language": ("язык", "language"), "personalization": ("персонализ", "personali"),
    "privacy": ("конфиденциальн", "privacy"),
}
KEYS = {"энтер": "enter", "ввод": "enter", "enter": "enter", "эскейп": "esc", "esc": "esc", "escape": "esc",
        "таб": "tab", "tab": "tab", "пробел": "space", "space": "space", "контрол": "ctrl", "ctrl": "ctrl",
        "control": "ctrl", "альт": "alt", "alt": "alt", "шифт": "shift", "shift": "shift", "виндовс": "win",
        "win": "win", "windows": "win", "delete": "delete", "удалить": "delete", "backspace": "backspace",
        "бэкспейс": "backspace", "вверх": "up", "вниз": "down", "влево": "left", "вправо": "right",
        "up": "up", "down": "down", "left": "left", "right": "right", "home": "home", "end": "end",
        "с": "c", "си": "c", "ви": "v", "в": "v", "икс": "x", "х": "x", "зет": "z", "эс": "s", "эй": "a", "а": "a",
        "шифт": "shift", "шфт": "shift", "плюс": "plus", "минус": "minus", "тэ": "t", "т": "t",
        "эл": "l", "эн": "n", "эр": "r", "дэ": "d", "ди": "d", "эф": "f", "кью": "q",
        "дабл-ю": "w", "даблю": "w", "джи": "g", "эм": "m", "пэ": "p", "кей": "k",
        "pageup": "pageup", "pagedown": "pagedown"}
KEY_PHRASES = {"копировать": ["ctrl", "c"], "вставить": ["ctrl", "v"], "вырезать": ["ctrl", "x"],
               "отменить": ["ctrl", "z"], "сохранить": ["ctrl", "s"], "выделить все": ["ctrl", "a"],
               "copy": ["ctrl", "c"], "paste": ["ctrl", "v"], "undo": ["ctrl", "z"], "save": ["ctrl", "s"],
               "select all": ["ctrl", "a"]}
PRONOUNS = {"его", "ее", "эту", "это", "эту программу", "это приложение", "текущее", "текущую", "текущее окно",
            "это окно", "активное окно", "it", "this", "that", "this app", "this program", "the current window",
            "current window", "this window", "the active window", "active window", "current", "this application"}
_NOISE_WORDS = re.compile(r"\b(?:приложение|приложения|программу|программа|прогу|app|application|program|the|my|мне|"
                          r"для|пожалуйста|please|окно|window)\b", _I)


def _clean(s: str) -> str:
    return " ".join(s.strip(" .,!?;:\"'«»").split())


def _unquote(s: str) -> str:
    return _clean(s.strip().strip("\"'«»“”"))


_APP_VARIANTS: dict[str, str] | None = None


def _name_variants(value: str) -> set[str]:
    """Все формы названия: каждое слово как есть и со снятым падежным окончанием."""
    from itertools import product
    from jarvisai.apps.text import ru_stem, tokens
    words = tokens(value)
    if not words or len(words) > 5:
        return set()
    return {" ".join(c) for c in product(*[{w, ru_stem(w)} for w in words])}


def _app_variant_index() -> dict[str, str]:
    global _APP_VARIANTS
    if _APP_VARIANTS is None:
        idx: dict[str, str] = {}
        for canon, names in APPS.items():
            for name in (*names, canon.replace("_", " ")):
                for v in _name_variants(name):
                    idx.setdefault(v, canon)
        _APP_VARIANTS = idx
    return _APP_VARIANTS


@lru_cache(maxsize=1)
def _display_aliases() -> dict[str, str]:
    from jarvisai.apps.known import PROCESS_HINTS, SEARCH_NAMES
    from jarvisai.apps.text import fold

    official: dict[str, str] = {}
    derived: dict[str, set[str]] = {}
    for canonical, names in SEARCH_NAMES.items():
        prefix = fold(canonical) + " "
        for name in names:
            full_name = fold(name)
            official.setdefault(full_name, canonical)
            if not full_name.startswith(prefix):
                continue
            suffix = full_name[len(prefix):]
            # Keep the exact qualifier from the registered product name, but
            # accept known alternatives for its leading app name.
            for spoken in APPS.get(canonical, ()):
                alias = fold(spoken)
                if len(alias) >= 3 and " " not in alias:
                    derived.setdefault(f"{alias} {suffix}", set()).add(canonical)
    for canonical, executables in PROCESS_HINTS.items():
        for executable in executables:
            derived.setdefault(fold(executable), set()).add(canonical)
    for name, candidates in derived.items():
        if len(candidates) == 1:
            official.setdefault(name, next(iter(candidates)))
    return official


_LEAD_PREP = re.compile(r"^(?:(?:в|во|на|к|с|со|из|по|to|into|in|on|at|for)\s+)+", _I)


def resolve_app(raw: str) -> str:
    """Псевдоним → канонический id; неизвестное имя остаётся как есть (разрешит каталог приложений).

    Понимает падежи и предлоги («в дискорде», «окно телеграма», «браузера»)."""
    from ntpath import isabs
    explicit = raw.strip().strip('"«»“”')
    if explicit.casefold().endswith(".exe") and isabs(explicit):
        return explicit
    cleaned = _clean(_NOISE_WORDS.sub(" ", raw))
    low = _LEAD_PREP.sub("", cleaned.lower()).strip()
    for canon, names in APPS.items():
        if low in names:
            return canon
    from jarvisai.apps.text import fold
    if "/" not in low and "\\" not in low:
        canonical = _display_aliases().get(fold(low))
        if canonical:
            return canonical
    index = _app_variant_index()
    for variant in sorted(_name_variants(low), key=len, reverse=True):
        if variant in index:
            return index[variant]
    return _LEAD_PREP.sub("", cleaned).strip() or cleaned


def _after_verb(verb: str, text: str) -> str | None:
    m = re.search(rf"{verb}\s+(.*)$", text, _I)
    return _clean(m.group(1)) if m and _clean(m.group(1)) else None


def _location(text: str) -> tuple[str | None, str]:
    """Находит место («на рабочем столе») и возвращает (id, текст без него)."""
    low = text.lower()
    for loc, names in LOCATIONS.items():
        for n in names:
            m = re.search(rf"\b(?:(?:на|в|in|on|at|to)\s+(?:the\s+|my\s+)?)?{re.escape(n)}\b", low)
            if m:
                return loc, _clean(text[:m.start()] + " " + text[m.end():])
    m = re.search(r"\b(?:диск|drive|disk)\s+([a-z])\b", low)
    if m:
        return f"{m.group(1).upper()}:\\", _clean(text[:m.start()] + " " + text[m.end():])
    return None, text


def _site_in(text: str) -> str | None:
    low = text.lower()
    for site, (_, names) in SITES.items():
        if any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", low) for n in names):
            return site
    return None


def site_url(site_or_url: str) -> str | None:
    value = _clean(site_or_url).strip("<>()[]{}\"'«»“”")
    key = value.casefold()
    if key in SITES:
        return SITES[key][0]
    for site, (_url, names) in SITES.items():
        if key in {alias.casefold() for alias in names}:
            return SITES[site][0]
    from jarvisai.web_address import browser_url

    if direct := browser_url(value):
        return direct
    if "://" in value or "\\" in value:
        return None
    # Accept a spoken domain such as «новости точка рф». A command name with
    # spaces elsewhere still needs to be resolved through website search.
    spoken = re.sub(r"(?<=\w)\s+(?:точка|dot)\s+(?=\w)", ".", value, flags=_I)
    if spoken != value:
        return browser_url(spoken) or None
    match = re.search(r"(?<![\w/:@-])((?:[\w-]+\.)+[^\W\d_]{2,}(?::[0-9]{1,5})?(?:[/?#]\S*)?)",
                      value, _I)
    return (browser_url(match[1].rstrip(".,!?;:")) or None) if match else None


def extract(intent: str, text: str) -> dict[str, Any]:
    """Слоты по «светлому» тексту. Правила работают по копии с ё→е (та же длина), а значения-подстроки
    берутся из оригинала — «Отчёты» остаётся «Отчёты»."""
    fn = _EXTRACTORS.get(intent)
    if fn is None:
        return {}
    m = text.replace("ё", "е").replace("Ё", "Е")
    out = fn(m)
    if m != text:
        for k, v in out.items():
            if isinstance(v, str) and k in ("name", "file_name", "content", "query", "text", "site_name"):
                i = m.find(v)
                if i >= 0:
                    out[k] = text[i:i + len(v)]
    return out


def _app_open(t: str) -> dict[str, Any]:
    rest = _after_verb(OPEN_V, t)
    if not rest:
        return {}
    rest, elevated = split_admin_suffix(rest)
    if not rest:
        return {}
    return {"app": resolve_app(rest), **({"elevated": True} if elevated else {})}


_ADMIN_SUFFIX = re.compile(
    r"\s+(?:от\s+имени\s+администратора|с\s+правами\s+администратора|от\s+админа|"
    r"с\s+правами\s+админа|as\s+administrator|with\s+administrator\s+privileges|"
    r"with\s+admin\s+rights|as\s+admin|elevated)$", re.I,
)


def split_admin_suffix(value: str) -> tuple[str, bool]:
    """Strip an explicit elevation request from an app name."""
    text = _clean(str(value or ""))
    match = _ADMIN_SUFFIX.search(text)
    if not match:
        return text, False
    return _clean(text[:match.start()]), True


def _app_close(t: str) -> dict[str, Any]:
    rest = _after_verb(CLOSE_V, t)
    if not rest or _clean(_NOISE_WORDS.sub(" ", rest)).lower() in PRONOUNS | {""}:
        return {}
    return {"app": resolve_app(rest)}


RELATIVE_WINDOWS = frozenset({
    "другое окно", "следующее окно", "предыдущее окно", "другое", "следующее", "предыдущее", "next", "previous", "other",
    "another", "next window", "previous window", "other window", "another window", "the next window",
    "the previous window", "the other window"})


def _window_switch(t: str) -> dict[str, Any]:
    t = _WINDOW_TARGET_NOISE.sub(" ", t)
    m = re.search(r"\b(?:на|в|во|to|into)\s+(.+)$", t, _I)
    if not m:
        return _window_target(t)
    if _clean(m.group(1)).lower() in RELATIVE_WINDOWS:
        return {}
    return {"app": resolve_app(m.group(1))}


_WINDOW_TARGET_NOISE = re.compile(
    r"\b(?:окно|окна|окне|окну|окном|window|пожалуйста|please|на\s+передний\s+план|на\s+весь\s+экран|"
    r"to\s+(?:the\s+)?(?:front|foreground|tray|taskbar)|в\s+(?:панель\s+задач|трей)|full\s*screen)\b", _I)
_WINDOW_VERB = re.compile(
    r"^(?:сверни\w*|свернуть|разверни\w*|развернуть|восстанов\w+|верни|закрой\w*|закрыть|минимизир\w+|максимизир\w+|"
    r"minimi[sz]e|maximi[sz]e|restore|close|переключ\w+|перейд\w+|перейти|покажи\w*|показать|focus|switch|show|go|"
    r"открой\w*|open|bring|raise|activate|брось|выведи|выдвинь|спрячь|скрой|убери|раскрой|активируй\w*|"
    r"активировать|сфокусируйся|фокус|unminimi[sz]e)\b\s*", _I)
NOT_WINDOW_OBJECT = re.compile(
    r"\b(?:вкладк\w*|tabs?|страниц\w*|page|поле|field|строк\w*|bar|панел\w*|panel|звук\w*|sound|громкост\w*|volume|"
    r"экран\w*|screen|файл\w*|files?|папк\w*|folders?|настройк\w*|settings|jarvis\w*|джарвис\w*|назад|вперед|back|forward|"
    r"последн\w+|last|закладк\w*|bookmark\w*)\b", _I)
_ALL_WORDS = re.compile(r"^(?:все|всё|all|everything)\b", _I)


def _window_target(t: str) -> dict[str, Any]:
    """Цель команды управления окном: «сверни Discord», «restore the browser window»."""
    if not _WINDOW_VERB.match(_clean(t)):
        return {}                                   # нет глагола в начале: не угадываем цель (напр. «Test window»)
    rest = _WINDOW_VERB.sub("", _clean(t), count=1)
    rest = _WINDOW_TARGET_NOISE.sub(" ", rest)
    rest = _clean(_LEAD_PREP.sub("", _clean(rest)))
    if not rest or _ALL_WORDS.match(rest) or rest.lower() in PRONOUNS or NOT_WINDOW_OBJECT.search(rest) \
            or rest.lower() in RELATIVE_WINDOWS:
        return {}
    return {"app": resolve_app(rest)}


_SEARCH = re.compile(
    r"(?:найди|найти|поищи|искать|ищи|загугли|погугли|гугли|search(?:\s+for)?|google|look\s*up|find)\s+"
    r"(?:мне\s+)?(?:(?:информацию|инфу|данные)\s+(?:о|об|про)\s+|информацию\s+|(?:в\s+интернете|в\s+сети|в\s+гугле|в\s+google|в\s+яндексе|в\s+браузере|в\s+поиске\s+браузера)\s+|"
    r"(?:on\s+the\s+(?:web|internet)|on\s+google|in\s+google|in\s+the\s+browser|in\s+browser|online)\s+|(?:information|info)\s+(?:about|on)\s+|about\s+|"
    r"(?:the\s+)?(?:web|internet)\s+(?:for|about)\s+|for\s+)*(.+)$", _I)
_TAIL = re.compile(r"\s+(?:в\s+интернете|в\s+сети|в\s+гугле|в\s+яндексе|в\s+google|in\s+google|online|on\s+the\s+(?:web|internet)|"
                   r"on\s+google|on\s+yandex)$", _I)


def _search_query(t: str) -> dict[str, Any]:
    m = _SEARCH.search(t)
    if not m:
        return {}
    q = _clean(m.group(1))
    out: dict[str, Any] = {}
    low = t.lower()
    for eng, keys in (("yandex", ("яндекс", "yandex")), ("bing", ("bing", "бинг")), ("duckduckgo", ("duckduckgo",))):
        if any(k in low for k in keys):
            out["engine"] = eng
    for _ in range(2):
        q = _TAIL.sub("", q)
    return {**out, "query": q} if q else out


def _youtube(t: str) -> dict[str, Any]:
    q = _search_query(t).get("query") or _after_verb(r"(?:найди|покажи|поищи|find|show|search)", t) or ""
    q = re.sub(r"\b(?:на|в|on|in)\s+(?:ютубе|ютуб|youtube)\b", "", q, flags=_I)
    q = re.sub(r"^(?:видео|видос|ролик[иа]?|videos?)\s*(?:(?:по|про|о|об|с|about|on|of|for)\s+)?", "", q, flags=_I)
    q = _clean(q)
    return {"query": q} if q else {}


def _site(t: str) -> dict[str, Any]:
    url = site_url(t)
    if url:
        return {"url": url}
    site = _site_in(t)
    if site:
        return {"url": SITES[site][0], "site": site}
    rest = _after_verb(r"(?:" + OPEN_V + r"|перейди\s+на|зайди\s+на|go\s+to)\s*(?:сайт|site|website)?", t)
    return {"site_name": rest} if rest else {}


def _create_folder(t: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    m = re.search(r"(?:папк[уа]|folder|directory)\s*(.*)$", t, _I)
    rest = m.group(1) if m else ""
    loc, rest = _location(rest)
    if loc:
        out["location"] = loc
    rest = re.sub(r"^(?:(?:с\s+(?:названием|именем)|под\s+(?:названием|именем)|называется|названием|named|called|"
                  r"with\s+the\s+name|with\s+name)\s+)", "", rest, flags=_I)
    name = _unquote(rest)
    if name and name.lower() not in {"на", "в", "in", "on"}:
        out["name"] = name
    if "location" not in out:
        loc2, _ = _location(t)
        if loc2:
            out["location"] = loc2
    return out



_FILE_WORKING_NAMES = (
    "рабочей папке", "рабочую папку", "текущей папке", "текущую папку",
    "рабочем каталоге", "текущем каталоге", "working folder", "current folder",
)


def _file_location_suffix(text: str) -> tuple[str | None, int | None]:
    """Find an explicit trailing destination without confusing filename extensions."""
    for loc, names in LOCATIONS.items():
        for label in sorted(names, key=len, reverse=True):
            pattern = re.compile(
                r"(?:^|\s+)(?:на|в|во|in|on|to)\s+"
                r"(?:(?:папке|папку|каталоге|каталог|the|my)\s+)?"
                + re.escape(label) + r"\s*$", _I,
            )
            match = pattern.search(text)
            if match:
                return loc, match.start()
    for label in _FILE_WORKING_NAMES:
        pattern = re.compile(
            r"(?:^|\s+)(?:в|во|in|into)\s+(?:the\s+)?" + re.escape(label) + r"\s*$", _I,
        )
        match = pattern.search(text)
        if match:
            return "working", match.start()
    return None, None


def _create_file(t: str) -> dict[str, Any]:
    """Extract a filename, optional UTF-8 text body and a known destination folder."""
    from jarvisai.understanding.filecmd import CREATE_RE, file_type_of
    lead = CREATE_RE.match(t)
    if not lead:
        return {}
    # Keep trailing newlines in file bodies; header text is trimmed separately below.
    rest = t[lead.end():].lstrip()
    file_type = file_type_of(lead.group("ftype") or "")
    location = "working"
    content = ""
    content_marker = re.search(
        r"\s+(?:с\s+(?:таким\s+)?(?:текстом|содержимым|содержанием)|"
        r"и\s+(?:запиши|напиши|добавь\s+туда)|with\s+(?:the\s+)?(?:content|text)|containing|and\s+write)"
        r"[ \t]*[:—-]?[ \t]*(?:\r?\n)?",
        rest, _I,
    )
    if content_marker:
        header = rest[:content_marker.start()].strip()
        # The marker regex already consumes the command/body separator. Keep meaningful
        # newlines (including a final newline in source code) instead of flattening them.
        content = rest[content_marker.end():].rstrip(" \t")
        if len(content) >= 2 and content[0] == content[-1] and content[0] in {'"', "'", "«", "“"}:
            content = content[1:-1]
        found_location, location_start = _file_location_suffix(content)
        if found_location is not None and location_start is not None:
            location = found_location
            content = content[:location_start].rstrip(" \t")
    else:
        header = rest

    # Destination is accepted only as an explicit trailing prepositional phrase. This
    # prevents filenames like ``documents.txt`` and body text mentioning a folder from
    # being rewritten as a destination.
    found_location, location_start = _file_location_suffix(header)
    if found_location is not None and location_start is not None:
        location = found_location
        header = header[:location_start].strip()

    header = re.sub(
        r"^(?:(?:с\s+(?:названием|именем)|под\s+(?:названием|именем)|называется|"
        r"named|called|with\s+(?:the\s+)?name)\s*)", "", header, flags=_I,
    ).strip()
    filename = header.strip()
    if len(filename) >= 2 and filename[0] == filename[-1] and filename[0] in {'"', "'", "«", "“"}:
        filename = filename[1:-1]
    filename = filename.strip().rstrip(" ,;:")
    result: dict[str, Any] = {"content": content, "location": location}
    if filename:
        result["file_name"] = filename
    if file_type:
        result["file_type"] = file_type          # «создай Python файл» → .py (только если тип назван)
    return result

def _find_file(t: str) -> dict[str, Any]:
    """Извлекает имя файла, сохраняя латинские имена и расширения без перевода/перефразирования."""
    m = re.search(
        r"(?:файл[а-я]*|files?|documents?|документ[а-я]*)\s*"
        r"(?:(?:с\s+(?:(?:английским|латинским|english)\s+)?(?:названием|именем)|называется|под\s+(?:названием|именем)|"
        r"named|called|with\s+(?:the\s+)?name)\s+)?(.+)$", t, _I
    )
    q = _unquote(m.group(1)) if m else _unquote(_search_query(t).get("query", ""))
    q = re.sub(r"^(?:мне\s+|the\s+|a\s+|an\s+)", "", q, flags=_I)
    q = re.sub(r"\s+(?:на|в|из|from|in|on)\s+(?:рабочем\s+столе|desktop|documents?|документах|"
               r"загрузках|downloads|рабочий\s+стол)$", "", q, flags=_I)
    q = _clean(q)
    return {"query": q} if q else {}


def _open_folder(t: str) -> dict[str, Any]:
    loc, rest = _location(t)
    if loc:
        return {"location": loc}
    m = re.search(r"(?:папк[уа]|folder)\s+(.+)$", t, _I)
    return {"name": _unquote(m.group(1))} if m else {}


def _settings(t: str) -> dict[str, Any]:
    low = t.lower()
    for page, keys in SETTINGS.items():
        if any(k in low for k in keys):
            return {"page": page}
    return {}


def _sysinfo(t: str) -> dict[str, Any]:
    low = t.lower()
    for what, keys in (("cpu", ("процессор", "cpu", "проц", "ядер", "поток")),
                       ("ram", ("памят", "озу", "ram", "memory")),
                       ("gpu", ("видеокарт", "gpu", "graphics")),
                       ("disk", ("диск", "disk", "storage")),
                       ("os", ("операционн", "windows", "linux", "системе"))):
        if any(k in low for k in keys):
            return {"what": what}
    return {"what": "all"}


def _screenshot(t: str) -> dict[str, Any]:
    return {"region": "window" if re.search(r"\b(?:окна|окно|window)\b", t, _I) else "screen"}


def _vol_delta(t: str) -> dict[str, Any]:
    n = parse_number(t)
    return {"amount": n} if n else {}


def _vol_set(t: str) -> dict[str, Any]:
    low = t.lower()
    if re.search(r"максимум|максимальн|full|max", low):
        return {"level": 100}
    if re.search(r"минимум|минимальн|\bmin\b", low):
        return {"level": 0}
    if re.search(r"половин|half", low):
        return {"level": 50}
    n = parse_number(t)
    return {"level": min(100, n)} if n is not None else {}


def _type_text(t: str) -> dict[str, Any]:
    m = re.search(r"(?:напечатай|набери|введи|впиши|напиши|type|write|enter|input)\s*(?:следующий\s+текст|текст|"
                  r"the\s+following\s+text|following\s+text|text)?\s*[:,-]?\s*(.*)$", t, _I)
    txt = m.group(1).strip().strip("\"'«»“”").strip() if m else ""     # знаки в конце печатаемого текста сохраняем
    return {"text": txt} if txt else {}


def _press_keys(t: str) -> dict[str, Any]:
    m = re.search(r"(?:нажми|нажать|нажмите|press|hit|push)\s+(?:клавишу\s+|кнопку\s+|key\s+|the\s+)*(.+)$", t, _I)
    if not m:
        return {}
    raw = _clean(m.group(1)).casefold()
    if raw in KEY_PHRASES:
        return {"keys": KEY_PHRASES[raw]}
    # Accept spoken and written chords: ctrl shift t, контрол шифт тэ, ctrl+t.
    raw = raw.replace("control", "ctrl").replace("контрол", "ctrl").replace("альт", "alt")
    raw = raw.replace("шифт", "shift")
    raw = re.sub(r"\bpage\s+up\b", "pageup", raw)
    raw = re.sub(r"\bpage\s+down\b", "pagedown", raw)
    tokens = [tok for tok in re.split(r"(?:\s+и\s+|\s+and\s+|[\s+,]+)", raw) if tok]
    keys: list[str] = []
    for tok in tokens:
        if tok in KEYS:
            keys.append(KEYS[tok])
        elif tok in {"ctrl", "alt", "shift", "win", "plus", "minus", "pageup", "pagedown"}:
            keys.append(tok)
        elif re.fullmatch(r"f(?:[1-9]|1[0-2])|[a-z0-9]", tok):
            keys.append(tok)
        elif tok:
            return {}
    modifiers = [key for key in keys if key in {"ctrl", "alt", "shift", "win"}]
    mains = [key for key in keys if key not in {"ctrl", "alt", "shift", "win"}]
    if not mains or len(modifiers) != len(set(modifiers)) or len(mains) > 2:
        return {}
    return {"keys": keys}


def _click(t: str) -> dict[str, Any]:
    low = t.lower()
    return {"button": "right" if re.search(r"правой|правый|right", low) else "left",
            "double": bool(re.search(r"двойной|дважды|double|twice", low))}


def _scroll(t: str) -> dict[str, Any]:
    low = t.lower()
    return {"direction": "up" if re.search(r"вверх|up", low) else "down", "amount": parse_number(t) or 3}


_EXTRACTORS = {
    "app.open": _app_open, "app.close": _app_close, "window.switch": _window_switch,
    "window.minimize": _window_target, "window.maximize": _window_target,
    "window.restore": _window_target, "window.close": _window_target,
    "web.search": _search_query, "web.youtube": _youtube, "web.open_site": _site,
    "files.create_folder": _create_folder, "files.create_file": _create_file,
    "files.find": _find_file, "files.open_folder": _open_folder,
    "system.open_settings": _settings, "system.info": _sysinfo, "system.screenshot": _screenshot,
    "volume.up": _vol_delta, "volume.down": _vol_delta, "volume.set": _vol_set,
    "keyboard.type": _type_text, "keyboard.press": _press_keys, "mouse.click": _click, "mouse.scroll": _scroll,
}
