"""Синтез речи через SAPI5 и опциональные локальные Piper и Qwen3-TTS.

Выбор голоса — чистая функция `pick_voice` (тестируется без Windows). COM-объект SpVoice создаётся и
используется ТОЛЬКО в потоке `TtsService` (квартира STA); прерывание делается этим же потоком по флагу:
цикл ожидания опрашивает `WaitUntilDone(50 мс)` и при остановке вызывает Speak("", purge).
"""
from __future__ import annotations

import logging
import math
import os
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from typing import Any, Callable, Protocol

from jarvisai.licensing.tiers import Tier
from jarvisai.voice.max_voice import MAX_VOICES, MaxSynth, installed_max_voices, max_root
from jarvisai.voice.neural import (NEURAL_BY_TOKEN, NEURAL_VOICES, SpeechPlaybackError, installed_voices,
                                   natural_speech_text, neural_root)
from jarvisai.voice.piper_session import PiperSession

# The lab packs remain available to all users, as when installed directly in Windows.
# Other installed SAPI voices also retain their previous availability.
_LAB_RUSSIAN_PACKS = ("Artemiy", "Tatiana", "Victoria", "Mikhail")
VOICE_PACKS = {
    "ru": {"Aleksandr": Tier.PRO, "Anna": Tier.MAX, "Elena": Tier.MAX, "Irina": Tier.PRO,
           **dict.fromkeys(_LAB_RUSSIAN_PACKS, Tier.FREE)},
    "en": {"BDL": Tier.MAX, "SLT": Tier.MAX, "CLB": Tier.PRO, "Alan": Tier.PRO},
}
for neural_voice in NEURAL_VOICES:
    VOICE_PACKS[neural_voice.lang][neural_voice.name] = Tier.PRO
for max_name, max_lang in MAX_VOICES.values():
    VOICE_PACKS[max_lang][max_name] = Tier.MAX


# SAPI installers linked by the publisher at rhvoice.org/{ru,en}-voices/.
_PACK_RELEASES = {"Aleksandr": "4.2", "Anna": "4.1", "Elena": "v4.3", "Irina": "4.1",
                  "BDL": "4.1", "SLT": "4.1", "CLB": "4.0", "Alan": "4.0"}


def pack_download_url(lang: str, name: str) -> str:
    if lang == "ru" and name in _LAB_RUSSIAN_PACKS:
        return f"https://rhvoice.su/downloads/?type=sapi&voice={name.lower()}"
    if name not in _PACK_RELEASES or name not in VOICE_PACKS.get(lang, {}):
        raise ValueError("Unknown RHVoice pack")
    tag = _PACK_RELEASES[name]
    language, suffix = ("Russian", "rus") if lang == "ru" else ("English", "eng")
    filename = f"RHVoice-voice-{language}-{name.title()}-v{tag.lstrip('v')}.2017.22-setup.exe"
    return f"https://github.com/RHVoice/{name.lower()}-{suffix}/releases/download/{tag}/{filename}"


def voice_pack_name(token_id: str, lang: str) -> str | None:
    max_voice = MAX_VOICES.get(token_id)
    if max_voice and max_voice[1] == lang:
        return max_voice[0]
    neural_voice = NEURAL_BY_TOKEN.get(token_id)
    if neural_voice and neural_voice.lang == lang:
        return neural_voice.name
    parts = token_id.casefold().split(chr(92))
    if "rhvoice" in parts[:-1]:
        return next((name for name in VOICE_PACKS.get(lang, {}) if parts[-1] == name.casefold()), None)
    return None


def voice_tier(token_id: str, lang: str) -> Tier:
    return VOICE_PACKS.get(lang, {}).get(voice_pack_name(token_id, lang), Tier.FREE)


log = logging.getLogger(__name__)
_PRIMARY_LANG = {0x19: "ru", 0x09: "en"}          # младшие 10 бит LCID: 0x419 → русский, 0x409/0x809 → английский
_PREFERRED_NAMES = {"ru": ("irina", "pavel", "ирина", "павел"), "en": ("zira", "david", "mark", "hazel")}
SVS_ASYNC, SVS_PURGE, SVS_NOT_XML = 1, 2, 16

# RHVoice reads UTF-8 phrase rules from its Russian user dictionary directory.
JARVIS_RHVOICE_DICTIONARY = "дж+арвис{,а,у,ом,е}\nпроверка г+олоса\n"


