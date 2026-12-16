"""Интеграция голоса с Jarvis Core и интерфейсом: передача текста в Core, озвучивание ответов,
голосовое подтверждение (CONFIRM) и запрет голоса для STRICT, переключение кнопкой/клавишей,
обновление состояний UI. Воркер и интерфейс — заглушки; настоящий JarvisCore, Executor и инструменты."""
from __future__ import annotations

import queue
import random
import tempfile
import threading
import time
import unittest
from pathlib import Path

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import default_nlu
from jarvisai.agent.runner import CoreRunner
from jarvisai.core.executor import ConfirmationRequest
from jarvisai.core.types import AssistantState, Risk, ToolResult
from jarvisai.i18n.strings import Translator
from jarvisai.ipc import protocol as P
from jarvisai.security.policy import Channel, PathPolicy
from jarvisai.settings.schema import AppSettings
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec
from jarvisai.voice import controller as C
from jarvisai.voice.hotkey import HotkeyManager, NullHotkeyBackend
from tests.qt_cleanup import dispose_window, final_flush

S = AssistantState


class FakeClient:
    def __init__(self, ready=True, tts=True):
        self.ready, self.active = ready, ready
        self.ready_info = {"tts": tts}
        self.sent: list[tuple[str, dict]] = []
        self.started = self.stopped = 0

    def start(self): self.started += 1; self.active = True
    def stop(self, grace=2.0): self.stopped += 1; self.active = self.ready = False
    def send(self, t, **p): self.sent.append((t, p)); return True
    def types(self): return [t for t, _ in self.sent]
    def last(self, t): return [p for tt, p in self.sent if tt == t][-1]


class FakeUi:
    def __init__(self):
        self.states, self.notices, self.statuses, self.transcripts, self.replies = [], [], [], [], []
        self.levels, self.confirm_shown, self.confirm_closed = [], [], 0
        self.devices, self.hotkey, self.mic_test = None, [], []

    def set_assistant_state(self, s): self.states.append(s)
    def set_level(self, v): self.levels.append(v)
    def show_transcript(self, t, final): self.transcripts.append((t, final))
    def show_reply(self, t): self.replies.append(t)
    def show_notice(self, t): self.notices.append(t)
    def set_voice_status(self, k): self.statuses.append(k)
    def show_confirmation(self, req, voice_possible): self.confirm_shown.append((req, voice_possible))
    def close_confirmation(self): self.confirm_closed += 1
    def set_voice_devices(self, p): self.devices = p
    def set_hotkey_status(self, s): self.hotkey.append(s)
    def mic_test_progress(self, t): self.mic_test.append(("progress", t))
    def mic_test_done(self, t, peak, reason): self.mic_test.append(("done", t, peak, reason))


