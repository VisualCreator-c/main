"""Stage 6.4F: wake-word, голосовая активация и сохранение команды. Только моки: микрофон, Vosk и TTS не нужны."""
from __future__ import annotations

import unittest

from jarvisai.agent.core import CoreReply
from jarvisai.core.types import AssistantState
from jarvisai.ipc import protocol as P
from jarvisai.voice.activation import (WAKE_ACK_TEXT, ActivationMachine, ActivationState as A,
                                       normalize_command, parse_wake_utterance)
from jarvisai.voice.fakes import FakeBackend, silence, speech_like
from jarvisai.voice.pipeline import PipelineConfig, VoicePipeline
from tests.test_voice_core import run_audio
from tests.test_voice_integration import Env

S = AssistantState


class Clock:
    def __init__(self): self.t = 100.0
    def __call__(self): return self.t
    def advance(self, dt): self.t += dt


# ------------------------------------------------------------------ извлечение команды
class ParseTests(unittest.TestCase):
    def test_extraction_examples(self):
        for text, cmd in [("Джарвис, открой браузер", "открой браузер"), ("Джарвис открой Discord", "открой Discord"),
                          ("Jarvis, open Steam", "open Steam"), ("Jarvis open Telegram", "open Telegram"),
                          ("Джарвис... открой Discord.", "открой Discord."), ("эй, джарвис, сверни окно", "сверни окно"),
                          ("Hey Jarvis, minimize the window", "minimize the window")]:
            with self.subTest(text=text):
                r = parse_wake_utterance(text)
                self.assertTrue(r.has_wake)
                self.assertEqual(r.command, cmd)

    def test_standalone_and_repeated_wake_have_empty_command(self):
        for text in ["Джарвис.", "джарвис", "Jarvis!", "Джарвис, Джарвис...", "дж-джарвис"]:
            with self.subTest(text=text):
                r = parse_wake_utterance(text)
                self.assertTrue(r.has_wake)
                self.assertEqual(r.command, "")

    def test_repeated_wake_before_command_collapses(self):
        self.assertEqual(parse_wake_utterance("Джарвис, Джарвис, открой браузер").command, "открой браузер")

    def test_similar_words_and_plain_text_are_kept(self):
        self.assertFalse(parse_wake_utterance("открой браузер").has_wake)
        self.assertEqual(parse_wake_utterance("открой браузер").command, "открой браузер")
        self.assertFalse(parse_wake_utterance("джарвисом нельзя").has_wake)
        self.assertFalse(parse_wake_utterance("привет как дела").has_wake)
        self.assertEqual(parse_wake_utterance("открой джарвис").command, "открой джарвис")  # не в начале

    def test_language_of_wake_word(self):
        self.assertEqual(parse_wake_utterance("Джарвис").lang, "ru")
        self.assertEqual(parse_wake_utterance("Jarvis").lang, "en")


