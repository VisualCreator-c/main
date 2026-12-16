"""Планировщик: намерение → план из шагов-инструментов (или вопрос, или «пока недоступно»).

Контракт имён и аргументов инструментов зафиксирован здесь; Windows Control Engine (этап 5)
регистрирует недостающие инструменты под теми же именами — Core менять не придётся.
Шаг может ссылаться на результат предыдущего: {"$ref": "0.title", "suffix": " …"}.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote_plus

from jarvisai.agent.nlu.slots import SITES, site_url
from jarvisai.core.types import Intent, Plan, PlanStep, Risk
from jarvisai.tools.registry import Param, ToolRegistry
from jarvisai.understanding.filecmd import has_explicit_extension, with_default_extension

REQUIRED: dict[str, tuple[str, ...]] = {
    "app.open": ("app",), "web.search": ("query",), "web.youtube": ("query",),
    "app.happ_connect": ("profile",), "web.play_media": ("query",),
    "browser.open_url": ("url", "browser"), "media.control": ("action",),
    "browser.video_control": ("action",), "browser.page_search": ("query",),
    "browser.youtube_search_in": ("query", "browser"),
    "workflow.play_first_result": ("query", "browser"),
    "files.create_folder": ("name",), "files.create_file": ("file_name",), "files.open_with": ("file_name", "app"),
    "files.open_path": ("path",),
    "window.tile_left": ("app",), "window.tile_right": ("app",), "agent.run": ("goal",), "ui.find": ("element",), "ui.focus": ("element",), "ui.scroll": ("element", "direction"), "ui.click": ("element",), "ui.set_value": ("element", "text"), "ui.select": ("element", "value"),
    "ui.toggle": ("element",), "ui.expand": ("element", "expanded"),
    "jarvis.ui.navigate": ("page",), "jarvis.ui.window": ("action",), "jarvis.ui.voice": ("enabled",),
    "files.find": ("query",), "keyboard.type": ("text",), "keyboard.press": ("keys",), "volume.set": ("level",),
    "web.open_site": ("url_or_name",), "browser.address": ("text",), "browser.search": ("query",),
}


# Контракт инструментов Windows Control Engine (этап 5): имена, параметры и риск. Встроенные — tools/builtin.py.
_P = Param
CONTRACT: dict[str, tuple[tuple[Param, ...], Risk]] = {
    "app.open": ((_P("name", str), _P("elevated", bool, False, False)), Risk.SAFE),
    "app.close": ((_P("name", (str, type(None)), False, None),), Risk.SAFE),      # без имени — активное приложение
    "window.active_info": ((), Risk.SAFE),                                           # data: title, process
    "window.minimize_all": ((), Risk.SAFE),
    # Stage 6.4E: без имени — активное окно (как раньше), с именем — окно указанного приложения.
    "window.minimize": ((_P("name", (str, type(None)), False, None),), Risk.SAFE),
    "window.maximize": ((_P("name", (str, type(None)), False, None),), Risk.SAFE),
    "window.restore": ((_P("name", (str, type(None)), False, None),), Risk.SAFE),
    "window.close": ((_P("name", (str, type(None)), False, None),), Risk.SAFE),
    "window.switch": ((_P("name", (str, type(None)), False, None),), Risk.SAFE),
    "files.open_folder": ((_P("location", str, False, ""), _P("name", str, False, "")), Risk.SAFE),
    "system.open_settings": ((_P("page", str, False, "home"),), Risk.SAFE),
    "system.performance": ((), Risk.SAFE),
    "system.screenshot": ((_P("region", str, False, "screen", ("screen", "window")),), Risk.SAFE),
    "volume.change": ((_P("delta", int),), Risk.SAFE), "volume.set": ((_P("level", int),), Risk.SAFE),
    "volume.mute": ((_P("muted", bool),), Risk.SAFE),
    "keyboard.type": ((_P("text", str),), Risk.SAFE), "keyboard.press": ((_P("keys", list), _P("target", str, False, "", ("", "browser"))), Risk.SAFE),
    "mouse.click": ((_P("button", str, False, "left", ("left", "right")), _P("double", bool, False, False)), Risk.SAFE),
    "mouse.scroll": ((_P("direction", str, False, "down", ("up", "down")), _P("amount", int, False, 3)), Risk.SAFE),
    "power.action": ((_P("action", str, True, None, ("shutdown", "restart", "sleep", "lock")),), Risk.STRICT),
    "process.end_active": ((), Risk.CONFIRM),
    "browser.search": ((_P("query", str), _P("engine", str, False, "google", ("google", "yandex", "bing", "duckduckgo"))), Risk.SAFE),
    "browser.close_window": ((), Risk.SAFE),
}
WINDOWS_TOOLS = tuple(CONTRACT)


@dataclass(frozen=True)
class Clarify:
    slot: str


@dataclass(frozen=True)
class Unavailable:
    tool: str


def _s(tool: str, desc: str = "", **args: Any) -> PlanStep:
    return PlanStep(tool, args, desc)


def _steps(it: Intent, engine: str) -> list[PlanStep] | Clarify:
    n, sl = it.name, it.slots
    if n == "app.open":
        return [_s("app.open", f"open {sl['app']}", name=sl["app"], elevated=bool(sl.get("elevated", False)))]
    if n in {"app.happ_connect", "web.play_media"}:
        slot = REQUIRED[n][0]
        return [_s(n, **{slot: sl[slot]})]
    if n == "browser.first_result":
        return Clarify("query")
    if n == "browser.youtube_search_in":
        # A compound "open and search" opens once; "search there" reuses a tab.
        tool = "browser.navigate_url" if sl.get("reuse_tab") else "browser.open_url"
        return [_s(tool, "search YouTube in selected browser",
                   url="https://www.youtube.com/results?search_query=" + quote_plus(str(sl["query"])),
                   browser=sl["browser"])]
    if n == "workflow.play_first_result":
        return [_s(n, **dict(sl))]
    if n == "browser.unknown_site":
        return Clarify("site_name")
    if n == "browser.unknown_browser":
        return Clarify("browser")
    if n in {"browser.open_url", "browser.video_control", "browser.page_search", "media.control"}:
        return [_s(n, **dict(sl))]
    if n == "app.close":
        return [_s("app.close", "close app", **({"name": sl["app"]} if "app" in sl else {}))]
    if n == "app.info":
        return [_s("window.active_info", "active window"),
                _s("web.search", "search the program", query={"$ref": "0.title", "suffix": " что это за программа"
                                                              if it.lang == "ru" else " what is this program"},
                   engine=engine)]
    if n == "window.minimize_all":
        return [_s(n)]
    if n in ("window.minimize", "window.maximize", "window.restore", "window.close", "window.list"):
        return [_s(n, **({"name": sl["app"]} if sl.get("app") else {}))]
    if n in {"window.tile_left", "window.tile_right"}:
        return [_s(n, name=sl["app"])]
    if n == "window.switch":
        return [_s("window.switch", **({"name": sl["app"]} if "app" in sl else {}))]
    if n == "web.search":
        return [_s("web.search", "web search", query=sl["query"], engine=sl.get("engine", engine))]
    if n == "web.youtube":
        return [_s("web.open_url", "youtube search",
                   url="https://www.youtube.com/results?search_query=" + quote_plus(sl["query"]))]
    if n == "web.open_site":
        url = sl.get("url") or site_url(str(sl.get("site_name", "")))
        if url:
            return [_s("web.open_url", f"open {url}", url=url)]
        return [_s("web.search", "unknown site → search", query=sl["site_name"], engine=engine)]
    if n in {"web.search_results", "web.lookup_site", "web.follow_result", "ui.read_region", "media.episode"}:
        return [_s(n, **dict(sl))]
    if n == "ui.ordinal":
        args = {k: sl[k] for k in ("index", "control_type", "window")}
        steps = [_s("ui.ordinal_item", **args)]
        if not sl["read"]:
            steps.append(_s("ui.ordinal_invoke", "Активировать найденный элемент", **args,
                            name={"$ref": "0.name"}, identity={"$ref": "0.identity"},
                            handle={"$ref": "0.handle"}))
        return steps
    if n == "files.create_folder":
        return [_s(n, "create folder", name=sl["name"], location=sl.get("location", "working"))]
    if n == "files.create_file":
        return [_s(n, "create text file", name=with_default_extension(sl["file_name"], str(sl.get("file_type", ""))), content=sl.get("content", ""),
                   location=sl.get("location", "working"))]
    if n == "files.open_path":
        return [_s(n, "open or run the explicit file path", path=sl["path"], mode=sl.get("mode", "open"))]
    if n == "files.open_with":
        raw = str(sl["file_name"])
        explicit = bool(sl["explicit_extension"]) if "explicit_extension" in sl else has_explicit_extension(raw)
        return [_s(n, "open file in editor", name=raw if explicit else with_default_extension(str(sl.get("file_stem") or raw)),
                   app=sl["app"], stem_search=not explicit)]
    if n == "files.find":
        return [_s(n, "find file", query=sl["query"])]
    if n == "files.open_folder":
        return [_s(n, "open folder", **({"location": sl["location"]} if "location" in sl else {"name": sl.get("name", "")}))]
    if n == "system.open_settings":
        return [_s(n, "open settings", page=sl.get("page", "home"))]
    if n == "workflow.check_app":
        return [_s(n, "check whether an app is running", name=sl["app"])]
    if n == "window.active_info":
        return [_s("window.foreground_title", "read the foreground window")]
    if n == "system.info":
        args = {"what": sl.get("what", "all")}
        if sl.get("drive"):
            args["drive"] = sl["drive"]
        return [_s(n, "system info", **args)]
    if n == "system.time":
        return [_s(n, "current local time")]
    if n == "web.weather":
        return [_s(n, "current weather", location=sl.get("location", ""))]
    if n == "system.performance":
        return [_s(n, "open Task Manager performance view")]
    if n == "agent.run":
        return [_s(n, "plan desktop task", goal=sl["goal"])]
    if n == "ui.find":
        return [_s(n, "verify interface element", element=sl["element"], present=sl.get("present", True),
                   window=sl.get("window", ""))]
    if n in {"ui.focus", "ui.scroll"}:
        return [_s(n, **dict(sl))]
    if n == "ui.inspect":
        return [_s(n, "inspect active application interface", window=sl.get("window", ""))]
    if n == "ui.click":
        return [_s(n, "activate interface element", element=sl["element"],
                   window=sl.get("window", ""), control_type=sl.get("control_type", ""))]
    if n == "ui.set_value":
        return [_s(n, "enter text into interface field", element=sl["element"], text=sl["text"],
                   window=sl.get("window", ""))]
    if n == "ui.select":
        return [_s(n, "select interface option", element=sl["element"], value=sl["value"],
                   window=sl.get("window", ""))]
    if n == "ui.toggle":
        return [_s(n, "change interface toggle", element=sl["element"], state=sl.get("state", "toggle"),
                   window=sl.get("window", ""))]
    if n == "ui.expand":
        return [_s(n, "expand or collapse interface control", element=sl["element"],
                   expanded=bool(sl["expanded"]), window=sl.get("window", ""))]
    if n == "jarvis.ui.navigate":
        return [_s(n, "navigate JarvisAI interface", page=sl["page"])]
    if n == "jarvis.ui.window":
        return [_s(n, "control JarvisAI window", action=sl["action"])]
    if n == "jarvis.ui.voice":
        return [_s(n, "enable or disable JarvisAI voice control", enabled=bool(sl["enabled"]))]
    if n in {"system.set_timer", "system.cancel_timer", "system.timer_status",
             "system.get_clipboard", "system.set_clipboard", "files.read_file", "files.write_file"}:
        return [_s(n, **sl)]
    if n == "system.screenshot":
        return [_s(n, "screenshot", region=sl.get("region", "screen"))]
    if n in ("volume.up", "volume.down"):
        step = int(sl.get("amount", 10))
        return [_s("volume.change", "change volume", delta=step if n == "volume.up" else -step)]
    if n == "volume.set":
        return [_s("volume.set", "set volume", level=int(sl["level"]))]
    if n in ("volume.mute", "volume.unmute"):
        return [_s("volume.mute", "mute" if n == "volume.mute" else "unmute", muted=n == "volume.mute")]
    if n == "browser.address":
        return [_s(n, "type into browser address bar", text=sl["text"], submit=bool(sl.get("submit", False)))]
    if n == "browser.search":
        return [_s(n, "search in browser search field", query=sl["query"], engine=sl.get("engine", engine))]
    if n == "browser.close_window":
        return [_s(n, "close active browser window and all its tabs")]
    browser_keys = {
        "browser.new_tab": ["ctrl", "t"], "browser.close_tab": ["ctrl", "w"],
        "browser.reopen_tab": ["ctrl", "shift", "t"], "browser.refresh": ["ctrl", "r"],
        "browser.back": ["alt", "left"], "browser.forward": ["alt", "right"],
        "browser.zoom_in": ["ctrl", "+"], "browser.zoom_out": ["ctrl", "-"],
        "browser.zoom_reset": ["ctrl", "0"],
    }
    if n in browser_keys:
        return [_s("keyboard.press", n.replace(".", " "), keys=browser_keys[n], target="browser")]
    if n == "keyboard.type":
        return [_s(n, "type text", text=sl["text"])]
    if n == "keyboard.press":
        return [_s(n, "press keys", keys=list(sl["keys"]))]
    if n == "mouse.click":
        return [_s(n, "click", button=sl.get("button", "left"), double=bool(sl.get("double", False)))]
    if n == "mouse.scroll":
        return [_s(n, "scroll", direction=sl.get("direction", "down"), amount=int(sl.get("amount", 3)))]
    if n.startswith("power."):
        return [_s("power.action", n.split(".")[1], action=n.split(".")[1])]
    if n == "task.end":
        return [_s("process.end_active", "end the active task")]
    return Clarify("query")


class Planner:
    def __init__(self, registry: ToolRegistry, default_engine: str = "google") -> None:
        self._reg, self._engine = registry, default_engine

    def plan(self, it: Intent) -> Plan | Clarify | Unavailable:
        slots = dict(it.slots)
        for req in REQUIRED.get(it.name, ()):
            if req == "url_or_name":
                if not (slots.get("url") or slots.get("site_name")):
                    return Clarify("site_name")
            elif req not in slots:
                return Clarify(req)
        steps = _steps(it, self._engine)
        if isinstance(steps, Clarify):
            return steps
        for s in steps:
            if self._reg.get(s.tool) is None:
                return Unavailable(s.tool)
        return Plan(tuple(steps), it)