class Env:
    """Весь стек без Qt: JarvisCore + CoreRunner (поток) + VoiceController; `post` складывает в очередь,
    которую тест «прокачивает» в своём потоке — как главный поток Qt."""

    def __init__(self, ready=True, tts=True, confirm_timeout=5.0):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "Desktop").mkdir()
        self.opened, self.ran = [], []
        reg = ToolRegistry()
        register_builtin(reg, opener=lambda u: self.opened.append(u) or True, home=self.tmp, search_roots=[self.tmp],
                         policy=PathPolicy(protected=[self.tmp / "Windows"], user_roots=[self.tmp]))
        reg.register(ToolSpec("test.confirm", "тест CONFIRM", (), Risk.CONFIRM,
                              lambda: self.ran.append("confirm") or ToolResult.success("ok")))
        reg.register(ToolSpec("test.strict", "тест STRICT", (), Risk.STRICT,
                              lambda: self.ran.append("strict") or ToolResult.success("ok")))
        self.reg = reg
        self.posted: queue.Queue = queue.Queue()
        self.holder = {}
        self.broker = C.ConfirmationBroker(
            confirm_timeout, lambda r: self.posted.put(lambda: self.holder["c"].on_confirm_request(r)),
            lambda: self.posted.put(lambda: self.holder["c"].on_confirm_resolved()))
        nlu = default_nlu()
        self.core = JarvisCore(reg, self.broker.confirm, nlu=nlu, rng=random.Random(1),
                               on_state=lambda st: self.posted.put(lambda: self.holder["c"].on_core_state(st)))
        self.runner = CoreRunner(self.core, self.posted.put)
        self.client, self.ui = FakeClient(ready, tts), FakeUi()
        self.settings = AppSettings()
        self.timers = []
        self.hk_backend = NullHotkeyBackend()
        self.hotkey = HotkeyManager(self.hk_backend, lambda: self.posted.put(lambda: self.holder["c"].toggle()), debounce=0)
        self.c = C.VoiceController(settings=self.settings, core=self.core, client=self.client, runner=self.runner,
                                   broker=self.broker, hotkey=self.hotkey, ui=self.ui, tr=Translator("ru"),
                                   schedule=lambda d, f: self.timers.append((d, f)), nlu=nlu)
        self.holder["c"] = self.c

    def pump(self, cond=None, timeout=3.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                self.posted.get(timeout=0.02)()
            except queue.Empty:
                if cond is None or cond():
                    return True
                continue
            if cond is not None and cond():
                return True
        return cond() if cond else True

    def say(self, text, purpose="command"):
        self.c.on_worker_message(P.Message(P.VOICE_FINAL, {"text": text, "lang": "ru", "conf": 0.9, "purpose": purpose}))

    def tts_done(self, reason="completed"):
        job = self.client.last(P.TTS_SPEAK)["id"]
        self.c.on_worker_message(P.Message(P.TTS_DONE, {"id": job, "reason": reason}))

    def close(self):
        self.broker.cancel_all()
        self.runner.shutdown()


class CoreBridgeTests(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.addCleanup(self.e.close)

    def test_english_transcript_reaches_core_with_correct_query(self):
        """Regression: 'search the web for Python' used to search for 'the web for Python'."""
        e = self.e
        e.say("search the web for python")
        self.assertTrue(e.pump(lambda: bool(e.opened)))
        url = e.opened[0].lower()
        self.assertIn("python", url)
        self.assertNotIn("the+web", url)
        self.assertNotIn("the%20web", url)

    def test_recognized_text_goes_through_core_and_reply_is_spoken(self):
        e = self.e
        e.say("найди в интернете погоду")
        self.assertEqual(e.ui.states[0], S.THINKING)
        self.assertTrue(e.pump(lambda: P.TTS_SPEAK in e.client.types()))
        self.assertTrue(any("weather" in u or "%D0%BF%D0%BE%D0%B3" in u or "погод" in u for u in e.opened))
        sp = e.client.last(P.TTS_SPEAK)
        self.assertIn(sp["text"], ("Готово", "Так точно", "Задача выполнена"))
        self.assertEqual(sp["lang"], "ru")
        self.assertEqual(e.c.state, S.SPEAKING)
        e.tts_done()
        self.assertEqual(e.c.state, S.IDLE)
        self.assertIn(S.THINKING, e.ui.states)
        self.assertEqual(e.ui.states[-2:], [S.SPEAKING, S.IDLE])

    def test_wake_word_alone_gets_random_ack_and_reopens_command_listening(self):
        e = self.e
        e.c.on_worker_message(P.Message(P.VOICE_WAKE, {"word": "джарвис", "score": 1.0}))
        self.assertNotIn(P.TTS_SPEAK, e.client.types())  # do not interrupt a command in the same utterance
        e.c.on_worker_message(P.Message(P.VOICE_FINAL, {
            "text": "", "lang": "", "conf": 0.0, "purpose": "command", "reason": "no_speech"
        }))
        self.assertIn(P.TTS_SPEAK, e.client.types())
        spoken = e.client.last(P.TTS_SPEAK)["text"]
        self.assertIn(spoken, e.core._resp._WAKE_ACKS["ru"])
        self.assertEqual(e.client.last(P.TTS_SPEAK)["lang"], "ru")
        self.assertEqual(e.c._after_speech, "command")
        e.tts_done()
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "command")

    def test_wake_ack_is_suppressed_when_command_is_in_same_utterance(self):
        e = self.e
        e.c.on_worker_message(P.Message(P.VOICE_WAKE, {"word": "джарвис", "score": 1.0}))
        e.say("открой браузер")
        self.assertTrue(e.pump(lambda: bool(e.opened)))
        self.assertFalse(e.c._awaiting_wake_ack)
        self.assertNotIn(P.TTS_SPEAK, e.client.types())  # action response is emitted after Core finishes
        self.assertTrue(e.pump(lambda: P.TTS_SPEAK in e.client.types()))
        self.assertNotIn(e.client.last(P.TTS_SPEAK)["text"], e.core._resp._WAKE_ACKS["ru"])

    def test_manual_empty_listen_does_not_get_wake_ack(self):
        e = self.e
        e.c.on_worker_message(P.Message(P.VOICE_FINAL, {
            "text": "", "lang": "", "purpose": "command", "reason": "no_speech"
        }))
        self.assertNotIn(P.TTS_SPEAK, e.client.types())
        self.assertFalse(e.c._awaiting_wake_ack)

    def test_worker_error_clears_pending_wake_ack(self):
        e = self.e
        e.c.on_worker_message(P.Message(P.VOICE_WAKE, {"word": "джарвис", "score": 1.0}))
        self.assertTrue(e.c._awaiting_wake_ack)
        e.c.on_worker_message(P.Message(P.WORKER_ERROR, {"code": "mic_lost", "message": "device lost"}))
        self.assertFalse(e.c._awaiting_wake_ack)
        e.c.on_worker_message(P.Message(P.VOICE_FINAL, {
            "text": "", "purpose": "command", "reason": "no_speech"
        }))
        self.assertNotIn(P.TTS_SPEAK, e.client.types())

    def test_tts_language_follows_user_utterance_for_model_fallback(self):
        e = self.e
        e.core._unknown_responder = lambda _text, _lang: "Это ответ на русском"
        e.say("tell me an interesting fact")
        self.assertTrue(e.pump(lambda: P.TTS_SPEAK in e.client.types()))
        self.assertEqual(e.client.last(P.TTS_SPEAK)["lang"], "en")

    def test_worker_error_clears_pending_wake_ack(self):
        e = self.e
        e.c.on_worker_message(P.Message(P.VOICE_WAKE, {"word": "джарвис", "score": 1.0}))
        self.assertTrue(e.c._awaiting_wake_ack)
        e.c.on_worker_message(P.Message(P.WORKER_ERROR, {"code": "mic_lost", "message": "device lost"}))
        self.assertFalse(e.c._awaiting_wake_ack)
        e.c.on_worker_message(P.Message(P.VOICE_FINAL, {
            "text": "", "purpose": "command", "reason": "no_speech"
        }))
        self.assertNotIn(P.TTS_SPEAK, e.client.types())

    def test_tts_language_follows_user_utterance_for_model_fallback(self):
        e = self.e
        e.core._unknown_responder = lambda _text, _lang: "Это ответ на русском"
        e.say("tell me an interesting fact")
        self.assertTrue(e.pump(lambda: P.TTS_SPEAK in e.client.types()))
        self.assertEqual(e.client.last(P.TTS_SPEAK)["lang"], "en")

    def test_voice_text_equals_typed_text(self):
        """Голос и ввод с клавиатуры — одно и то же ядро и тот же результат."""
        e = self.e
        direct = Env()
        self.addCleanup(direct.close)
        r = direct.core.handle("найди в интернете котиков")
        e.say("найди в интернете котиков")
        e.pump(lambda: P.TTS_SPEAK in e.client.types())
        self.assertEqual(e.opened, direct.opened)
        self.assertTrue(r.ok)

    def test_english_command_gets_english_reply(self):
        e = self.e
        e.say("search the web for cats")
        e.pump(lambda: P.TTS_SPEAK in e.client.types())
        self.assertEqual(e.client.last(P.TTS_SPEAK)["lang"], "en")

    def test_failure_is_spoken_in_error_state(self):
        e = self.e
        e.say("абракадабра ыыы фффф")
        e.pump(lambda: P.TTS_SPEAK in e.client.types())
        self.assertEqual(e.c.state, S.ERROR)
        e.tts_done()
        self.assertEqual(e.c.state, S.IDLE)

    def test_clarifying_question_reopens_listening(self):
        e = self.e
        e.say("создай папку")
        e.pump(lambda: P.TTS_SPEAK in e.client.types())
        self.assertIn("назвать", e.client.last(P.TTS_SPEAK)["text"])
        e.tts_done()
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "command")
        e.say("Отчёты")
        e.pump(lambda: len([t for t in e.client.types() if t == P.TTS_SPEAK]) == 2)
        self.assertTrue((e.tmp / "Отчёты").exists())

    def test_effective_volume_uses_master(self):
        e = self.e
        e.settings.voice.tts_volume, e.settings.general.master_volume = 0.5, 0.4
        e.settings.voice.tts_rate, e.settings.voice.tts_voice = 1.5, "voice-id"
        e.settings.voice.output_device = "Headphones"
        e.say("найди в интернете что-нибудь")
        e.pump(lambda: P.TTS_SPEAK in e.client.types())
        sp = e.client.last(P.TTS_SPEAK)
        self.assertAlmostEqual(sp["volume"], 0.2)
        self.assertEqual((sp["rate"], sp["voice"], sp["output"]), (1.5, "voice-id", "Headphones"))

    def test_selected_voice_changes_for_next_command_and_preview(self):
        e = self.e
        e.settings.voice.tts_voice_ru = "old-ru"
        e.c.test_speech("ru")
        self.assertEqual(e.client.last(P.TTS_SPEAK)["voice"], "old-ru")
        e.tts_done()

        e.settings.voice.tts_voice_ru = "new-ru"
        e.c.apply_settings()
        e.say("который час")
        self.assertTrue(e.pump(lambda: e.client.types().count(P.TTS_SPEAK) == 2))
        self.assertEqual(e.client.last(P.TTS_SPEAK)["voice"], "new-ru")
        self.assertEqual(e.client.stopped, 0)
        e.tts_done()
        e.c.test_speech("ru")
        self.assertEqual(e.client.last(P.TTS_SPEAK)["voice"], "new-ru")

    def test_muted_master_or_voice_means_silent_reply(self):
        for master, vol in ((0.0, 0.8), (0.8, 0.0)):
            e = Env()
            self.addCleanup(e.close)
            e.settings.general.master_volume, e.settings.voice.tts_volume = master, vol
            e.say("найди в интернете что-нибудь")
            e.pump(lambda: e.c.state == S.IDLE and not e.c._busy)
            self.assertNotIn(P.TTS_SPEAK, e.client.types())
            self.assertEqual(e.c.state, S.IDLE)

    def test_missing_tts_gives_silent_reply_with_notice(self):
        e = Env(tts=False)
        self.addCleanup(e.close)
        e.say("найди в интернете что-нибудь")
        e.pump(lambda: not e.c._busy)
        self.assertNotIn(P.TTS_SPEAK, e.client.types())
        self.assertTrue(e.ui.notices)

    def test_phrase_while_core_busy_is_ignored(self):
        e = self.e
        e.c._busy = True
        e.say("найди в интернете что-нибудь")
        self.assertEqual(e.opened, [])

    def test_emergency_stop_interrupts_speech_and_prevents_follow_up(self):
        e = self.e
        e.say("кто ты")
        self.assertTrue(e.pump(lambda: P.TTS_SPEAK in e.client.types()))
        old_job = e.client.last(P.TTS_SPEAK)["id"]
        e.c.on_worker_message(P.Message(P.VOICE_EMERGENCY_STOP, {"word": "стоп", "score": 0.99}))
        self.assertIn(P.TTS_STOP, e.client.types())
        self.assertIn(P.VOICE_STOP, e.client.types())
        self.assertEqual(e.c.state, S.IDLE)
        self.assertEqual(e.ui.replies[-1], "Остановлено")
        e.c.on_worker_message(P.Message(P.TTS_DONE, {"id": old_job, "reason": "interrupted"}))
        self.assertEqual(e.c.state, S.IDLE)

    def test_wake_during_reply_waits_for_tts_and_then_captures_command(self):
        e = self.e
        e.say("который час")
        self.assertTrue(e.pump(lambda: P.TTS_SPEAK in e.client.types()))
        starts = e.client.types().count(P.VOICE_START)
        e.c.on_worker_message(P.Message(P.VOICE_WAKE, {"word": "джарвис", "lang": "ru", "interrupt": True}))
        self.assertIn(P.TTS_STOP, e.client.types())
        self.assertEqual(e.client.types().count(P.VOICE_START), starts)
        e.tts_done("interrupted")
        self.assertEqual(e.client.types().count(P.VOICE_START), starts + 1)
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "command")

    def test_busy_emergency_stop_cancels_core_and_suppresses_reply(self):
        from jarvisai.agent.core import CoreReply
        e = self.e
        requested = []
        e.core.request_cancel = lambda: requested.append(True)
        e.c._busy = True
        e.c.emergency_stop()
        self.assertEqual(requested, [True])
        self.assertTrue(e.c._stop_requested)
        e.c._on_reply("long task", CoreReply("done"))
        self.assertFalse(e.c._busy)
        self.assertFalse(e.c._stop_requested)
        self.assertEqual(e.ui.replies[-1], "Остановлено")
        self.assertNotIn(P.TTS_SPEAK, e.client.types())

    def test_long_reply_is_shortened_for_speech(self):
        long = "Первое предложение. " + "Слово " * 80
        self.assertLessEqual(len(C.speech_text(long)), 220)
        self.assertEqual(C.speech_text("Готово"), "Готово")
        self.assertEqual(C.speech_text("Нашёл: C:\\Users\\Ivan\\Desktop\\отчёт.docx"), "Нашёл: отчёт.docx")
        self.assertEqual(C.speech_text('Сохранил: C:\\Users\\Ivan\\My Documents\\Quarterly Report\\budget.xlsx'),
                         "Сохранил: budget.xlsx")


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.addCleanup(self.e.close)

    def run_tool_via_core(self, tool):
        """Запускает инструмент риска CONFIRM/STRICT через настоящий Executor ядра в потоке Core."""
        from jarvisai.core.types import PlanStep
        e = self.e
        result = []

        def go():
            result.append(e.core._exec.run_step(PlanStep(tool, {}, "тестовое действие")))

        t = threading.Thread(target=go, daemon=True)
        t.start()
        self.assertTrue(e.pump(lambda: e.ui.confirm_shown, 3))
        return t, result

    def test_confirm_by_voice_yes(self):
        e = self.e
        t, res = self.run_tool_via_core("test.confirm")
        req, voice_possible = e.ui.confirm_shown[0]
        self.assertTrue(voice_possible)
        self.assertEqual(req.risk, Risk.CONFIRM)
        self.assertIn("да", e.client.last(P.TTS_SPEAK)["text"])
        e.tts_done()
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "confirm")
        e.say("да", "confirm")
        t.join(3)
        self.assertTrue(res[0].ok)
        self.assertEqual(e.ran, ["confirm"])
        e.pump(lambda: e.ui.confirm_closed >= 1)
        self.assertGreaterEqual(e.ui.confirm_closed, 1)

    def test_confirm_by_voice_no(self):
        e = self.e
        t, res = self.run_tool_via_core("test.confirm")
        e.say("нет", "confirm")
        t.join(3)
        self.assertFalse(res[0].ok)
        self.assertEqual(res[0].error_code, "cancelled")
        self.assertEqual(e.ran, [])

    def test_unclear_answer_is_asked_again_once(self):
        e = self.e
        t, res = self.run_tool_via_core("test.confirm")
        e.say("включи музыку погромче", "confirm")
        self.assertIn("Не понял", e.client.last(P.TTS_SPEAK)["text"])
        e.broker.answer(False, Channel.UI)
        t.join(3)

    def test_confirm_by_button(self):
        e = self.e
        t, res = self.run_tool_via_core("test.confirm")
        e.c.confirmation_answered_in_ui(True)
        t.join(3)
        self.assertTrue(res[0].ok)

    def test_strict_is_not_confirmable_by_voice(self):
        e = self.e
        t, res = self.run_tool_via_core("test.strict")
        req, voice_possible = e.ui.confirm_shown[0]
        self.assertFalse(voice_possible)
        self.assertIn("кнопк", e.client.last(P.TTS_SPEAK)["text"])
        e.tts_done()
        self.assertNotIn(P.VOICE_START, e.client.types())      # для STRICT голосовое окно не открывается
        e.say("да, подтверждаю", "command")
        e.say("да", "confirm")
        time.sleep(0.2)
        self.assertEqual(e.ran, [])
        self.assertTrue(t.is_alive())
        self.assertIsNotNone(e.broker.pending)
        self.assertTrue(any("кнопк" in n for n in e.ui.notices))
        e.c.confirmation_answered_in_ui(True)                  # только кнопка
        t.join(3)
        self.assertEqual(e.ran, ["strict"])
        self.assertTrue(res[0].ok)

    def test_strict_can_be_cancelled_by_voice(self):
        e = self.e
        t, res = self.run_tool_via_core("test.strict")
        e.say("нет")
        t.join(3)
        self.assertEqual(e.ran, [])
        self.assertFalse(res[0].ok)

    def test_broker_api_level_guarantees(self):
        b = C.ConfirmationBroker(1.0)
        self.assertEqual(b.answer(True, Channel.UI), "none")
        out = []
        th = threading.Thread(target=lambda: out.append(b.confirm(ConfirmationRequest("x", {}, Risk.STRICT, "d"))))
        th.start()
        wait = time.monotonic() + 2
        while b.pending is None and time.monotonic() < wait:
            time.sleep(0.01)
        self.assertEqual(b.answer(True, Channel.VOICE), "ui_required")
        self.assertEqual(b.answer(True, Channel.UI), "ok")
        th.join(2)
        self.assertEqual(out, [Channel.UI])

    def test_broker_timeout_cancels(self):
        b = C.ConfirmationBroker(0.1)
        self.assertIsNone(b.confirm(ConfirmationRequest("x", {}, Risk.CONFIRM, "d")))
        self.assertIsNone(b.pending)

    def test_yes_no_parser(self):
        nlu = default_nlu()
        for t in ("да", "Да!", "конечно", "yes", "Yes please", "подтверждаю", "угу"):
            self.assertIs(C.parse_yes_no(t, nlu), True, t)
        for t in ("нет", "Нет, не надо", "no", "cancel", "отмена"):
            self.assertIs(C.parse_yes_no(t, nlu), False, t)
        for t in ("открой браузер", "", "да вот что я хотел сказать тебе сегодня утром"):
            self.assertIsNone(C.parse_yes_no(t, nlu), t)
        self.assertIs(C.parse_yes_no("да нет", nlu), False)      # отказ приоритетнее