def install_rhvoice_dictionary(appdata: Path) -> None:
    path = appdata / "RHVoice" / "dicts" / "Russian" / "JarvisAI.dict"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="\n") as dictionary:
            dictionary.write(JARVIS_RHVOICE_DICTIONARY)
    except FileExistsError:
        return  # Respect an existing dictionary, including a user's changes to these rules.
    except OSError:
        log.warning("Could not install the JarvisAI RHVoice dictionary", exc_info=True)


@dataclass(frozen=True)
class VoiceInfo:
    id: str
    name: str
    lang: str            # "ru" | "en" | "other"
    lcid: int = 0


def lang_from_lcid(lcid: int) -> str:
    return _PRIMARY_LANG.get(lcid & 0x3FF, "other")


def parse_language_attr(attr: str) -> int:
    """Атрибут SAPI Language: «419» или «409;9» — шестнадцатеричные LCID через «;». Первый и берём."""
    try:
        return int(str(attr).split(";")[0].strip(), 16)
    except ValueError:
        return 0


def rate_to_sapi(rate: float) -> int:
    """Скорость 0,5…2,0 (1 — обычная) → Rate SAPI −10…+10 по логарифму (≈ 2^(n/10))."""
    r = max(0.5, min(2.0, float(rate)))
    return max(-10, min(10, int(round(10.0 * math.log2(r)))))


def volume_to_sapi(volume: float) -> int:
    return max(0, min(100, int(round(float(volume) * 100))))


def pick_voice(voices: list[VoiceInfo], lang: str, preferred: str | None) -> tuple[VoiceInfo | None, str | None]:
    """(голос, предупреждение). Предупреждение: no_voices | no_voice_<lang> — тогда голос None.
    Ручной выбор действует для своего языка; для другого языка выбирается подходящий автоматически."""
    if not voices:
        return None, "no_voices"
    if preferred:
        for v in voices:
            if preferred in (v.id, v.name) and v.lang == lang:
                return v, None
    same = [v for v in voices if v.lang == lang]
    if not same:
        return None, f"no_voice_{lang}"
    names = _PREFERRED_NAMES.get(lang, ())
    neural = next((v for v in same if v.id in NEURAL_BY_TOKEN), None)
    if neural is not None:
        return neural, None
    same.sort(key=lambda v: next((i for i, n in enumerate(names) if n in v.name.lower()), len(names)))
    return same[0], None


class TtsEngine(Protocol):
    def voices(self) -> list[VoiceInfo]: ...
    def outputs(self) -> list[str]: ...
    def configure(self, voice_id: str | None, rate: int, volume: int, output: str | None) -> None: ...
    def speak(self, text: str) -> str: ...        # блокирует до конца; "completed" | "interrupted"
    def stop(self) -> None: ...
    def close(self) -> None: ...


