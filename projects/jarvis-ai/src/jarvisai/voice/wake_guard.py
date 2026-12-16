"""Защита wake-word от ложных срабатываний: проверка кандидата «вторым мнением».

Узкая грамматика Vosk ([«джарвис», [unk]]) любой звук старается превратить в «джарвис», поэтому обычная
команда («создай фал») может дать кандидата. Защита работает только на кандидате (не на каждом кадре,
скорость детектора не меняется) и только отвергает:
* A. свободное распознавание начинается с командного глагола («создай …») — это команда, а не обращение;
* B. первое значимое слово свободного распознавания не похоже ни на один вариант имени;
* C. сегмент из одного слова заведомо длиннее любого произнесения имени.
Пустой результат второго мнения ничего не опровергает (принимаем). Разбор команды от wake-word отделён:
здесь нет ни NLU, ни каталога приложений.
"""
from __future__ import annotations

from dataclasses import dataclass

from jarvisai.voice import wake as wakemod

MIN_FIRST_WORD_SIMILARITY = 0.55
MAX_SINGLE_WORD_SECONDS = 2.0


@dataclass(frozen=True)
class WakeVerdict:
    ok: bool
    reason: str


def verify_wake(free_text: str, lang: str, *, segment_seconds: float = 0.0, wake_token_count: int = 1) -> WakeVerdict:
    tokens = [t for t in (wakemod.normalize_token(x) for x in str(free_text or "").split()) if t and t != wakemod.UNK]
    if not tokens:
        if wake_token_count == 1 and segment_seconds > MAX_SINGLE_WORD_SECONDS:
            return WakeVerdict(False, "implausible_duration")
        return WakeVerdict(True, "no_second_opinion")
    significant = [t for t in tokens if t not in wakemod.FILLERS]
    if not significant:
        return WakeVerdict(True, "fillers_only")
    starters = wakemod.WAKE_COMMAND_STARTERS.get(lang, set()) | wakemod.WAKE_COMMAND_STARTERS.get(
        "en" if lang == "ru" else "ru", set())
    if len(significant) >= 2 and wakemod._is_stutter_prefix(significant[0], significant[1]):
        significant = significant[1:]
    first = significant[0]
    variants = set(wakemod.all_variants()) | set(wakemod.WAKE_TOKEN_ALIASES.get(lang, {}))
    if first in variants:
        return WakeVerdict(True, "second_opinion_confirms")
    if any(tuple(significant[:len(phrase)]) == phrase
           for phrase, _ in wakemod.WAKE_PHRASE_ALIASES.get(lang, ())):
        return WakeVerdict(True, "phrase_alias")
    if first in starters:
        return WakeVerdict(False, "command_speech_not_wake")
    best = max((wakemod.similarity(first, v) for v in variants), default=0.0)
    if best < MIN_FIRST_WORD_SIMILARITY:
        return WakeVerdict(False, "second_opinion_mismatch")
    return WakeVerdict(True, "similar_enough")