class ControllerFlowTests(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.addCleanup(self.e.close)

    def test_toggle_state_machine(self):
        e, c = self.e, self.e.c
        c.toggle()
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "command")
        c.on_worker_message(P.Message(P.VOICE_STATE, {"state": "listening"}))
        self.assertEqual(c.state, S.LISTENING)
        c.toggle()                                              # второй раз — остановить
        self.assertEqual(e.client.types()[-1], P.VOICE_STOP)
        self.assertEqual(c.state, S.IDLE)
        c.state = S.SPEAKING
        c.toggle()                                              # во время речи — прервать и слушать
        self.assertEqual(e.client.types()[-2:], [P.TTS_STOP, P.VOICE_START])
        c.state = S.THINKING
        n = len(e.ui.notices)
        c.toggle()
        self.assertEqual(len(e.ui.notices), n + 1)

    def test_hotkey_press_toggles(self):
        e = self.e
        e.c.start()
        self.assertTrue(e.ui.hotkey[-1].ok)
        e.hk_backend.press()
        e.pump()
        self.assertEqual(e.client.types()[-1], P.VOICE_START)

    def test_failed_voice_delivery_leaves_controls_ready_for_retry(self):
        from unittest.mock import patch

        e, c = self.e, self.e.c
        dictation = []
        c.dictation_result = lambda text, status: dictation.append((text, status))
        with patch.object(e.client, "send", return_value=False):
            self.assertFalse(c._speak("Готов.", "ru", job_prefix="ack", purpose_after="command"))
            c.toggle()
            c.start_dictation()
            c.test_microphone()
        self.assertIsNone(c._ack_job)
        self.assertIsNone(c._speak_id)
        self.assertIsNone(c._listen_purpose)
        self.assertEqual(dictation, [("", "unavailable")])
        self.assertEqual(e.ui.mic_test[-1], ("done", "", 0.0, "worker"))
        c.toggle()
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "command")

    def test_hotkey_conflict_is_reported_and_setting_reverts(self):
        e = self.e
        e.c.start()
        from jarvisai.voice.hotkey import parse_hotkey
        e.hk_backend.conflicts.add(parse_hotkey("Ctrl+Alt+K"))
        e.settings.voice.hotkey = "Ctrl+Alt+K"
        e.c.apply_settings()
        st = e.ui.hotkey[-1]
        self.assertEqual((st.ok, st.code, st.text), (False, "conflict", "Ctrl+Alt+J"))
        self.assertEqual(e.settings.voice.hotkey, "Ctrl+Alt+J")       # занятая комбинация не сохраняется
        self.assertTrue(any("занято" in n for n in e.ui.notices))

    def test_hotkey_change_applies_and_persists_in_settings(self):
        e = self.e
        e.c.start()
        e.settings.voice.hotkey = "ctrl+shift+f7"
        e.c.apply_settings()
        self.assertEqual(e.settings.voice.hotkey, "Ctrl+Shift+F7")
        self.assertEqual(e.hk_backend.registered.vk, 0x76)

    def test_voice_disabled(self):
        e, c = self.e, self.e.c
        e.settings.general.voice_control_enabled = False
        c.start()
        self.assertEqual(e.ui.statuses[-1], "off")
        c.toggle()
        self.assertTrue(any("выключено" in n for n in e.ui.notices))
        self.assertNotIn(P.VOICE_START, e.client.types())
        e.client.active = e.client.ready = False                # воркер не запущен (как после выключения)
        e.settings.general.voice_control_enabled = True
        c.apply_settings()
        self.assertGreaterEqual(e.client.started, 1)
        self.assertEqual(e.ui.statuses[-1], "starting")

    def test_disabling_stops_worker(self):
        e = self.e
        e.settings.general.voice_control_enabled = False
        e.c.apply_settings()
        self.assertEqual(e.client.stopped, 1)
        self.assertEqual(e.ui.statuses[-1], "off")

    def test_settings_are_forwarded_only_on_change(self):
        e = self.e
        e.c.on_worker_message(P.Message(P.WORKER_READY, {"tts": True}))
        n = e.client.types().count(P.VOICE_CONFIG)
        e.c.apply_settings()
        self.assertEqual(e.client.types().count(P.VOICE_CONFIG), n)
        e.settings.voice.mic_sensitivity = 0.9
        e.settings.voice.stt_language = "en"
        e.c.apply_settings()
        cfg = e.client.last(P.VOICE_CONFIG)
        self.assertEqual((cfg["mic_sensitivity"], cfg["stt_language"]), (0.9, "en"))

    def test_ready_sends_config_and_requests_devices(self):
        e = self.e
        e.c.on_worker_message(P.Message(P.WORKER_READY, {"tts": True}))
        self.assertIn(P.VOICE_CONFIG, e.client.types())
        self.assertIn(P.VOICE_LIST_DEVICES, e.client.types())
        e.c.on_worker_message(P.Message(P.VOICE_DEVICES, {"inputs": ["A"], "outputs": [], "voices": []}))
        self.assertEqual(e.ui.devices["inputs"], ["A"])

    def test_wake_event_immediately_marks_command_capture_as_listening(self):
        e, c = self.e, self.e.c
        c.on_worker_message(P.Message(P.VOICE_WAKE, {"word": "джарвис", "score": 1.0}))
        self.assertEqual(c.state, S.LISTENING)
        self.assertEqual(e.ui.statuses[-1], "listening")

    def test_voice_states_map_to_ui_states(self):
        e, c = self.e, self.e.c
        c.on_worker_message(P.Message(P.VOICE_STATE, {"state": "waiting"}))
        self.assertEqual(e.ui.statuses[-1], "waiting")
        c.on_worker_message(P.Message(P.VOICE_STATE, {"state": "listening"}))
        self.assertEqual((c.state, e.ui.statuses[-1]), (S.LISTENING, "listening"))
        c.on_worker_message(P.Message(P.VOICE_STATE, {"state": "waiting"}))
        self.assertEqual((c.state, e.ui.statuses[-1]), (S.IDLE, "waiting"))
        c.on_worker_message(P.Message(P.VOICE_STATE, {"state": "stopped", "reason": "mic_lost"}))
        self.assertEqual(e.ui.statuses[-1], "error.mic_lost")
        self.assertEqual(e.ui.levels[-1], None)

    def test_recovered_microphone_clears_transient_worker_error(self):
        e, c = self.e, self.e.c
        c._on_worker_error({"code": "mic_lost", "message": "device unplugged"})
        self.assertEqual(c.worker_error, "error.mic_lost")
        c.on_worker_message(P.Message(P.VOICE_STATE, {"state": "waiting"}))
        self.assertIsNone(c.worker_error)
        self.assertEqual(e.ui.statuses[-1], "waiting")

    def test_level_partial_and_final_reach_ui(self):
        e, c = self.e, self.e.c
        c.on_worker_message(P.Message(P.VOICE_LEVEL, {"level": 0.42}))
        self.assertEqual(e.ui.levels[-1], 0.42)
        c.on_worker_message(P.Message(P.VOICE_PARTIAL, {"text": "открой", "lang": "ru", "purpose": "command"}))
        self.assertEqual(e.ui.transcripts[-1], ("открой", False))
        e.say("найди в интернете что-то")
        self.assertEqual(e.ui.transcripts[-1], ("найди в интернете что-то", True))

    def test_nothing_heard_returns_to_idle_with_notice(self):
        e, c = self.e, self.e.c
        c.on_worker_message(P.Message(P.VOICE_STATE, {"state": "listening"}))
        c.on_worker_message(P.Message(P.VOICE_FINAL, {"text": "", "lang": "", "purpose": "command", "reason": "no_speech"}))
        self.assertEqual(c.state, S.IDLE)
        self.assertTrue(any("Речь не обнаружена" in n for n in e.ui.notices))

    def test_speech_heard_but_not_understood_is_a_different_message(self):
        e, c = self.e, self.e.c
        c.on_worker_message(P.Message(P.VOICE_STATE, {"state": "listening"}))
        c.on_worker_message(P.Message(P.VOICE_FINAL, {"text": "", "lang": "", "purpose": "command", "reason": "empty"}))
        self.assertEqual(c.state, S.IDLE)
        self.assertIn("разобрать", e.ui.notices[-1])
        self.assertNotIn("Речь не обнаружена", e.ui.notices[-1])

    def test_mic_errors_are_clear_messages(self):
        e, c = self.e, self.e.c
        expect = {"mic_not_found": "Микрофон не найден", "mic_denied": "Нет доступа к микрофону",
                  "mic_busy": "занят", "stt_model_missing": "fetch_vosk_models", "tts_unavailable": "Синтез речи",
                  "no_voice_ru": "русский голос", "worker_crashed": "перезапускаю"}
        for code, frag in expect.items():
            c.on_worker_message(P.Message(P.WORKER_ERROR, {"code": code, "message": "x"}))
            self.assertIn(frag, e.ui.notices[-1], code)

    def test_mic_error_on_listen_shows_error_state_then_idle(self):
        e, c = self.e, self.e.c
        c.on_worker_message(P.Message(P.VOICE_FINAL, {"text": "", "purpose": "command", "reason": "mic_error"}))
        self.assertEqual(c.state, S.ERROR)
        e.timers[-1][1]()
        self.assertEqual(c.state, S.IDLE)

    def test_worker_failure_resets_everything(self):
        e, c = self.e, self.e.c
        c.state = S.LISTENING
        c.on_worker_message(P.Message(P.WORKER_ERROR, {"code": "worker_failed", "fatal": True, "message": "x"}))
        self.assertEqual(c.state, S.ERROR)
        self.assertIn("Перезапустите", e.ui.notices[-1])

    def test_worker_crash_while_listening_returns_idle(self):
        e, c = self.e, self.e.c
        c.state = S.LISTENING
        c.on_worker_message(P.Message(P.WORKER_ERROR, {"code": "worker_crashed", "fatal": False, "restart_in": 1.0}))
        self.assertEqual(c.state, S.IDLE)

    def test_repeated_notice_is_throttled(self):
        e, c = self.e, self.e.c
        for _ in range(3):
            c.on_worker_message(P.Message(P.WORKER_ERROR, {"code": "mic_denied", "message": "x"}))
        self.assertEqual(len([n for n in e.ui.notices if "доступа" in n]), 1)

    def test_mic_test_events_do_not_reach_core(self):
        e, c = self.e, self.e.c
        c.test_microphone()
        self.assertEqual(e.client.last(P.VOICE_TEST_MIC)["seconds"], 5.0)
        c.on_worker_message(P.Message(P.VOICE_PARTIAL, {"text": "раз", "purpose": "test"}))
        c.on_worker_message(P.Message(P.VOICE_FINAL, {"text": "раз два", "purpose": "test", "peak": 0.6}))
        self.assertEqual(e.ui.mic_test[-1], ("done", "раз два", 0.6, ""))
        self.assertEqual(e.opened, [])
        self.assertFalse(e.c._busy)

    def test_speech_test_uses_ui_language(self):
        e = self.e
        e.c.test_speech()
        sp = e.client.last(P.TTS_SPEAK)
        self.assertIn("Проверка голоса", sp["text"])
        self.assertTrue(sp["id"].startswith("test-"))

    def test_barge_in_interrupt_marks_old_job_stale(self):
        e, c = self.e, self.e.c
        e.say("найди в интернете что-то")
        e.pump(lambda: P.TTS_SPEAK in e.client.types())
        old = e.client.last(P.TTS_SPEAK)["id"]
        c.toggle()
        self.assertEqual(e.client.types()[-2:], [P.TTS_STOP, P.VOICE_START])
        starts = e.client.types().count(P.VOICE_START)
        c.on_worker_message(P.Message(P.VOICE_STATE, {"state": "listening"}))
        c.on_worker_message(P.Message(P.TTS_DONE, {"id": old, "reason": "interrupted"}))   # запоздавшее событие
        self.assertEqual(c.state, S.LISTENING)                  # не сбросило прослушивание
        self.assertEqual(e.client.types().count(P.VOICE_START), starts)

    def test_worker_not_ready_toggle_warns(self):
        e = Env(ready=False)
        self.addCleanup(e.close)
        e.c.toggle()
        self.assertTrue(any("запускается" in n for n in e.ui.notices))