# ------------------------------------------------------------------ машина состояний
class MachineTests(unittest.TestCase):
    def setUp(self):
        self.clk = Clock()
        self.m = ActivationMachine(self.clk)

    def test_standalone_wake_gets_exactly_one_ack_then_listens(self):
        m = self.m
        self.assertTrue(m.wake("ru"))
        self.assertEqual(m.state, A.WAKE_DETECTED)
        m.capture_started()
        self.assertEqual(m.state, A.LISTENING_FOR_COMMAND)
        self.assertEqual(m.wake_idle().action, "ack")
        self.assertEqual(m.state, A.SPEAKING_ACK)
        self.assertEqual(m.wake_idle().action, "ignore")           # повторный сигнал — без второго ack
        m.ack_finished()
        self.assertEqual(m.state, A.LISTENING_FOR_COMMAND)
        d = m.final("Открой Discord")                              # без повторного wake-word
        self.assertEqual((d.action, d.command), ("dispatch", "Открой Discord"))
        self.assertEqual(m.state, A.PROCESSING)

    def test_command_in_same_utterance_has_no_ack(self):
        m = self.m
        m.wake("ru"); m.capture_started()
        d = m.final("Джарвис, открой браузер")
        self.assertEqual((d.action, d.command), ("dispatch", "открой браузер"))
        self.assertFalse(m.ack_pending)

    def test_command_activity_suppresses_ack(self):
        m = self.m
        m.wake("ru"); m.capture_started(); m.command_activity()
        self.assertEqual(m.wake_idle().action, "ignore")
        self.assertEqual(m.final("открой браузер").action, "dispatch")

    def test_empty_command_is_never_dispatched(self):
        m = self.m
        m.wake("ru"); m.capture_started()
        self.assertNotEqual(m.final("Джарвис").action, "dispatch")
        self.assertEqual(m.final("   ").action, "ignore")

    def test_repeated_wake_does_not_repeat_ack(self):
        m = self.m
        m.wake("ru"); m.capture_started()
        self.assertEqual(m.wake_idle().action, "ack")
        m.ack_finished()
        self.clk.advance(1.0)
        self.assertEqual(m.final("Джарвис").action, "ignore")      # уже слушаем
        m.reset(); self.clk.advance(0.5)
        m.wake("ru"); m.capture_started()
        self.assertEqual(m.wake_idle().action, "ignore")           # слишком скоро после прошлого ack

    def test_duplicate_final_dispatches_once(self):
        m = self.m
        m.wake("ru"); m.capture_started()
        self.assertEqual(m.final("открой браузер").action, "dispatch")
        m.reply_done()
        self.clk.advance(0.3)
        d = m.final("Открой браузер!")
        self.assertEqual((d.action, d.reason), ("ignore", "duplicate"))
        self.clk.advance(5)
        self.assertEqual(m.final("открой браузер").action, "dispatch")   # новая команда спустя время

    def test_cooldown_returns_to_idle_by_time(self):
        m = self.m
        m.wake("ru"); m.final("громче"); m.reply_done()
        self.assertEqual(m.state, A.COOLDOWN)
        self.clk.advance(m.cooldown + 0.1)
        self.assertEqual(m.state, A.IDLE)

    def test_listening_timeout_resets(self):
        m = self.m
        m.wake("ru"); m.capture_started()
        self.assertEqual(m.tick(), "")
        self.clk.advance(m.listen_timeout + 1)
        self.assertEqual(m.tick(), "listen_expired")
        self.assertEqual(m.state, A.IDLE)

    def test_stuck_ack_is_released_by_watchdog(self):
        m = self.m
        m.wake("ru"); m.capture_started(); m.wake_idle()
        self.clk.advance(m.ack_timeout + 1)
        self.assertEqual(m.tick(), "ack_expired")
        self.assertEqual(m.state, A.LISTENING_FOR_COMMAND)

    def test_manual_capture_needs_no_wake_and_gets_no_ack(self):
        m = self.m
        m.capture_started()
        self.assertFalse(m.ack_pending)
        self.assertEqual(m.final("открой браузер").action, "dispatch")

    def test_normalize_command(self):
        self.assertEqual(normalize_command("Открой  Ёлку!"), "открой елку")


