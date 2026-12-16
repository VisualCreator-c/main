"""Связка голоса с Jarvis Core и интерфейсом (без Qt; всё, что приходит из потоков, — через `post`).

Поток: микрофон → VAD → wake → STT (voice-worker) → [VOICE_FINAL] → CoreRunner → JarvisCore (тот же
разбор, что и у текстовой команды) → ответ → TTS_SPEAK → TTS_DONE → ожидание.
Подтверждения: CONFIRM — голосом («да»/«нет») или кнопкой; STRICT — только кнопкой (`Channel.UI`).
Методы вызываются из главного потока; исключение — `ConfirmationBroker.confirm` (поток Core).
"""
from __future__ import annotations

import logging
import ntpath
import re
import threading
import uuid
from collections import deque
from typing import Any, Callable, Protocol

from jarvisai.agent.nlu.local_commands import protected_command_text
from jarvisai.agent.core import CoreReply, JarvisCore
from jarvisai.agent.nlu.normalize import detect_lang, light
from jarvisai.agent.runner import CoreRunner
from jarvisai.core.executor import ConfirmationRequest
from jarvisai.core.types import AssistantState, Risk
from jarvisai.i18n.strings import Translator
from jarvisai.ipc import protocol as P
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.settings.schema import AppSettings
from jarvisai.voice.interrupt import is_stop
from jarvisai.voice.activation import (WAKE_ACK_TEXT, ActivationMachine, Decision, normalize_command,
                                       parse_wake_utterance)
from jarvisai.voice.client import WorkerClient
from jarvisai.voice.max_voice import MAX_VOICES
from jarvisai.voice.hotkey import HotkeyManager, HotkeyStatus
from jarvisai.voice.phase import VoicePhase

log = logging.getLogger(__name__)
CONFIRM_TIMEOUT = 30.0
LISTEN_RETRY_ONCE = 1
ERROR_FLASH_SECONDS = 2.0
NOTICE_REPEAT_SECONDS = 10.0
MAX_SPEECH_CHARS = 220
WATCHDOG_SLACK = 0.5
ECHO_GUARD_SECONDS = 2.5          # после подтверждения его собственный текст не считается командой пользователя

_YES = {"да", "подтверждаю", "подтверди", "конечно", "давай", "ага", "угу", "выполняй", "ок", "окей",
        "yes", "yeah", "yep", "confirm", "sure", "ok", "okay", "proceed"}
_NO = {"нет", "отмена", "отмени", "стоп", "не", "no", "nope", "cancel", "stop", "dont", "don't"}


def parse_yes_no(text: str, nlu: Any = None) -> bool | None:
    """True — подтверждение, False — отказ, None — непонятно. Отказ приоритетнее; «да» засчитывается только
    в короткой фразе (чтобы фоновая речь из видео не подтверждала действия)."""
    tokens = [t for t in re.split(r"[\s,.!?;:]+", light(text).lower().replace("ё", "е")) if t]
    if not tokens:
        return None
    if any(t in _NO for t in tokens):
        return False
    if len(tokens) <= 4 and any(t in _YES for t in tokens):
        return True
    if nlu is not None and len(tokens) <= 4:
        try:
            it = nlu.parse_clause(text)
        except Exception:                            # noqa: BLE001
            return None
        if it.confidence >= 0.8:
            if it.name == "meta.confirm_yes":
                return True
            if it.name in ("meta.confirm_no", "meta.cancel"):
                return False
    return None


def speech_text(text: str, limit: int = MAX_SPEECH_CHARS) -> str:
    """Что озвучивать: не диктуем каталоги, оставляем только basename файла."""
    out = str(text)

    def short_path(raw: str) -> str:
        clean = raw.strip().strip('"\'').rstrip(" .,;:!?\\/")
        return ntpath.basename(clean) or "файл"

    # Quoted Windows/UNC paths may contain spaces in directory and file names.
    out = re.sub(r'"((?:[A-Za-z]:\\|\\\\[^\\\s]+\\[^\\\s]+\\)[^"\r\n]+)"',
                 lambda m: short_path(m.group(1)), out)
    # Unquoted absolute path at the end of a reply (common for screenshot/file results).
    out = re.sub(r"(?i)(?<![\w])((?:[A-Z]:\\|\\\\[^\\\s]+\\[^\\\s]+\\)[^<>\"|\r\n]*$)",
                 lambda m: short_path(m.group(1)), out)
    # Simple paths can also occur before the end of a sentence.
    out = re.sub(r"(?:[A-Za-z]:)?(?:[\\/][^\s\\/]+)+[\\/]?",
                 lambda m: short_path(m.group(0)), out).strip()
    if len(out) <= limit:
        return out
    cut = out[:limit]
    m = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return (cut[:m + 1] if m > 40 else cut.rsplit(" ", 1)[0]).strip()


