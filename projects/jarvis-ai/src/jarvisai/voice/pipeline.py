"""Конвейер голоса: кадры микрофона → усиление → VAD → wake-word → STT. Без потоков и без Qt.

`feed(frame)` вызывается из аудио-потока воркера и возвращает события; время — по числу кадров
(20 мс), поэтому конвейер детерминирован и проверяется синтетическим звуком.

Состояния: stopped (микрофон не нужен) → waiting (ждём «Jarvis»: в простое работает только дешёвый
VAD, распознаватель получает звук лишь во время речи) → listening (идёт команда).
"""
from __future__ import annotations

import logging
from time import monotonic
from collections import deque
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from jarvisai.voice import wake as wakemod
from jarvisai.voice.activation import parse_wake_utterance
from jarvisai.voice.interrupt import STOP_PHRASES, WAKE_NAMES, is_stop, phrase
from jarvisai.voice.wake_guard import verify_wake
from jarvisai.voice.stt import ModelPool, Recognizer, SttBackend, SttResult, choose_best
from jarvisai.voice.vad import FRAME_SEC, Vad, frame_db, input_gain, level_from_db

log = logging.getLogger(__name__)
PREROLL_FRAMES = 20            # 400 мс звука до срабатывания VAD (не обрезать тихое начало wake-word)
LEVEL_EVERY = 3                # кадров между событиями уровня (60 мс)
PARTIAL_EVERY = 5              # кадров между запросами частичного результата (100 мс)
AUTO_CONF_OK = 0.90            # при неуверенном/смешанном произношении проверяем и вторую локальную модель
WAKE_VAD_BONUS = 0.20
WAKE_ABS_FLOOR_DB = -63.0
WAKE_START_FRAMES = 1
MAX_WAKE_RECHECK_SECONDS = 2.4
COMMAND_VAD_BONUS = 0.15
COMMAND_START_FRAMES = 2
ASR_GAIN_CEILING = 16.0
ASR_TARGET_DB = -23.0
MANUAL_ECHO_TAIL = 0.08



class SttUnavailable(Exception):
    """Нет ни одной модели Vosk."""


@dataclass
class PipelineConfig:
    sensitivity: float = 0.65
    wake_enabled: bool = True
    wake_threshold: float = 0.32
    stt_language: str = "auto"            # auto | ru | en
    ui_language: str = "ru"
    start_timeout: float = 8.0            # даём время произнести команду после активации
    max_command: float = 15.0
    end_silence: float = 0.62              # пауза, завершающая команду
    wake_end_silence: float = 0.30
    wake_command_window: float = 0.32      # оставляем короткое окно для команды без паузы после имени
    max_wake_segment: float = 4.0
    cooldown: float = 0.5                 # после срабатывания/команды wake-word игнорируется
    tail_guard: float = 0.5               # после озвучивания (эхо динамиков)
    wake_debug: bool = False              # подробный локальный вывод завершённых wake-сегментов


@dataclass
class Ev:
    kind: str                             # level | state | wake | partial | final | timeout | emergency_stop | error
    data: dict[str, Any] = field(default_factory=dict)


