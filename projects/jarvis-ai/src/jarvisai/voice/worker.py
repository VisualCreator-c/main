"""voice-worker: отдельный процесс (`python -m jarvisai --worker voice`).

Микрофон → VAD → wake-word → STT и озвучивание (TTS). Общается с главным приложением JSON-строками
через stdin/stdout (ipc/protocol.py). Один основной поток (команды + аудио), отдельные: чтение stdin и
TTS (COM). Пока микрофон закрыт, основной поток спит на очереди команд (нагрузки на CPU нет).
В stdout — только протокол; всё прочее (логи, сообщения Vosk) — в stderr.
"""
from __future__ import annotations

import logging
import os
import queue
import sys
import threading
import time
from typing import Any, BinaryIO, Callable

from jarvisai.ipc import protocol as P
from jarvisai.voice.audio_in import MicCapture, MicError, list_devices
from jarvisai.voice.pipeline import Ev, PipelineConfig, SttUnavailable, VoicePipeline
from jarvisai.voice.stt import SttBackend, VoskBackend
from jarvisai.voice.tts import SpeakJob, TtsEngine, TtsService

log = logging.getLogger("jarvisai.voice.worker")
DEBUG_SAY = "debug.say"                 # только в режиме JARVISAI_VOICE_FAKE=1
RETRY_BACKOFF = (2.0, 4.0, 8.0, 16.0, 30.0)
INTERNAL = "_internal"


