"""Диалоговое состояние Jarvis Core: что делали последним, местоимения, незавершённая команда."""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from jarvisai.core.types import Intent, Plan

_TARGET_ACTIONS = {"app.close", "window.close", "window.minimize", "window.maximize", "window.restore", "window.switch",
                   "window.tile_left", "window.tile_right"}

_IT = re.compile(r"\b(?:его|ее|её|it)\b", re.I)   # «эту программу» — это активное окно, не прошлое приложение


@dataclass
class Pending:
    """Команде не хватает слота: ждём ответ пользователя; rest — остальные клаузы той же фразы."""
    intent: Intent
    slot: str
    rest: list[Intent] = field(default_factory=list)
    candidates: tuple[str, ...] = ()
    candidate_targets: tuple[str, ...] = ()


@dataclass
class DialogueState:
    last_app: str | None = None
    last_site: str | None = None          # id сайта, открытого прошлой командой («открой ютуб» → «найди видео …»)
    last_browser: str | None = None
    last_youtube_query: str | None = None
    last_plan: Plan | None = None
    pending: Pending | None = None

    def resolve(self, it: Intent) -> Intent:
        """Подставляет контекст: «закрой его», «найди видео …» после открытия YouTube."""
        slots = dict(it.slots)
        if it.name in _TARGET_ACTIONS and not slots.get("app") and self.last_app and _IT.search(it.source_text):
            slots["app"] = self.last_app
        if it.name == "web.search" and self.last_site == "youtube":
            query = str(slots.get("query", "")).strip()
            # Remove only context words ('there', 'song', 'video') from a
            # search referring to YouTube; preserve the actual search target.
            query = re.sub(r"^(?:(?:там|there)\s+)?(?:песн(?:ю|я|и)|трек|видео|ролик|song|video)\s+",
                           "", query, flags=re.I)
            query = re.sub(r"^(?:там|there)\s+", "", query, flags=re.I).strip()
            if self.last_browser and query:
                return replace(it, name="browser.youtube_search_in",
                               slots={"query": query, "browser": self.last_browser, "reuse_tab": True})
            return replace(it, name="web.youtube", slots=slots)
        if it.name == "browser.first_result" and self.last_youtube_query and self.last_browser:
            return replace(it, name="workflow.play_first_result",
                           slots={"query": self.last_youtube_query, "browser": self.last_browser})
        return replace(it, slots=slots)

    def needs_target(self, it: Intent) -> bool:
        return it.name in _TARGET_ACTIONS and not it.slots.get("app") and bool(_IT.search(it.source_text))

    def remember(self, it: Intent, plan: Plan) -> None:
        self.last_plan = plan
        if it.name == "browser.youtube_search_in":
            self.last_site = "youtube"
            self.last_browser = str(it.slots.get("browser", "")) or None
            self.last_youtube_query = str(it.slots.get("query", "")) or None
        elif it.name == "browser.open_url":
            self.last_site = _site_of(str(it.slots.get("url", "")))
            self.last_browser = str(it.slots.get("browser", "")) or None
            self.last_youtube_query = None
        elif it.name == "web.open_site":
            self.last_site = it.slots.get("site") or _site_of(str(it.slots.get("url", "")))
            self.last_browser, self.last_youtube_query = None, None
        elif it.name != "browser.video_control":
            self.last_site, self.last_browser, self.last_youtube_query = None, None, None
        if it.name in {"app.close", "window.close"}:
            if not it.slots.get("app") or it.slots.get("app") == self.last_app or str(it.slots.get("app", "")).startswith("window-ref:"):
                self.last_app = None
        elif (it.name == "app.open" or it.name in _TARGET_ACTIONS) and it.slots.get("app"):
            self.last_app = str(it.slots["app"])
        elif it.name.startswith("browser.") or it.name in {"web.open_site", "web.open_url"}:
            self.last_app = "browser"


def _site_of(url: str) -> str | None:
    return "youtube" if "youtube.com" in url else None