class VoicePipeline:
    def __init__(self, backend: SttBackend, cfg: PipelineConfig | None = None, pool: ModelPool | None = None) -> None:
        self.backend = backend
        self.pool = pool or ModelPool(backend)
        self.cfg = cfg or PipelineConfig()
        self.vad = Vad(self.cfg.sensitivity, hangover_sec=self.cfg.wake_end_silence)
        self.state = "stopped"
        self.t = 0.0
        self.muted = False
        self._spoken_phrase = ""
        self.last_lang = self.cfg.ui_language
        self.wake_mode = "grammar"
        self._n = 0
        self._gain = input_gain(self.cfg.sensitivity)
        self._level = 0.0
        self._preroll: deque[np.ndarray] = deque(maxlen=PREROLL_FRAMES)
        self._wake_rec: Recognizer | None = None
        self._wake_lang: str | None = None
        self._matcher: wakemod.WakeMatcher | None = None
        self._alternate_wake: str | None = None
        self._seg: list[np.ndarray] = []
        self._wake_pcm: list[np.ndarray] = []
        self._seg_active = False
        self._cooldown_until = 0.0
        self._guard_until = 0.0
        self._wake_echo_until = self._wake_echo_cutoff = 0.0
        # команда
        self._purpose = "command"
        self._cmd: list[np.ndarray] = []
        self._cmd_rec: Recognizer | None = None
        self._cmd_lang = "ru"
        self._cmd_parts: list[SttResult] = []
        self._heard = False
        self._cmd_t0 = 0.0
        self._last_partial = ""
        self._max_seconds = self.cfg.max_command
        self._from_wake = False
        self._wake_idle_sent = False
        self._fallback: SttResult | None = None   # команда, уже услышанная wake-распознавателем (free-режим)
        self._events: list[Ev] = []

    # ------------------------------------------------------------ управление
    def configure(self, cfg: PipelineConfig) -> list[Ev]:
        prev = self.cfg
        self.cfg = cfg
        self.vad.set_sensitivity(cfg.sensitivity)
        self._gain = input_gain(cfg.sensitivity)
        if self._matcher is not None:
            self._matcher.threshold = cfg.wake_threshold
        if (cfg.stt_language, cfg.wake_enabled) != (prev.stt_language, prev.wake_enabled):
            self._drop_wake()
        self._events = []
        if self.state == "waiting" and not cfg.wake_enabled:
            self._set_state("stopped")
        elif self.state == "waiting":
            self._ensure_wake()
        return self._take()

    def languages(self) -> list[str]:
        return self.backend.available_languages()

    def _primary_lang(self) -> str:
        langs = self.languages()
        if not langs:
            raise SttUnavailable("no vosk models")
        if self.cfg.stt_language in langs:
            return self.cfg.stt_language
        if self.cfg.stt_language != "auto":
            raise SttUnavailable(f"no vosk model for {self.cfg.stt_language}")
        return self.last_lang if self.last_lang in langs else langs[0]

    def start_wake(self) -> list[Ev]:
        """Ждать «Jarvis». Бросает SttUnavailable, если моделей нет."""
        self._events = []
        self._ensure_wake()
        self._set_state("waiting")
        return self._take()

    def start_manual(self, purpose: str = "command", max_seconds: float | None = None) -> list[Ev]:
        """Начать слушать команду сразу (кнопка, горячая клавиша, ответ на вопрос)."""
        self._events = []
        # The controller already announced listening after TTS. Keep the longer
        # echo guard for passive wake only, or the first syllable can be lost.
        self._guard_until = min(self._guard_until, self.t + MANUAL_ECHO_TAIL)
        self._wake_echo_until = self._guard_until
        self._begin_command([], purpose, speech_now=False, max_seconds=max_seconds)
        return self._take()

    def stop(self) -> list[Ev]:
        self._events = []
        self._cmd_rec, self._cmd, self._cmd_parts = None, [], []
        self._seg, self._seg_active, self._wake_pcm = [], False, []
        self._preroll.clear()
        self.vad.reset()
        self.vad.set_hangover(self.cfg.wake_end_silence)
        self._set_state("waiting" if (self.cfg.wake_enabled and self._wake_rec is not None) else "stopped")
        return self._take()

    def reset_after_error(self) -> list[Ev]:
        """Полный сброс аудиосостояния после сбоя устройства/распознавателя.

        Обычный stop сохраняет wake-recognizer для быстрого возврата в ожидание. После ошибки
        лучше пересоздать его: сбойный поток или Kaldi-recognizer не должны блокировать повторный запуск.
        """
        self._events = []
        self._cmd_rec, self._cmd, self._cmd_parts = None, [], []
        self._seg, self._seg_active, self._wake_pcm = [], False, []
        self._preroll.clear()
        self._drop_wake()
        self.vad.reset()
        self._set_state("stopped")
        return self._take()

    def set_muted(self, muted: bool, utterance: str = "") -> None:
        """During TTS accept only immediate interruption commands."""
        self._spoken_phrase = phrase(utterance) if muted else ""
        if muted == self.muted:
            return
        self.muted = muted
        self.vad.reset()
        self._seg, self._seg_active, self._wake_pcm = [], False, []
        self._preroll.clear()
        # Clear audio buffered before/during TTS so playback is never prefixed to the next wake phrase.
        if self._wake_rec is not None:
            reset = getattr(self._wake_rec, "reset", None)
            if callable(reset):
                reset()
        if not muted:
            self._guard_until = self.t + self.cfg.tail_guard
            self._wake_echo_until = self._guard_until
            self._wake_echo_cutoff = self._guard_until + 1.0
            if not self.cfg.wake_enabled and self.state == "stopped":
                self._drop_wake()

    def _drop_wake(self) -> None:
        self._wake_rec, self._matcher, self._wake_lang = None, None, None
        self.pool.pinned.clear()
        self._alternate_wake = None

    def _ensure_wake(self) -> None:
        langs = self.languages()
        if not langs:
            raise SttUnavailable("no vosk models")
        lang = self.cfg.stt_language if self.cfg.stt_language in langs else ("ru" if "ru" in langs else langs[0])
        if self._wake_rec is not None and self._wake_lang == lang:
            return
        self.pool.get(lang)
        self.pool.pinned = {lang}
        supports_grammar = getattr(self.backend, "supports_dynamic_grammar", lambda _lang: False)
        dynamic_grammar = supports_grammar(lang)
        candidates = set(wakemod.all_variants(lang))
        stop_phrases = STOP_PHRASES[lang]
        candidates.update(word for text in stop_phrases for word in text.split())
        candidates.add(wakemod.UNK)
        for phrase, _ in wakemod.WAKE_PHRASE_ALIASES.get(lang, ()):
            candidates.update(phrase)
        probe = getattr(self.backend, "wake_vocabulary", None)
        vocabulary = probe(lang, candidates) if probe is not None else self.backend.vocabulary(lang)
        mode, variants = wakemod.choose_mode(lang, vocabulary, dynamic_grammar=dynamic_grammar)
        if probe is not None and (not dynamic_grammar or (vocabulary is not None and wakemod.UNK not in vocabulary)):
            mode = "free"
        self._alternate_wake = None
        other = "en" if lang == "ru" else "ru"
        if self.cfg.stt_language == "auto" and other in langs:
            try:
                self.pool.get(other)
                self.pool.pinned.add(other)
                self._alternate_wake = other
            except Exception:
                log.warning("Optional %s wake model unavailable", other, exc_info=True)
        log.info("Wake vocabulary: lang=%s canonical=%s alternate=%s",
                 lang, "unknown" if vocabulary is None else ("джарвис" if lang == "ru" else "jarvis") in vocabulary,
                 self._alternate_wake)
        self.wake_mode = mode
        grammar = None
        if mode == "grammar":
            supported = [text for text in stop_phrases
                         if vocabulary is None or all(word in vocabulary for word in text.split())]
            grammar = wakemod.build_grammar([*variants, *supported])
        self._wake_rec = self.backend.recognizer(lang, grammar)
        self._matcher = wakemod.WakeMatcher(lang, self.cfg.wake_threshold, mode)
        self._wake_lang = lang
        log.info("wake-word: язык %s, режим %s", lang, mode)

    def prepare_playback_interrupt(self) -> None:
        self._ensure_wake()

    # ------------------------------------------------------------ кадры
    def feed(self, frame: np.ndarray) -> list[Ev]:
        self._events = []
        self._n += 1
        self.t = self._n * FRAME_SEC
        self._level += (level_from_db(frame_db(frame)) - self._level) * 0.5
        if self._n % LEVEL_EVERY == 0:
            self._emit("level", level=0.0 if self.muted else round(self._level, 3))
        if self.muted:
            self._preroll.clear()
            if self.state in ("waiting", "stopped") and self._wake_rec is not None:
                self._wake_step(frame, during_tts=True)
            return self._take()
        if self.state == "waiting" and self.t < min(self._wake_echo_until, self._wake_echo_cutoff):
            # An utterance that started while the speaker was still audible must not
            # re-enter wake detection halfway through the same continuous sound.
            if frame_db(frame) >= max(WAKE_ABS_FLOOR_DB, self.vad.floor_db + 5):
                self._wake_echo_until = max(self._wake_echo_until, self.t + self.cfg.wake_end_silence)
            self._preroll.clear()
            return self._take()
        if self.t < self._guard_until:
            self._preroll.clear()
            return self._take()
        if self.state == "listening":
            self._listen_step(frame)
        elif self.state == "waiting":
            self._wake_step(frame)
        return self._take()

    def _recognizer_audio(self, frame: np.ndarray) -> np.ndarray:
        # Keep the noise estimate and speech detector on the unmodified input.
        # Give STT extra level only on frames measurably above the noise floor.
        db = frame_db(frame)
        gain = self._gain
        if db >= WAKE_ABS_FLOOR_DB and db > self.vad.floor_db + 5:
            desired = 10 ** ((ASR_TARGET_DB - db) / 20)
            gain = max(gain, min(ASR_GAIN_CEILING, desired) * min(1.0, self._gain))
        samples = frame.astype(np.float32)
        peak = float(np.max(np.abs(samples)))
        if peak:
            gain = min(gain, 32767 / peak)
        return frame if gain == 1.0 else (samples * gain).astype(np.int16)

    # ------------------------------------------------------------ ожидание wake-word
    def _wake_step(self, frame: np.ndarray, during_tts: bool = False) -> None:
        self.vad.set_sensitivity(min(1.0, self.cfg.sensitivity + WAKE_VAD_BONUS))
        self.vad.abs_floor_db = WAKE_ABS_FLOOR_DB
        self.vad.start_frames = WAKE_START_FRAMES
        events, in_speech = self.vad.process(frame)
        for ev in events:
            if ev.kind == "start" and self._wake_rec is not None:
                self._seg = list(self._preroll)
                self._wake_pcm = [self._recognizer_audio(f) for f in self._seg]
                self._seg_active = True
                for f in self._wake_pcm:
                    self._wake_rec.accept(f.tobytes())
        if self._seg_active and self._wake_rec is not None:
            self._seg.append(frame)
            pcm = self._recognizer_audio(frame)
            self._wake_pcm.append(pcm)
            endpoint = self._wake_rec.accept(pcm.tobytes())
            too_long = len(self._seg) * FRAME_SEC >= self.cfg.max_wake_segment
            ended = any(e.kind == "end" for e in events)
            if endpoint or ended or too_long:
                self._finish_wake_segment(still_speaking=in_speech and not ended and not endpoint,
                                          during_tts=during_tts, endpoint=endpoint)
        else:
            self._preroll.append(frame)

    def _finish_wake_segment(self, still_speaking: bool, during_tts: bool = False,
                             endpoint: bool = False) -> None:
        started = monotonic()
        rec, matcher, seg, audio = self._wake_rec, self._matcher, self._seg, self._wake_pcm
        self._seg, self._seg_active, self._wake_pcm = [], False, []
        self._preroll.clear()
        if rec is None or matcher is None:
            return
        if endpoint:
            res = rec.result()
            reset = getattr(rec, "reset", None)
            if reset is not None:
                reset()
        else:
            res = rec.final()
        lang = self._wake_lang or self._primary_lang()
        seconds = len(seg) * FRAME_SEC
        if during_tts:
            if not still_speaking and seconds <= MAX_WAKE_RECHECK_SECONDS and self.t >= self._cooldown_until:
                self._interrupt_playback(lang, res, audio)
            return
        if is_stop(res.text) and res.conf >= .72:
            self._emit_stop(phrase(res.text), res.conf)
            return
        if self.t < self._cooldown_until:
            return
        hit, diagnostic = matcher.match_with_diagnostics(res)
        if self.cfg.wake_debug:
            diagnostic["segment_seconds"] = round(len(seg) * FRAME_SEC, 3)
            self._emit("wake_debug", **diagnostic)
            log.info("wake-debug: %s", diagnostic)
        if still_speaking:
            self.vad.rebase()
            if hit is None:
                log.info("wake: sustained sound %.1f s treated as background noise (floor %.1f dB)",
                         len(seg) * FRAME_SEC, self.vad.floor_db)
            else:
                log.info("wake: long segment %.1f s contains the wake-word; continuing speech is kept as the command",
                         len(seg) * FRAME_SEC)

        can_recheck = not still_speaking and seconds <= MAX_WAKE_RECHECK_SECONDS
        free = None
        if hit is not None or can_recheck:
            free = res if self.wake_mode == "free" else self._replay_wake(lang, audio)
        verdict = verify_wake(free.text if free else "", lang, segment_seconds=seconds)
        if not verdict.ok and hit is not None:
            log.info("Wake candidate rejected by guard (%s)", verdict.reason)
            if self.cfg.wake_debug:
                self._emit("wake_debug", decision="guard_rejected", reason=verdict.reason)
            hit = None
        if hit is None and can_recheck and verdict.reason != "command_speech_not_wake":
            # Only a recognized name at the beginning can rescue a rejected candidate.
            hit = self._exact_wake_recovery(free, lang)
            if hit is None and self._alternate_wake:
                alternate = self._alternate_wake
                other_result = self._replay_wake(alternate, audio)
                hit = self._exact_wake_recovery(other_result, alternate)
                if hit is not None:
                    lang, free = alternate, other_result
        if hit is None:
            return
        self.last_lang = lang

        fallback = None
        if free is not None:
            # Reuse the full decoder's transcript when it independently recognized
            # the leading wake name, including a known split or phonetic alias.
            full_hit = wakemod.WakeMatcher(lang, self.cfg.wake_threshold, "free").match(free)
            if full_hit is not None:
                words = free.text.split()
                inline = " ".join(words[full_hit.index + full_hit.span:]).strip()
                if inline:
                    fallback = SttResult(inline, free.conf, (), free.lang or lang)
                hit = replace(hit, end=full_hit.end or hit.end)

        log.info("wake timing: score=%.2f segment_ms=%.0f decode_ms=%.0f",
                 hit.score, len(seg) * FRAME_SEC * 1000, (monotonic() - started) * 1000)
        self._emit("wake", word=hit.word, score=hit.score, lang=wakemod.variant_language(hit.word) or lang)
        self.vad.reset()
        cut = min(len(seg), max(0, round(hit.end / FRAME_SEC)))
        self._begin_command(seg[cut:], "command", speech_now=still_speaking, from_wake=True,
                            fallback=fallback, language=lang)

    def _emit_stop(self, words: str, confidence: float) -> None:
        self._cooldown_until = self.t + max(.8, self.cfg.cooldown)
        self._emit("emergency_stop", word=words, score=round(confidence, 3))
        self.vad.reset()

    def _interrupt_playback(self, lang: str, result: SttResult, audio: list[np.ndarray]) -> None:
        # A constrained decoder may force arbitrary playback audio into a control phrase.
        # Verify against unprompted speech, including slang absent from the wake grammar.
        free = result if self.wake_mode == "free" else self._replay_wake(lang, audio)
        if self._try_interrupt(free):
            return
        if self._alternate_wake:
            self._try_interrupt(self._replay_wake(self._alternate_wake, audio))

    def _try_interrupt(self, result: SttResult | None) -> bool:
        if result is None or result.conf < .72:
            return False
        words = phrase(result.text)
        if not words:
            return False
        wake_name = words in WAKE_NAMES or any(
            words == " ".join(alias) for alias, _ in wakemod.WAKE_PHRASE_ALIASES.get(result.lang, ()))
        spoken = " " + self._spoken_phrase + " "
        if f" {words} " in spoken or wake_name and any(f" {name} " in spoken for name in WAKE_NAMES):
            return False
        if is_stop(words):
            self._emit_stop(words, result.conf)
            return True
        if self.cfg.wake_enabled and wake_name:
            self._emit("wake", word=words, score=round(result.conf, 3), lang=result.lang, interrupt=True)
            self._cooldown_until = self.t + max(.8, self.cfg.cooldown)
            self.vad.reset()
            return True
        return False

    def _exact_wake_recovery(self, result: SttResult | None, lang: str) -> wakemod.WakeHit | None:
        if result is None:
            return None
        hit = wakemod.WakeMatcher(lang, max(0.60, self.cfg.wake_threshold), "grammar").match(result)
        if hit is None:
            return None
        words = tuple(wakemod.normalize_token(w) for w in result.text.split())
        heard = words[hit.index:hit.index + hit.span]
        if hit.word in wakemod.all_variants(lang) and heard == (hit.word,):
            return hit
        if lang == "ru" and any(heard == phrase for phrase, _ in wakemod.WAKE_PHRASE_ALIASES[lang]):
            return hit
        return None

    def _replay_wake(self, lang: str, audio: list[np.ndarray]) -> SttResult | None:
        try:
            factory = getattr(self.backend, "verification_recognizer", self.backend.recognizer)
            rec = factory(lang)
            parts = []
            for frame in audio:
                if rec.accept(frame.tobytes()):
                    parts.append(rec.result())
            parts.append(rec.final())
            return self._merge(parts, lang)
        except Exception:
            log.warning("wake verification decoder unavailable", exc_info=True)
            return None

    # ------------------------------------------------------------ команда
    def _begin_command(self, initial: list[np.ndarray], purpose: str, speech_now: bool,
                       from_wake: bool = False, max_seconds: float | None = None,
                       fallback: SttResult | None = None, language: str | None = None) -> None:
        lang = language or self._primary_lang()
        self.pool.get(lang)
        self._cmd_lang = lang
        self._cmd_rec = self.backend.recognizer(lang)
        self._cmd, self._cmd_parts = [], []
        self._from_wake, self._wake_idle_sent, self._fallback = from_wake, False, fallback
        self._purpose, self._last_partial = purpose, ""
        self._cmd_t0 = self.t
        self._last_text_at = self.t
        self._capture_peak_db = -90.0
        self._max_seconds = max_seconds or self.cfg.max_command
        self.vad.reset()
        self.vad.set_hangover(self.cfg.end_silence)
        self._heard = speech_now
        self.vad.set_sensitivity(min(1.0, self.cfg.sensitivity + COMMAND_VAD_BONUS))
        self.vad.abs_floor_db = WAKE_ABS_FLOOR_DB
        self.vad.start_frames = COMMAND_START_FRAMES
        if purpose.startswith("dictation:"):
            self.vad.set_hangover(max(1.2, self.cfg.end_silence))
        initial_ended = False
        initial_voice_seen = False
        for f in initial:
            # Wake recognizer may leave a short phonetic tail of the word "Jarvis".
            # Re-run tail frames through command VAD, but do not treat that tail alone
            # as a command until the command recognizer produces a meaningful partial.
            initial_events, _initial_speech = self.vad.process(f)
            for event in initial_events:
                if event.kind == "start":
                    initial_voice_seen = True
                elif event.kind == "end" and initial_voice_seen:
                    initial_ended = True
            self._push_cmd(f)
        partial_tail = self._cmd_rec.partial().strip()
        initial_has_command = self._has_command(partial_tail) or any(self._has_command(part.text) for part in self._cmd_parts)
        if initial_has_command:
            self._last_partial = partial_tail
        self._heard = bool(speech_now or initial_has_command)
        tail_sec = len(initial) * FRAME_SEC
        self._set_state("listening")
        if from_wake and initial_has_command and initial_ended:
            self._finish_command()                      # команда в той же фразе уже закончилась
        elif from_wake and initial_has_command and not speech_now and tail_sec >= 0.6 + self.cfg.wake_end_silence:
            self._finish_command()                      # распознанный хвост команды уже завершён

    @staticmethod
    def _has_command(text: str) -> bool:
        return any(char.isalnum() for char in parse_wake_utterance(text.replace("[unk]", "")).command)

    def _push_cmd(self, frame: np.ndarray) -> None:
        assert self._cmd_rec is not None
        pcm = self._recognizer_audio(frame)
        self._cmd.append(pcm)
        if self._cmd_rec.accept(pcm.tobytes()):       # движок сам закончил фразу: копим, иначе потеряем начало
            part = self._cmd_rec.result()
            if not part.empty:
                self._cmd_parts.append(part)
                if self._has_command(part.text):
                    self._heard = True
                    self._last_text_at = self.t

    def _listen_step(self, frame: np.ndarray) -> None:
        if self._cmd_rec is None:
            return
        events, voice_now = self.vad.process(frame)
        self._capture_peak_db = max(self._capture_peak_db, self.vad.last_db)
        self._push_cmd(frame)
        for ev in events:
            if ev.kind == "start":
                self._heard = True
            elif ev.kind == "end" and self._heard:
                self._finish_command()
                return
        elapsed = self.t - self._cmd_t0
        if len(self._cmd) % PARTIAL_EVERY == 0:
            p = self._cmd_rec.partial().strip()
            if p and p != self._last_partial:
                self._last_partial = p
                if self._has_command(p):
                    self._heard = True
                    self._last_text_at = self.t
                self._emit("partial", text=p, lang=self._cmd_lang, purpose=self._purpose)
        if (self._from_wake and not self._heard and elapsed >= self.cfg.wake_command_window
                and self._fallback is not None and not self._fallback.empty):
            self._finish_command()                        # команду уже услышал wake-распознаватель: не ждём тайм-аут
            return
        if (self._from_wake and not self._heard and not self._wake_idle_sent
                and elapsed >= self.cfg.wake_command_window):
            # Одиночное «Джарвис»: речь команды не началась — просим быстрый ack, окно команды остаётся открытым.
            self._wake_idle_sent = True
            self._emit("wake_idle")
        dictation = self._purpose.startswith("dictation:")
        speech_end_wait = max(1.8, self.cfg.end_silence) if dictation else self.cfg.end_silence
        have_text = self._has_command(self._last_partial) or any(self._has_command(p.text) for p in self._cmd_parts)
        if (have_text and not voice_now and self.vad.last_db < self.vad.threshold_db - 3
                and self.t - self._last_text_at >= speech_end_wait):
            # Recovery when STT understood quiet words but VAD never emitted an endpoint.
            self._finish_command()
        elif not self._heard and elapsed >= self.cfg.start_timeout:
            self._finish_command(empty_reason="no_speech")
        elif elapsed >= self._max_seconds:
            self._finish_command()

    def _merge(self, parts: list[SttResult], lang: str) -> SttResult:
        parts = [p for p in parts if not p.empty]
        if not parts:
            return SttResult(lang=lang)
        words = tuple(w for p in parts for w in p.words)
        conf = sum(p.conf * max(1, len(p.words)) for p in parts) / sum(max(1, len(p.words)) for p in parts)
        return SttResult(" ".join(p.text for p in parts), conf, words, lang)

    def _finish_command(self, empty_reason: str = "empty") -> None:
        rec, lang = self._cmd_rec, self._cmd_lang
        if rec is None:
            return
        started = monotonic()
        parts = list(self._cmd_parts)
        parts.append(rec.final())
        res = self._merge(parts, lang)
        reused = not self._has_command(res.text) and self._fallback is not None
        if reused:
            res = self._fallback                          # команда не должна теряться при смене состояния
        self._fallback = None
        audio = self._cmd
        self._cmd_rec, self._cmd, self._cmd_parts = None, [], []
        if (not reused and self.cfg.stt_language == "auto" and (res.empty or res.conf < AUTO_CONF_OK)
                and (self._heard or self._capture_peak_db >= self.vad.threshold_db - 3)):
            res = self._try_other_language(res, lang, audio)
        if res.empty:
            log.info("capture-empty: purpose=%s peak_db=%.1f threshold_db=%.1f vad_heard=%s",
                     self._purpose, self._capture_peak_db, self.vad.threshold_db, self._heard)
            self._emit("timeout", purpose=self._purpose, reason=empty_reason)
        else:
            log.info("speech timing: purpose=%s lang=%s capture_ms=%.0f decode_ms=%.0f",
                     self._purpose, res.lang, (self.t - self._cmd_t0) * 1000,
                     (monotonic() - started) * 1000)
            self.last_lang = res.lang
            self._emit("final", text=res.text, lang=res.lang, conf=round(res.conf, 3), purpose=self._purpose)
        self._back_to_idle()

    def _try_other_language(self, first: SttResult, first_lang: str, audio: list[np.ndarray]) -> SttResult:
        others = [lang for lang in self.languages() if lang != first_lang]
        if not others or not audio:
            return first
        results = {first_lang: first}
        for lang in others[:1]:
            try:
                self.pool.get(lang)
                rec = self.backend.recognizer(lang)
                for f in audio:
                    rec.accept(f.tobytes())
                results[lang] = rec.final()
            except Exception:                                    # noqa: BLE001 — второй язык необязателен
                log.warning("распознавание вторым языком не удалось", exc_info=True)
        return choose_best(results, first_lang)

    def _back_to_idle(self) -> None:
        self._cooldown_until = self.t + self.cfg.cooldown
        self.vad.reset()
        self.vad.set_hangover(self.cfg.wake_end_silence)
        self.vad.start_frames = WAKE_START_FRAMES
        self.vad.set_sensitivity(min(1.0, self.cfg.sensitivity + WAKE_VAD_BONUS))
        self.vad.abs_floor_db = WAKE_ABS_FLOOR_DB
        self._preroll.clear()
        self._set_state("waiting" if (self.cfg.wake_enabled and self._wake_rec is not None) else "stopped")

    # ------------------------------------------------------------ служебное
    def _set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self._emit("state", state=state)

    def _emit(self, kind: str, **data: Any) -> None:
        self._events.append(Ev(kind, data))

    def _take(self) -> list[Ev]:
        out, self._events = self._events, []
        return out


def with_config(cfg: PipelineConfig, **kw: Any) -> PipelineConfig:
    return replace(cfg, **kw)
