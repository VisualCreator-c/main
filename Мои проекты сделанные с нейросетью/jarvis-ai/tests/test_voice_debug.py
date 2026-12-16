"""Regression tests for the voice-system debugging pass (each test pins a confirmed bug or a diagnostic)."""
from __future__ import annotations

import types
import unittest

import numpy as np

from jarvisai.agent.nlu import _site_or_app, default_nlu
from jarvisai.agent.nlu.normalize import normalize
from jarvisai.voice.audio_in import MicCapture
from jarvisai.voice.fakes import FakeBackend, frames, silence, speech_like
from jarvisai.voice.pipeline import PipelineConfig, VoicePipeline
from jarvisai.voice.vad import FRAME, Vad


def first(text: str):
    return default_nlu().parse(text)[0]


class NluVoiceRegressionTests(unittest.TestCase):
    """The exact phrases from the task, and the lowercase/no-punctuation form a Vosk transcript really has."""

    CASES = [
        # (phrase, intent, slots that must be present)
        ("Открой браузер.", "app.open", {"app": "browser"}),
        ("Открой Discord.", "app.open", {"app": "discord"}),
        ("Сверни все окна.", "window.minimize_all", {}),
        ("Увеличь громкость.", "volume.up", {}),
        ("Найди в интернете информацию о Python.", "web.search", {"query": "Python"}),
        ("Создай папку на рабочем столе.", "files.create_folder", {"location": "desktop"}),
        ("Open the browser.", "app.open", {"app": "browser"}),          # was web.open_site
        ("Launch Discord.", "app.open", {"app": "discord"}),
        ("Minimize all windows.", "window.minimize_all", {}),
        ("Increase the volume.", "volume.up", {}),
        ("Search the web for Python.", "web.search", {"query": "Python"}),   # was query='the web for Python'
        ("Create a folder on my desktop.", "files.create_folder", {"location": "desktop"}),
    ]

    def test_exact_task_commands(self):
        for text, intent, slots in self.CASES:
            for variant in (text, text.lower().rstrip(".")):          # raw and STT-style (lowercase, no punctuation)
                it = first(variant)
                self.assertEqual(it.name, intent, variant)
                for k, v in slots.items():
                    self.assertEqual(it.slots.get(k).lower() if isinstance(it.slots.get(k), str) else it.slots.get(k),
                                     v.lower(), f"{variant}: slot {k}")

    def test_two_step_commands(self):
        ru = default_nlu().parse("Открой Discord, а затем перейди в браузер.")
        self.assertEqual([i.name for i in ru], ["app.open", "window.switch"])
        self.assertEqual([i.slots.get("app") for i in ru], ["discord", "browser"])
        en = default_nlu().parse("Open Discord and then switch to the browser.")
        self.assertEqual([i.name for i in en], ["app.open", "window.switch"])
        self.assertEqual([i.slots.get("app") for i in en], ["discord", "browser"])

    def test_article_and_possessive_variants_of_open(self):
        for t in ("open browser", "open my browser", "please open the browser", "jarvis open the browser",
                  "open the calculator", "launch the notepad"):
            self.assertEqual(first(t).name, "app.open", t)

    def test_wake_word_prefix_is_stripped(self):
        self.assertEqual(first("джарвис открой браузер").slots, {"app": "browser"})
        self.assertEqual(first("jarvis open discord").slots, {"app": "discord"})

    def test_search_leadins(self):
        for t, q in (("search the internet for funny cats", "funny cats"), ("search for python tutorials", "python tutorials"),
                     ("search the web about rust", "rust")):
            self.assertEqual(first(t).slots.get("query"), q, t)

    def test_real_sites_stay_sites(self):
        for t in ("open youtube", "открой ютуб", "go to github"):
            self.assertEqual(first(t).name, "web.open_site", t)

    def test_site_or_app_rule(self):
        self.assertEqual(_site_or_app("web.open_site", {"site_name": "the browser"}), ("app.open", {"app": "browser"}))
        self.assertEqual(_site_or_app("web.open_site", {"url": "https://x.org", "site_name": "browser"})[0], "web.open_site")
        self.assertEqual(_site_or_app("web.open_site", {"site_name": "example site"})[0], "web.open_site")
        self.assertEqual(_site_or_app("app.open", {"app": "x"})[0], "app.open")

    def test_garbage_is_unknown_not_a_guess(self):
        self.assertEqual(first("бла бла нечто ъъъ").name, "unknown")
        self.assertEqual(normalize("Открой  Браузер!"), "открой браузер")


