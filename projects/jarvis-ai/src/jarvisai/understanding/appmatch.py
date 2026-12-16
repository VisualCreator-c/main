"""Устойчивое к ошибкам ASR сопоставление названий приложений с каталогом установленных программ.

Не заменяет ``apps.catalog``: тот остаётся механизмом запуска. Этот слой работает *до* запуска и отвечает
на вопрос «какое приложение имел в виду пользователь и насколько мы в этом уверены».

Принципы:
* кандидаты — записи каталога (подтверждённо установлены) + статические алиасы из ``nlu.slots.APPS``
  (только для нормализации имени; сами по себе приложение «установленным» не делают);
* сравнение фонетическое (``phonetics``): «вижуал студио код» ≈ «Visual Studio Code»;
* хвост фразы, не объяснённый кандидатом, — либо мусор ASR («черт»: небольшой штраф), либо слово, которое
  относится к *другому* известному названию («код», «лаунчер»: большой штраф). Так «майнкрафт лаунж черт»
  выбирает Minecraft Launcher, а «майнкрафт лаунж» никогда не открывает просто Minecraft;
* уверенность = оценка совпадения, ограниченная доказательствами: без подтверждения каталогом она не
  поднимается выше средней зоны (переспрашиваем), при близком втором кандидате — неоднозначность;
* ничего не выдумываем: нет кандидата выше порога → ``not_found``.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Sequence

from jarvisai.apps.known import SEARCH_NAMES
from jarvisai.apps.text import fold, ru_stem
from jarvisai.agent.nlu.slots import APPS
from jarvisai.understanding.phonetics import skeleton, token_similarity

log = logging.getLogger(__name__)

HIGH_MIN = 0.85          # выполнить без вопросов (только с подтверждением каталогом)
MEDIUM_MIN = 0.62        # спросить «Ты хочешь открыть …?»
MARGIN_MIN = 0.10        # лидер обязан опережать второе приложение минимум на столько
UNCONFIRMED_CAP = 0.84   # без каталога выше средней зоны не поднимаемся
CONTRADICTION_PENALTY = 0.30
RESIDUE_PENALTY = 0.04
RESIDUE_PENALTY_CAP = 0.45
VOCAB_HIT = 0.80

_DECOR = frozenset({"microsoft", "windows", "google", "adobe", "the", "app", "desktop", "for", "by", "inc", "x64",
                    "x86", "classic", "майкрософт", "виндовс", "приложение"})
_NOISE = frozenset({"приложение", "приложения", "программа", "программу", "программы", "прогу", "окно", "app",
                    "application", "program", "the", "my", "мой", "моя", "мое", "пожалуйста", "плиз", "please",
                    "в", "на", "во", "с", "со", "из", "и", "to", "in", "on", "of", "а", "у"})


def _tokens(text: str) -> list[str]:
    """Слова названия: «+» → «plus» («Notepad++» ≠ «Notepad»), шум и регистр убраны."""
    value = str(text or "").replace("++", " plus plus ").replace("+", " plus ").replace("#", " sharp ")
    words = fold(value).split()
    kept = [w for w in words if w not in _NOISE]
    return kept or words


@dataclass(frozen=True)
class AppCandidate:
    key: str                              # app_id записи каталога либо «static:<canon>»
    name: str                             # отображаемое имя
    names: tuple[str, ...]                # все формы для поиска (имя, алиасы, имя exe, статические алиасы)
    installed: bool                       # подтверждено каталогом
    canonical: str = ""                   # id из nlu.slots.APPS, если известен
    entry: Any = field(default=None, compare=False)

    @property
    def launch_name(self) -> str:
        """Строка для прежнего лаунчера: точное имя записи каталога (разрешается однозначно) либо id из APPS."""
        return self.name if self.installed else (self.canonical or self.name)


@dataclass(frozen=True)
class AppMatch:
    status: str                           # found | confirm | ambiguous | not_found
    band: str                             # high | medium | low
    confidence: float
    score: float
    candidate: AppCandidate | None = None
    candidates: tuple[AppCandidate, ...] = ()
    residue: tuple[str, ...] = ()         # хвост фразы, который кандидат не объяснил
    catalog_available: bool = False
    reason: str = ""

    @property
    def name(self) -> str:
        return self.candidate.name if self.candidate else ""

    @property
    def launch_name(self) -> str:
        """Строка, которую отдаём существующему лаунчеру: точное имя записи (оно разрешается однозначно)."""
        return self.candidate.launch_name if self.candidate else ""


def _key(text: str) -> str:
    return " ".join(_tokens(text))


def _exe_stem(entry: Any) -> str:
    try:
        exe = entry.exe_path()
    except Exception:  # noqa: BLE001 — запись может быть неполной
        exe = ""
    return os.path.basename(str(exe).replace("\\", "/")).rsplit(".", 1)[0] if exe else ""


def _canon_of(names: Iterable[str]) -> str:
    keys = {_key(n) for n in names if _key(n)}
    for canon, search in SEARCH_NAMES.items():
        if keys & {_key(s) for s in search}:
            return canon
    return ""


def build_candidates(entries: Sequence[Any]) -> list[AppCandidate]:
    """Записи каталога → кандидаты; статические русские алиасы привязываются только к реально найденным."""
    out: list[AppCandidate] = []
    seen: dict[str, int] = {}
    for entry in entries:
        name = str(getattr(entry, "name", "") or "").strip()
        if not name:
            continue
        names = [name, *[str(a) for a in getattr(entry, "aliases", ()) or ()]]
        stem = _exe_stem(entry)
        if stem:
            names.append(stem)
        canon = _canon_of(names)
        if canon:
            names.extend(APPS.get(canon, ()))
            names.extend(SEARCH_NAMES.get(canon, ()))
        key = _key(name)
        if key in seen:                   # ярлык + exe одного приложения: один кандидат, лучшая запись первой
            prev = out[seen[key]]
            out[seen[key]] = AppCandidate(prev.key, prev.name, tuple(dict.fromkeys((*prev.names, *names))),
                                          True, prev.canonical or canon, prev.entry)
            continue
        seen[key] = len(out)
        out.append(AppCandidate(str(getattr(entry, "app_id", name)), name, tuple(dict.fromkeys(names)), True,
                                canon, entry))
    return out


def static_candidates() -> list[AppCandidate]:
    """Резервный набор без подтверждения установки (каталог недоступен)."""
    out = []
    for canon, aliases in APPS.items():
        names = tuple(dict.fromkeys((*SEARCH_NAMES.get(canon, ()), *aliases, canon.replace("_", " "))))
        out.append(AppCandidate(f"static:{canon}", (SEARCH_NAMES.get(canon) or (names[0],))[0], names, False, canon))
    return out


def _forms(query: list[str]) -> list[list[str]]:
    stemmed = [ru_stem(t) for t in query]
    return [query] if stemmed == query else [query, stemmed]


def _phrase_similarity(q: Sequence[str], n: Sequence[str]) -> float:
    return token_similarity("".join(q), "".join(n))


class AppUnderstanding:
    """Фонетический разбор названия приложения. Потокобезопасен для чтения (кэш заменяется целиком)."""

    def __init__(self, entries_provider: Callable[[], Sequence[Any]] | None = None, *,
                 static_fallback: bool = True) -> None:
        self._provider = entries_provider
        self._static_fallback = static_fallback
        self._sig: tuple | None = None
        self._cands: list[AppCandidate] = []
        self._vocab: frozenset[str] = frozenset()
        self._available = False

    # ---------------------------------------------------------------- кандидаты
    def _refresh(self) -> None:
        entries: Sequence[Any] = ()
        if self._provider is not None:
            try:
                entries = list(self._provider() or ())
            except Exception:  # noqa: BLE001 — каталог не должен ломать разбор речи
                log.warning("app catalog provider failed", exc_info=True)
        sig = tuple(sorted((str(getattr(e, "app_id", "")), str(getattr(e, "name", ""))) for e in entries))
        if sig == self._sig:
            return
        self._sig = sig
        self._available = bool(entries)
        cands = build_candidates(entries)
        if not cands and self._static_fallback:
            cands = static_candidates()
        self._cands = cands
        vocab: set[str] = set()
        for cand in cands:
            for name in cand.names:
                vocab.update(t for t in _tokens(name) if t not in _DECOR and len(t) >= 3 and not t.isdigit())
        self._vocab = frozenset(vocab)

    @property
    def catalog_available(self) -> bool:
        self._refresh()
        return self._available

    def candidates(self) -> list[AppCandidate]:
        self._refresh()
        return list(self._cands)

    # ---------------------------------------------------------------- оценка
    def _vocab_hit(self, tok: str) -> float:
        """Насколько слово похоже на слово из названий других программ (в том числе на его начало: «лаунж» → «launcher»)."""
        sk = skeleton(tok)
        best = 0.0
        for v in self._vocab:
            if abs(len(v) - len(tok)) <= 4:
                best = max(best, token_similarity(tok, v))
            if len(sk) >= 2 and len(v) > len(tok) and skeleton(v).startswith(sk):
                best = max(best, 0.85)          # оборванное слово: ASR часто теряет окончание
        return best

    def _residue_penalty(self, residue: Sequence[str]) -> float:
        penalty = 0.0
        for tok in residue:
            penalty += CONTRADICTION_PENALTY if self._vocab_hit(tok) >= VOCAB_HIT else RESIDUE_PENALTY
        return min(penalty, RESIDUE_PENALTY_CAP)

    def _score_name(self, forms: list[list[str]], name: str) -> tuple[float, tuple[str, ...]]:
        n_full = _tokens(name)
        n_core = [t for t in n_full if t not in _DECOR and not re.fullmatch(r"[0-9]{1,4}", t)] or n_full
        variants = [(n_full, 0.0)]
        if n_core != n_full:
            variants.append((n_core, 0.02))
        best, best_res = 0.0, ()
        for q in forms:
            for n, cost in variants:
                for k in range(len(q), 0, -1):
                    sim = _phrase_similarity(q[:k], n)
                    if sim < 0.5:
                        continue
                    residue = tuple(q[k:])
                    score = sim - cost - (self._residue_penalty(residue) if residue else 0.0)
                    if score > best:
                        best, best_res = score, residue
        return max(0.0, best), best_res

    def interpret(self, spoken: str) -> AppMatch:
        self._refresh()
        query = _tokens(spoken)
        if not query or not self._cands:
            return AppMatch("not_found", "low", 0.0, 0.0, reason="empty_query" if not query else "no_candidates",
                            catalog_available=self._available)
        forms = _forms(query)
        scored: list[tuple[float, AppCandidate, tuple[str, ...]]] = []
        for cand in self._cands:
            top, res = 0.0, ()
            for name in cand.names:
                s, r = self._score_name(forms, name)
                if s > top or (s == top and len(r) < len(res)):
                    top, res = s, r
            if top > 0.0:
                scored.append((top + (0.01 if cand.installed else 0.0), cand, res))
        scored.sort(key=lambda t: (-t[0], t[1].name.casefold()))
        if not scored or scored[0][0] < MEDIUM_MIN:
            return AppMatch("not_found", "low", scored[0][0] if scored else 0.0, scored[0][0] if scored else 0.0,
                            candidate=None, candidates=tuple(c for _, c, _ in scored[:3]),
                            catalog_available=self._available, reason="below_threshold")
        top_score, top_cand, residue = scored[0]
        rivals = [(s, c) for s, c, _ in scored[1:] if c.key != top_cand.key and top_score - s < MARGIN_MIN and s >= MEDIUM_MIN]
        if rivals:
            group = (top_cand, *[c for _, c in rivals][:4])
            return AppMatch("ambiguous", "medium", round(top_score * 0.6, 3), round(top_score, 3), None, group,
                            residue, self._available, "close_rivals")
        confidence = min(top_score, 0.99)
        reason = "catalog_confirmed" if top_cand.installed else "unconfirmed_static"
        if not top_cand.installed:
            confidence = min(confidence, UNCONFIRMED_CAP)
        band = "high" if confidence >= HIGH_MIN else "medium"
        status = "found" if band == "high" else "confirm"
        return AppMatch(status, band, round(confidence, 3), round(top_score, 3), top_cand,
                        (top_cand,), residue, self._available, reason)
