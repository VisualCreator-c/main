"""Conservative, macro-local links between explicitly sequenced desktop actions.

This is *not* general agent planning: it never guesses a server or video from a
free-form instruction. Only adjacent, unambiguous context unlocks shortcuts.
"""
from __future__ import annotations

import re
from urllib.parse import quote_plus

from jarvisai.agent.nlu.slots import APPS, resolve_app
from jarvisai.agent.nlu.interaction import browser_id
from jarvisai.core.types import PlanStep


_YOUTUBE_IN_BROWSER = re.compile(
    r"^(?:открой|открыть|open)\s+(?:youtube|ютуб|ютьюб)\s+"
    r"(?:в|во|in|using|через)\s+(.+?)\s+(?:и\s+|and\s+)"
    r"(?:найди|поищи|find|search\s+for)\s+(?:там\s+|there\s+)?"
    r"(?:(?:песня|песню|видео|ролик|трек|song|video)\s+)?(.+)$", re.I,
)
_SEARCH_THERE = re.compile(
    r"^(?:найди|поищи|find|search\s+for)\s+(?:там\s+|there\s+)?"
    r"(?:(?:песня|песню|видео|ролик|трек|song|video)\s+)?(.+)$", re.I,
)
_FIRST_VIDEO = re.compile(
    r"^(?:запусти|включи|открой|воспроизведи|проиграй|play|open)\s+"
    r"(?:перв(?:ое|ый|ую)\s+(?:видео|ролик|результат)|first\s+(?:video|result))$", re.I,
)
_Q = '"«»“”\'` '
_LOC = r"(?P<loc>загрузк\w*|downloads|документ\w*|documents|рабоч\w+\s+стол\w*|desktop|[A-Za-z]:\\.*|\"[^\"]+\"|«[^»]+»)"
_FIND_NEWEST = re.compile(
    r"^(?:найди|найти|поищи|find|locate)\s+(?:самый\s+)?(?:новый|свежий|последний|newest|latest)\s+"
    r"(?:по\s+дате\s+)?(?P<kind>архив\w*|файл\w*|папк\w*|каталог\w*|archive|file|folder)"
    r"(?:\s+по\s+дате)?(?:\s+(?:в|из|in|from)\s+" + _LOC + r")?$", re.I)
_REFINE = re.compile(
    r"^(?:примерн\w+\s+(?:его\s+|её\s+)?название|название\s+примерно|называется\s+примерно|"
    r"approximate\s+name|name\s+like)\s*(?:[:=—-]\s*)?(?P<name>.+)$", re.I)
_EXTRACT = re.compile(
    r"^(?:распакуй|распаковать|разархивируй|extract|unzip)\s+(?P<what>этот\s+архив|его|this\s+archive|it)"
    r"(?:\s+(?:в|в\s+папку|into|in)\s+" + _LOC + r")?$", re.I)
_EXTRACT_PATH = re.compile(
    r"^(?:распакуй|распаковать|разархивируй|extract|unzip)\s+(?:архив\s+)?(?P<arc>\"[^\"]+\"|«[^»]+»|[A-Za-z]:\\\S.*?)"
    r"(?:\s+(?:в|into|in)\s+" + _LOC + r")?$", re.I)
_STAGE = re.compile(
    r"^(?P<verb>скопируй|копируй|copy|вырежи|cut|перемести|переместить|move)\s+"
    r"(?P<what>распакованн\w+\s+(?:каталог|папк\w+)|этот\s+(?:архив|файл|каталог|папку)|"
    r"найденн\w+\s+\w+|выбранн\w+\s+\w+|его|this\s+\w+|it)$", re.I)
_PASTE = re.compile(
    r"^(?:вставь|вставить|paste|помести|положи)\s+(?:его\s+|её\s+|это\s+|it\s+)?"
    r"(?:в\s+папку|в|into|in|to)\s+(?P<dest>.+)$", re.I)
_LOCATION_KEYS = (("загрузк", "downloads"), ("download", "downloads"), ("документ", "documents"),
                  ("document", "documents"), ("рабоч", "desktop"), ("desktop", "desktop"))
