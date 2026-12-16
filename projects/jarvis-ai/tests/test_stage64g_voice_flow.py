"""Stage 6.4G — wake-word → подтверждение → автоматическое слушание команды.

Стек как в test_voice_integration: настоящие VoiceController + ActivationMachine + JarvisCore; воркер,
микрофон и TTS — заглушки (ничего не звучит, окна/приложения не трогаются). Завершение озвучивания подаётся
тестом как настоящее событие TTS_DONE, а не задержкой.
"""
from __future__ import annotations

import unittest

from jarvisai.agent.core import CoreReply
from jarvisai.agent.responder import Responder
from jarvisai.core.types import AssistantState as S
from jarvisai.ipc import protocol as P
from jarvisai.voice.phase import VoicePhase as V
from tests.test_stage64f_wake_activation import Clock
from tests.test_voice_integration import Env


class FlowCase(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.addCleanup(self.e.close)
        self.clk = Clock()
        self.e.c._act._clock = self.clk
        self.handled: list[str] = []
        self.e.core.handle = lambda t, *, cancel_event=None: (self.handled.append(t), CoreReply("Готово"))[1]
        self.events: list[tuple] = []              # единая хронология: фазы UI и сообщения воркеру
        ui, client = self.e.ui, self.e.client
        ui.phases = []
        ui.set_voice_phase = lambda ph: (ui.phases.append(ph), self.events.append(("phase", ph)))
        real_send = client.send
        client.send = lambda t, **p: (self.events.append(("send", t)), real_send(t, **p))[1]

    # --- помощники
    def msg(self, t, **p): self.e.c.on_worker_message(P.Message(t, p))
    def wake(self, lang="ru"): self.msg(P.VOICE_WAKE, word="джарвис", score=1.0, lang=lang)
    def idle(self): self.msg(P.VOICE_WAKE_IDLE)
    def final(self, text, **kw): self.msg(P.VOICE_FINAL, text=text, lang="ru", conf=0.9, purpose="command", **kw)
    def speaks(self): return [p for t, p in self.e.client.sent if t == P.TTS_SPEAK]
    def count(self, t): return self.e.client.types().count(t)
    def drain(self): self.assertTrue(self.e.pump(lambda: not self.e.c._busy and self.e.posted.empty()))
    @property
    def c(self): return self.e.c


class WakeAckFlowTests(FlowCase):
    def test_wake_enters_ack_processing_not_listening(self):                          # 1
        self.wake()
        self.assertEqual(self.c.phase, V.WAKE_ACK_PROCESSING)
        self.assertIn(V.WAKE_ACK_PROCESSING, self.e.ui.phases)
        self.assertNotIn(V.COMMAND_LISTENING, self.e.ui.phases)
        self.assertEqual(self.speaks(), [])                                          # TTS ещё не начат

    def test_processing_phase_reaches_ui_before_ack_playback(self):                  # 2
        self.wake(); self.idle()
        kinds = [(k, v) for k, v in self.events if (k, v) in (("phase", V.WAKE_ACK_PROCESSING), ("send", P.TTS_SPEAK))]
        self.assertEqual(kinds, [("phase", V.WAKE_ACK_PROCESSING), ("send", P.TTS_SPEAK)])
        self.assertEqual(self.c.phase, V.ACK_SPEAKING)

    def test_ack_is_played_exactly_once(self):                                       # 3, 12
        self.wake(); self.idle()
        self.wake(); self.wake(); self.idle(); self.idle()                           # дубли wake / wake_idle
        self.assertEqual(len(self.speaks()), 1)
        self.assertIn(self.speaks()[0]["text"], Responder._WAKE_ACKS["ru"])
        self.assertEqual(self.speaks()[0]["lang"], "ru")

    def test_english_ack_uses_english_vocabulary(self):
        self.wake("en"); self.idle()
        self.assertIn(self.speaks()[0]["text"], Responder._WAKE_ACKS["en"])
        self.assertEqual(self.speaks()[0]["lang"], "en")

    def test_listening_starts_only_after_real_tts_done(self):                        # 4
        self.wake(); self.idle()
        self.assertEqual(self.count(P.VOICE_START), 0)
        self.assertEqual(self.c.phase, V.ACK_SPEAKING)
        self.e.tts_done()
        self.assertEqual(self.count(P.VOICE_START), 1)
        self.assertEqual(self.c.phase, V.COMMAND_LISTENING)
        order = [v for k, v in self.events if k == "send" and v in (P.TTS_SPEAK, P.VOICE_START)]
        self.assertEqual(order, [P.TTS_SPEAK, P.VOICE_START])

    def test_stale_wake_capture_is_stopped_before_ack(self):
        self.wake(); self.idle()
        sends = [v for k, v in self.events if k == "send"]
        self.assertLess(sends.index(P.VOICE_STOP), sends.index(P.TTS_SPEAK))

    def test_first_command_after_ack_runs_without_second_wake(self):                 # 5
        self.wake(); self.idle(); self.e.tts_done()
        self.final("Открой браузер"); self.drain()
        self.assertEqual(self.handled, ["Открой браузер"])
        self.assertEqual(self.count(P.VOICE_WAKE), 0)

    def test_full_cycle_returns_to_standby(self):
        self.wake(); self.idle(); self.e.tts_done()
        self.final("Открой браузер"); self.drain()
        self.assertEqual(self.c.phase, V.RESPONSE_SPEAKING)
        self.e.tts_done()
        self.assertEqual(self.c.phase, V.STANDBY)
        seq = [p for i, p in enumerate(self.e.ui.phases) if i == 0 or p != self.e.ui.phases[i - 1]]
        self.assertEqual(seq, [V.WAKE_ACK_PROCESSING, V.ACK_SPEAKING, V.COMMAND_LISTENING,
                               V.COMMAND_PROCESSING, V.RESPONSE_SPEAKING, V.STANDBY])

    def test_manual_button_listening_has_no_ack_and_is_command_listening(self):
        self.c.toggle()
        self.assertEqual(self.c.phase, V.COMMAND_LISTENING)
        self.assertEqual(self.speaks(), [])


class SameUtteranceTests(FlowCase):
    def test_wake_and_command_in_one_utterance_is_not_lost(self):                    # 6
        self.wake(); self.final("Джарвис, открой браузер"); self.drain()
        self.assertEqual(self.handled, ["открой браузер"])

    def test_command_heard_while_ack_prepared_is_queued_then_runs_once(self):         # 6, 7
        self.wake(); self.idle()
        self.final("открой браузер"); self.drain()
        self.assertEqual(self.handled, [])                                           # ждёт конца подтверждения
        self.assertNotIn(P.TTS_STOP, self.e.client.types())
        self.e.tts_done(); self.drain()
        self.assertEqual(self.handled, ["открой браузер"])
        self.assertEqual(self.count(P.VOICE_START), 0)                               # повторное окно не открывалось

    def test_buffered_speech_is_not_executed_twice(self):                            # 7
        self.wake(); self.idle()
        self.final("открой браузер"); self.final("Открой браузер.")                  # дубль partial/final
        self.e.tts_done(); self.drain()
        self.final("открой браузер"); self.drain()                                   # эхо в новом окне
        self.assertEqual(self.handled, ["открой браузер"])

    def test_queued_command_survives_tts_error_but_not_user_interrupt(self):
        self.wake(); self.idle(); self.final("открой браузер")
        self.e.tts_done("error"); self.drain()
        self.assertEqual(self.handled, ["открой браузер"])

    def test_queue_dropped_when_ack_is_interrupted_by_user(self):
        self.wake(); self.idle(); self.final("открой браузер")
        self.c.emergency_stop()
        self.e.tts_done("interrupted"); self.drain()
        self.assertEqual(self.handled, [])


class SelfEchoAndTimeoutTests(FlowCase):
    def test_own_ack_text_is_not_recognised_as_command(self):                        # 8
        self.wake(); self.idle()
        ack = self.speaks()[0]["text"]
        self.final(ack); self.drain()                                                # во время подтверждения
        self.e.tts_done()
        self.final(ack); self.drain()                                                # сразу после — эхо динамиков
        self.assertEqual(self.handled, [])

    def test_listening_timeout_returns_to_standby(self):                             # 9
        self.wake(); self.idle(); self.e.tts_done()
        self.assertEqual(self.c.phase, V.COMMAND_LISTENING)
        self.final("", reason="no_speech")
        self.assertEqual(self.c.phase, V.STANDBY)
        self.assertEqual(len(self.speaks()), 1)                                      # повторного подтверждения нет
        self.assertEqual(self.c._act.state.value, "idle")

    def test_watchdog_returns_to_standby_and_stops_worker_capture(self):
        self.wake()
        self.clk.advance(60)
        self.c._activation_tick()
        self.assertEqual(self.c.phase, V.STANDBY)
        self.assertIn(P.VOICE_STOP, self.e.client.types())


class FailureTests(FlowCase):
    def test_worker_error_during_ack_does_not_leave_stuck_state(self):               # 10
        self.wake(); self.idle()
        self.msg(P.WORKER_ERROR, code="mic_lost", message="device lost")
        self.assertEqual(self.c._ack_job, None)
        self.e.tts_done()                                                            # поздний TTS_DONE безвреден
        self.assertEqual(self.c._act.state.value, "idle")
        self.assertIn(self.c.phase, (V.STANDBY, V.COMMAND_LISTENING))
        self.c.state = S.IDLE
        self.c._refresh_phase()
        self.assertEqual(self.c.phase, V.STANDBY)

    def test_microphone_failure_flashes_error_then_standby(self):                    # 10
        self.wake(); self.idle(); self.e.tts_done()
        self.final("", reason="mic_error")
        self.assertEqual(self.c.phase, V.ERROR)
        for _delay, fn in self.e.timers:
            fn()
        self.assertEqual(self.c.phase, V.STANDBY)

    def test_tts_error_still_opens_listening(self):                                  # 11
        self.wake(); self.idle(); self.e.tts_done("error")
        self.assertEqual(self.count(P.VOICE_START), 1)
        self.assertEqual(self.c.phase, V.COMMAND_LISTENING)

    def test_tts_send_exception_still_opens_listening(self):                         # 11
        real = self.e.client.send

        def send(t, **p):
            if t == P.TTS_SPEAK:
                raise OSError("pipe closed")
            return real(t, **p)
        self.e.client.send = send
        self.wake(); self.idle()
        self.assertEqual(self.c.phase, V.COMMAND_LISTENING)
        self.assertEqual(self.c._ack_job, None)

    def test_tts_unavailable_skips_ack_and_listens(self):                            # 11
        self.e.client.ready_info["tts"] = False
        self.wake(); self.idle()
        self.assertEqual(self.speaks(), [])
        self.assertEqual(self.c.phase, V.COMMAND_LISTENING)

    def test_watchdog_releases_ack_whose_tts_done_never_arrives(self):
        self.wake(); self.idle()
        self.clk.advance(60)
        self.c._activation_tick()
        self.assertEqual(self.c.phase, V.COMMAND_LISTENING)

    def test_worker_restart_drops_queue_and_late_tts_done(self):
        self.wake(); self.idle(); self.final("открой браузер")
        self.msg(P.WORKER_ERROR, code="worker_crashed", message="died")
        self.e.tts_done(); self.drain()
        self.assertEqual(self.handled, [])
        self.assertEqual(self.c.phase, V.STANDBY)

    def test_shutdown_cleans_state_and_ignores_late_events(self):
        self.wake(); self.idle(); self.final("открой браузер")
        self.c.shutdown()
        self.assertIsNone(self.c._speak_id)
        n = len(self.e.ui.phases)
        self.e.tts_done(); self.drain()
        self.assertEqual(self.handled, [])
        self.assertEqual(len(self.e.ui.phases), n)
        self.assertEqual(self.c._act.state.value, "idle")


if __name__ == "__main__":
    unittest.main()
