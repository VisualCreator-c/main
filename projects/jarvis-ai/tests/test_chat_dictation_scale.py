"""Dictation routing, RU/EN capture, scale persistence, reduced rain distribution."""
import json
import tempfile
import unittest
from pathlib import Path
from jarvisai.ipc import protocol as P
from jarvisai.settings.schema import AppSettings, SettingsStore
from jarvisai.ui.animations.fields import RainField
from tests.test_voice_integration import Env
from tests.test_voice_core import run_audio
from jarvisai.voice.fakes import FakeBackend, speech_like, silence
from jarvisai.voice.pipeline import VoicePipeline, PipelineConfig

class DictationRoutingTests(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.addCleanup(self.e.close)
        self.results = []
        self.e.c.dictation_result = lambda text, reason: self.results.append((text, reason))

    def test_both_languages_go_to_composer_never_core(self):
        for text in ('открой браузер', 'open the browser'):
            self.e.c.start_dictation()
            purpose = self.e.client.last(P.VOICE_START)['purpose']
            self.e.say(text, purpose)
            self.assertEqual(self.results[-1], (text, ''))
        self.e.pump()
        self.assertEqual(self.e.opened, [])
        self.assertEqual(self.e.ran, [])
        self.assertEqual(self.e.ui.transcripts, [])

    def test_cancelled_capture_cannot_fill_a_later_session(self):
        self.e.c.start_dictation()
        old = self.e.client.last(P.VOICE_START)['purpose']
        self.e.c.cancel_dictation()
        self.e.c.start_dictation()
        new = self.e.client.last(P.VOICE_START)['purpose']
        self.e.say('old text', old)
        self.assertEqual(self.results, [])
        self.e.say('new text', new)
        self.assertEqual(self.results, [('new text', '')])

    def test_worker_failure_finishes_capture(self):
        self.e.c.start_dictation()
        self.e.c.on_worker_message(P.Message(P.WORKER_ERROR, {'code':'worker_crashed'}))
        self.assertEqual(self.results, [('', 'worker_crashed')])
        self.assertIsNone(self.e.c._listen_purpose)

    def test_unready_worker_returns_error_without_listening(self):
        self.e.client.ready = False
        self.e.c.start_dictation()
        self.assertEqual(self.results, [('', 'unavailable')])
        self.assertNotIn(P.VOICE_START, self.e.client.types())

    def test_hotkey_during_dictation_cancels_without_starting_command(self):
        self.e.c.start_dictation()
        before = len(self.e.client.sent)
        self.e.c.toggle()
        self.assertNotIn(P.VOICE_START, [t for t, _ in self.e.client.sent[before:]])
        self.assertEqual(self.results, [('', 'cancelled')])

class CaptureAndSettingsTests(unittest.TestCase):
    def test_russian_and_english_pipeline_keep_dictation_purpose(self):
        for lang, text in [('ru','объясни как работает компьютер'),('en','explain how computers work')]:
            backend = FakeBackend()
            pipe = VoicePipeline(backend, PipelineConfig(wake_enabled=False, stt_language=lang))
            pipe.start_manual('dictation:1', 45)
            backend.script.say(text, lang, .9)
            events = run_audio(pipe, speech_like(1.2), silence(1.5))
            final = next(e for e in events if e.kind=='final')
            self.assertEqual(final.data['text'],text)
            self.assertEqual(final.data['purpose'],'dictation:1')
            self.assertEqual(final.data['lang'],lang)

    def test_scale_roundtrip_limits_and_old_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            store=SettingsStore(Path(folder)/'settings.json')
            self.assertEqual(store.load().appearance.ui_scale,100)
            settings=AppSettings();settings.appearance.ui_scale=125
            store.save(settings)
            self.assertEqual(store.load().appearance.ui_scale,125)
            for value, expected in [(1,80),(999,150),('bad',100)]:
                (Path(folder)/'settings.json').write_text(json.dumps({'appearance':{'ui_scale':value}}))
                self.assertEqual(store.load().appearance.ui_scale,expected)

    def test_rain_reduced_quality_still_covers_right_side(self):
        rain=RainField(100,seed=1)
        for count in (4,10,25,50,100):
            x,*_=rain.streaks(count)
            self.assertEqual(len(x),count)
            self.assertLess(x.min(),.1)
            self.assertGreater(x.max(),.9)
        self.assertEqual(len(rain.streaks(0)[0]),0)
        self.assertTrue(.4 < rain.streaks(1)[0][0] < .6)
