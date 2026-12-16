from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.local_fallback import LocalConversationFallback
from jarvisai.chat.local_models import LocalModelManager
from jarvisai.core.types import Risk, ToolResult
from jarvisai.security.policy import Channel
from jarvisai.tools.registry import ToolRegistry, ToolSpec
from jarvisai.voice.fakes import FakeBackend, frames, make_result, silence, speech_like
from jarvisai.voice.pipeline import PipelineConfig, VoicePipeline
from jarvisai.voice.stt import VoskBackend, _VoskRecognizer


def feed(pipe, samples):
    return [(pipe.t, event) for frame in frames(samples) for event in pipe.feed(frame)]


class VoiceLatencyTests(unittest.TestCase):
    def test_quiet_canonical_wake_ack_within_three_quarters_of_a_second(self):
        backend = FakeBackend(vocabulary={"джарвис"}, languages=("ru",))
        pipe = VoicePipeline(backend)
        pipe.start_wake()
        feed(pipe, silence(0.8, noise=0.0003))
        backend.script.say("джарвис", conf=0.85)
        feed(pipe, speech_like(0.62, amp=0.009))
        speech_end = pipe.t
        events = feed(pipe, silence(0.9, noise=0.0003))
        wake = next((stamp, event) for stamp, event in events if event.kind == "wake")
        ack = next(stamp for stamp, event in events if event.kind == "wake_idle")
        self.assertEqual(wake[1].data["word"], "джарвис")
        self.assertLessEqual(ack - speech_end, 0.75)

        backend.script.say("открой блокнот")
        feed(pipe, speech_like(0.9, amp=0.009))
        speech_end = pipe.t
        events = feed(pipe, silence(0.8, noise=0.0003))
        final = next((stamp, event) for stamp, event in events if event.kind == "final")
        self.assertEqual(final[1].data["text"], "открой блокнот")
        self.assertLessEqual(final[0] - speech_end, 0.68)

    def test_short_command_immediately_after_spoken_ack_is_not_truncated(self):
        backend = FakeBackend(languages=("ru",))
        pipe = VoicePipeline(backend)
        pipe.start_wake()
        feed(pipe, silence(0.8))
        pipe.set_muted(True)
        pipe.set_muted(False)
        pipe.start_manual()
        backend.script.say("стоп")
        events = feed(pipe, speech_like(0.30)) + feed(pipe, silence(0.8))
        self.assertEqual([event.data["text"] for _, event in events if event.kind == "final"], ["стоп"])

    def test_split_name_is_stripped_before_inline_command(self):
        backend = FakeBackend(vocabulary={"джар", "вис"}, languages=("ru",))
        pipe = VoicePipeline(backend)
        pipe.start_wake()
        self.assertIn("джар вис", backend.created[0][1])
        feed(pipe, silence(0.8))
        backend.script.say("джар вис открой блокнот")
        events = feed(pipe, speech_like(1.5)) + feed(pipe, silence(1.0))
        self.assertEqual([event.data["word"] for _, event in events if event.kind == "wake"], ["джарвис"])
        self.assertEqual([event.data["text"] for _, event in events if event.kind == "final"], ["открой блокнот"])
        self.assertNotIn("wake_idle", [event.kind for _, event in events])

    def test_bilingual_wake_uses_english_even_when_russian_model_knows_jarvis(self):
        class Backend(FakeBackend):
            def wake_vocabulary(self, lang, words):
                available = {"джарвис", "жарвис", "[unk]"} if lang == "ru" else {"jarvis"}
                return words & available

            def supports_dynamic_grammar(self, lang):
                return True

            def verification_recognizer(self, lang):
                heard = "жар" if lang == "ru" else "jarvis"
                return Mock(accept=Mock(return_value=False), final=Mock(return_value=make_result(heard, lang)))

        backend = Backend()
        pipe = VoicePipeline(backend)
        pipe.start_wake()
        self.assertIn("джарвис", backend.created[0][1])
        feed(pipe, silence(0.8))
        backend.script.say("[unk]")
        feed(pipe, speech_like(0.6))
        events = feed(pipe, silence(1.0))
        self.assertEqual([event.data["word"] for _, event in events if event.kind == "wake"], ["jarvis"])
        self.assertEqual(pipe._cmd_lang, "en")

    def test_split_russian_name_survives_a_missed_grammar_match(self):
        class Backend(FakeBackend):
            def verification_recognizer(self, lang):
                return Mock(accept=Mock(return_value=False),
                            final=Mock(return_value=make_result("джар вис открой блокнот", lang)))

        backend = Backend(vocabulary={"джарвис"}, languages=("ru",))
        pipe = VoicePipeline(backend)
        pipe.start_wake()
        feed(pipe, silence(0.8))
        backend.script.say("[unk]")
        feed(pipe, speech_like(0.6))
        events = feed(pipe, silence(1.0))
        self.assertEqual([event.data["word"] for _, event in events if event.kind == "wake"], ["джарвис"])
        self.assertEqual([event.data["text"] for _, event in events if event.kind == "final"], ["открой блокнот"])

    def test_second_wake_segment_uses_relative_word_times_after_reset(self):
        import json
        def result(start, end):
            return json.dumps({"text": "джарвис", "result": [
                {"word": "джарвис", "conf": 0.95, "start": start, "end": end}]})
        raw = Mock(AcceptWaveform=Mock(return_value=False),
                   FinalResult=Mock(side_effect=[result(0.1, 0.45), result(1.15, 1.50)]))
        recognizer = _VoskRecognizer(raw, "ru")
        recognizer.accept(bytes(32000))
        self.assertAlmostEqual(recognizer.final().words[0].end, 0.45)
        recognizer.accept(bytes(32000))
        self.assertAlmostEqual(recognizer.final().words[0].end, 0.5)

    def test_vosk_probes_loaded_dictionary_without_words_file(self):
        backend = VoskBackend()
        model = Mock(vosk_model_find_word=lambda word: 42 if word == "джарвис" else -1)
        backend._models["ru"] = model
        self.assertEqual(backend.wake_vocabulary("ru", {"джарвис", "жарвис"}), {"джарвис"})