# ------------------------------------------------------------------ конвейер (синтетический звук)
class PipelineWakeTests(unittest.TestCase):
    def make(self, vocab=frozenset({"джарвис", "jarvis"}), **cfg):
        be = FakeBackend(vocabulary=set(vocab) if vocab is not None else None)
        return be, VoicePipeline(be, PipelineConfig(**cfg))

    def kinds(self, evs): return [e.kind for e in evs if e.kind != "state"]

    def test_standalone_wake_emits_single_wake_idle_and_keeps_listening(self):
        be, p = self.make()
        p.start_wake(); be.script.say("джарвис")
        evs = run_audio(p, silence(1), speech_like(0.6), silence(3.0))
        self.assertEqual(self.kinds(evs), ["wake", "wake_idle"])
        self.assertEqual(next(e for e in evs if e.kind == "wake").data["lang"], "ru")
        self.assertEqual(p.state, "listening")                      # окно команды не закрыто

    def test_english_wake_reports_language(self):
        be, p = self.make(stt_language="en")
        p.start_wake(); be.script.say("jarvis", "en")
        evs = run_audio(p, silence(1), speech_like(0.6), silence(2.0))
        self.assertEqual(next(e for e in evs if e.kind == "wake").data["lang"], "en")

    def test_command_in_one_breath_has_no_wake_idle(self):
        be, p = self.make()
        p.start_wake()
        be.script.say("джарвис открой браузер"); be.script.say("открой браузер")
        evs = run_audio(p, silence(1), speech_like(2.2), silence(1.5))
        k = self.kinds(evs)
        self.assertNotIn("wake_idle", k)
        self.assertEqual([e.data["text"] for e in evs if e.kind == "final"], ["открой браузер"])

    def test_short_pause_then_command_is_one_sequence(self):
        be, p = self.make()
        p.start_wake(); be.script.say("джарвис")
        evs = run_audio(p, silence(1), speech_like(0.6), silence(0.3))
        be.script.say("открой дискорд")
        evs += run_audio(p, speech_like(1.4), silence(1.6))
        k = self.kinds(evs)
        self.assertNotIn("wake_idle", k)
        self.assertEqual([e.data["text"] for e in evs if e.kind == "final"], ["открой дискорд"])

    def test_free_mode_keeps_command_heard_by_wake_recognizer(self):
        be, p = self.make(vocab=None)                               # free: распознаватель слышит всю фразу
        p.start_wake(); self.assertEqual(p.wake_mode, "free")
        be.script.say("джарвис открой браузер")                    # хвост повторно распознаётся пустым
        evs = run_audio(p, silence(1), speech_like(2.0), silence(2.0))
        self.assertEqual([e.data["text"] for e in evs if e.kind == "final"], ["открой браузер"])

    def test_tts_audio_cannot_reactivate_wake(self):
        be, p = self.make()
        p.start_wake(); p.set_muted(True, "Джарвис готов")
        be.script.say("джарвис")                                    # «подтверждение» слышно в микрофон
        evs = run_audio(p, silence(1), speech_like(0.8), silence(1.0))
        self.assertNotIn("wake", self.kinds(evs))
        p.set_muted(False)
        evs = run_audio(p, speech_like(0.8), silence(1.0))          # охранный хвост ещё действует
        self.assertNotIn("wake", self.kinds(evs))

    def test_manual_capture_is_independent_of_wake_word(self):
        be, p = self.make(wake_enabled=False)
        p.start_manual(); be.script.say("сделай громче")
        evs = run_audio(p, silence(0.5), speech_like(1.2), silence(1.5))
        k = self.kinds(evs)
        self.assertNotIn("wake", k); self.assertNotIn("wake_idle", k)
        self.assertEqual([e.data["text"] for e in evs if e.kind == "final"], ["сделай громче"])


