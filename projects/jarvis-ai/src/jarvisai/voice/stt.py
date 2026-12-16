"""STT на Vosk: загрузка компактных моделей по требованию, распознаватели, выбор языка.

Всё локально. Модуль `vosk` импортируется только при реальной загрузке модели — остальной код
работает с протоколами `Recognizer`/`SttBackend`, поэтому тестируется на заглушках.
В памяти держим только нужные модели: вторая модель (для автоопределения языка) грузится по
требованию и выгружается после простоя (`ModelPool.maintain`).
"""
from __future__ import annotations

import glob
import json
import logging
import os
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from jarvisai.settings.paths import resource_path
from typing import Any, Protocol

from jarvisai.voice.vad import SAMPLE_RATE

log = logging.getLogger(__name__)
MODEL_PATTERNS = {"ru": ("vosk-model-small-ru*", "vosk-model-ru*"),
                  "en": ("vosk-model-small-en-us*", "vosk-model-en-us*", "vosk-model-small-en*")}
UNLOAD_IDLE_SECONDS = 90.0


@dataclass(frozen=True)
class Word:
    word: str
    conf: float = 1.0
    start: float = 0.0
    end: float = 0.0


@dataclass(frozen=True)
class SttResult:
    text: str = ""
    conf: float = 0.0                       # средняя уверенность по словам (0, если слов нет)
    words: tuple[Word, ...] = ()
    lang: str = "ru"

    @property
    def empty(self) -> bool:
        return not self.text.strip() or self.text.strip() == "[unk]"


def parse_vosk_json(raw: str, lang: str) -> SttResult:
    try:
        d = json.loads(raw)
    except ValueError:
        return SttResult(lang=lang)
    text = str(d.get("text", "")).strip()
    words = tuple(Word(str(w.get("word", "")), float(w.get("conf", 1.0)), float(w.get("start", 0.0)),
                       float(w.get("end", 0.0))) for w in d.get("result", []) or [])
    real = [w for w in words if w.word != "[unk]"]
    conf = sum(w.conf for w in real) / len(real) if real else (1.0 if text and not words else 0.0)
    return SttResult(text, conf, words, lang)


class Recognizer(Protocol):
    def accept(self, pcm: bytes) -> bool: ...       # True — движок сам закончил фразу
    def partial(self) -> str: ...
    def result(self) -> SttResult: ...
    def final(self) -> SttResult: ...
    def reset(self) -> None: ...


class SttBackend(Protocol):
    def available_languages(self) -> list[str]: ...
    def load(self, lang: str) -> None: ...
    def unload(self, lang: str) -> None: ...
    def loaded(self) -> list[str]: ...
    def recognizer(self, lang: str, grammar: list[str] | None = None) -> Recognizer: ...
    def vocabulary(self, lang: str) -> set[str] | None: ...
    def supports_dynamic_grammar(self, lang: str) -> bool: ...


def default_model_roots() -> list[Path]:
    roots: list[Path] = []
    env = os.environ.get("JARVISAI_VOSK_MODELS")
    if env:
        roots += [Path(p) for p in env.split(os.pathsep) if p]
    try:
        from jarvisai.settings.paths import app_data_dir
        roots.append(app_data_dir() / "models" / "vosk")
    except Exception:
        log.debug("app data dir unavailable", exc_info=True)
    roots.append(resource_path("models/vosk"))      # рядом с проектом
    return roots


def find_model_dir(lang: str, roots: list[Path] | None = None) -> Path | None:
    for root in roots if roots is not None else default_model_roots():
        for pattern in MODEL_PATTERNS.get(lang, ()):
            for hit in sorted(glob.glob(str(root / pattern)), reverse=True):
                p = Path(hit)
                if p.is_dir() and (p / "am").exists():       # каталог Kaldi-модели Vosk содержит «am»
                    return p
    return None


def load_vocabulary(model_dir: Path) -> set[str] | None:
    """Слова модели из words.txt (формат «слово номер»); small-модели могут не поставлять этот файл."""
    for rel in ("graph/words.txt", "words.txt", "am/words.txt"):
        f = model_dir / rel
        if f.is_file():
            try:
                with open(f, encoding="utf-8", errors="replace") as fh:
                    return {line.split(" ", 1)[0].strip() for line in fh if line.strip()}
            except OSError:
                return None
    return None


def supports_dynamic_grammar(model_dir: Path) -> bool:
    """Проверяет наличие динамического графа Vosk, не полагаясь на необязательный words.txt.

    Компактные модели Vosk могут не поставлять читаемый список слов, но содержать
    граф lookahead (Gr.fst + HCLr.fst), который позволяет KaldiRecognizer принимать
    ограниченную грамматику во время выполнения. Статический HCLG.fst сам по себе
    такой возможности не даёт.
    """
    graph = model_dir / "graph"
    return (graph / "Gr.fst").is_file() and (graph / "HCLr.fst").is_file()