class VoiceWorker:
    def __init__(self, out: BinaryIO, backend: SttBackend, mic_factory: Callable[[str | None], Any],
                 tts_factory: Callable[[], TtsEngine], devices_fn: Callable[[], tuple[list[str], list[str]]],
                 fake: Any = None, clock: Callable[[], float] = time.monotonic) -> None:
        self._out = out
        self._out_lock = threading.Lock()
        self._cmds: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._backend = backend
        self._mic_factory = mic_factory
        self._devices_fn = devices_fn
        self._fake = fake
        self._clock = clock
        self.pipeline = VoicePipeline(backend)
        self.tts = TtsService(tts_factory, self._tts_started, self._tts_done, self._tts_warning)
        self._mic: Any = None
        self._mic_name: str | None = None
        self._cfg: dict[str, Any] = {}
        self._running = True
        self._retry_at: float | None = None
        self._retry_i = 0
        self._last_maint = clock()
        self._test_until: float | None = None
        self._test_peak = 0.0
        self._level_only = False
        self._reported_stt_missing = False
        self._tts_job: str | None = None
        self._tts_text: dict[str, str] = {}

    # ------------------------------------------------------------------ вывод
    def send(self, type_: str, **payload: Any) -> None:
        try:
            with self._out_lock:
                self._out.write(P.Message(type_, payload).encode())
                self._out.flush()
        except (BrokenPipeError, ValueError, OSError):
            self._running = False                  # родитель закрыл канал

    def error(self, code: str, message: str, fatal: bool = False) -> None:
        log.warning("%s: %s", code, message)
        self.send(P.WORKER_ERROR, code=code, message=message, fatal=fatal)

    # ------------------------------------------------------------------ жизненный цикл
    def feed_stdin(self, stdin: BinaryIO) -> None:
        """Поток чтения stdin. EOF = родитель завершился → выходим."""
        try:
            for raw in iter(stdin.readline, b""):
                if not raw.strip():
                    continue
                try:
                    msg = P.decode(raw)
                except (ValueError, UnicodeDecodeError):
                    self.error("bad_message", "undecodable line ignored")
                    continue
                self._cmds.put((msg.type, msg.payload))
        finally:
            self._cmds.put((P.WORKER_SHUTDOWN, {}))

    def run(self) -> int:
        self.tts.start()
        ready = self.tts.wait_ready(5.0)
        self.send(P.WORKER_READY, stt_languages=self._backend.available_languages(), tts=ready,
                  tts_error=self.tts.error, voices=self._voices_payload(), fake=self._fake is not None)
        if not self._backend.available_languages():
            self._report_stt_missing()
        while self._running:
            timeout = 0.02 if self._mic is not None else 0.25
            self._drain(timeout)
            if not self._running:
                break
            self._safe_audio_step()
            try:
                self._housekeeping()
            except Exception:                            # noqa: BLE001 — обслуживание моделей необязательно для захвата
                log.exception("voice housekeeping failed; worker continues")
        self._close_mic()
        self.tts.shutdown()
        return 0

    # ------------------------------------------------------------------ команды
    def _drain(self, timeout: float) -> None:
        try:
            first = self._cmds.get(timeout=timeout) if self._mic is None else self._cmds.get_nowait()
        except queue.Empty:
            return
        item: tuple[str, dict[str, Any]] | None = first
        while item is not None:
            try:
                self._handle(*item)
            except Exception:                      # noqa: BLE001 — одна команда не роняет воркер
                log.exception("command %s failed", item[0])
                self.error("worker_exception", f"command {item[0]} failed")
            try:
                item = self._cmds.get_nowait()
            except queue.Empty:
                item = None

    def _handle(self, type_: str, p: dict[str, Any]) -> None:
        if type_ == P.WORKER_SHUTDOWN:
            self._running = False
        elif type_ == P.VOICE_CONFIG:
            self._apply_config(p)
        elif type_ == P.VOICE_START:
            self._start_listening(str(p.get("purpose", "command")), p.get("max_seconds"))
        elif type_ == P.VOICE_STOP:
            self._dispatch(self.pipeline.stop())
        elif type_ == P.VOICE_TEST_MIC:
            self._start_mic_test(float(p.get("seconds", 4.0)))
        elif type_ == P.VOICE_LIST_DEVICES:
            self._send_devices()
        elif type_ == P.TTS_SPEAK:
            self._speak(p)
        elif type_ == P.TTS_STOP:
            self.tts.stop()
        elif type_ == INTERNAL:
            self._internal(p)
        elif type_ == DEBUG_SAY and self._fake is not None:
            self._fake.say(p)
        else:
            log.debug("ignored message %s", type_)

    def _internal(self, p: dict[str, Any]) -> None:
        what = p.get("what")
        if what == "tts_started":
            self._tts_job = p["id"]
            self._discard_audio()
            self.pipeline.set_muted(True, self._tts_text.get(self._tts_job, ""))
            if not self._cfg.get("wake_word_enabled", True) and self.pipeline.languages():
                self.pipeline.prepare_playback_interrupt()
                self._open_mic()
        elif what == "tts_done":
            self._tts_text.pop(p.get("id"), None)
            if self._tts_job is not None and p.get("id") == self._tts_job:
                self._tts_job = None
                self._discard_audio()
                self.pipeline.set_muted(False)
                if self.pipeline.state == "stopped":
                    self._maybe_close_mic()
            self.send(P.TTS_DONE, id=p.get("id"), reason=p.get("reason"), error=p.get("error"))

    def _discard_audio(self) -> None:
        discard = getattr(self._mic, "discard_pending", None)
        if discard is not None:
            discard()

    # TTS-коллбэки вызываются из потока TTS → через очередь в основной поток
    def _tts_started(self, job_id: str) -> None:
        self._cmds.put((INTERNAL, {"what": "tts_started", "id": job_id}))

    def _tts_done(self, job_id: str, reason: str, error: str | None) -> None:
        self._cmds.put((INTERNAL, {"what": "tts_done", "id": job_id, "reason": reason, "error": error}))

    def _tts_warning(self, code: str, message: str) -> None:
        self.error(code, message)

    def _apply_config(self, p: dict[str, Any]) -> None:
        from jarvisai.licensing.tiers import Tier

        previous = (self._cfg.get("tts_prepare_voice"), self._cfg.get("voice_plan"))
        self._cfg.update(p)
        c = self._cfg
        prepare = (c.get("tts_prepare_voice"), c.get("voice_plan"))
        if prepare != previous:
            self.tts.prepare_voice(prepare[0], Tier(prepare[1] or "free"))
        cfg = PipelineConfig(
            sensitivity=float(c.get("mic_sensitivity", 0.65)), wake_enabled=bool(c.get("wake_word_enabled", True)),
            wake_threshold=float(c.get("wake_threshold", 0.32)), stt_language=str(c.get("stt_language", "auto")),
            ui_language=str(c.get("ui_language", "ru")),
            wake_debug=bool(c.get("wake_debug", os.environ.get("JARVISAI_VOICE_DEBUG_WAKE") == "1")))
        try:
            self._dispatch(self.pipeline.configure(cfg))
        except SttUnavailable:
            pass
        new_mic = c.get("mic_device")
        if self._mic is not None and new_mic != self._mic_name:
            self._close_mic()                        # сменили устройство: переоткроем ниже
        if cfg.wake_enabled:
            if self.pipeline.state != "listening":
                self._wait_for_wake()
        elif self.pipeline.state == "waiting":
            self._dispatch(self.pipeline.stop())
            if self._test_until is None:
                self._close_mic()

    # ------------------------------------------------------------------ микрофон
    def _open_mic(self) -> bool:
        if self._mic is not None:
            return True
        name = self._cfg.get("mic_device")
        try:
            mic = self._mic_factory(name)
            mic.open()
        except MicError as exc:
            self.error(exc.code, exc.detail)
            self.send(P.VOICE_STATE, state="stopped", reason=exc.code)
            return False
        except Exception as exc:                     # noqa: BLE001
            self.error("mic_error", f"{type(exc).__name__}: {exc}")
            self.send(P.VOICE_STATE, state="stopped", reason="mic_error")
            return False
        self._mic, self._mic_name = mic, name
        self._retry_at, self._retry_i = None, 0
        return True

    def _close_mic(self) -> None:
        mic, self._mic = self._mic, None
        if mic is not None:
            try:
                mic.close()
            except Exception:                         # noqa: BLE001 — ошибка close не должна останавливать recovery
                log.warning("microphone close failed; worker will continue recovery", exc_info=True)

    def _wait_for_wake(self) -> None:
        if not self._open_mic():
            self._schedule_retry()
            return
        try:
            self._dispatch(self.pipeline.start_wake())
        except SttUnavailable:
            self._report_stt_missing()
            self._close_mic()
        except Exception as exc:                     # noqa: BLE001 — например, модель повреждена
            self.error("stt_load_failed", f"{type(exc).__name__}: {exc}")
            self._close_mic()

    def _report_stt_missing(self) -> None:
        if not self._reported_stt_missing:
            self._reported_stt_missing = True
            from jarvisai.voice.stt import default_model_roots
            self.error("stt_model_missing", "Vosk models not found; searched: "
                       + "; ".join(str(r) for r in default_model_roots()))

    def _schedule_retry(self) -> None:
        if not self._cfg.get("wake_word_enabled", True):
            return
        delay = RETRY_BACKOFF[min(self._retry_i, len(RETRY_BACKOFF) - 1)]
        self._retry_i += 1
        self._retry_at = self._clock() + delay

    def _start_listening(self, purpose: str, max_seconds: Any) -> None:
        self.tts.stop()
        if not self._open_mic():
            self.send(P.VOICE_FINAL, text="", lang="", purpose=purpose, reason="mic_error")
            return
        try:
            self._dispatch(self.pipeline.start_manual(purpose, float(max_seconds) if max_seconds else None))
        except SttUnavailable:
            self._report_stt_missing()
            self.send(P.VOICE_FINAL, text="", lang="", purpose=purpose, reason="stt_missing")
            self._maybe_close_mic()
        except Exception as exc:                     # noqa: BLE001
            self.error("stt_load_failed", f"{type(exc).__name__}: {exc}")
            self.send(P.VOICE_FINAL, text="", lang="", purpose=purpose, reason="stt_failed")
            self._maybe_close_mic()

    def _start_mic_test(self, seconds: float) -> None:
        if not self._open_mic():
            self.send(P.VOICE_FINAL, text="", lang="", purpose="test", reason="mic_error", peak=0.0)
            return
        self._test_peak = 0.0
        if self.pipeline.languages():
            try:
                self._dispatch(self.pipeline.start_manual("test", seconds))
                return
            except Exception as exc:                 # noqa: BLE001
                self.error("stt_load_failed", f"{type(exc).__name__}: {exc}")
        self._level_only = True                      # моделей нет: проверяем только уровень
        self._test_until = self._clock() + seconds

    def _maybe_close_mic(self) -> None:
        if not self._cfg.get("wake_word_enabled", True) and self._test_until is None and self._tts_job is None:
            self._close_mic()

    # ------------------------------------------------------------------ аудио
    def _audio_step(self) -> None:
        mic = self._mic
        if mic is None:
            return
        frame = mic.read(0.05)
        if frame is None:
            if mic.lost:
                self._on_mic_lost()
            return
        if self._level_only:
            from jarvisai.voice.vad import frame_db, level_from_db
            lvl = level_from_db(frame_db(frame))
            self._test_peak = max(self._test_peak, lvl)
            self.send(P.VOICE_LEVEL, level=round(lvl, 3))
            if self._clock() >= (self._test_until or 0):
                self._level_only, self._test_until = False, None
                self.send(P.VOICE_FINAL, text="", lang="", purpose="test", reason="level_only",
                          peak=round(self._test_peak, 3))
                self._maybe_close_mic()
            return
        evs = self.pipeline.feed(frame)
        for e in evs:
            if e.kind == "level":
                self._test_peak = max(self._test_peak, float(e.data.get("level", 0.0)))
        self._dispatch(evs)

    def _safe_audio_step(self) -> None:
        """Граница ошибок аудиоцикла: PortAudio/Vosk сбой не завершает voice-worker."""
        try:
            self._audio_step()
        except Exception as exc:                         # noqa: BLE001 — воркер должен пережить сбой одного кадра
            self._recover_audio_error(exc)

    def _recover_audio_error(self, exc: Exception) -> None:
        """Recover the voice loop in-process instead of silently killing the worker process."""
        log.exception("voice audio loop failed; resetting capture and recognizers")
        purpose = str(getattr(self.pipeline, "_purpose", "command"))
        try:
            self._dispatch(self.pipeline.reset_after_error())
        except Exception:
            log.exception("voice pipeline reset failed")
        self._close_mic()
        self._level_only, self._test_until = False, None
        self.error("audio_loop_error", f"{type(exc).__name__}: {exc}")
        self.send(P.VOICE_STATE, state="stopped", reason="mic_error")
        if self._cfg.get("wake_word_enabled", True):
            self._schedule_retry()
        else:
            self.send(P.VOICE_FINAL, text="", lang="", purpose=purpose, reason="mic_error")

    def _on_mic_lost(self) -> None:
        self.error("mic_lost", "microphone stopped delivering audio")
        self._close_mic()
        self._dispatch(self.pipeline.reset_after_error())
        self.send(P.VOICE_STATE, state="stopped", reason="mic_lost")
        self._schedule_retry()

    def _housekeeping(self) -> None:
        now = self._clock()
        if now - self._last_maint > 5.0:
            self._last_maint = now
            self.pipeline.pool.maintain()
        if self._retry_at is not None and now >= self._retry_at and self._mic is None:
            self._retry_at = None
            self._wait_for_wake()

    # ------------------------------------------------------------------ события конвейера → IPC
    def _dispatch(self, evs: list[Ev]) -> None:
        for e in evs:
            d = e.data
            if e.kind == "level":
                self.send(P.VOICE_LEVEL, level=d["level"])
            elif e.kind == "state":
                log.info("voice-state: %s", d["state"])
                self.send(P.VOICE_STATE, state=d["state"])
                if d["state"] == "stopped":
                    self._maybe_close_mic()
            elif e.kind == "wake_debug":
                # Debug transcript is intentionally opt-in because it may contain
                # arbitrary nearby speech. It is written to stderr, never IPC/stdout.
                log.info("wake-debug: %s", d)
            elif e.kind == "wake":
                if not d.get("interrupt"):
                    log.info("wake accepted; command capture started (score=%.2f)", float(d.get("score", 0.0)))
                self.send(P.VOICE_WAKE, **d)
            elif e.kind == "wake_idle":
                self.send(P.VOICE_WAKE_IDLE)
            elif e.kind == "emergency_stop":
                self.send(P.VOICE_EMERGENCY_STOP, word=d.get("word", "stop"), score=d.get("score", 0.0))
            elif e.kind == "partial":
                self.send(P.VOICE_PARTIAL, text=d["text"], lang=d["lang"], purpose=d["purpose"])
            elif e.kind == "final":
                text = str(d.get("text", ""))
                log.info("voice-final: purpose=%s lang=%s confidence=%.2f chars=%d",
                         d.get("purpose", "command"), d.get("lang", ""),
                         float(d.get("conf", 0.0)), len(text))
                extra = {"peak": round(self._test_peak, 3)} if d["purpose"] == "test" else {}
                self.send(P.VOICE_FINAL, text=text, lang=d["lang"], conf=d["conf"], purpose=d["purpose"], **extra)
            elif e.kind == "timeout":
                log.info("voice-timeout: purpose=%s reason=%s", d.get("purpose", "command"), d.get("reason", ""))
                extra = {"peak": round(self._test_peak, 3)} if d["purpose"] == "test" else {}
                self.send(P.VOICE_FINAL, text="", lang="", purpose=d["purpose"], reason=d["reason"], **extra)

    # ------------------------------------------------------------------ устройства и TTS
    def _voices_payload(self) -> list[dict[str, str]]:
        return [{"id": v.id, "name": v.name, "lang": v.lang} for v in self.tts.voices]

    def _send_devices(self) -> None:
        try:
            ins, outs = self._devices_fn()
        except MicError as exc:
            self.error(exc.code, exc.detail)
            ins, outs = [], []
        sapi_out = self.tts.outputs
        self.send(P.VOICE_DEVICES, inputs=ins, outputs=outs or sapi_out, voices=self._voices_payload(),
                  tts_ready=self.tts.error is None, tts_error=self.tts.error,
                  stt_languages=self._backend.available_languages())

    def _speak(self, p: dict[str, Any]) -> None:
        from jarvisai.licensing.tiers import Tier
        job = SpeakJob(tier=Tier(p.get("voice_plan", "free")), id=str(p.get("id", "")), text=str(p.get("text", "")), lang=str(p.get("lang", "ru")),
                       volume=float(p.get("volume", self._cfg.get("tts_volume", 0.8))),
                       rate=float(p.get("rate", self._cfg.get("tts_rate", 1.0))),
                       voice=p.get("voice", self._cfg.get("tts_voice")),
                       output=p.get("output", self._cfg.get("output_device")))
        self._tts_text[job.id] = job.text
        self.tts.speak(job)


