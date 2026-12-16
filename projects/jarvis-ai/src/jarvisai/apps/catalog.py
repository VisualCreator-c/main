"""Каталог приложений: поиск по имени/алиасу, неоднозначность, кэш и обновление.

Стратегия выбора (детерминированная, документирована в docs/STAGE_6_4E_WINDOWS_CONTROL.md):
  * оценка совпадения запроса с каждым именем записи (имя, имя файла, алиасы):
      1.00 точное (после нормализации) · 0.98 совпали основы слов · 0.80–0.90 все слова запроса есть
      в имени (штраф за лишние слова) · ≤0.90 фонетическое совпадение (дискорд ≈ discord);
  * порог 0.80; побеждает запись, опережающая вторую (другое приложение) минимум на 0.05;
  * иначе — ``ambiguous`` со списком кандидатов; ничего не найдено — ``not_found``.
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from jarvisai.apps.discovery import AppEntry, DiscoveryReport, WindowsEnv, discover
from jarvisai.apps.text import fold, phonetic_name, phonetic_variants, stem_tokens, tokens

log = logging.getLogger(__name__)

THRESHOLD = 0.80
MARGIN = 0.05
CACHE_VERSION = 1


@dataclass(frozen=True)
class Resolution:
    status: str                                   # "found" | "ambiguous" | "not_found"
    entry: AppEntry | None = None
    candidates: tuple[AppEntry, ...] = ()
    score: float = 0.0

    @property
    def names(self) -> list[str]:
        return [c.name for c in self.candidates]


def _name_score(query_forms: list[str], name: str) -> float:
    nf = fold(name)
    n_tokens, n_stems, n_ph = set(tokens(name)), set(stem_tokens(name)), phonetic_name(name)
    best = 0.0
    for q in query_forms:
        qf = fold(q)
        if not qf:
            continue
        q_tokens, q_stems = set(tokens(q)), set(stem_tokens(q))
        if qf == nf or tokens(q) == tokens(name):
            return 1.0
        if q_stems and q_stems == n_stems:
            best = max(best, 0.98)
        elif q_stems and q_stems <= n_stems or q_tokens and q_tokens <= n_tokens:
            extra = len(n_stems - q_stems)
            best = max(best, max(0.80, 0.90 - 0.03 * extra))
        qv, nv = phonetic_variants(q), phonetic_variants(name)
        if qv and nv:
            hit = [any(a & b for b in nv) for a in qv]
            if all(hit):
                if len(qv) == len(nv):
                    best = max(best, 0.93)
                else:
                    best = max(best, max(0.80, 0.88 - 0.03 * (len(nv) - len(qv))))
        if len(qv) == len(nv) and best < 0.9:
            qj = " ".join(next(iter(sorted(v, key=len, reverse=True))) for v in qv)
            nj = " ".join(next(iter(sorted(v, key=len, reverse=True))) for v in nv)
            if len(qj) >= 4:
                ratio = difflib.SequenceMatcher(None, qj, nj).ratio()
                if ratio >= 0.84:
                    best = max(best, min(0.88, ratio))
    return best


def score_entry(query_forms: list[str], entry: AppEntry) -> float:
    raw = {q.strip().casefold() for q in query_forms}
    bonus = 0.06 if entry.name.strip().casefold() in raw else 0.0     # «Notepad» точнее, чем «Notepad++»
    return min(1.06, _score_entry(query_forms, entry) + (bonus if _score_entry(query_forms, entry) >= 0.98 else 0))


def _score_entry(query_forms: list[str], entry: AppEntry) -> float:
    names = [entry.name, *entry.aliases]
    exe = entry.exe_path()
    if exe:
        names.append(os.path.basename(exe.replace("\\", "/")).rsplit(".", 1)[0])
    return max((_name_score(query_forms, n) for n in names if n), default=0.0)


class AppCatalog:
    """Потокобезопасный каталог с ленивой загрузкой, кэшем и ограничением частоты обновления."""

    def __init__(self, *, discover_fn: Callable[[], DiscoveryReport] | None = None,
                 cache_path: str | Path | None = None, ttl_seconds: float = 6 * 3600,
                 min_refresh_interval: float = 30.0, clock: Callable[[], float] = time.time,
                 isfile: Callable[[str], bool] = os.path.isfile) -> None:
        self._discover = discover_fn or (lambda: discover(WindowsEnv()))
        self._cache_path = Path(cache_path) if cache_path else None
        self._ttl, self._min_interval, self._clock, self._isfile = ttl_seconds, min_refresh_interval, clock, isfile
        self._entries: list[AppEntry] = []
        self._loaded_at = 0.0
        self._last_refresh = -1e12
        self._lock = threading.RLock()
        self.last_report: DiscoveryReport | None = None

    # ---- состояние
    def entries(self, *, ensure: bool = True) -> list[AppEntry]:
        if ensure:
            self._ensure()
        with self._lock:
            return list(self._entries)

    def _ensure(self) -> None:
        with self._lock:
            if self._entries and self._clock() - self._loaded_at < self._ttl:
                return
            if not self._entries and self._load_cache():
                return
            self.refresh(force=True)

    def refresh(self, *, force: bool = False) -> bool:
        """Пересобрать каталог. Возвращает True, если обнаружение реально выполнялось."""
        with self._lock:
            now = self._clock()
            if not force and now - self._last_refresh < self._min_interval:
                return False
            self._last_refresh = now
            try:
                report = self._discover()
            except Exception as exc:  # noqa: BLE001
                log.warning("app catalog refresh failed: %s", exc, exc_info=True)
                return False
            self.last_report = report
            self._entries = list(report.entries)
            self._loaded_at = now
            self._save_cache()
            log.info("app catalog refreshed: %d apps, %d errors, %d broken shortcuts",
                     len(self._entries), len(report.errors), report.skipped_broken)
            return True

    def forget(self, app_id: str) -> None:
        """Убрать запись (приложение удалено)."""
        with self._lock:
            self._entries = [e for e in self._entries if e.app_id != app_id]
            self._save_cache()

    def is_present(self, entry: AppEntry) -> bool:
        """Запись всё ещё указывает на существующий файл (приложение не удалено после построения каталога)."""
        if entry.kind == "packaged":
            return True                       # наличие пакета проверяется при запуске/обновлении
        if entry.kind == "shortcut":
            return self._isfile(entry.path) and (not entry.target or self._isfile(entry.target))
        return bool(entry.path) and self._isfile(entry.path)

    # ---- поиск
    def resolve(self, query: str, extra_names: Iterable[str] = ()) -> Resolution:
        forms = [q for q in (query, *extra_names) if fold(q)]
        if not forms:
            return Resolution("not_found")
        res = self._resolve_once(forms)
        if res.status == "not_found" and self.refresh():          # возможно, приложение только что установили
            res = self._resolve_once(forms)
        return res

    def resolve_loaded(self, query: str, extra_names: Iterable[str] = ()) -> Resolution:
        """Поиск только по уже загруженным записям: без обнаружения и обновления (быстро)."""
        forms = [q for q in (query, *extra_names) if fold(q)]
        return self._resolve_once(forms, ensure=False) if forms else Resolution("not_found")

    def _resolve_once(self, forms: list[str], *, ensure: bool = True) -> Resolution:
        scored = sorted(((score_entry(forms, e), e) for e in self.entries(ensure=ensure)),
                        key=lambda p: (-p[0], p[1].name.casefold(), p[1].app_id))
        scored = [(s, e) for s, e in scored if s >= THRESHOLD]
        if not scored:
            return Resolution("not_found")
        best = scored[0][0]
        top = [e for s, e in scored if best - s < MARGIN]
        if len(top) == 1:
            return Resolution("found", top[0], (top[0],), best)
        return Resolution("ambiguous", None, tuple(top[:5]), best)

    # ---- кэш
    def _load_cache(self) -> bool:
        if not self._cache_path:
            return False
        try:
            raw = json.loads(self._cache_path.read_text(encoding="utf-8"))
            if raw.get("version") != CACHE_VERSION or self._clock() - float(raw["saved_at"]) > self._ttl:
                return False
            entries = [AppEntry.from_dict(d) for d in raw["entries"]]
        except (OSError, ValueError, KeyError, TypeError):
            return False
        with self._lock:
            self._entries, self._loaded_at = entries, float(raw["saved_at"])
        return bool(entries)

    def _save_cache(self) -> None:
        if not self._cache_path:
            return
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {"version": CACHE_VERSION, "saved_at": self._loaded_at,
                       "entries": [e.to_dict() for e in self._entries]}
            fd, tmp = tempfile.mkstemp(dir=str(self._cache_path.parent), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            os.replace(tmp, self._cache_path)
        except OSError as exc:
            log.debug("app catalog cache not saved: %s", exc)