class PersistenceTests(unittest.TestCase):
    def test_voice_settings_survive_restart(self):
        from jarvisai.settings.schema import SettingsStore
        path = Path(tempfile.mkdtemp()) / "settings.json"
        st = AppSettings()
        v = st.voice
        v.mic_device, v.output_device, v.stt_language = "USB Mic", "Headphones", "en"
        v.mic_sensitivity, v.wake_word_enabled, v.wake_threshold = 0.8, False, 0.7
        v.hotkey, v.tts_voice, v.tts_rate, v.tts_volume = "Ctrl+Shift+F7", "voice-id", 1.4, 0.3
        st.general.voice_control_enabled = False
        SettingsStore(path).save(st)
        back = SettingsStore(path).load()
        self.assertEqual((back.voice.mic_device, back.voice.output_device, back.voice.stt_language),
                         ("USB Mic", "Headphones", "en"))
        self.assertEqual((back.voice.mic_sensitivity, back.voice.wake_word_enabled, back.voice.wake_threshold),
                         (0.8, False, 0.7))
        self.assertEqual((back.voice.hotkey, back.voice.tts_voice, back.voice.tts_rate, back.voice.tts_volume),
                         ("Ctrl+Shift+F7", "voice-id", 1.4, 0.3))
        self.assertFalse(back.general.voice_control_enabled)

    def test_default_hotkey_is_ctrl_alt_j(self):
        self.assertEqual(AppSettings().voice.hotkey, "Ctrl+Alt+J")