class ConfirmationBroker:
    """Подтверждения для Executor. `confirm` блокирует поток Core; `answer` вызывается из главного потока."""

    def __init__(self, timeout: float = CONFIRM_TIMEOUT, on_request: Callable[[ConfirmationRequest], None] | None = None,
                 on_resolved: Callable[[], None] | None = None) -> None:
        self._timeout = timeout
        self._on_request, self._on_resolved = on_request, on_resolved
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._pending: ConfirmationRequest | None = None
        self._result: Channel | None = None

    @property
    def pending(self) -> ConfirmationRequest | None:
        return self._pending

    def confirm(self, req: ConfirmationRequest, *, cancelled: Callable[[], bool] | None = None) -> Channel | None:
        with self._lock:
            if cancelled is not None and cancelled():
                return None
            self._pending, self._result = req, None
            self._event.clear()
        if self._on_request:
            self._on_request(req)
        self._event.wait(self._timeout)
        with self._lock:
            result, self._pending = self._result, None
        if self._on_resolved:
            self._on_resolved()
        return result

    def answer(self, accepted: bool, channel: Channel) -> str:
        """'ok' | 'none' (нечего подтверждать) | 'ui_required' (STRICT голосом не принимается)."""
        with self._lock:
            req = self._pending
            if req is None or self._event.is_set():
                return "none"
            if accepted and req.risk == Risk.STRICT and channel != Channel.UI:
                return "ui_required"
            self._result = channel if accepted else None
        self._event.set()
        return "ok"

    def cancel_all(self) -> None:
        with self._lock:
            self._result = None
        self._event.set()


class UiPort(Protocol):
    def set_assistant_state(self, state: AssistantState) -> None: ...
    def set_voice_phase(self, phase: VoicePhase) -> None: ...     # необязательно: UI без анимаций может не иметь
    def set_level(self, level: float | None) -> None: ...
    def show_transcript(self, text: str, final: bool) -> None: ...
    def show_reply(self, text: str) -> None: ...
    def show_private_preview(self, text: str) -> None: ...
    def show_notice(self, text: str) -> None: ...
    def set_voice_status(self, key: str) -> None: ...
    def show_confirmation(self, req: ConfirmationRequest, voice_possible: bool) -> None: ...
    def close_confirmation(self) -> None: ...
    def set_voice_devices(self, payload: dict[str, Any]) -> None: ...
    def set_hotkey_status(self, status: HotkeyStatus) -> None: ...
    def mic_test_progress(self, text: str) -> None: ...
    def mic_test_done(self, text: str, peak: float, reason: str) -> None: ...


def build_voice_config(s: AppSettings, tier: Tier = Tier.FREE) -> dict[str, Any]:
    v = s.voice
    language = v.stt_language if v.stt_language in ("ru", "en") else s.general.language
    return {"mic_device": v.mic_device, "output_device": v.output_device, "stt_language": v.stt_language,
            "mic_sensitivity": v.mic_sensitivity, "wake_word_enabled": v.wake_word_enabled,
            "wake_threshold": v.wake_threshold, "tts_voice": v.tts_voice, "tts_rate": v.tts_rate,
            "ui_language": s.general.language, "tts_prepare_voice": v.preferred_voice(language),
            "voice_plan": tier.value}