class _VoskRecognizer:
    def __init__(self, rec: Any, lang: str) -> None:
        self._rec, self._lang = rec, lang
        self._samples = self._segment_start = 0

    def accept(self, pcm: bytes) -> bool:
        self._samples += len(pcm) // 2  # 16-bit mono PCM
        return bool(self._rec.AcceptWaveform(pcm))

    def partial(self) -> str:
        try:
            return str(json.loads(self._rec.PartialResult()).get("partial", ""))
        except ValueError:
            return ""

    def _segment_result(self, raw: str) -> SttResult:
        result = parse_vosk_json(raw, self._lang)
        if not self._segment_start or not result.words:
            return result
        # Vosk timestamps are elapsed time since the recognizer was created, even after Reset.
        # Wake audio is buffered per segment, so consumers need times relative to its start.
        offset = self._segment_start / SAMPLE_RATE
        words = tuple(replace(word, start=max(0.0, word.start - offset), end=max(0.0, word.end - offset))
                      for word in result.words)
        return replace(result, words=words)

    def result(self) -> SttResult:
        return self._segment_result(self._rec.Result())

    def final(self) -> SttResult:
        res = self._segment_result(self._rec.FinalResult())
        self.reset()
        return res

    def reset(self) -> None:
        """Discard any buffered audio without producing a recognized phrase."""
        reset = getattr(self._rec, "Reset", None)
        if callable(reset):
            reset()
        self._segment_start = self._samples


class VoskBackend:
    def __init__(self, roots: list[Path] | None = None, vosk_module: Any = None) -> None:
        self._roots = roots
        self._vosk = vosk_module
        self._models: dict[str, Any] = {}
        self._dirs: dict[str, Path | None] = {}

    def _module(self) -> Any:
        if self._vosk is None:
            import vosk                       # noqa: PLC0415 — по требованию
            try:
                vosk.SetLogLevel(-1)
            except Exception:
                pass
            self._vosk = vosk
        return self._vosk

    def model_dir(self, lang: str) -> Path | None:
        if lang not in self._dirs:
            self._dirs[lang] = find_model_dir(lang, self._roots)
        return self._dirs[lang]

    def available_languages(self) -> list[str]:
        return [lang for lang in ("ru", "en") if self.model_dir(lang) is not None]

    def load(self, lang: str) -> None:
        if lang in self._models:
            return
        d = self.model_dir(lang)
        if d is None:
            raise FileNotFoundError(f"vosk model for '{lang}' not found")
        t0 = time.monotonic()
        self._models[lang] = self._module().Model(str(d))
        log.info("vosk model %s loaded in %.1f s", d.name, time.monotonic() - t0)

    def unload(self, lang: str) -> None:
        if self._models.pop(lang, None) is not None:
            log.info("vosk model %s unloaded", lang)

    def loaded(self) -> list[str]:
        return list(self._models)

    def recognizer(self, lang: str, grammar: list[str] | None = None) -> Recognizer:
        self.load(lang)
        vosk = self._module()
        if grammar:
            rec = vosk.KaldiRecognizer(self._models[lang], SAMPLE_RATE, json.dumps(grammar, ensure_ascii=False))
        else:
            rec = vosk.KaldiRecognizer(self._models[lang], SAMPLE_RATE)
        try:
            rec.SetWords(True)
        except Exception:
            pass
        return _VoskRecognizer(rec, lang)

    def vocabulary(self, lang: str) -> set[str] | None:
        d = self.model_dir(lang)
        return load_vocabulary(d) if d else None

    def wake_vocabulary(self, lang: str, words: set[str]) -> set[str] | None:
        """Probe the loaded symbol table, also on small models without words.txt."""
        self.load(lang)
        find_word = getattr(self._models[lang], "vosk_model_find_word", None)
        if callable(find_word):
            try:
                return {word for word in words if find_word(word) >= 0}
            except (AttributeError, TypeError, RuntimeError):
                log.debug("Vosk symbol lookup unavailable for %s", lang, exc_info=True)
        return self.vocabulary(lang)

    def supports_dynamic_grammar(self, lang: str) -> bool:
        d = self.model_dir(lang)
        return supports_dynamic_grammar(d) if d else False


@dataclass
class ModelPool:
    """Ленивая загрузка и выгрузка по простою. Модель, нужная для ожидания wake-word, не выгружается."""
    backend: SttBackend
    clock: Any = time.monotonic
    _used: dict[str, float] = field(default_factory=dict)
    pinned: set[str] = field(default_factory=set)

    def get(self, lang: str) -> None:
        self.backend.load(lang)
        self._used[lang] = self.clock()

    def touch(self, lang: str) -> None:
        self._used[lang] = self.clock()

    def maintain(self) -> list[str]:
        """Выгружает модели, не нужные дольше UNLOAD_IDLE_SECONDS. Возвращает выгруженные."""
        now, gone = self.clock(), []
        for lang in list(self.backend.loaded()):
            if lang in self.pinned:
                continue
            if now - self._used.get(lang, 0.0) > UNLOAD_IDLE_SECONDS:
                self.backend.unload(lang)
                gone.append(lang)
        return gone


def score(result: SttResult) -> float:
    """Оценка результата для сравнения языков: уверенность × доля «настоящих» слов."""
    if result.empty:
        return 0.0
    real = [w for w in result.words if w.word != "[unk]"]
    total = len(result.words) or 1
    return result.conf * (len(real) / total if result.words else 1.0)


def choose_best(results: dict[str, SttResult], primary: str, margin: float = 0.08) -> SttResult:
    """Выбирает результат лучшего языка; основной язык предпочитается при близких оценках."""
    best = results.get(primary) or next(iter(results.values()))
    for lang, res in results.items():
        if lang != primary and score(res) > score(best) + margin:
            best = res
    return best
