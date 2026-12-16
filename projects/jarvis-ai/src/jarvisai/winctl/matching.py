"""Сопоставление цели («Discord», «браузер», «Minecraft Launcher») с окнами. Чистая логика без Win32.

Документированная стратегия выбора:
  уровень A — процесс приложения И название совпало с запросом;
  уровень B — процесс приложения; уровень C — заголовок неизвестной цели или Store-host (запрос ≥ 3 символов).
Известное приложение не подменяется документом другого процесса по одному заголовку.
Берётся лучший непустой уровень. Дальше:
  * окна разных процессов в одном уровне → ``ambiguous`` (нельзя решить безопасно);
  * несколько окон одного приложения: окно с лучшим совпадением заголовка, если оно единственное;
    иначе активное окно; иначе самое верхнее по Z-порядку (для focus/minimize/maximize/restore);
    для ``close`` без однозначного заголовка — ``ambiguous`` (не закрываем «наугад»).
"""
from __future__ import annotations

from dataclasses import dataclass

from jarvisai.apps.text import fold, phonetic_variants, stem_tokens, tokens
from jarvisai.winctl.api import WindowInfo


@dataclass(frozen=True)
class WindowTarget:
    query: str
    process_names: frozenset[str] = frozenset()
    title_names: tuple[str, ...] = ()           # доп. названия (Discord, Яндекс Браузер ...)
    category: str = ""                          # "browser" — любой известный браузер


@dataclass(frozen=True)
class WindowMatch:
    status: str                                 # found | ambiguous | not_found
    window: WindowInfo | None = None
    candidates: tuple[WindowInfo, ...] = ()
    reason: str = ""


def title_score(target: WindowTarget, title: str) -> float:
    forms = [target.query, *target.title_names]
    t_tokens, t_stems = set(tokens(title)), set(stem_tokens(title))
    best = 0.0
    for form in forms:
        if not fold(form):
            continue
        qt, qs = set(tokens(form)), set(stem_tokens(form))
        if fold(form) == fold(title):
            return 1.0
        if qt <= t_tokens or qs <= t_stems:
            best = max(best, 0.9)
        else:
            qv, tv = phonetic_variants(form), phonetic_variants(title)
            if qv and all(any(a & b for b in tv) for a in qv):
                best = max(best, 0.8)
        if fold(form) and len(fold(form)) >= 3 and fold(form) in fold(title):
            best = max(best, 0.7)
    return best


def match_windows(windows: list[WindowInfo], target: WindowTarget, *, for_close: bool = False) -> WindowMatch:
    wins = [w for w in windows if w.title]
    procs = {p.casefold() for p in target.process_names}
    # A shared Store host does not identify the application by itself.
    by_proc = [w for w in wins if w.process.casefold() in procs
               and (w.process.casefold() != "applicationframehost.exe" or title_score(target, w.title) >= 0.7)] if procs else []
    if "minecraftlauncher.exe" in procs:
        by_proc += [w for w in wins if w.process.casefold() == "minecraft.exe"
                    and any(marker in w.exe_path.casefold() for marker in
                            ("minecraft launcher", "minecraftlauncher", "minecraft_launcher", "minecraft-launcher"))]
    scored = [(w, title_score(target, w.title)) for w in wins]
    tier_a = [w for w in by_proc if title_score(target, w.title) > 0 and not target.category]
    tier_b = by_proc
    tier_c = [w for w, s in scored if s >= 0.7 and len(fold(target.query)) >= 3
              and (not procs or (w.process.casefold() == "applicationframehost.exe" and not target.category))]
    chosen: list[WindowInfo] = []
    for tier in (tier_a, tier_b, tier_c):
        if tier:
            chosen = tier
            break
    if target.category:
        # A document named "browser" is not a browser. Categories require process identity.
        chosen = by_proc
    if not chosen:
        return WindowMatch("not_found")
    if len(chosen) == 1:
        return WindowMatch("found", chosen[0], (chosen[0],), "single")
    if len({w.process.casefold() for w in chosen}) > 1 and not target.category:
        return WindowMatch("ambiguous", None, tuple(chosen[:5]), "several applications")
    best = max(title_score(target, w.title) for w in chosen)
    top = [w for w in chosen if title_score(target, w.title) == best]
    if len(top) == 1 and best > 0:
        return WindowMatch("found", top[0], tuple(chosen), "best title")
    if for_close:
        return WindowMatch("ambiguous", None, tuple(sorted(chosen, key=lambda w: w.z_order)[:5]),
                           "several windows of one application")
    fg = [w for w in chosen if w.foreground]
    if fg:
        return WindowMatch("found", fg[0], tuple(chosen), "foreground")
    return WindowMatch("found", min(chosen, key=lambda w: w.z_order), tuple(chosen), "topmost")