class Sapi5Engine:
    """SAPI5 через win32com. Создавать и вызывать только из одного потока (см. TtsService)."""

    def __init__(self) -> None:
        import pythoncom                            # noqa: PLC0415 — только Windows
        import win32com.client                      # noqa: PLC0415
        if appdata := os.environ.get("APPDATA"):
            install_rhvoice_dictionary(Path(appdata))
        self._pythoncom = pythoncom
        pythoncom.CoInitialize()
        self._v = win32com.client.Dispatch("SAPI.SpVoice")
        self._stop = threading.Event()
        self._tokens: dict[str, Any] = {}
        self._out_tokens: dict[str, Any] = {}
        self._neural_root = neural_root()
        self._piper = PiperSession(self._neural_root)
        self._neural_config = None
        self._max_synth = MaxSynth(max_root())
        self._max_config = None
        self._outputs_cache: list[str] = []

    def voices(self) -> list[VoiceInfo]:
        out: list[VoiceInfo] = []
        coll = self._v.GetVoices()
        tokens = {}
        for i in range(coll.Count):
            tok = coll.Item(i)
            try:
                lcid = parse_language_attr(tok.GetAttribute("Language"))
            except Exception:                         # noqa: BLE001
                lcid = 0
            vid = str(tok.Id)
            tokens[vid] = tok
            out.append(VoiceInfo(vid, str(tok.GetDescription()), lang_from_lcid(lcid), lcid))
        self._tokens = tokens
        out.extend(VoiceInfo(v.token, v.name, v.lang) for v in installed_voices(self._neural_root))
        out.extend(VoiceInfo(token, *MAX_VOICES[token]) for token in installed_max_voices(self._max_synth.root))
        return out

    def outputs(self) -> list[str]:
        names: list[str] = []
        coll = self._v.GetAudioOutputs()
        for i in range(coll.Count):
            tok = coll.Item(i)
            name = str(tok.GetDescription())
            self._out_tokens[name] = tok
            names.append(name)
        self._outputs_cache = names
        return names

    def configure(self, voice_id: str | None, rate: int, volume: int, output: str | None) -> None:
        self._neural_config = None
        self._max_config = None
        if voice_id in MAX_VOICES:
            self._max_config = (voice_id, 2 ** (rate / 10), volume / 100, output)
            return
        self._max_synth.close()
        if voice_id in NEURAL_BY_TOKEN:
            self._neural_config = (NEURAL_BY_TOKEN[voice_id], 2 ** (rate / 10), volume / 100, output)
            return
        if voice_id:
            self._v.Voice = self._tokens[voice_id]
            if self._v.Voice.Id != voice_id:
                raise RuntimeError("SAPI did not activate the selected voice")
        self._v.Rate = rate
        self._v.Volume = volume
        if output:
            match = match_output(output, list(self._out_tokens) or self.outputs())
            if match:
                self._v.AudioOutput = self._out_tokens[match]

    def speak(self, text: str) -> str:
        try:
            if self._max_config is not None:
                token, rate, volume, output = self._max_config
                return self._max_synth.speak(token, text, rate, volume, output, self._stop)
            if self._neural_config is not None:
                voice, rate, volume, output = self._neural_config
                return self._piper.speak(voice, text, rate, volume, output, self._stop)
            self._v.Speak(text, SVS_ASYNC | SVS_NOT_XML)
            try:
                while not self._v.WaitUntilDone(50):
                    self._pythoncom.PumpWaitingMessages()
                    if self._stop.is_set():
                        self._v.Speak("", SVS_ASYNC | SVS_PURGE)
                        return "interrupted"
            except Exception as exc:
                try:
                    self._v.Speak("", SVS_ASYNC | SVS_PURGE)
                except Exception:
                    log.debug("Failed to clear the SAPI playback queue", exc_info=True)
                raise SpeechPlaybackError("SAPI playback interrupted by a driver error") from exc
            return "interrupted" if self._stop.is_set() else "completed"
        finally:
            self._stop.clear()

    def stop(self) -> None:
        self._stop.set()                            # единственное, что безопасно звать из другого потока

    def prepare_voice(self, voice_id: str | None) -> None:
        if voice_id is None:
            self._piper.close()
        else:
            self._piper.prepare(NEURAL_BY_TOKEN[voice_id])

    def close(self) -> None:
        self._v = None
        try:
            try:
                self._piper.close()
            finally:
                self._max_synth.close()
        finally:
            self._pythoncom.CoUninitialize()


def match_output(name: str, candidates: list[str]) -> str | None:
    """Имя устройства из настроек (sounddevice) → описание SAPI: точное совпадение или вложение подстроки."""
    low = name.strip().lower()
    for c in candidates:
        if c.lower() == low:
            return c
    for c in candidates:
        cl = c.lower()
        if low in cl or cl in low:
            return c
    return None


@dataclass
class SpeakJob:
    id: str
    text: str
    lang: str
    volume: float = 0.8            # 0..1, уже с учётом общей громкости
    rate: float = 1.0
    voice: str | None = None
    output: str | None = None
    tier: Tier = Tier.FREE
    gen: int = 0                   # поколение: stop() делает уже поставленные реплики недействительными


@dataclass(frozen=True)
class WarmVoice:
    token: str | None


