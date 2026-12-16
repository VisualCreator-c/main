"""Quiet dictation and explicit browser targeting regressions (no real desktop actions)."""
import unittest
from unittest.mock import patch
from jarvisai.tools.builtin import _close_named_app, register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.winctl.matching import WindowTarget, match_windows
from tests.test_stage64e_windows import FakeApi, W, manager, build_core
from tests.test_voice_core import run_audio
from jarvisai.voice.fakes import FakeBackend, speech_like, silence
from jarvisai.voice.pipeline import VoicePipeline, PipelineConfig

class BrowserTargetTests(unittest.TestCase):
    def test_close_browser_targets_minimized_yandex_not_foreground_notes(self):
        api=FakeApi([W(1,'Notes','notepad.exe',foreground=True), W(2,'Search','browser.exe',minimized=True)])
        registry=ToolRegistry()
        register_builtin(registry,window_manager=manager(api,default_browser=lambda:'browser.exe'))
        result=registry.get('app.close').handler(name='browser')
        self.assertTrue(result.ok)
        self.assertEqual(api.log,[('close',2)])
        self.assertTrue(api.is_window(1))

    def test_russian_and_english_commands_route_to_the_named_browser(self):
        for phrase in ("закрой браузер", "close the browser"):
            api=FakeApi([W(1,"Notes","notepad.exe",foreground=True),W(2,"Search","browser.exe",minimized=True)])
            core,_=build_core(api)
            reply=core.handle(phrase)
            self.assertTrue(reply.ok,reply.text)
            self.assertEqual(api.log,[("close",2)])

    def test_core_requests_clarification_for_several_browser_windows(self):
        api=FakeApi([W(1,"One","browser.exe"),W(2,"Two","browser.exe")])
        core,_=build_core(api)
        reply=core.handle("закрой браузер")
        self.assertTrue(reply.needs_input)
        self.assertEqual(api.log,[])

    def test_missing_browser_does_not_touch_foreground(self):
        api=FakeApi([W(1,'browser notes','notepad.exe',foreground=True)])
        result=_close_named_app('browser',window_manager=manager(api))
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code,'not_found')
        self.assertEqual(api.log,[])

    def test_category_never_uses_title_as_process_identity(self):
        result=match_windows([W(1,'browser','notepad.exe')],WindowTarget('browser',frozenset({'chrome.exe'}),(), 'browser'))
        self.assertEqual(result.status,'not_found')

    def test_running_other_browser_when_default_is_closed(self):
        api=FakeApi([W(1,'Work','firefox.exe',minimized=True)])
        result=_close_named_app('browser',window_manager=manager(api,default_browser=lambda:'msedge.exe'))
        self.assertTrue(result.ok)
        self.assertEqual(api.log,[('close',1)])

    def test_several_browser_windows_ask_instead_of_closing_all(self):
        api=FakeApi([W(1,'One','browser.exe',minimized=True),W(2,'Two','browser.exe',minimized=True)])
        result=_close_named_app('браузер',window_manager=manager(api))
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code,'ambiguous')
        self.assertEqual(api.log,[])

    def test_pending_close_is_not_reported_as_closed(self):
        api=FakeApi([W(1,'Work','chrome.exe')],ignore_close=True)
        result=_close_named_app('browser',window_manager=manager(api))
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code,'close_not_confirmed')

class DictationDetectionTests(unittest.TestCase):
    def make(self,lang='ru',timeout=.6):
        backend=FakeBackend()
        pipe=VoicePipeline(backend,PipelineConfig(wake_enabled=False,stt_language=lang,start_timeout=timeout))
        pipe.start_manual('dictation:1',45)
        return backend,pipe

    def test_final_recognition_survives_missing_vad_start(self):
        for lang,text in [('ru','объясни этот пример'),('en','explain this example')]:
            backend,pipe=self.make(lang)
            backend.script.say(text,lang,.9)
            with patch.object(pipe.vad,'process',return_value=([],False)), patch.object(pipe._cmd_rec,'partial',return_value=''):
                events=run_audio(pipe,speech_like(1.0))
            final=next(e for e in events if e.kind=='final')
            self.assertEqual(final.data['text'],text)
            self.assertFalse(any(e.kind=='timeout' for e in events))

    def test_recognized_partial_is_evidence_of_speech(self):
        backend,pipe=self.make(timeout=1)
        backend.script.say('расскажи о питоне','ru',.9)
        with patch.object(pipe.vad,'process',return_value=([],False)):
            events=run_audio(pipe,speech_like(1.4),silence(2))
        self.assertTrue(any(e.kind=='partial' for e in events))
        self.assertTrue(any(e.kind=='final' for e in events))
        self.assertFalse(any(e.kind=='timeout' for e in events))

    def test_real_silence_remains_no_speech(self):
        _,pipe=self.make()
        events=run_audio(pipe,silence(1))
        self.assertFalse(any(e.kind=='final' for e in events))
        self.assertEqual(next(e.data['reason'] for e in events if e.kind=='timeout'),'no_speech')