_RUN_PROFILE = re.compile(r"^(?:запусти|включи|подключи|start|connect)\s+(.+)$", re.I)
_PROFILE_PREFIX = re.compile(r"^(?:к\s+)?(?:сервер(?:у)?|профил(?:ь|ю))\s+", re.I)


class MacroContext:
    """State scoped to one compilation, never shared across runs or workflows."""

    def __init__(self) -> None:
        self.last_app = ""
        self.youtube_query = ""
        self.youtube_browser = ""
        self.last_site = ""
        self.reset_files()

    def reset_files(self) -> None:
        """Compile-time knowledge of what the previous file line will produce."""
        self.file_found = ""        # "" | archive | file | folder  (result of a find)
        self.file_extracted = False
        self.file_staged = False
        self.file_last = ""         # $last_found | $last_extracted | $staged

    def reset(self) -> None:
        """Prevent conditional branches from sharing potentially incompatible context."""
        self.last_app = ""
        self.youtube_query = ""
        self.youtube_browser = ""
        self.last_site = ""
        self.reset_files()

    @staticmethod
    def _location(raw: str | None, default: str) -> str:
        if not raw:
            return default
        text = raw.strip().strip(_Q).strip()
        low = text.casefold()
        for stem, key in _LOCATION_KEYS:
            if low.startswith(stem):
                return key
        return text

    def _file_steps(self, line: str, text: str) -> list[PlanStep] | None:
        found = _FIND_NEWEST.fullmatch(line)
        if found:
            word = found["kind"].casefold()
            kind = "archive" if word.startswith(("архив", "archive")) else "folder" \
                if word.startswith(("папк", "каталог", "folder")) else "file"
            self.reset_files()
            self.file_found, self.file_last = kind, "$last_found"
            return [PlanStep("files.find_recent", {"kind": kind, "location": self._location(found["loc"], "downloads"),
                                                   "name_hint": ""}, text)]
        refine = _REFINE.fullmatch(line)
        if refine:
            if not self.file_found:
                raise ValueError("Уточнение названия должно идти сразу после поиска файла или архива.")
            name = refine["name"].strip().strip(_Q).strip()
            if not 0 < len(name) <= 120:
                raise ValueError("Укажи примерное название длиной до 120 символов.")
            return [PlanStep("workflow.refine_find", {"name_hint": name}, text)]
        extract = _EXTRACT.fullmatch(line)
        if extract:
            if self.file_found != "archive":
                raise ValueError("Сначала найди архив («найди самый новый архив в загрузки»).")
            self.file_extracted, self.file_last = True, "$last_extracted"
            return [PlanStep("files.extract_archive", {"archive": "$last_found",
                                                       "location": self._location(extract["loc"], "same")}, text)]
        direct = _EXTRACT_PATH.fullmatch(line)
        if direct:
            self.file_extracted, self.file_last = True, "$last_extracted"
            return [PlanStep("files.extract_archive", {"archive": direct["arc"].strip(_Q).strip(),
                                                       "location": self._location(direct["loc"], "same")}, text)]
        stage = _STAGE.fullmatch(line)
        if stage:
            what = stage["what"].casefold()
            if what.startswith("распакован"):
                if not self.file_extracted:
                    raise ValueError("Сначала распакуй архив: нет «распакованного каталога».")
                ref = "$last_extracted"
            elif what in {"его", "it"} or what.startswith(("найденн", "выбранн", "this")):
                ref = self.file_last
            else:
                ref = "$last_found"
                if not self.file_found:
                    raise ValueError("Сначала найди файл или архив.")
            if not ref:
                raise ValueError("Не к чему относится «его»: сначала найди или распакуй объект.")
            mode = "move" if stage["verb"].casefold() in {"вырежи", "cut", "перемести", "переместить", "move"} else "copy"
            self.file_staged = True
            return [PlanStep("files.stage", {"path": ref, "mode": mode}, text)]
        paste = _PASTE.fullmatch(line)
        if paste:
            if not self.file_staged:
                raise ValueError("Сначала выбери объект командой «скопируй …».")
            dest = self._location(paste["dest"], "")
            if not dest:
                raise ValueError("Укажи папку назначения.")
            return [PlanStep("files.paste", {"source": "$staged", "destination": dest, "mode": "$staged"}, text)]
        return None

    def contextual_steps(self, text: str) -> list[PlanStep] | None:
        line = text.strip().strip(".! ")
        # Explicit file paths always take precedence over app-specific contextual guesses.
        # A path following Happ/YouTube must remain a file operation.
        from jarvisai.understanding.pathcmd import parse_path_command
        if parse_path_command(line) is not None:
            return None
        file_steps = self._file_steps(line, text)
        if file_steps is not None:
            return file_steps
        generic = _YOUTUBE_IN_BROWSER.fullmatch(line)
        if generic:
            browser = browser_id(generic[1])
            if browser is None:
                raise ValueError("Укажи известный установленный браузер для YouTube.")
            query = generic[2].strip().strip('"«»“”')
            if not 0 < len(query) <= 300:
                raise ValueError("Укажи поисковый запрос YouTube длиной до 300 символов.")
            self.last_app, self.last_site = browser, "youtube"
            self.youtube_browser, self.youtube_query = browser, query
            url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
            return [PlanStep("browser.open_url", {"url": url, "browser": browser}, text)]
        search = _SEARCH_THERE.fullmatch(line)
        if search and self.last_site == "youtube" and self.youtube_browser:
            query = search[1].strip().strip('"«»“”')
            if not 0 < len(query) <= 300:
                raise ValueError("Укажи поисковый запрос YouTube длиной до 300 символов.")
            self.youtube_query = query
            url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
            # A search *within* an already opened site should navigate the
            # selected tab, not launch the browser again with another URL.
            return [PlanStep("browser.navigate_url", {"url": url, "browser": self.youtube_browser}, text)]
        if _FIRST_VIDEO.fullmatch(line):
            if not self.youtube_query or not self.youtube_browser:
                raise ValueError("Сначала добавь шаг поиска видео на YouTube в выбранном браузере.")
            query, browser = self.youtube_query, self.youtube_browser
            self.youtube_query, self.youtube_browser = "", ""
            self.last_app, self.last_site = "", ""
            return [PlanStep("workflow.play_first_result", {"query": query, "browser": browser}, text)]
        match = _RUN_PROFILE.fullmatch(line)
        if self.last_app == "happ" and match:
            profile = _PROFILE_PREFIX.sub("", match[1].strip()).strip(' "«»“”')
            if profile and resolve_app(profile) not in APPS and 0 < len(profile) <= 200:
                self.last_app = ""  # Shortcut applies only immediately after opening Happ.
                self.youtube_query = ""
                return [PlanStep("app.happ_connect", {"profile": profile}, text)]
        return None

    def observe(self, steps: list[PlanStep]) -> None:
        """Remember only confirmed *planned* context, not invented navigation outcomes."""
        # Waiting does not replace the user's current application or site.
        # Preserve contextual references across an explicit delay/readiness wait.
        if len(steps) == 1 and steps[0].tool in {"workflow.delay", "workflow.wait_window", "workflow.noop"}:
            return
        self.reset_files()
        self.youtube_query, self.youtube_browser, self.last_site = "", "", ""
        self.last_app = ""
        if len(steps) != 1:
            return
        step = steps[0]
        if step.tool == "app.open":
            self.last_app = str(step.args.get("name", ""))
        elif step.tool in {"browser.open_url", "browser.navigate_url"}:
            from urllib.parse import urlsplit
            parts = urlsplit(str(step.args.get("url", "")))
            if parts.hostname in {"youtube.com", "www.youtube.com"}:
                self.last_site = "youtube"
                self.youtube_browser = str(step.args.get("browser", ""))
                self.last_app = self.youtube_browser
                if parts.path == "/results":
                    from urllib.parse import parse_qs
                    self.youtube_query = (parse_qs(parts.query).get("search_query") or [""])[0]