class TtsService:
    """Поток озвучивания: очередь реплик, прерывание, события started/done. Движок создаётся в потоке."""

    def __init__(self, engine_factory: Callable[[], TtsEngine], on_started: Callable[[str], None],
                 on_done: Callable[[str, str, str | None], None], on_warning: Callable[[str, str], None]) -> None:
        self._factory = engine_factory
        self._on_started, self._on_done, self._on_warning = on_started, on_done, on_warning
        self._q: queue.Queue[SpeakJob | WarmVoice | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._engine: TtsEngine | None = None
        self._voices: list[VoiceInfo] = []
        self._outputs: list[str] = []
        self._ready = threading.Event()
        self._init_error: str | None = None
        self._current: str | None = None
        self._gen = 0
        self._lock = threading.Lock()

    # ---- жизненный цикл
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="tts", daemon=True)
            self._thread.start()

    def wait_ready(self, timeout: float = 10.0) -> bool:
        self._ready.wait(timeout)
        return self._init_error is None and self._ready.is_set()

    @property
    def error(self) -> str | None:
        return self._init_error

    @property
    def voices(self) -> list[VoiceInfo]:
        return list(self._voices)

    @property
    def outputs(self) -> list[str]:
        return list(self._outputs)

    def shutdown(self) -> None:
        self.stop()
        self._q.put(None)
        if self._thread is not None:
            self._thread.join(timeout=3.0)

    # ---- команды
    def speak(self, job: SpeakJob) -> None:
        job.gen = self._gen
        self._q.put(job)

    def prepare_voice(self, token: str | None, tier: Tier) -> None:
        allowed = token in NEURAL_BY_TOKEN and tier.includes(Tier.PRO)
        self._q.put(WarmVoice(token if allowed else None))

    def stop(self) -> None:
        """Прервать текущую реплику и сбросить очередь (каждая отменённая получает done=interrupted)."""
        self._gen += 1
        eng = self._engine
        if eng is not None and self._current is not None:
            eng.stop()

    # ---- поток
    def _run(self) -> None:
        try:
            self._engine = self._factory()
            self._voices = self._engine.voices()
            self._outputs = self._engine.outputs()
        except Exception as exc:                      # noqa: BLE001 — нет pywin32/SAPI: голос недоступен, остальное живёт
            self._init_error = f"{type(exc).__name__}: {exc}"
            log.warning("SAPI5 недоступен: %s", self._init_error)
            self._ready.set()
            self._drain_unavailable()
            return
        self._ready.set()
        while True:
            job = self._q.get()
            if job is None:
                break
            if isinstance(job, WarmVoice):
                prepare = getattr(self._engine, "prepare_voice", None)
                if prepare is not None:
                    try:
                        prepare(job.token if any(v.id == job.token for v in self._voices) else None)
                    except (OSError, RuntimeError):
                        log.debug("Could not prepare neural voice", exc_info=True)
            elif job.gen != self._gen:
                self._on_done(job.id, "interrupted", None)
            else:
                self._speak_one(job)
        try:
            self._engine.close()
        except Exception:                             # noqa: BLE001
            pass

    def _drain_unavailable(self) -> None:
        while True:
            job = self._q.get()
            if job is None:
                return
            if isinstance(job, WarmVoice):
                continue
            self._on_warning("tts_unavailable", self._init_error or "")
            self._on_done(job.id, "error", "tts_unavailable")

    def _speak_one(self, job: SpeakJob) -> None:
        eng = self._engine
        assert eng is not None
        available = [v for v in self._voices if job.tier.includes(voice_tier(v.id, v.lang))]
        voice, warn = pick_voice(available, job.lang, job.voice)
        if voice is None:
            self._on_warning(warn or "no_voices", job.lang)
            self._on_done(job.id, "error", warn)
            return
        text = job.text.strip()
        if not text or job.volume <= 0.0:
            self._on_done(job.id, "completed", None)
            return
        started = monotonic()
        try:
            with self._lock:
                self._current = job.id
            if job.gen != self._gen:                  # stop() пришёл, пока готовились: не говорим
                self._on_done(job.id, "interrupted", None)
                return
            self._on_started(job.id)
            try:
                eng.configure(voice.id, rate_to_sapi(job.rate), volume_to_sapi(job.volume), job.output)
                log.info("Speech voice: %s (%s), job=%s", voice.name, job.lang, job.id)
                spoken = natural_speech_text(text, job.lang) if voice_tier(voice.id, voice.lang) != Tier.FREE else text
                reason = eng.speak(spoken) if spoken else "completed"
            except SpeechPlaybackError:
                # The first voice may already have been heard. Replaying the job
                # on the fallback voice would sound like an echo.
                raise
            except Exception:
                if job.gen != self._gen:
                    self._on_done(job.id, "interrupted", None)
                    return
                backup, _ = pick_voice([v for v in available if v.id != voice.id], job.lang, None)
                if backup is None:
                    raise
                log.warning("Voice %s failed, switching to %s", voice.name, backup.name, exc_info=True)
                eng.configure(backup.id, rate_to_sapi(job.rate), volume_to_sapi(job.volume), job.output)
                reason = eng.speak(text) if job.gen == self._gen else "interrupted"
            log.info("Speech timing: job=%s total_ms=%.0f reason=%s", job.id, (monotonic() - started) * 1000, reason)
            self._on_done(job.id, reason, None)
        except Exception as exc:                      # noqa: BLE001 — сбой драйвера не роняет воркер
            log.exception("tts failed")
            self._on_warning("tts_error", f"{type(exc).__name__}: {exc}")
            self._on_done(job.id, "error", "tts_error")
        finally:
            with self._lock:
                self._current = None