# ------------------------------------------------------------------ контроллер + Core (моки)
class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.addCleanup(self.e.close)
        self.clk = Clock()
        self.e.c._act._clock = self.clk
        self.handled: list[str] = []
        self.e.core.handle = lambda t, *, cancel_event=None: (self.handled.append(t), CoreReply("Готово"))[1]

    def msg(self, t, **p): self.e.c.on_worker_message(P.Message(t, p))
    def wake(self, lang="ru"): self.msg(P.VOICE_WAKE, word="джарвис", score=1.0, lang=lang)
    def final(self, text, **kw): self.msg(P.VOICE_FINAL, text=text, lang="ru", conf=0.9, purpose="command", **kw)
    def speaks(self): return [p for t, p in self.e.client.sent if t == P.TTS_SPEAK]
    def drain(self): self.assertTrue(self.e.pump(lambda: not self.e.c._busy and self.e.posted.empty()))

    def test_standalone_ru_ack_then_command_without_second_wake(self):
        e = self.e
        self.wake(); self.msg(P.VOICE_WAKE_IDLE)
        self.assertEqual(len(self.speaks()), 1)
        from jarvisai.agent.responder import Responder
        self.assertIn(self.speaks()[0]["text"], Responder._WAKE_ACKS["ru"])     # Stage 6.4G: varied language-aware ack
        self.assertEqual(self.speaks()[0]["lang"], "ru")
        e.tts_done()
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "command")   # слушаем дальше
        self.final("Открой Discord"); self.drain()
        self.assertEqual(self.handled, ["Открой Discord"])

    def test_standalone_en_ack_text(self):
        from jarvisai.agent.responder import Responder
        self.wake("en"); self.msg(P.VOICE_WAKE_IDLE)
        self.assertIn(self.speaks()[0]["text"], Responder._WAKE_ACKS["en"])
        self.assertEqual(self.speaks()[0]["lang"], "en")

    def test_ru_wake_and_command_in_one_utterance_no_ack(self):
        self.wake(); self.final("Джарвис, открой браузер"); self.drain()
        self.assertEqual(self.handled, ["открой браузер"])
        self.assertNotIn("Я здесь, слушаю вас.", [p["text"] for p in self.speaks()])

    def test_en_wake_and_command_in_one_utterance_no_ack(self):
        self.wake("en"); self.final("Jarvis, open the browser"); self.drain()
        self.assertEqual(self.handled, ["open the browser"])
        self.assertNotIn("I'm here, listening.", [p["text"] for p in self.speaks()])

    def test_partial_command_speech_blocks_ack_then_final_dispatches(self):
        self.wake()
        self.msg(P.VOICE_PARTIAL, text="открой", lang="ru", purpose="command")
        self.msg(P.VOICE_WAKE_IDLE)
        self.assertEqual(self.speaks(), [])
        self.final("открой дискорд"); self.drain()
        self.assertEqual(self.handled, ["открой дискорд"])

    def test_partial_with_wake_only_does_not_dispatch_or_block_ack(self):
        self.wake()
        self.msg(P.VOICE_PARTIAL, text="джарвис", lang="ru", purpose="command")
        self.msg(P.VOICE_WAKE_IDLE)
        self.assertEqual(len(self.speaks()), 1)
        self.assertEqual(self.handled, [])

    def test_separate_finals_wake_then_command(self):
        self.final("Джарвис")                                       # одиночный wake как отдельный final
        self.assertEqual(len(self.speaks()), 1)
        self.e.tts_done()
        self.final("сверни окно"); self.drain()
        self.assertEqual(self.handled, ["сверни окно"])

    def test_empty_command_after_wake_is_not_dispatched(self):
        self.wake(); self.final("Джарвис."); self.drain()
        self.assertEqual(self.handled, [])
        self.assertEqual(len(self.speaks()), 1)

    def test_duplicate_final_runs_command_once(self):
        self.wake(); self.final("открой браузер"); self.drain()
        self.final("открой браузер"); self.drain()
        self.assertEqual(self.handled, ["открой браузер"])

    def test_repeated_wake_events_single_ack(self):
        self.wake(); self.msg(P.VOICE_WAKE_IDLE); self.msg(P.VOICE_WAKE_IDLE)
        self.wake(); self.msg(P.VOICE_WAKE_IDLE)
        self.assertEqual(len(self.speaks()), 1)

    def test_no_speech_timeout_after_ack_does_not_repeat_ack(self):
        self.wake(); self.msg(P.VOICE_WAKE_IDLE); self.e.tts_done()
        self.msg(P.VOICE_FINAL, text="", lang="", purpose="command", reason="no_speech")
        self.assertEqual(len(self.speaks()), 1)
        self.assertEqual(self.e.c._act.state, A.IDLE)

    def test_fallback_ack_when_window_ends_empty_without_wake_idle(self):
        self.wake()
        self.msg(P.VOICE_FINAL, text="", lang="", purpose="command", reason="no_speech")
        self.assertEqual(len(self.speaks()), 1)

    def test_tts_failure_keeps_listening(self):
        e = self.e
        e.client.ready_info["tts"] = False
        self.wake(); self.msg(P.VOICE_WAKE_IDLE)
        self.assertEqual(self.speaks(), [])
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "command")
        self.final("открой браузер"); self.drain()
        self.assertEqual(self.handled, ["открой браузер"])

    def test_tts_send_exception_does_not_block(self):
        e = self.e
        orig = e.client.send
        def boom(t, **p):
            if t == P.TTS_SPEAK: raise OSError("pipe")
            return orig(t, **p)
        e.client.send = boom
        self.wake(); self.msg(P.VOICE_WAKE_IDLE)
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "command")
        self.assertIsNone(e.c._speak_id)

    def test_tts_error_done_still_reopens_listening(self):
        self.wake(); self.msg(P.VOICE_WAKE_IDLE)
        self.e.tts_done(reason="error")
        self.assertEqual(self.e.client.last(P.VOICE_START)["purpose"], "command")
        self.assertEqual(self.e.c._act.state, A.LISTENING_FOR_COMMAND)

    def test_dispatcher_failure_does_not_stick(self):
        e = self.e
        def broken(text, cb): raise RuntimeError("queue closed")
        e.runner.submit = broken
        self.wake(); self.final("открой браузер")
        self.assertFalse(e.c._busy)
        self.assertEqual(e.c._act.state, A.IDLE)
        del e.runner.submit                                         # вернули настоящий submit
        self.wake(); self.final("громче"); self.drain()
        self.assertEqual(self.handled, ["громче"])

    def test_command_during_ack_playback_is_queued_until_playback_completes(self):
        """Stage 6.4G: команда не обрывает подтверждение и не теряется — выполняется после настоящего TTS_DONE."""
        e = self.e
        self.wake(); self.msg(P.VOICE_WAKE_IDLE)
        self.final("открой браузер"); self.drain()
        self.assertEqual(self.handled, [])                                  # ещё звучит подтверждение
        self.assertNotIn(P.TTS_STOP, e.client.types())
        e.tts_done(); self.drain()
        self.assertEqual(self.handled, ["открой браузер"])                  # без повторного wake и без нового окна

    def test_watchdog_releases_stuck_ack(self):
        e = self.e
        self.wake(); self.msg(P.VOICE_WAKE_IDLE)                   # TTS_DONE не придёт
        self.clk.advance(30)
        e.c._activation_tick()
        self.assertEqual(e.client.last(P.VOICE_START)["purpose"], "command")

    def test_listening_timeout_resets_state(self):
        self.wake()
        self.clk.advance(60)
        self.e.c._activation_tick()
        self.assertEqual(self.e.c._act.state, A.IDLE)
        self.assertNotEqual(self.e.c.state, S.LISTENING)

    def test_worker_error_resets_activation(self):
        self.wake()
        self.msg(P.WORKER_ERROR, code="mic_lost", message="x")
        self.assertEqual(self.e.c._act.state, A.IDLE)
        self.msg(P.VOICE_WAKE_IDLE)
        self.assertEqual(self.speaks(), [])

    def test_rapid_distinct_commands_both_run(self):
        self.wake(); self.final("громче"); self.drain()
        self.clk.advance(2.5)
        self.final("тише"); self.drain()
        self.assertEqual(self.handled, ["громче", "тише"])

    def test_shutdown_during_listening_is_clean(self):
        self.wake()
        self.e.c.shutdown()
        self.assertEqual(self.e.c._act.state, A.IDLE)

    def test_manual_mic_capture_needs_no_wake_word(self):
        self.msg(P.VOICE_STATE, state="listening")                 # кнопка микрофона, без wake
        self.msg(P.VOICE_WAKE_IDLE)
        self.assertEqual(self.speaks(), [])
        self.final("открой браузер"); self.drain()
        self.assertEqual(self.handled, ["открой браузер"])


class IsolationTests(unittest.TestCase):
    def test_ai_chat_modules_do_not_use_wake_activation(self):
        import pathlib
        root = pathlib.Path(__file__).resolve().parents[1] / "src" / "jarvisai"
        files = [*(root / "chat").rglob("*.py"), root / "ui" / "pages" / "chat_page.py",
                 root / "ui" / "pages" / "jarvis_chat_page.py"]
        for f in files:
            text = f.read_text(encoding="utf-8")
            self.assertNotIn("voice.activation", text, f.name)
            self.assertNotIn("wake_word", text, f.name)

    def test_required_ack_phrases_are_in_core_vocabulary(self):
        from jarvisai.agent.responder import Responder
        for lang, phrase in WAKE_ACK_TEXT.items():
            self.assertIn(phrase, Responder._WAKE_ACKS[lang])


if __name__ == "__main__":
    unittest.main()