class UiStateTests(unittest.TestCase):
    """Обновление интерфейса: MainWindow на заглушке Qt (или настоящем PySide6, если установлен)."""

    @classmethod
    def setUpClass(cls):
        try:
            import PySide6
            cls.real = hasattr(PySide6, "__version__")           # у заглушки (tests/fake_qt.py) версии нет
        except ImportError:
            cls.real = False
        if not cls.real and "PySide6" not in __import__("sys").modules:
            from tests import fake_qt
            fake_qt.install()
        if cls.real:
            import os
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtWidgets import QApplication
            from jarvisai.ui.theme import app_stylesheet
            cls.app = QApplication.instance() or QApplication([])
            cls.app.setStyleSheet(app_stylesheet())

    def make(self):
        from jarvisai.settings.schema import SettingsStore
        from jarvisai.ui.main_window import MainWindow
        tmp = Path(tempfile.mkdtemp())
        win = MainWindow(AppSettings(), SettingsStore(tmp / "s.json"), demo=False)
        win.resize(1280, 760)
        self.addCleanup(dispose_window, win)
        return win

    @classmethod
    def tearDownClass(cls):
        final_flush()

    class Voice:
        def __init__(self): self.calls = []
        def toggle(self): self.calls.append("toggle")
        def apply_settings(self): self.calls.append("apply")
        def shutdown(self): self.calls.append("shutdown")
        def test_microphone(self): self.calls.append("test_mic")
        def test_speech(self): self.calls.append("test_tts")
        def request_devices(self): self.calls.append("devices")
        def confirmation_answered_in_ui(self, ok): self.calls.append(("answer", ok))

    def test_mic_button_with_voice_calls_controller(self):
        win = self.make()
        v = self.Voice()
        win.attach_voice(v)
        win._on_mic_clicked()
        self.assertEqual(v.calls, ["toggle"])
        self.assertEqual(win.engine.assistant_state, AssistantState.IDLE)       # состояние меняет контроллер, не кнопка

    def test_state_level_and_status_updates(self):
        win = self.make()
        win.attach_voice(self.Voice())
        for st in AssistantState:
            win.set_assistant_state(st)
            self.assertEqual(win.engine.assistant_state, st)
        win.set_level(0.7)
        self.assertAlmostEqual(win._level, 0.7)
        win.set_level(None)
        self.assertEqual(win._level, 0.0)
        for key in ("starting", "waiting", "ready", "off", "listening", "error.mic_denied"):
            win.set_voice_status(key)
        win.advance(5)

    def test_transcript_reply_and_notice_widgets(self):
        win = self.make()
        win.home.show_transcript("открой браузер", False)
        win.home.show_transcript("открой браузер", True)
        win.home.show_reply("Готово")
        win.home.show_notice("Не услышал команду")

    def test_confirmation_dialog_lifecycle(self):
        win = self.make()
        v = self.Voice()
        win.attach_voice(v)
        req = ConfirmationRequest("test.confirm", {}, Risk.CONFIRM, "Выключить компьютер")
        win.show_confirmation(req, True)
        self.assertIsNotNone(win._confirm_dialog)
        if self.real:                                           # на заглушке Qt сигналы не доставляются
            win._confirm_dialog.answered.emit(True)
            self.assertIn(("answer", True), v.calls)
        win.show_confirmation(ConfirmationRequest("x", {}, Risk.STRICT, "Опасное"), False)
        win.close_confirmation()
        self.assertIsNone(win._confirm_dialog)

    def test_settings_change_is_forwarded_to_voice(self):
        win = self.make()
        v = self.Voice()
        win.attach_voice(v)
        win._on_settings_changed()
        self.assertIn("apply", v.calls)

    def test_voice_settings_card_updates_settings_and_status_text(self):
        win = self.make()
        page = win.settings_page
        page.set_voice_devices({"inputs": ["Mic 1", {"name": "Mic 2"}], "outputs": ["Spk"],
                                "voices": [{"id": "v1", "name": "Irina", "lang": "ru"}]})
        from jarvisai.voice.hotkey import HotkeyStatus
        page.set_hotkey_status(HotkeyStatus(True, "ok", "Ctrl+Alt+J"))
        page.set_hotkey_status(HotkeyStatus(False, "conflict", "Ctrl+Alt+J"))
        page.mic_test_progress("раз")
        page.mic_test_done("раз два", 0.5, "")
        page.mic_test_done("", 0.0, "mic_error")
        page.mic_test_done("", 0.7, "level_only")
        page.retranslate()

    def test_close_shuts_voice_down(self):
        win = self.make()
        v = self.Voice()
        win.attach_voice(v)
        win.closeEvent(_close_event())
        self.assertIn("shutdown", v.calls)


def _close_event():
    try:
        from PySide6.QtGui import QCloseEvent
        return QCloseEvent()
    except Exception:
        return object()


if __name__ == "__main__":
    unittest.main()
