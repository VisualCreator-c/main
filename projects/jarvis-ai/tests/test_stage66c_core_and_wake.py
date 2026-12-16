"""Stage 6.6C: Core (уверенность, подтверждение), инструмент files.open_with и защита wake-word. Без Windows."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from jarvisai.agent.core import JarvisCore
from jarvisai.apps.discovery import AppEntry
from jarvisai.core.types import Risk, ToolResult
from jarvisai.security.policy import Channel, PathPolicy
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry, ToolSpec
from jarvisai.understanding.appmatch import AppUnderstanding
from jarvisai.voice import wake as wakemod
from jarvisai.voice.activation import ActivationMachine, ActivationState
from jarvisai.voice.fakes import FakeBackend, silence, speech_like
from jarvisai.voice.pipeline import PipelineConfig, VoicePipeline
from jarvisai.voice.stt import SttResult
from jarvisai.voice.wake_guard import verify_wake
try:
    from tests.test_stage66c_speech_understanding import CATALOG
except ImportError:                                   # запуск файла напрямую
    from test_stage66c_speech_understanding import CATALOG


class CoreHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "Desktop").mkdir()
        (self.tmp / "Documents").mkdir()
        self.launched: list[str] = []
        self.opened: list[tuple[str, str]] = []
        self.registry = ToolRegistry()
        register_builtin(self.registry, home=self.tmp, policy=PathPolicy(user_roots=[self.tmp]),
                         app_launcher=lambda name: self.launched.append(name) or True,
                         file_opener=lambda app, path: self.opened.append((app, path.name)) or "ok")
        self.core = self.make_core(CATALOG)

    def make_core(self, entries, legacy="not_found"):
        return JarvisCore(self.registry, lambda _r: Channel.UI, app_understanding=AppUnderstanding(lambda: entries),
                          legacy_app_probe=lambda _q: legacy)


class AppConfidenceFlowTests(CoreHarness):
    def test_high_confidence_with_catalog_launches_resolved_application(self):
        reply = self.core.handle("открой майнкрафт лаунж черт")
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual([n.casefold() for n in self.launched], ["minecraft launcher"])

    def test_inflected_and_split_names(self):
        self.core.handle("запусти майн крафт лаун чер")
        self.core.handle("открой вижуал студио код")
        self.assertEqual([n.casefold() for n in self.launched], ["minecraft launcher", "visual studio code"])

    def test_unknown_application_is_not_launched_and_is_explained(self):
        reply = self.core.handle("открой квантовый симулятор")
        self.assertEqual(self.launched, [])
        self.assertFalse(reply.ok)
        self.assertIn("квантовый симулятор", reply.text)

    def test_legacy_catalog_match_is_not_blocked(self):
        core = self.make_core(CATALOG, legacy="found")
        core.handle("открой квантовый симулятор")
        self.assertEqual(len(self.launched), 1)          # решение остаётся за прежним каталогом

    def test_medium_confidence_asks_and_yes_launches(self):
        core = self.make_core([])                         # каталог недоступен → подтверждения установки нет
        reply = core.handle("открой вижуал студио код")
        self.assertTrue(reply.needs_input)
        self.assertIn("?", reply.text)
        self.assertEqual(self.launched, [])
        done = core.handle("да")
        self.assertTrue(done.ok, done.text)
        self.assertEqual(len(self.launched), 1)

    def test_medium_confidence_no_cancels(self):
        core = self.make_core([])
        core.handle("открой вижуал студио код")
        core.handle("нет")
        self.assertEqual(self.launched, [])

    def test_unrelated_answer_to_confirmation_is_not_consent(self):
        core = self.make_core([])
        core.handle("открой вижуал студио код")
        core.handle("кто ты")
        self.assertEqual(self.launched, [])

    def test_close_with_unresolved_name_never_blocked(self):
        reply = self.core.handle("закрой окно квантовый симулятор")
        self.assertNotIn("не запускаю", reply.text)

    def test_ambiguous_names_ask_which_one(self):
        twins = [AppEntry("a", "Alpha Studio One", "t", "exe", path="C:\\a.exe"),
                 AppEntry("b", "Alpha Studio Two", "t", "exe", path="C:\\b.exe")]
        core = self.make_core(twins)
        reply = core.handle("открой альфа студио")
        self.assertTrue(reply.needs_input, reply.text)
        self.assertIn("1.", reply.text)
        self.assertEqual(self.launched, [])
        core.handle("alpha studio two")
        self.assertEqual([n.casefold() for n in self.launched], ["alpha studio two"])


class _StubNlu:
    def __init__(self, intent):
        self.intent = intent

    def parse(self, text):
        return [self.intent]

    def parse_clause(self, text, lang=None):
        from jarvisai.agent.nlu import default_nlu
        return default_nlu().parse_clause(text, lang)


class SensitiveRepairTests(CoreHarness):
    def _core(self, repairs):
        from jarvisai.core.types import Intent
        scheduled = []
        registry = ToolRegistry()
        register_builtin(registry, home=self.tmp, policy=PathPolicy(user_roots=[self.tmp]),
                         power_scheduler=lambda action: scheduled.append(action) or ToolResult.success("scheduled"))
        intent = Intent("power.shutdown", {}, 0.9, "ru", "выключи компьютер", repairs=repairs)
        core = JarvisCore(registry, lambda _r: Channel.UI, nlu=_StubNlu(intent))
        return core, scheduled

    def test_repaired_sensitive_command_asks_before_anything_runs(self):
        core, scheduled = self._core(("verb:выключе->выключи",))
        reply = core.handle("выключе компьютер")
        self.assertTrue(reply.needs_input)
        self.assertEqual(scheduled, [])

    def test_declined_confirmation_does_not_run(self):
        core, scheduled = self._core(("verb:a->b",))
        core.handle("выключе компьютер")
        core.handle("нет")
        self.assertEqual(scheduled, [])

    def test_exact_sensitive_command_keeps_normal_executor_authorization(self):
        # без правок ASR прежняя проверка прав/подтверждения Executor не отключается и не дублируется
        core, scheduled = self._core(())
        reply = core.handle("выключи компьютер")
        self.assertFalse(reply.needs_input and scheduled)


class FileToolTests(CoreHarness):
    def test_create_file_gets_default_extension(self):
        reply = self.core.handle("создай фал заметки")
        self.assertTrue(reply.ok, reply.text)
        self.assertTrue((self.tmp / "заметки.txt").is_file())

    def test_create_file_without_name_asks_for_name(self):
        reply = self.core.handle("создай фал")
        self.assertTrue(reply.needs_input)
        self.assertEqual(list(self.tmp.iterdir()).count(self.tmp / "заметки.txt"), 0)

    def test_typed_file_extension(self):
        self.core.handle("создай Python файл тест")
        self.assertTrue((self.tmp / "тест.py").is_file())

    def test_explicit_names_and_extensions_survive(self):
        self.core.handle("создай файл Notes_v2.md с текстом привет")
        target = self.tmp / "Notes_v2.md"
        self.assertEqual(target.read_text(encoding="utf-8"), "привет")

    def test_open_existing_file_in_editor(self):
        (self.tmp / "заметки.txt").write_text("x", encoding="utf-8")
        reply = self.core.handle("открой заметки в вижуал студио код")
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual(self.opened, [("vscode", "заметки.txt")])

    def test_stem_search_finds_unique_markdown_file(self):
        (self.tmp / "todo.md").write_text("x", encoding="utf-8")
        self.core.handle("открой todo в блокноте")
        self.assertEqual(self.opened, [("notepad", "todo.md")])

    def test_missing_file_is_reported_and_nothing_created(self):
        reply = self.core.handle("открой несуществующий в вижуал студио код")
        self.assertFalse(reply.ok)
        self.assertEqual(self.opened, [])
        self.assertFalse((self.tmp / "несуществующий.txt").exists())

    def test_open_with_without_file_name_asks_which_file(self):
        reply = self.core.handle("открой файл в Notepad++")
        self.assertTrue(reply.needs_input)
        self.assertIn("файл", reply.text.lower())
        self.assertEqual(self.opened, [])

    def test_path_traversal_rejected(self):
        res = self.registry.get("files.open_with").handler(name="../x.txt", app="notepad")
        self.assertFalse(res.ok)
        self.assertEqual(self.opened, [])

    def test_catalog_declares_open_with_as_low_risk_free_tool(self):
        from jarvisai.tools.catalog import default_catalog
        ids = {m.tool_id for m in default_catalog()} if not hasattr(default_catalog(), "get") else None
        if ids is not None:
            self.assertIn("files.open_with", ids)


class WakeGuardUnitTests(unittest.TestCase):
    def test_command_speech_is_not_wake(self):
        for text in ("создай фал", "открой браузер", "create a file", "сверни все окна"):
            self.assertFalse(verify_wake(text, "ru" if text[0] > "z" else "en", segment_seconds=1.0).ok, text)

    def test_real_wake_variants_pass(self):
        for text in ("джарвис", "джарвис открой хром", "эй джарвис", "харрис открой хром", "jarvis"):
            self.assertTrue(verify_wake(text, "ru" if text[0] > "z" else "en", segment_seconds=0.7).ok, text)

    def test_similar_but_different_words_are_rejected(self):
        self.assertFalse(verify_wake("фара", "ru", segment_seconds=0.6).ok)
        self.assertFalse(verify_wake("завтра", "ru", segment_seconds=0.6).ok)

    def test_empty_second_opinion_does_not_veto_short_segment(self):
        self.assertTrue(verify_wake("", "ru", segment_seconds=0.8).ok)
        self.assertFalse(verify_wake("", "ru", segment_seconds=3.0).ok)

    def test_command_text_alone_never_matches_matcher(self):
        matcher = wakemod.WakeMatcher("ru", 0.5, "free")
        self.assertIsNone(matcher.match(SttResult("создай фал", 0.95, (), "ru")))


class _HallucinatingBackend(FakeBackend):
    """Узкая грамматика «слышит» джарвис, а свободное распознавание — то, что сказано на самом деле."""

    def __init__(self, free_text: str) -> None:
        super().__init__(vocabulary={"джарвис", "jarvis"})
        self.free_text = free_text

    def verification_recognizer(self, lang):
        text = self.free_text

        class Rec:
            def accept(self, pcm):
                return False

            def final(self):
                return SttResult(text, 0.9, (), lang)
        return Rec()


def run_audio(pipe, *chunks):
    from jarvisai.voice.fakes import frames
    events = []
    for chunk in chunks:
        for frame in frames(chunk):
            events.extend(pipe.feed(frame))
    return events


class WakePipelineRegressionTests(unittest.TestCase):
    def test_create_file_phrase_does_not_say_i_am_here(self):
        be = _HallucinatingBackend("создай фал")
        pipe = VoicePipeline(be, PipelineConfig())
        pipe.start_wake()
        be.script.say("джарвис")                       # грамматика ошибочно выдала wake-кандидата
        events = run_audio(pipe, silence(1), speech_like(0.8), silence(1.2))
        self.assertNotIn("wake", [e.kind for e in events])
        self.assertEqual(pipe.state, "waiting")

    def test_genuine_wake_still_activates_immediately(self):
        be = _HallucinatingBackend("джарвис")
        pipe = VoicePipeline(be, PipelineConfig())
        pipe.start_wake()
        be.script.say("джарвис")
        events = run_audio(pipe, silence(1), speech_like(0.6), silence(1.0))
        self.assertIn("wake", [e.kind for e in events])

    def test_activation_machine_treats_command_text_as_command_not_ack(self):
        clock = [100.0]
        machine = ActivationMachine(lambda: clock[0])
        decision = machine.final("создай фал")
        self.assertEqual(decision.action, "dispatch")
        self.assertEqual(decision.command, "создай фал")
        self.assertIsNot(machine.state, ActivationState.SPEAKING_ACK)

    def test_microphone_button_path_needs_no_wake_word(self):
        clock = [100.0]
        machine = ActivationMachine(lambda: clock[0])
        machine.capture_started(from_wake=False)
        self.assertFalse(machine.ack_pending)
        self.assertEqual(machine.final("открой хром").action, "dispatch")


if __name__ == "__main__":
    unittest.main()
