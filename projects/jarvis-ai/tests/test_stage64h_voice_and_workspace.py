"""Stage 6.4H (part 2): voice reliability regressions and unified-workspace preservation.

Linux/stub environment: real microphone, Vosk, SAPI5 and real PySide6 widgets were NOT exercised."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from jarvisai.ipc import protocol as P
from jarvisai.voice.fakes import FakeBackend, silence, speech_like
from jarvisai.voice.phase import VoicePhase as V
from jarvisai.voice.pipeline import PipelineConfig, VoicePipeline
from tests.test_stage64g_voice_flow import FlowCase
from tests.test_voice_core import run_audio

SRC = Path(__file__).resolve().parents[1] / "src" / "jarvisai"


class PipelineNoiseVsSpeechTests(unittest.TestCase):
    def make(self, **cfg):
        be = FakeBackend(vocabulary={"джарвис", "jarvis"})
        return be, VoicePipeline(be, PipelineConfig(**cfg))

    def test_long_utterance_with_wake_word_is_not_logged_as_noise_and_keeps_command(self):
        be, p = self.make()
        p.start_wake()
        be.script.say("джарвис открой браузер")
        be.script.say("открой браузер")
        with self.assertLogs("jarvisai.voice.pipeline", "INFO") as logs:
            evs = run_audio(p, silence(1), speech_like(5.0), silence(2.0))
        text = "\n".join(logs.output)
        self.assertNotIn("treated as background noise", text)
        self.assertIn("wake", [e.kind for e in evs])
        self.assertTrue([e for e in evs if e.kind == "final"])           # command not discarded

    def test_sustained_sound_without_wake_word_is_noise_and_does_not_wake(self):
        be, p = self.make()
        p.start_wake()
        be.script.say("шум шум шум")                                      # not the wake-word
        with self.assertLogs("jarvisai.voice.pipeline", "INFO") as logs:
            evs = run_audio(p, silence(1), speech_like(5.0), silence(2.0))
        self.assertIn("treated as background noise", "\n".join(logs.output))
        self.assertNotIn("wake", [e.kind for e in evs])

    def test_no_speech_after_wake_times_out_to_waiting(self):
        be, p = self.make(start_timeout=2.0)
        p.start_wake()
        be.script.say("джарвис")
        evs = run_audio(p, silence(1), speech_like(0.6), silence(6.0))
        timeouts = [e for e in evs if e.kind == "timeout"]
        self.assertTrue(timeouts)
        self.assertEqual(p.state, "waiting")

    def test_mic_overflow_counter_is_logged_sparsely(self):
        """Events #1-3 and every 100th are logged: two log lines in the user's log ⇒ at most 2 events then."""
        src = (SRC / "voice" / "audio_in.py").read_text(encoding="utf-8")
        self.assertIn("self.status_events <= 3 or self.status_events % 100 == 0", src)


class VoiceControllerRegressionTests(FlowCase):
    def test_first_command_after_ack_is_preserved(self):
        self.wake(); self.idle(); self.e.tts_done()
        self.final("Открой браузер"); self.drain()
        self.assertEqual(self.handled, ["Открой браузер"])

    def test_wake_and_command_in_one_utterance(self):
        self.wake()
        self.final("Джарвис, открой браузер"); self.drain()
        self.assertEqual(self.handled, ["открой браузер"])
        self.assertFalse([s for s in self.speaks() if s["id"].startswith("ack")])

    def test_buffered_command_executes_once(self):
        self.wake(); self.idle()
        self.final("Открой браузер"); self.final("Открой браузер")
        self.e.tts_done(); self.drain()
        self.assertEqual(self.handled, ["Открой браузер"])

    def test_own_tts_text_is_never_a_command(self):
        self.wake(); self.idle()
        ack_text = self.speaks()[0]["text"]
        self.e.tts_done()
        self.final(ack_text); self.drain()
        self.assertEqual(self.handled, [])

    def test_timeout_returns_to_standby(self):
        self.wake(); self.idle(); self.e.tts_done()
        self.msg(P.VOICE_FINAL, text="", lang="ru", conf=0.0, purpose="command", reason="no_speech")
        self.msg(P.VOICE_STATE, state="waiting", reason=None)
        self.assertEqual(self.c.phase, V.STANDBY)
        self.assertEqual(self.handled, [])

    def test_mic_error_returns_to_safe_state(self):
        self.wake()
        self.msg(P.VOICE_STATE, state="waiting", reason="mic_lost")
        self.assertNotIn(self.c.phase, (V.COMMAND_LISTENING, V.ACK_SPEAKING))


class UnifiedWorkspaceStaticTests(unittest.TestCase):
    def test_workspace_reuses_home_and_command_chat(self):
        src = (SRC / "ui" / "pages" / "workspace_page.py").read_text(encoding="utf-8")
        self.assertIn("HomePage", src)
        self.assertIn("JarvisChatPage", src)

    def test_main_window_has_macros_and_separate_llm_chat(self):
        src = (SRC / "ui" / "main_window.py").read_text(encoding="utf-8")
        self.assertRegex(src, r"for page in \(self\.workspace, self\.chat, self\.settings_page, self\.subscription_page, self\.macros_page\)")
        self.assertIn("self.workspace = WorkspacePage(self.home, self.jarvis_chat", src)
        self.assertIn("self.chat = ChatPage(", src)                      # Local LLM chat stays a separate page

    def test_llm_chat_progress_changes_do_not_touch_command_chat(self):
        src = (SRC / "ui" / "pages" / "jarvis_chat_page.py").read_text(encoding="utf-8")
        self.assertNotIn("chat.progress", src)
        self.assertIsNone(re.search(r"Signal\([^)]*\bint\b[^)]*\bint\b", src))


if __name__ == "__main__":
    unittest.main()