class FastReplyTests(unittest.TestCase):
    def test_core_remains_available_after_model_misses_its_deadline(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()

        def slow_model(*args, **kwargs):
            entered.set()
            release.wait(2.0)
            finished.set()
            return "Запоздалый ответ"

        model = Mock(chat_if_ready=Mock(side_effect=slow_model))
        fallback = LocalConversationFallback(model, lambda: "jarvis-nano", fast=True)
        tools = ToolRegistry()
        tools.register(ToolSpec("system.time", "time", (), Risk.SAFE,
                                lambda: ToolResult.success("time", time="12:00")))
        core = JarvisCore(tools, lambda _: Channel.UI, unknown_responder=fallback)
        try:
            with patch("jarvisai.agent.local_fallback.FAST_REPLY_SECONDS", 0.08):
                f = fallback("Почему небо голубое?", "ru")
                self.assertIsNone(f)
                self.assertTrue(entered.is_set())
                self.assertFalse(finished.is_set())
                self.assertIsNone(fallback("И другой вопрос?", "ru"))
                self.assertTrue(core.handle("сколько времени").ok)
                self.assertFalse(finished.is_set())
                self.assertIsNone(fallback("открой такое-то приложение", "ru"))
                self.assertEqual(model.chat_if_ready.call_count, 1)
        finally:
            release.set()
            self.assertTrue(finished.wait(1))

    def test_short_reply_skips_cold_and_busy_models_and_caps_ready_reply(self):
        with TemporaryDirectory() as tmp:
            manager = LocalModelManager(Path(tmp))
            kwargs = dict(timeout=2.8, system_prompt="brief", max_tokens=64)
            with patch.object(manager, "_start_server_locked") as start, patch.object(
                manager, "_chat_request", return_value=Mock(text="Краткий ответ")
            ) as request:
                self.assertIsNone(manager.chat_if_ready("jarvis-nano", [], **kwargs))
                start.assert_not_called()
                fake_process = Mock(poll=Mock(return_value=None))
                manager._process, manager._active_model, manager._port = fake_process, "jarvis-nano", 8888
                manager._inflight = 1
                self.assertIsNone(manager.chat_if_ready("jarvis-nano", [], **kwargs))
                request.assert_not_called()
                manager._inflight = 0
                self.assertEqual(manager.chat_if_ready("jarvis-nano", [], **kwargs), "Краткий ответ")
                self.assertEqual(request.call_args.args[4], 2.8)
                self.assertEqual(request.call_args.args[6], 64)
                self.assertEqual(manager._inflight, 0)
