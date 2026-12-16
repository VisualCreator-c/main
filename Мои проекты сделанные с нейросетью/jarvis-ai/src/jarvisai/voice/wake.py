"""Wake-word «Jarvis»/«Джарвис»: варианты написания, грамматика Vosk, правила против ложных срабатываний.

Режимы:
* grammar — Vosk с узкой грамматикой [варианты, "[unk]"]: дёшево и точно, но слово должно быть в словаре
  модели (проверяется по words.txt модели, если файл есть);
* free — полный словарь + нечёткое сравнение первых слов с вариантами (если слова нет в словаре или
  словарь неизвестен): дороже, но работает с любой моделью. Выбирает `choose_mode`.
Правила против ложных срабатываний (`WakeMatcher.match`): слово должно стоять в начале фразы (после до двух
вводных слов вроде «эй, привет» или короткого фонетического начала), уверенность выше порога из настроек, дальше пайплайн добавляет
охранный интервал после своей речи и после ответа. Для конкретных подтверждённых ошибок Vosk доступны
ограниченные фонетические алиасы: они требуют последующей команды или очень высокой уверенности в
одиночном обращении, чтобы не активироваться на произвольные похожие слова.
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass

from jarvisai.voice.stt import SttResult, Word

WAKE_VARIANTS: dict[str, tuple[str, ...]] = {
    "ru": ("джарвис", "джарвиз", "джарвес", "джервис", "жарвис", "джарвисе"),
    "en": ("jarvis", "jarvice", "jervis"),
}
# Observed Vosk confusions from real Windows recordings. These are deliberately
# kept separate from the canonical wake vocabulary: they may only be accepted
# with corroborating command context (or unusually high confidence alone).
WAKE_TOKEN_ALIASES: dict[str, dict[str, str]] = {
    "ru": {"харрис": "джарвис", "гаррис": "джарвис"},
    "en": {},
}
# Multi-token confusions must be grounded in an actual transcript. The English
# phrase below was observed in the user's microphone test instead of "Jarvis".
# Require a command verb after it so ordinary conversation is not enough.
WAKE_PHRASE_ALIASES: dict[str, tuple[tuple[tuple[str, ...], str], ...]] = {
    "ru": ((("джар", "вис"), "джарвис"), (("джар", "виз"), "джарвис")),
    "en": ((("god", "of", "us"), "jarvis"),),
}
WAKE_COMMAND_STARTERS: dict[str, set[str]] = {
    "ru": {
        "открой", "открыть", "запусти", "запустить", "включи", "выключи", "найди", "найти",
        "сверни", "разверни", "закрой", "закрыть", "переключись", "перейди", "создай",
        "сделай", "поставь", "увеличь", "уменьши", "покажи", "перемести", "напечатай",
        "скопируй", "удали", "сохрани", "найди", "поищи", "запиши", "скачай", "выполни", "реши", "проверь", "прокрути", "пролистай",
    },
    "en": {
        "open", "launch", "start", "run", "close", "quit", "minimize", "maximize", "restore",
        "switch", "find", "search", "create", "make", "increase", "decrease", "set", "play",
        "pause", "stop", "show", "take", "capture", "move", "type", "copy", "delete",
        "save", "download", "install", "turn", "mute", "unmute", "complete", "perform", "check", "focus", "scroll",
    },
}
ALIAS_MIN_WORD_CONF = 0.40
ALIAS_MIN_RESULT_CONF = 0.65
FILLERS = {"эй", "hey", "ok", "okay", "окей", "ну", "а", "и", "привет", "hi", "hello", "слушай"}
UNK = "[unk]"


def normalize_token(token: str) -> str:
    value = token.strip().lower().replace("ё", "е").strip(".,!?;:«»\"'")
    # Vosk may emit a stutter as one hyphenated token: ``дж-джарвис``.
    match = re.fullmatch(r"([а-яa-z]{1,5})[-–—]([а-яa-z]+)", value)
    if match and match.group(2).startswith(match.group(1)):
        value = match.group(2)
    return value.strip("-–—")


def _is_stutter_prefix(token: str, following: str) -> bool:
    """Recognize a short abandoned wake-word prefix before its complete correction."""
    a, b = normalize_token(token), normalize_token(following)
    return 2 <= len(a) <= 4 and len(b) >= 5 and b.startswith(a) and b in all_variants()


def variant_language(word: str) -> str:
    """Язык канонического варианта wake-word ("ru"/"en") или пустая строка."""
    for lang, variants in WAKE_VARIANTS.items():
        if word in variants:
            return lang
    return ""


def all_variants(lang: str | None = None) -> tuple[str, ...]:
    if lang:
        return WAKE_VARIANTS.get(lang, ())
    return WAKE_VARIANTS["ru"] + WAKE_VARIANTS["en"]


def choose_mode(
    lang: str, vocabulary: set[str] | None, *, dynamic_grammar: bool = False
) -> tuple[str, list[str]]:
    """Выбирает ограниченную грамматику, если её можно обосновать структурой модели.

    Если words.txt присутствует, используем только варианты, подтверждённые словарём.
    Если файл отсутствует, но у модели есть динамический lookahead-граф, передаём
    варианты Vosk: словарь small-модели встроен в FST и не обязан быть доступен как текст.
    """
    variants = all_variants(lang)
    if vocabulary is None:
        return ("grammar", list(variants)) if dynamic_grammar and variants else ("free", [])
    usable = [v for v in variants if v in vocabulary]
    if lang == "ru":
        usable += [" ".join(phrase) for phrase, _ in WAKE_PHRASE_ALIASES[lang]
                   if all(word in vocabulary for word in phrase)]
    return ("grammar", usable) if usable else ("free", [])


def build_grammar(variants: list[str]) -> list[str]:
    return [*variants, UNK]


def grammar_json(variants: list[str]) -> str:
    return json.dumps(build_grammar(variants), ensure_ascii=False)


def min_conf(threshold: float) -> float:
    """Настраиваемый порог 0..1 → минимальная уверенность слова (0,30…0,90).

    The old 0.35 floor made quiet but otherwise exact grammar matches unnecessarily
    fragile at the default slider position. The detector still requires a wake token
    at the beginning of the segment; lowering this floor does not accept arbitrary text.
    """
    return 0.30 + 0.6 * max(0.0, min(1.0, threshold))


def similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


@dataclass(frozen=True)
class WakeHit:
    word: str
    score: float
    end: float                 # время конца слова в сегменте (с)
    index: int
    span: int = 1


class WakeMatcher:
    def __init__(self, lang: str = "ru", threshold: float = 0.5, mode: str = "grammar") -> None:
        self.lang, self.threshold, self.mode = lang, threshold, mode

    def _best_variant(self, token: str) -> tuple[str, float]:
        best, best_s = "", 0.0
        # Very short tokens (e.g. "эй" / "hey") can have a misleadingly high
        # SequenceMatcher ratio against a much longer wake word. They are handled
        # as fillers before matching, and short tokens are never fuzzy candidates.
        if len(token) < 4:
            return best, best_s
        # Compare only against variants for the recognizer's language.
        for variant in all_variants(self.lang):
            score = similarity(token, variant)
            if score > best_s:
                best, best_s = variant, score
        return best, best_s

    def _command_context(self, words: list[Word], start: int) -> bool:
        """Return True when a recognized command verb follows a weak wake alias."""
        starters = WAKE_COMMAND_STARTERS.get(self.lang, set())
        tail = [normalize_token(w.word) for w in words[start:start + 6]]
        return any(token in starters for token in tail)

    def _alias_candidate(
        self, words: list[Word], index: int, res: SttResult, required_conf: float
    ) -> tuple[str, float, float, int, str] | None:
        """Resolve only known Vosk confusions, with phrase-level corroboration.

        Returns (canonical word, score, end time, token span, method). Weak aliases
        require a following command verb. A standalone alias is accepted only at
        high confidence, so a surname in ordinary speech is less likely to wake Jarvis.
        """
        tokens = [normalize_token(w.word) for w in words]
        token = tokens[index]
        alias_target = WAKE_TOKEN_ALIASES.get(self.lang, {}).get(token)
        span = 1
        method = "phonetic_alias"
        if alias_target is None:
            for phrase, target in WAKE_PHRASE_ALIASES.get(self.lang, ()):
                size = len(phrase)
                if tuple(tokens[index:index + size]) == phrase:
                    alias_target, span = target, size
                    method = "phrase_alias"
                    break
        if alias_target is None:
            return None

        alias_words = words[index:index + span]
        if len(alias_words) != span:
            return None
        word_conf = min((w.conf for w in alias_words), default=0.0)
        command_follows = self._command_context(words, index + span)
        strong_standalone = (
            index + span == len(words)
            and word_conf >= 0.82
            and res.conf >= 0.82
        )
        if word_conf < ALIAS_MIN_WORD_CONF or res.conf < ALIAS_MIN_RESULT_CONF:
            return None
        if not command_follows and not strong_standalone:
            return None

        # Phrase confidence corroborates a weakly recognized wake token; it does
        # not bypass the user's configured threshold.
        score = 0.40 * word_conf + 0.60 * res.conf
        if score < required_conf:
            return None
        return alias_target, score, alias_words[-1].end, span, method

    def _evaluate(self, res: SttResult) -> tuple[WakeHit | None, dict]:
        words: list[Word] = list(res.words)
        if not words and res.text.strip():
            words = [Word(t, res.conf or 1.0) for t in res.text.split()]

        required_conf = min_conf(self.threshold)
        fuzzy_required = 0.72 + 0.2 * self.threshold
        details: list[dict] = []
        hit: WakeHit | None = None
        stop_reason = "no_candidate"
        lang_variants = set(all_variants(self.lang))

        for i, word in enumerate(words):
            token = normalize_token(word.word)
            best_variant, raw_similarity = self._best_variant(token) if token and token != UNK else ("", 0.0)
            exact = token in lang_variants
            candidate_score = 0.0
            candidate_word = ""
            candidate_end = word.end
            candidate_span = 1
            method = "none"
            reason = "not_similar"

            if i >= 3:
                reason = "outside_prefix_window"
            else:
                prefix_words = [normalize_token(x.word) for x in words[:i]]
                blocked_prefix = any(
                    prev != UNK and prev not in FILLERS
                    and not _is_stutter_prefix(prev, token)
                    for prev in prefix_words
                )
                if blocked_prefix:
                    reason = "wake_word_not_at_start"
                    stop_reason = reason
                else:
                    if token in FILLERS:
                        reason = "filler"
                    elif i + 1 < len(words) and _is_stutter_prefix(token, words[i + 1].word):
                        reason = "stutter_prefix"
                    else:
                        alias = self._alias_candidate(words, i, res, required_conf)
                        if alias is not None:
                            candidate_word, candidate_score, candidate_end, candidate_span, method = alias
                            best_variant = candidate_word
                            raw_similarity = 1.0
                        elif token in WAKE_TOKEN_ALIASES.get(self.lang, {}):
                            reason = "alias_needs_command_context_or_higher_confidence"
                        elif any(
                            tuple(normalize_token(w.word) for w in words[i:i + len(phrase)]) == phrase
                            for phrase, _ in WAKE_PHRASE_ALIASES.get(self.lang, ())
                        ):
                            reason = "phrase_alias_needs_command_context_or_higher_confidence"
                        elif exact:
                            candidate_word = token
                            candidate_score = word.conf
                            method = "exact"
                        elif self.mode == "free" and raw_similarity >= fuzzy_required:
                            candidate_word = token
                            candidate_score = word.conf * raw_similarity
                            method = "fuzzy"
                        elif self.mode == "free" and token not in FILLERS and i + 1 < len(words):
                            joined = token + normalize_token(words[i + 1].word)
                            joined_variant, joined_similarity = self._best_variant(joined)
                            if joined_similarity >= 0.8:
                                candidate_word = joined_variant
                                candidate_score = word.conf * joined_similarity
                                candidate_end = words[i + 1].end
                                best_variant, raw_similarity = joined_variant, joined_similarity
                                candidate_span = 2
                                method = "joined_tokens"

                    if candidate_word:
                        if candidate_score >= required_conf:
                            reason = "accepted"
                            hit = WakeHit(candidate_word, round(candidate_score, 3), candidate_end, i, candidate_span)
                            stop_reason = "matched"
                        else:
                            reason = "below_confidence_threshold"
                            stop_reason = reason
                    elif reason not in ("wake_word_not_at_start", "filler", "stutter_prefix") and not reason.startswith("alias_") and not reason.startswith("phrase_alias_"):
                        reason = "no_candidate"

            details.append({
                "index": i,
                "token": word.word,
                "normalized": token,
                "word_confidence": round(float(word.conf), 3),
                "closest_variant": best_variant,
                "similarity": round(float(raw_similarity), 3),
                "method": method,
                "candidate_score": round(float(candidate_score), 3),
                "required_confidence": round(float(required_conf), 3),
                "decision": reason,
            })
            for offset in range(1, candidate_span):
                if i + offset < len(words):
                    alias_word = words[i + offset]
                    details.append({
                        "index": i + offset,
                        "token": alias_word.word,
                        "normalized": normalize_token(alias_word.word),
                        "word_confidence": round(float(alias_word.conf), 3),
                        "closest_variant": candidate_word,
                        "similarity": 1.0,
                        "method": method,
                        "candidate_score": round(float(candidate_score), 3),
                        "required_confidence": round(float(required_conf), 3),
                        "decision": "part_of_wake_alias" if candidate_word else "not_evaluated",
                    })

            if hit is not None or stop_reason in ("below_confidence_threshold", "wake_word_not_at_start"):
                break

        # Include unexamined tokens in diagnostic output without allowing them
        # to affect the actual wake decision. Explain why evaluation stopped.
        if hit is not None:
            unexamined_reason = "not_evaluated_after_match"
        elif stop_reason == "below_confidence_threshold":
            unexamined_reason = "not_evaluated_after_low_confidence_candidate"
        elif stop_reason == "wake_word_not_at_start":
            unexamined_reason = "not_evaluated_after_non_filler_prefix"
        else:
            unexamined_reason = "outside_prefix_window"
        if len(details) < len(words):
            next_index = len(details)
            for i in range(next_index, len(words)):
                word = words[i]
                token = normalize_token(word.word)
                best, sim = self._best_variant(token) if token and token != UNK else ("", 0.0)
                details.append({
                    "index": i, "token": word.word, "normalized": token,
                    "word_confidence": round(float(word.conf), 3),
                    "closest_variant": best, "similarity": round(float(sim), 3),
                    "method": "none", "candidate_score": 0.0,
                    "required_confidence": round(float(required_conf), 3),
                    "decision": unexamined_reason,
                })

        diagnostic = {
            "transcript": res.text,
            "language": res.lang,
            "result_confidence": round(float(res.conf), 3),
            "mode": self.mode,
            "threshold": round(float(self.threshold), 3),
            "required_confidence": round(float(required_conf), 3),
            "fuzzy_required_similarity": round(float(fuzzy_required), 3),
            "matched": hit is not None,
            "decision": stop_reason,
            "tokens": details,
        }
        return hit, diagnostic

    def diagnose(self, res: SttResult) -> dict:
        """Return the exact token-level evidence used by the wake matcher."""
        return self._evaluate(res)[1]

    def match_with_diagnostics(self, res: SttResult) -> tuple[WakeHit | None, dict]:
        """Evaluate once and return both the decision and its diagnostic evidence."""
        return self._evaluate(res)

    def match(self, res: SttResult) -> WakeHit | None:
        return self._evaluate(res)[0]