class VoiceController:
    def __init__(self, *, settings: AppSettings, core: JarvisCore, client: WorkerClient, runner: CoreRunner,
                 broker: ConfirmationBroker, hotkey: HotkeyManager | None, ui: UiPort, tr: Translator,
                 schedule: Callable[[float, Callable[[], None]], None], nlu: Any = None,
                 voice_plan: Callable[[], Tier] = lambda: Tier.FREE) -> None:
        self.settings, self.core, self.client, self.runner = settings, core, client, runner
        self.broker, self.hotkey, self.ui, self.tr = broker, hotkey, ui, tr
        self._schedule = schedule
        self._voice_plan = voice_plan
        self._nlu = nlu
        self.state = AssistantState.IDLE
        self.phase = VoicePhase.STANDBY       # явная фаза голосового диалога (источник истины для UI)
        self.phase_history: deque[VoicePhase] = deque([VoicePhase.STANDBY], maxlen=64)
        self._ack_norm = ""                   # текст последнего подтверждения (защита от эха собственного голоса)
        self._ack_done_at = -1e9
        self._busy = False
        self._command_ticket = None                    # Core думает/выполняет
        self._stop_requested = False
        self._speak_id: str | None = None
        self._after_speech: str | None = None     # purpose, с которым надо слушать после озвучивания
        self._dictation_serial = 0
        self.dictation_progress: Callable[[str, float], None] = lambda text, level: None
        self.dictation_result: Callable[[str, str], None] = lambda text, reason: None
        self._listen_purpose: str | None = None
        self._interrupt_job: str | None = None
        self._ack_job: str | None = None      # id озвучивания подтверждения wake-word
        self._confirm_retries = 0
        self._last_notice: dict[str, float] = {}
        self._cfg_sent: dict[str, Any] = {}
        self._clock_now = __import__("time").monotonic
        self._act = ActivationMachine(self._clock_now)
        self.worker_error: str | None = None
        self.voice_status = "starting"
        self._down = False

    @property
    def _awaiting_wake_ack(self) -> bool:
        """Совместимость: подтверждение wake-word ещё возможно (состояние хранит ActivationMachine)."""
        return self._act.ack_pending

    # ------------------------------------------------------------------ запуск и настройки
    @property
    def voice_enabled(self) -> bool:
        return self.settings.general.voice_control_enabled

    def start(self) -> None:
        if self.hotkey is not None:
            self.ui.set_hotkey_status(self.hotkey.apply(self.settings.voice.hotkey))
        if self.voice_enabled:
            self.client.start()
            self._set_status("starting")
        else:
            self._set_status("off")

    def apply_settings(self) -> None:
        """Вызывается после любого изменения настроек: применяет голосовые параметры."""
        if self.hotkey is not None and self.hotkey.active != self.settings.voice.hotkey:
            st = self.hotkey.apply(self.settings.voice.hotkey)
            if st.ok:
                self.settings.voice.hotkey = st.text
            elif st.text:
                self.settings.voice.hotkey = st.text      # прежняя рабочая комбинация: не храним занятую
            self.ui.set_hotkey_status(st)
            if not st.ok:
                self._notice(f"voice.hotkey.{st.code}", st.text or self.settings.voice.hotkey)
        if not self.voice_enabled:
            if self.client.active:
                self._abort_everything()
                self.client.stop()
            self._set_status("off")
            return
        if not self.client.active:
            self.client.start()
            self._set_status("starting")
            return
        cfg = build_voice_config(self.settings, self._voice_plan())
        if cfg != self._cfg_sent and self.client.ready:
            self._cfg_sent = dict(cfg)
            self.client.send(P.VOICE_CONFIG, **cfg)
            self._update_idle_status()

    def shutdown(self) -> None:
        if self._down:
            return
        self._down = True
        self._speak_id = self._ack_job = self._after_speech = self._listen_purpose = None
        self._act.reset("shutdown")
        self.broker.cancel_all()
        self.client.stop()
        self.runner.shutdown()
        if self.hotkey is not None:
            self.hotkey.shutdown()
        self._refresh_phase()                # UI получает STANDBY один раз; поздние события воркера фазу не меняют

    def _abort_everything(self) -> None:
        if (self._listen_purpose or "").startswith("dictation:"):
            self.dictation_result("", "cancelled")
        self.client.send(P.TTS_STOP)
        self.client.send(P.VOICE_STOP)
        self._speak_id = None
        self._after_speech = None
        self._ack_job = None
        self._act.reset("abort")
        self._listen_purpose = None
        self._set_state(AssistantState.IDLE)
        self._refresh_phase()

    # ------------------------------------------------------------------ управление пользователем
    def toggle(self) -> None:
        """Кнопка микрофона и горячая клавиша: начать/остановить прослушивание, прервать озвучивание."""
        if (self._listen_purpose or "").startswith("dictation:"):
            self.cancel_dictation()
            self.dictation_result("", "cancelled")
            return
        if not self.voice_enabled:
            self._notice("voice.disabled")
            return
        if self.state == AssistantState.SPEAKING:
            self.client.send(P.TTS_STOP)
            self._speak_id, self._after_speech, self._ack_job = None, None, None
            self._act.reset("manual_toggle")
            self._set_state(AssistantState.IDLE)             # поздний TTS_DONE прерванной реплики будет проигнорирован
            self._listen("command")
        elif self.state == AssistantState.LISTENING:
            self.client.send(P.VOICE_STOP)
            self._listen_purpose = None
            self._act.reset("manual_stop")
            self._set_state(AssistantState.IDLE)
            self._refresh_phase()
        elif self.state in (AssistantState.THINKING, AssistantState.ACTING):
            self._notice("voice.busy")
        else:
            self._listen("command")

    def stop_speaking(self) -> None:
        if self._speak_id is not None:
            self.client.send(P.TTS_STOP)

    def emergency_stop(self) -> None:
        """Immediate spoken stop: interrupt TTS, release confirmations and skip remaining plan steps."""
        self.client.send(P.TTS_STOP)
        self.client.send(P.VOICE_STOP)
        self._speak_id = None
        self._interrupt_job = None
        self._after_speech = None
        self._ack_job = None
        self._listen_purpose = None
        self._act.reset("emergency_stop")
        self.broker.cancel_all()
        workflow = getattr(self.core, "workflows", None)
        if workflow is not None:
            workflow.cancel()
        if self._busy:
            self._stop_requested = True
            if self._command_ticket is not None:
                self.runner.cancel(self._command_ticket)
            else:
                self.core.request_cancel()
            self.ui.show_reply(self.tr.t("voice.stopping"))
        else:
            self.ui.show_reply(self.tr.t("voice.stopped"))
        self._set_state(AssistantState.IDLE)
        self._refresh_phase()
        self._update_idle_status()

    def request_devices(self) -> None:
        if not self.voice_enabled or not self.client.ready:
            return
        if (self.state not in (AssistantState.IDLE, AssistantState.ERROR) or self._busy
                or self._speak_id or self._listen_purpose or self.broker.pending):
            self._notice("voice.busy")
            return
        self._act.reset("refresh_devices")
        self._set_status("starting")
        self.client.restart()

    def start_dictation(self) -> None:
        if (not self.voice_enabled or not self.client.ready or self._busy
                or self.state not in (AssistantState.IDLE, AssistantState.ERROR)
                or self._listen_purpose is not None
                or self.broker.pending is not None or self._speak_id is not None):
            self.dictation_result("", "unavailable")
            return
        self._dictation_serial += 1
        self._listen_purpose = f"dictation:{self._dictation_serial}"
        if self.client.send(P.VOICE_START, purpose=self._listen_purpose, max_seconds=45.0) is False:
            self._listen_purpose = None
            self.dictation_result("", "unavailable")
        self._refresh_phase()

    def cancel_dictation(self) -> None:
        if (self._listen_purpose or "").startswith("dictation:"):
            self._listen_purpose = None
            self.client.send(P.VOICE_STOP)
            self._refresh_phase()

    def test_microphone(self) -> None:
        if not self.client.ready or self.client.send(P.VOICE_TEST_MIC, seconds=5.0) is False:
            self._notice("voice.worker_not_ready")
            self.ui.mic_test_done("", 0.0, "worker")

    def test_speech(self, lang: str | None = None) -> None:
        if self._speak_id and self._speak_id.startswith("test-"):
            self.stop_speaking()
        lang = lang or self.settings.general.language
        text = Translator(lang).t("voice.test_phrase")
        self._speak(text, lang, purpose_after=None, job_prefix="test", state_speaking=True)

    def confirmation_answered_in_ui(self, accepted: bool) -> None:
        self.broker.answer(accepted, Channel.UI)

    def _listen(self, purpose: str) -> None:
        if not self.client.active:
            self.client.start()
        if not self.client.ready:
            self._notice("voice.worker_not_ready")
            return
        self._listen_purpose = purpose
        if self.client.send(P.VOICE_START, purpose=purpose) is False:
            self._listen_purpose = None
            self._notice("voice.worker_not_ready")
        self._refresh_phase()

    # ------------------------------------------------------------------ сообщения воркера
    def on_worker_message(self, msg: P.Message) -> None:
        try:
            self._handle_worker_message(msg)
        finally:
            self._refresh_phase()

    def _handle_worker_message(self, msg: P.Message) -> None:
        p, t = msg.payload, msg.type
        if t == P.VOICE_LEVEL:
            level = float(p.get("level", 0.0))
            self.ui.set_level(level)
            if (self._listen_purpose or "").startswith("dictation:"):
                self.dictation_progress("", level)
        elif t == P.VOICE_STATE:
            self._on_voice_state(str(p.get("state", "")), p.get("reason"))
        elif t == P.VOICE_WAKE:
            if p.get("interrupt"):
                if self._speak_id and self.settings.voice.wake_word_enabled:
                    self._interrupt_job = self._speak_id
                    self._ack_job = None
                    self._after_speech = "command"
                    self._act.reset("speech_interrupted")
                    self.broker.cancel_all()
                    self.client.send(P.TTS_STOP)
                return
            # Подтверждение не звучит сразу: пользователь мог сказать «Джарвис, открой браузер» одной фразой.
            # Его запускает VOICE_WAKE_IDLE (тишина после wake) либо пустое окно команды.
            accepted = self._act.wake(str(p.get("lang", "")) or None)
            log.info("wake accepted=%s", accepted)
            if not accepted:
                log.info("duplicate/overlapping wake ignored (activation already in progress)")
            if accepted and not self._busy and self.state not in (AssistantState.THINKING, AssistantState.ACTING):
                self._set_state(AssistantState.LISTENING)
                self._set_status("listening")
                self._schedule(self._act.listen_timeout + WATCHDOG_SLACK, self._activation_tick)
        elif t == P.VOICE_WAKE_IDLE:
            self._on_wake_idle()
        elif t == P.VOICE_PARTIAL:
            if str(p.get("purpose", "")).startswith("dictation:"):
                if p.get("purpose") == self._listen_purpose:
                    self.dictation_progress(str(p.get("text", "")), -1.0)
                return
            if p.get("purpose") == "test":
                self.ui.mic_test_progress(str(p.get("text", "")))
            else:
                partial = str(p.get("text", ""))
                parsed = parse_wake_utterance(partial)
                if parsed.command or (partial.strip() and not parsed.has_wake):
                    self._act.command_activity()          # речь команды уже идёт: подтверждение не нужно
                self.ui.show_transcript(partial, False)
        elif t == P.VOICE_FINAL:
            self._on_final(p)
        elif t == P.VOICE_EMERGENCY_STOP:
            self.emergency_stop()
        elif t == P.TTS_DONE:
            self._on_tts_done(p)
        elif t == P.WORKER_READY:
            self._on_ready(p)
        elif t == P.WORKER_ERROR:
            self._on_worker_error(p)
        elif t == P.VOICE_DEVICES:
            self.ui.set_voice_devices(p)

    def _on_ready(self, p: dict[str, Any]) -> None:
        self.worker_error = None
        cfg = build_voice_config(self.settings, self._voice_plan())
        self._cfg_sent = dict(cfg)
        self.client.send(P.VOICE_CONFIG, **cfg)
        self.client.send(P.VOICE_LIST_DEVICES)
        self._update_idle_status()

    def _on_voice_state(self, state: str, reason: Any) -> None:
        if state == "listening":
            self._act.capture_started()
            self._set_state(AssistantState.LISTENING)
            self._set_status("listening")
        elif state in ("waiting", "stopped"):
            if self.state == AssistantState.LISTENING:
                self._set_state(AssistantState.IDLE)
            if state == "waiting" and self.worker_error in {"error.mic_lost", "error.audio_loop_error"}:
                # Воркер смог заново открыть микрофон и вернулся к wake-word: временная ошибка снята.
                self.worker_error = None
            if reason in ("mic_lost", "mic_not_found", "mic_denied", "mic_busy", "mic_error", "audio_error"):
                self._set_status(f"error.{reason}")
                self.ui.set_level(None)
            else:
                self._update_idle_status(state)

    def _update_idle_status(self, state: str | None = None) -> None:
        if not self.voice_enabled:
            self._set_status("off")
        elif self.worker_error:
            self._set_status(self.worker_error)
        elif state == "waiting" or (state is None and self.settings.voice.wake_word_enabled):
            self._set_status("waiting" if self.settings.voice.wake_word_enabled else "ready")
        else:
            self._set_status("ready")
            if state == "stopped":
                self.ui.set_level(None)

    def _on_final(self, p: dict[str, Any]) -> None:
        purpose = str(p.get("purpose", "command"))
        text = str(p.get("text", "")).strip()
        if purpose.startswith("dictation:"):
            if self._listen_purpose == purpose:
                self._listen_purpose = None
                self.dictation_result(text, str(p.get("reason", "")))
            return
        if purpose == "test":
            self.ui.mic_test_done(text, float(p.get("peak", 0.0)), str(p.get("reason", "")))
            return
        self._listen_purpose = None
        if not text:
            reason = str(p.get("reason", ""))
            if purpose == "command":
                decision = self._act.final_empty(reason)
                if decision.action == "ack":
                    self._start_wake_ack(decision.lang)
                    return
            if reason in ("mic_error", "stt_missing", "stt_failed"):
                self._set_state(AssistantState.ERROR)
                self._schedule(ERROR_FLASH_SECONDS, self._flash_done)
            else:
                self._set_state(AssistantState.IDLE)
                if purpose == "confirm" and self.broker.pending is not None and self._confirm_retries < LISTEN_RETRY_ONCE:
                    self._confirm_retries += 1
                    self._speak(self.tr.t("voice.say.confirm_repeat"), self.settings.general.language,
                                purpose_after="confirm")
                else:                                         # "empty": speech was detected but not recognized
                    self._notice("voice.not_understood" if reason == "empty" else "voice.nothing_heard")
            return
        self.ui.show_transcript(protected_command_text(text), True)
        parsed = parse_wake_utterance(text)
        if is_stop(parsed.command or text, full_command=True):
            self.emergency_stop()
            return
        if self.broker.pending is not None:
            if purpose == "command":
                self._act.reset("confirm_answer")
            self._voice_confirm(text)
            return
        if self._busy:
            log.info("фраза проигнорирована: Core занят")
            return
        if purpose != "command":
            self.submit_text(text)
            return
        if self._is_ack_echo(text):
            log.info("final ignored: looks like Jarvis's own acknowledgement")
            return
        decision = self._act.final(text)
        if decision.action == "ack":
            self._start_wake_ack(decision.lang)
        elif decision.action == "dispatch":
            self.submit_text(decision.command)
        elif decision.action == "queue":
            log.info("command heard during acknowledgement: queued until playback completes")
        else:
            log.info("final ignored: %s", decision.reason)
            if decision.reason == "duplicate":
                self._set_state(AssistantState.THINKING if self._busy else AssistantState.IDLE)

    # ------------------------------------------------------------------ быстрое подтверждение wake-word
    def _on_wake_idle(self) -> None:
        if self._busy or self.state in (AssistantState.THINKING, AssistantState.ACTING, AssistantState.SPEAKING):
            return
        decision = self._act.wake_idle()
        if decision.action == "ack":
            self._start_wake_ack(decision.lang)

    def _start_wake_ack(self, lang: str) -> None:
        """Один короткий ответ на одиночное «Джарвис» (без LLM); после него окно команды открывается снова."""
        if lang not in WAKE_ACK_TEXT:
            lang = self.settings.general.language if self.settings.general.language in WAKE_ACK_TEXT else "ru"
        text = self._ack_phrase(lang)
        self._ack_norm = normalize_command(text)
        self.ui.show_reply(text)
        self.client.send(P.VOICE_STOP)                        # снимаем устаревший захват wake-окна: слушать начнём заново после TTS
        try:
            spoken = self._speak(text, lang, purpose_after="command", job_prefix="ack")
        except Exception:                                     # noqa: BLE001 — сбой TTS не должен блокировать прослушивание
            log.exception("wake acknowledgement failed")
            spoken = False
        if spoken:
            self._ack_job = self._speak_id
            self._schedule(self._act.ack_timeout + WATCHDOG_SLACK, self._activation_tick)
            return
        self._act.ack_finished(ok=False)
        self._ack_job = None
        if self.client.ready:                                 # TTS выключен/недоступен: команда всё равно принимается
            self._listen("command")

    def _ack_phrase(self, lang: str) -> str:
        """Подтверждение — из существующего языкового словаря Core (`Responder.acknowledge`); запасной — фиксированный."""
        selected = self.settings.voice.preferred_voice(lang)
        if selected in MAX_VOICES and MAX_VOICES[selected][1] == lang and self._voice_plan() == Tier.MAX:
            return WAKE_ACK_TEXT[lang]
        try:
            text = self.core._resp.acknowledge(lang)         # noqa: SLF001 — тот же словарь, что у Core
            if isinstance(text, str) and text.strip():
                return text
        except Exception:                                     # noqa: BLE001
            log.debug("acknowledge vocabulary unavailable; using the fixed phrase", exc_info=True)
        return WAKE_ACK_TEXT[lang]

    def _is_ack_echo(self, text: str) -> bool:
        """Собственное подтверждение, попавшее в распознавание, не должно стать командой."""
        if not self._ack_norm:
            return False
        recent = self._ack_job is not None or (self._clock_now() - self._ack_done_at) < ECHO_GUARD_SECONDS
        if not recent:
            return False
        norm = normalize_command(parse_wake_utterance(text).command or text)
        return bool(norm) and (norm == self._ack_norm or (len(norm.split()) >= 2 and norm in self._ack_norm))

    def _activation_tick(self) -> None:
        """Watchdog: ни зависшее подтверждение, ни окно команды не остаются активными навсегда."""
        what = self._act.tick()
        if what == "ack_expired":
            job, self._ack_job = self._ack_job, None
            if job is not None and job == self._speak_id:
                self._ack_job = job                           # _on_tts_done должен распознать это как подтверждение
                self._on_tts_done({"id": job, "reason": "watchdog"})
        elif what == "listen_expired":
            log.info("activation window expired")
            if self._listen_purpose in (None, "command"):
                self.client.send(P.VOICE_STOP)                # воркер не должен остаться в захвате при «ожидании» в UI
                self._listen_purpose = None
            if self.state == AssistantState.LISTENING:
                self._set_state(AssistantState.IDLE)
        self._refresh_phase()

    def _flash_done(self) -> None:
        if self.state == AssistantState.ERROR:
            self._set_state(AssistantState.IDLE)
        self._refresh_phase()

    # ------------------------------------------------------------------ Core
    def submit_text(self, text: str) -> None:
        """Текст команды — из голоса или с клавиатуры — обрабатывается одним и тем же ядром."""
        self._busy = True
        self._set_state(AssistantState.THINKING)
        try:
            self._command_ticket = self.runner.submit(text, lambda reply, t=text: self._on_reply(t, reply))
        except Exception:                                     # noqa: BLE001 — сбой диспетчера не оставляет «занято»
            log.exception("command dispatch failed")
            self._busy = False
            self._act.reset("dispatch_failed")
            self._set_state(AssistantState.ERROR)
            self._schedule(ERROR_FLASH_SECONDS, self._flash_done)
            self._notice("voice.err.dispatch_failed")

    def on_core_state(self, st: AssistantState) -> None:
        """Колбэк Core (поток Core, переправлен в главный): показываем только «думаю/выполняю»;
        итоговое состояние выбирает контроллер после ответа."""
        if st in (AssistantState.THINKING, AssistantState.ACTING) and self._busy:
            self._set_state(st)

    def _on_reply(self, text: str, reply: CoreReply) -> None:
        self._command_ticket = None
        self._busy = False
        self._act.reply_done()
        if self._stop_requested:
            self._stop_requested = False
            self.ui.show_reply(self.tr.t("voice.stopped"))
            self._set_state(AssistantState.IDLE)
            self._update_idle_status()
            return
        self.ui.show_reply(reply.text)
        if reply.private_preview:
            self.ui.show_private_preview(reply.private_preview)
        # Speak in the language of the user's utterance, not a possibly mismatched model reply.
        lang = detect_lang(text or reply.text)
        follow = "command" if reply.needs_input else None
        spoken = self._speak(reply.text, lang, purpose_after=follow,
                             state_speaking=reply.ok)
        if not spoken:
            if not reply.ok:
                self._set_state(AssistantState.ERROR)
                self._schedule(ERROR_FLASH_SECONDS, self._flash_done)
            else:
                self._set_state(AssistantState.IDLE)
            if follow:
                self._listen(follow)
        elif not reply.ok:
            self._set_state(AssistantState.ERROR)           # ошибка показывается, пока звучит фраза
        self._refresh_phase()
        self._update_idle_status()

    # ------------------------------------------------------------------ подтверждения
    def on_confirm_request(self, req: ConfirmationRequest) -> None:
        """Запрос от Executor (переправлен в главный поток)."""
        voice_ok = req.risk != Risk.STRICT and self.client.ready
        self.ui.show_confirmation(req, voice_ok)
        self._confirm_retries = 0
        key = "voice.say.confirm_strict" if req.risk == Risk.STRICT else "voice.say.confirm"
        spoken = self._speak(self.tr.t(key), self.settings.general.language,
                             purpose_after="confirm" if voice_ok else None)
        if not spoken and voice_ok:
            self._listen("confirm")

    def on_confirm_resolved(self) -> None:
        self.ui.close_confirmation()
        if self._listen_purpose == "confirm":
            self.client.send(P.VOICE_STOP)
            self._listen_purpose = None

    def _voice_confirm(self, text: str) -> None:
        verdict = parse_yes_no(text, self._nlu)
        req = self.broker.pending
        if verdict is None:
            if self._confirm_retries < LISTEN_RETRY_ONCE:
                self._confirm_retries += 1
                self._speak(self.tr.t("voice.say.confirm_repeat"), self.settings.general.language,
                            purpose_after="confirm")
            return
        res = self.broker.answer(verdict, Channel.VOICE)
        if res == "ui_required":
            self._speak(self.tr.t("voice.say.confirm_strict"), self.settings.general.language)
            self._notice("voice.strict_ui_only")

    # ------------------------------------------------------------------ TTS
    def announce_timer(self, text: str) -> bool:
        """Accept an announcement when it will not interrupt a command or reply."""
        if self._busy or self._speak_id or self._listen_purpose or self.broker.pending is not None:
            return False
        self._speak(text, self.settings.general.language, job_prefix="timer")
        return True

    def _speak(self, text: str, lang: str, purpose_after: str | None = None, job_prefix: str = "r",
               state_speaking: bool = True) -> bool:
        """Отправляет реплику на озвучивание. False — озвучивание невозможно/выключено (тихий режим)."""
        v = self.settings.voice
        volume = v.tts_volume * self.settings.general.master_volume       # общий регулятор учитывается
        spoken = speech_text(text)
        if lang == "ru":
            spoken = re.sub(r"(?i)\bJarvis(?:AI| Core)?\b", lambda m: {
                "jarvisai": "Джарвис Эй Ай", "jarvis core": "Джарвис Кор",
                "jarvis": "Джарвис"}[m[0].casefold()], spoken)
        if not self.client.ready or volume <= 0.0 or not spoken:
            return False
        if self.client.ready_info.get("tts") is False:
            self._notice("voice.err.tts_unavailable")
            return False
        job = f"{job_prefix}-{uuid.uuid4().hex[:8]}"
        self._speak_id, self._after_speech = job, purpose_after
        if job_prefix == "ack":
            self._ack_job = job              # до смены состояния: фаза сразу ACK_SPEAKING, а не «ответ»
        try:
            sent = self.client.send(P.TTS_SPEAK, id=job, text=spoken, lang=lang, volume=volume, rate=v.tts_rate,
                                    voice=v.preferred_voice(lang), voice_plan=self._voice_plan().value,
                                    output=v.output_device)
        except Exception:                                     # noqa: BLE001
            log.exception("TTS request failed")
            sent = False
        if sent is False:
            self._speak_id, self._after_speech = None, None
            if job_prefix == "ack":
                self._ack_job = None
            return False
        if state_speaking:
            self._set_state(AssistantState.SPEAKING)
        return True

    def _on_tts_done(self, p: dict[str, Any]) -> None:
        """Настоящее завершение озвучивания (TTS_DONE из воркера): единственная точка, где после подтверждения
        открывается слушание команды или выдаётся отложенная команда."""
        job = p.get("id")
        if job != self._speak_id:
            return                                          # устаревшая реплика (прервана и заменена)
        self._speak_id = None
        reason = p.get("reason")
        interrupted_by_wake = job == self._interrupt_job
        self._interrupt_job = None
        was_ack = job == self._ack_job
        queued: Decision | None = None
        if was_ack:
            self._ack_job = None
            self._ack_done_at = self._clock_now()
            if reason == "interrupted":
                self._act.reset("ack_interrupted")
            else:
                self._act.ack_finished(ok=reason != "error")
                if self._act.has_queued:
                    queued = self._act.release_queued()
        if reason == "error":
            self._notice(f"voice.err.{p.get('error') or 'tts_error'}")
        follow, self._after_speech = self._after_speech, None
        if queued is not None and queued.action == "dispatch":
            # Команда прозвучала вместе с «Джарвис»: выполняем её теперь, без нового wake-word и без повторного окна.
            self.submit_text(queued.command)
            self._update_idle_status()
            return
        listening = False
        if follow and (reason != "interrupted" or interrupted_by_wake) and not (follow == "confirm" and self.broker.pending is None):
            self._listen(follow)
            listening = self._listen_purpose is not None
        if self.state in (AssistantState.SPEAKING, AssistantState.ERROR) and not self._busy:
            self._set_state(AssistantState.LISTENING if listening and (was_ack or interrupted_by_wake) else AssistantState.IDLE)
        self._update_idle_status()

    # ------------------------------------------------------------------ ошибки и статус
    def _on_worker_error(self, p: dict[str, Any]) -> None:
        code = str(p.get("code", "worker_error"))
        if (self._listen_purpose or "").startswith("dictation:"):
            self.cancel_dictation()
            self.dictation_result("", code)
        # A wake acknowledgement belongs to the current capture only. Any worker error
        # invalidates that capture so a later manual listen cannot trigger a stale reply.
        self._act.reset("worker_error")
        if self._ack_job is not None:
            self._after_speech = None        # прерванное подтверждение не должно после TTS_DONE открывать слушание
        self._ack_job = None
        log.warning("voice-worker: %s %s", code, p.get("message"))
        sticky = code in ("stt_model_missing", "stt_load_failed", "worker_failed", "worker_start_failed",
                          "mic_not_found", "mic_denied", "mic_busy", "mic_error", "mic_lost")
        if code in ("worker_failed", "worker_start_failed"):
            self._speak_id = None
            self._busy = False
            self._set_state(AssistantState.ERROR)
            self._schedule(ERROR_FLASH_SECONDS, self._flash_done)
            self.ui.set_level(None)
        if code == "worker_crashed":
            self._speak_id, self._after_speech, self._listen_purpose = None, None, None
            if self.state in (AssistantState.LISTENING, AssistantState.SPEAKING):
                self._set_state(AssistantState.IDLE)
            self.ui.set_level(None)
        if sticky:
            self.worker_error = f"error.{code}"
            self._set_status(f"error.{code}")
        self._notice(f"voice.err.{code}", str(p.get("message", "")))

    def _set_status(self, key: str) -> None:
        if key != self.voice_status:
            self.voice_status = key
            self.ui.set_voice_status(key)

    def _set_state(self, st: AssistantState) -> None:
        if st != self.state:
            self.state = st
            self._refresh_phase()                            # фаза уходит в UI раньше «грубого» состояния
            self.ui.set_assistant_state(st)

    # ------------------------------------------------------------------ фаза голосового диалога
    def _compute_phase(self) -> VoicePhase:
        """Фаза выводится только из настоящих данных контроллера и ActivationMachine (не из таймеров и не из UI)."""
        if self._down or not self.voice_enabled:
            return VoicePhase.STANDBY
        st = self.state
        if st == AssistantState.ERROR:
            return VoicePhase.ERROR
        if self._ack_job is not None and self._ack_job == self._speak_id:
            return VoicePhase.ACK_SPEAKING
        if st in (AssistantState.THINKING, AssistantState.ACTING):
            return VoicePhase.COMMAND_PROCESSING
        listening = st == AssistantState.LISTENING or self._listen_purpose is not None
        if st == AssistantState.SPEAKING and not listening:
            return VoicePhase.RESPONSE_SPEAKING
        if listening:
            # wake услышан, подтверждение ещё не началось: это обработка, а не запись команды
            return VoicePhase.WAKE_ACK_PROCESSING if self._act.ack_pending else VoicePhase.COMMAND_LISTENING
        return VoicePhase.STANDBY

    def _refresh_phase(self) -> None:
        new = self._compute_phase()
        if new == self.phase:
            return
        old, self.phase = self.phase, new
        self.phase_history.append(new)
        log.info("voice phase: %s -> %s", old.value, new.value)
        hook = getattr(self.ui, "set_voice_phase", None)
        if hook is not None:
            hook(new)

    def _notice(self, key: str, detail: str = "") -> None:
        now = self._clock_now()
        if now - self._last_notice.get(key, -1e9) < NOTICE_REPEAT_SECONDS:
            return
        self._last_notice[key] = now
        text = self.tr.t(key)
        if text == key:                                      # нет перевода: показываем код и подробности
            text = f"{self.tr.t('status.error')}: {key} {detail}".strip()
        self.ui.show_notice(text)