class VadNoiseRegressionTests(unittest.TestCase):
    """Confirmed bug: a steady sound that starts after calibration left the VAD in the speech state forever,
    so no new speech-start was ever produced and the wake word was never heard while the sound lasted."""

    @staticmethod
    def noise(sec: float, amp: float, seed: int = 3) -> np.ndarray:
        return (np.random.default_rng(seed).normal(0, amp, int(sec * 16000)) * 32767).astype(np.int16)

    @staticmethod
    def run_pipeline(p, *chunks):
        out = []
        for c in chunks:
            for f in frames(c):
                out += p.feed(f)
        return [e.kind for e in out if e.kind != "level"]

    def make(self):
        be = FakeBackend(vocabulary={"джарвис"})
        p = VoicePipeline(be, PipelineConfig())
        p.start_wake()
        return be, p

    def test_wake_word_heard_over_steady_noise_that_starts_later(self):
        be, p = self.make()
        self.run_pipeline(p, silence(1.0))
        self.run_pipeline(p, self.noise(12, 0.01))                    # fan / AGC hiss appears after calibration
        self.assertFalse(p.vad.in_speech)
        be.script.say("джарвис")
        self.assertIn("wake", self.run_pipeline(p, speech_like(0.7, amp=0.3), silence(1.2)))

    def test_rebase_only_raises_the_floor(self):
        v = Vad(0.5)
        for f in frames(silence(1.0)):
            v.process(f)
        low = v.floor_db
        v.avg_db = -80.0
        v.rebase()
        self.assertEqual(v.floor_db, low)
        v.avg_db = -30.0
        v.rebase()
        self.assertEqual(v.floor_db, -30.0)
        self.assertFalse(v.in_speech)

    def test_normal_speech_is_not_treated_as_noise(self):
        be, p = self.make()
        be.script.say("джарвис")
        self.assertIn("wake", self.run_pipeline(p, silence(1.0), speech_like(0.6), silence(1.0)))
        self.assertLess(p.vad.floor_db, -40.0)               # floor stayed at the background level


class CaptureDiagnosticsTests(unittest.TestCase):
    class Sd:
        def __init__(self):
            self.default = types.SimpleNamespace(device=(0, 0))
            self.cb = None

        def query_devices(self, idx=None):
            d = [{"name": "Mic", "max_input_channels": 1, "max_output_channels": 0, "default_samplerate": 16000.0}]
            return d if idx is None else d[idx]

        def InputStream(self, **kw):
            self.cb = kw["callback"]
            s = types.SimpleNamespace()
            s.start = s.stop = s.close = lambda: None
            return s

    def test_status_flags_and_counts_are_exposed(self):
        sd = self.Sd()
        mic = MicCapture(None, sd=sd)
        mic.open()
        block = np.zeros((FRAME, 1), np.float32)
        sd.cb(block, FRAME, None, None)
        sd.cb(block, FRAME, None, "input overflow")
        self.assertEqual((mic.blocks_in, mic.status_events, mic.rate), (2, 1, 16000))
        self.assertIsNotNone(mic.read(0.01))

    def test_dropped_blocks_counted(self):
        sd = self.Sd()
        mic = MicCapture(None, sd=sd)
        mic.open()
        block = np.zeros((FRAME, 1), np.float32)
        for _ in range(450):                                   # queue holds 400
            sd.cb(block, FRAME, None, None)
        self.assertGreater(mic.dropped_blocks, 0)


if __name__ == "__main__":
    unittest.main()


class SelftestTimingRegressionTests(unittest.TestCase):
    def test_record_does_not_feed_frames_after_its_deadline(self):
        from unittest.mock import patch
        from scripts import voice_selftest

        clock = [0.0]

        class FakeMic:
            rate = 16000
            blocks_in = 0
            status_events = 0
            dropped_blocks = 0

            def read(self, timeout):
                step = min(0.02, timeout)
                clock[0] += step
                self.blocks_in += 1
                return np.zeros(FRAME, dtype=np.int16)

        class CountingPipe:
            def __init__(self):
                self.frames = 0

            def feed(self, frame):
                self.frames += 1
                return []

        mic, pipe = FakeMic(), CountingPipe()
        with patch.object(voice_selftest.time, "monotonic", side_effect=lambda: clock[0]):
            voice_selftest._record(mic, 1.0, pipe, show_level=False)

        self.assertEqual(pipe.frames, 50)
        self.assertEqual(mic.blocks_in, 50)
        self.assertAlmostEqual(clock[0], 1.0)