class _FakeControl:
    """Режим разработки: `debug.say` кладёт в «микрофон» синтетическую речь и тут же задаёт её текст."""

    def __init__(self, backend: Any, mic: Any) -> None:
        self.backend, self.mic = backend, mic

    def say(self, p: dict[str, Any]) -> None:
        from jarvisai.voice.fakes import silence, speech_like
        self.backend.script.say(str(p.get("text", "")), str(p.get("lang", "ru")), float(p.get("conf", 0.95)))
        self.mic.push(speech_like(float(p.get("seconds", 0.8))))
        self.mic.push(silence(float(p.get("tail", 1.4))))


def build_real() -> VoiceWorker:
    def devices() -> tuple[list[str], list[str]]:
        ins = [d.name for d in list_devices("input")]
        outs = [d.name for d in list_devices("output")]
        return ins, outs

    def tts_factory() -> TtsEngine:
        from jarvisai.voice.tts import Sapi5Engine
        return Sapi5Engine()

    return VoiceWorker(_stdout_binary(), VoskBackend(), lambda name: MicCapture(name), tts_factory, devices)


def build_fake() -> VoiceWorker:
    from jarvisai.voice.fakes import FAKE_INPUTS, FAKE_OUTPUTS, FakeBackend, FakeMic, FakeTtsEngine
    backend, mic = FakeBackend(vocabulary={"джарвис", "jarvis"}), FakeMic()
    w = VoiceWorker(_stdout_binary(), backend, lambda name: mic, lambda: FakeTtsEngine(),
                    lambda: ([d.name for d in FAKE_INPUTS], [d.name for d in FAKE_OUTPUTS]))
    w._fake = _FakeControl(backend, mic)
    return w


_REAL_STDOUT: BinaryIO | None = None


def _stdout_binary() -> BinaryIO:
    return _REAL_STDOUT or sys.stdout.buffer


def main(argv: list[str] | None = None) -> int:
    global _REAL_STDOUT
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s voice-worker %(levelname)s %(message)s")
    _REAL_STDOUT = sys.stdout.buffer
    sys.stdout = sys.stderr                          # случайный print не должен ломать протокол
    worker = build_fake() if os.environ.get("JARVISAI_VOICE_FAKE") == "1" else build_real()
    reader = threading.Thread(target=worker.feed_stdin, args=(sys.stdin.buffer,), name="stdin", daemon=True)
    reader.start()
    rc = worker.run()
    try:
        _REAL_STDOUT.flush()
        sys.stderr.flush()
    except (OSError, ValueError):
        pass
    os._exit(rc)       # поток чтения stdin заблокирован в readline: штатное завершение интерпретатора с ним падает


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
