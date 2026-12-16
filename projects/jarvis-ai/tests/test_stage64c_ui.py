"""Stage 6.4C UI tests.

* Static / stub tests run everywhere (they use tests/fake_qt.py when PySide6 is missing: they verify OUR code,
  not Qt behaviour).
* The `RealQt*` classes need PySide6 and are SKIPPED otherwise (unittest reports them as skipped).
"""
from __future__ import annotations

import ast
import importlib.util
import os
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path


def _real_qt_available() -> bool:
    mod = sys.modules.get("PySide6")
    if mod is not None:                       # already loaded: real Qt or another test module's stub
        return not getattr(mod, "_JARVIS_FAKE", False)
    try:
        return importlib.util.find_spec("PySide6") is not None
    except (ImportError, ValueError):
        return False


REAL_QT = _real_qt_available()
_installed_stub = False


def setUpModule():
    """The Qt stub is installed here (not at import) so it cannot confuse Qt detection in sibling modules."""
    global _installed_stub
    if REAL_QT:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    elif "PySide6" not in sys.modules:
        from tests import fake_qt
        fake_qt.install()
        _installed_stub = True


def tearDownModule():
    if _installed_stub:
        for name in [n for n in sys.modules if n == "PySide6" or n.startswith("PySide6.")
                     or n.startswith("jarvisai.ui")]:
            del sys.modules[name]


from jarvisai.i18n.strings import EN, RU  # noqa: E402

SRC = Path(__file__).resolve().parents[1] / "src" / "jarvisai"
CHAT_PAGE = SRC / "ui" / "pages" / "chat_page.py"
CARD_FILE = SRC / "ui" / "pages" / "exec_card.py"
FORBIDDEN_LABELS = ("выполнить python", "run python", "запустить код", "run code", "execute", "подтвердить запуск",
                    "confirm run", "запустить", "выполнить")


def _calls(tree: ast.AST, name: str):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if (isinstance(f, ast.Name) and f.id == name) or (isinstance(f, ast.Attribute) and f.attr == name):
                yield node


class StaticUiTests(unittest.TestCase):
    """Source-level guarantees (AST), valid with or without Qt."""

    def setUp(self):
        self.src = CHAT_PAGE.read_text(encoding="utf-8")
        self.tree = ast.parse(self.src)

    def test_composer_has_send_and_dictation_without_execution_buttons(self):
        added = []
        for call in _calls(self.tree, "addWidget"):
            if isinstance(call.func.value, ast.Name) and call.func.value.id == "composer_layout":
                added.append(ast.unparse(call.args[0]))
        self.assertEqual(added, ["self._input", "self._mic_button", "self._send_button"])

    def test_no_run_or_confirm_buttons_in_the_page(self):
        for forbidden in ("_run_button", "run_python", "run_block", "_confirm_button", "_approve", "_execute_button",
                          "RestrictedPythonRunner", "_run_editor_code"):
            self.assertNotIn(forbidden, self.src)
        buttons = [ast.unparse(n.targets[0]) for n in ast.walk(self.tree)
                   if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                   and ast.unparse(n.value.func) == "QPushButton"]
        self.assertEqual(sorted(buttons), sorted(["self._new_thread", "self._mic_button", "self._send_button", "self._clear_button", "self._download_button",
                                                  "self._delete_button", "self._refresh_button"]))

    def test_send_button_label_is_exactly_send(self):
        self.assertEqual(RU["llm_chat.send"], "Отправить")
        self.assertEqual(EN["llm_chat.send"], "Send")

    def test_no_execution_wording_on_any_chat_button_string(self):
        keys = [k for k in RU if k.startswith(("llm_chat.", "chat.", "card."))]
        for table in (RU, EN):
            for key in keys:
                if key.endswith((".send", ".copy", "download_model", "delete_model", "refresh_models", "clear")) or \
                        ".button" in key:
                    for bad in FORBIDDEN_LABELS:
                        self.assertNotIn(bad, table[key].lower(), (key, table[key]))
        for table in (RU, EN):
            for stale in ("chat.run_python", "chat.run_block", "chat.run_confirm.title", "chat.run_confirm.body"):
                self.assertNotIn(stale, table)

    def test_card_widget_only_control_is_copy(self):
        tree = ast.parse(CARD_FILE.read_text(encoding="utf-8"))
        buttons = [ast.unparse(n.targets[0]) for n in ast.walk(tree)
                   if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                   and ast.unparse(n.value.func) == "QPushButton"]
        self.assertEqual(buttons, ["self._copy"])
        names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        names |= {ast.unparse(t) for n in ast.walk(tree) if isinstance(n, ast.Assign) for t in n.targets}
        for name in names:
            for word in ("approve", "confirm", "run_button", "execute", "reject"):
                self.assertNotIn(word, name.lower())
        clicked = [ast.unparse(c.args[0]) for c in _calls(tree, "connect")
                   if isinstance(c.func.value, ast.Attribute) and c.func.value.attr == "clicked"]
        self.assertEqual(clicked, ["self._copy_code"])

    def test_composer_uses_enter_to_send_rule(self):
        from jarvisai.ui.pages.chat_page import should_submit
        self.assertTrue(should_submit(True, False))        # Enter
        self.assertFalse(should_submit(True, True))        # Shift+Enter -> newline
        self.assertFalse(should_submit(False, False))      # any other key
        self.assertIn("submit_requested", self.src)

    def test_worker_never_calls_the_engine_directly(self):
        # the Qt page only talks to the controller; it never issues approvals or starts engine runs itself
        for forbidden in (".approvals", "engine.start", "engine.execute", "ExecutionRequest("):
            self.assertNotIn(forbidden, self.src)

    def test_callbacks_are_guarded_against_destroyed_widgets(self):
        self.assertIn("self._closed", self.src)
        self.assertGreaterEqual(self.src.count("except RuntimeError"), 3)


@unittest.skipIf(REAL_QT, "stub construction smoke is only for environments without PySide6")
class StubConstructionTests(unittest.TestCase):
    """Runs the page's constructor and helpers on the Stub Qt: catches NameError/TypeError in OUR code only."""

    def test_page_constructs_and_shuts_down(self):
        from jarvisai.settings.schema import ChatSettings
        from jarvisai.ui.pages.chat_page import ChatPage
        from jarvisai.ui.qt_i18n import QtTranslator
        page = ChatPage(QtTranslator("ru"), ChatSettings(), Path(tempfile.mkdtemp()) / "code_workspace")
        self.assertIsNone(page.controller.engine)
        page.shutdown()


# ------------------------------------------------------------------------------ real Qt (skipped without PySide6)
@unittest.skipUnless(REAL_QT, "PySide6 is not installed: real-Qt tests skipped (NOT verified in this environment)")
class RealQtChatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make_page(self, plan=None):
        from jarvisai.chat.code_flow.setup import build_execution_engine
        from jarvisai.licensing.tiers import Tier
        from jarvisai.settings.schema import ChatSettings
        from jarvisai.storage.history import HistoryStore
        from jarvisai.ui.pages.chat_page import ChatPage
        from jarvisai.ui.qt_i18n import QtTranslator
        from tests.exec_helpers import entitlements
        data = Path(tempfile.mkdtemp())
        page = ChatPage(QtTranslator("ru"), ChatSettings(), data / "code_workspace", tier=plan or Tier.PRO)
        page.set_execution_engine(build_execution_engine(entitlements(plan or Tier.PRO), data))
        history = HistoryStore(data / "history.db")
        page.set_history_store(history)
        self.addCleanup(history.close)
        self.addCleanup(page.shutdown)
        self.pump(lambda: not page._busy)
        return page, history

    def test_named_threads_keep_context_drafts_and_history_separate(self):
        from unittest.mock import patch
        from jarvisai.licensing.tiers import Tier
        from jarvisai.ui.pages.chat_page import QInputDialog

        page, history = self.make_page()
        page._append_message("user", "a" * 2048)
        initial = page._context_bar.value()
        self.assertGreater(initial, 0)
        page._input.setPlainText("draft")
        with patch.object(QInputDialog, "getText", return_value=("Project", True)):
            page._new_thread.click()
        second = history.current_chat_id
        self.assertNotEqual(second, 1)
        self.assertEqual(page._context_bar.value(), 0)
        page._append_message("assistant", "b" * 500)
        self.assertGreater(page._context_bar.value(), 0)
        history.clear_chat_messages()
        page.clear_messages()
        page.set_tier(Tier.FREE)
        self.assertEqual(history.current_chat_id, 1)
        self.assertTrue(page._threads.isHidden())
        self.assertEqual(page._input.toPlainText(), "draft")
        self.assertEqual(page._context_bar.value(), initial)
        self.assertEqual(history.chat_message_count(), 1)
        self.assertIn((second, "Project"), history.list_chat_threads())

    def pump(self, cond, timeout=20.0):
        end = time.time() + timeout
        while time.time() < end:
            self.app.processEvents()
            if cond():
                return True
            time.sleep(0.02)
        self.fail("condition not reached while pumping the Qt event loop")

    def send(self, page, text):
        page._input.setPlainText(text)
        page._send_button.click()
        self.pump(lambda: not page._busy)

    def test_exactly_one_send_button_in_composer_and_no_run_buttons(self):
        from PySide6.QtWidgets import QPushButton
        page, _ = self.make_page()
        texts = [b.text() for b in page.findChildren(QPushButton)]
        self.assertEqual(texts.count("Отправить"), 1)
        lowered = " ".join(texts).lower()
        for bad in ("выполнить python", "запустить код", "run code", "подтвердить"):
            self.assertNotIn(bad, lowered)

    def test_dictation_keeps_draft_and_waits_for_send(self):
        page, _ = self.make_page()
        page._input.setPlainText("My draft:")
        page._toggle_dictation()
        self.assertFalse(page._send_button.isEnabled())
        page.receive_dictation("explain Python")
        self.assertEqual(page._input.toPlainText(), "My draft: explain Python")
        self.assertFalse(page._dictating)
        self.assertTrue(page._send_button.isEnabled())
        self.assertEqual(len(page._log), 0)

    def test_dictation_to_llm_route_on_free_pro_max_in_ru_and_en(self):
        from jarvisai.licensing.tiers import Tier
        for tier, model in [(Tier.FREE, "jarvis-nano"), (Tier.PRO, "jarvis-lite"), (Tier.MAX, "jarvis-pro")]:
            page, _ = self.make_page(tier)
            self.assertEqual(page._manager.tier, tier)
            index = page._model.findData(model)
            self.assertGreaterEqual(index, 0)
            page._model.setCurrentIndex(index)
            for text in ("Объясни, почему небо голубое", "Explain why the sky is blue"):
                with self.subTest(tier=tier, text=text):
                    page.clear_messages()
                    page._input.setPlainText("Draft:")
                    page._toggle_dictation()
                    self.assertEqual(page._dictation_model, model)
                    page.receive_dictation(text)
                    full_text = "Draft: " + text
                    self.assertEqual(page._input.toPlainText(), full_text)
                    # Check both UI -> router and router -> LLM preparation without
                    # downloading weights or pretending to test real generation.
                    with mock.patch.object(page, "_start_worker") as start:
                        page._send_button.click()
                        self.assertEqual(start.call_args.args[0].text, full_text)
                    route = page.controller.route(full_text)
                    self.assertTrue(route.llm)
                    for row in page._catalog_rows:
                        row["installed"] = row["id"] == model
                    with mock.patch.object(page, "_start_worker") as start:
                        page._apply_route(route, full_text)
                        worker = start.call_args.args[0]
                        self.assertEqual(worker.kind, "chat")
                        self.assertEqual(worker.model, model)
                        self.assertEqual(worker.messages[-1]["content"], full_text)
                    page._end_thinking()
                    self.assertEqual(page._log.llm_messages()[-1]["content"], full_text)
                    page._set_busy(False)

    def test_dictation_timeout_is_visible_and_cancels_worker(self):
        page, _ = self.make_page()
        cancelled = []
        page.dictation_cancelled.connect(lambda: cancelled.append(True))
        page._input.setPlainText("Draft")
        page._toggle_dictation()
        page._dictation_timeout()
        self.assertEqual(cancelled, [True])
        self.assertFalse(page._dictating)
        self.assertIn("вовремя", page._status.text())
        self.assertEqual(page._input.toPlainText(), "Draft")
        self.assertEqual(page._voice_diagnostics.records[-1]["outcome"], "capture_timeout")
        page.receive_dictation("late speech")
        self.assertEqual(page._input.toPlainText(), "Draft")

    def test_dictation_diagnostics_follow_free_generation_failure(self):
        from jarvisai.licensing.tiers import Tier
        page, _ = self.make_page(Tier.FREE)
        for row in page._catalog_rows:
            row["installed"] = True
        page._toggle_dictation()
        page.show_dictation_progress("private text", .4)
        page.receive_dictation("Explain the sky")
        with mock.patch("jarvisai.ui.pages.chat_page._ChatWorker.start"):
            page._send_button.click()
            worker = next(w for w in page._workers if w.kind == "route")
            route = page.controller.route(worker.text)
            page._worker_result(worker, "route", {"ok": True, "value": route})
            chat = next(w for w in page._workers if w.kind == "chat")
            page._worker_result(chat, "chat", {"ok": False, "error_kind": "oom", "error": "test failure"})
        row = page._voice_diagnostics.records[-1]
        self.assertEqual(row["tier"], "free")
        self.assertEqual(row["model"], "jarvis-nano")
        self.assertEqual(row["stage"], "generation_failed")
        self.assertEqual(row["peak_level"], .4)
        stored = page._voice_diagnostics.path.read_text()
        self.assertNotIn("private text", stored)
        self.assertNotIn("Explain the sky", stored)
        self.assertNotIn("test failure", stored)

    def test_cancelled_dictation_ignores_late_result(self):
        page, _ = self.make_page()
        page._input.setPlainText("Keep this")
        page._toggle_dictation()
        page.cancel_dictation()
        page.receive_dictation("late result")
        self.assertEqual(page._input.toPlainText(), "Keep this")
        self.assertTrue(page._send_button.isEnabled())

    def test_dictation_error_keeps_draft_and_restores_controls(self):
        page, _ = self.make_page()
        page._input.setPlainText("Draft")
        page._toggle_dictation()
        page.receive_dictation("", "stt_missing")
        self.assertEqual(page._input.toPlainText(), "Draft")
        self.assertTrue(page._send_button.isEnabled())
        self.assertTrue(page._model.isEnabled())
        self.assertFalse(page._status.isHidden())

    def test_dictation_progress_and_reason_specific_message(self):
        page, _ = self.make_page()
        page._toggle_dictation()
        page.show_dictation_progress("", .25)
        self.assertIn("25%", page._status.text())
        page.show_dictation_progress("распознанные слова", -1)
        self.assertIn("распознанные слова", page._status.text())
        page.receive_dictation("", "no_speech")
        self.assertIn("уровень микрофона", page._status.text())
        self.assertTrue(page._mic_button.isEnabled())

    def test_enter_sends_and_shift_enter_adds_newline(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        page, _ = self.make_page()
        page._input.setPlainText("первая")
        page._input.moveCursor(page._input.textCursor().MoveOperation.End)
        QTest.keyClick(page._input, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(page._input.toPlainText(), "первая\n")
        page._input.setPlainText("```python\nprint(5)\n```")
        QTest.keyClick(page._input, Qt.Key.Key_Return)
        self.pump(lambda: len(page._card_widgets) == 1)
        self.assertEqual(page._input.toPlainText(), "")

    def test_confirmation_through_the_normal_input_runs_the_code_and_result_persists(self):
        page, history = self.make_page()
        self.send(page, "```python\nprint(6*7)\n```")
        card_id = next(iter(page._card_widgets))
        self.assertEqual(page._card_widgets[card_id].view.state, "awaiting_confirmation")
        self.send(page, "Да")
        self.pump(lambda: page._card_widgets[card_id].view.state == "success")
        self.assertIn("42", page._card_widgets[card_id].view.stdout)
        self.assertEqual(history.load_exec_cards()[0]["state"], "success")

    def test_unrelated_yes_does_not_create_or_run_anything(self):
        page, history = self.make_page()
        engine = page._controller.engine
        # A bare "да" with no pending execution is ordinary chat. Keep the test
        # independent from installed local models: _start_llm is the hand-off
        # boundary, while the model itself is outside this UI test's scope.
        with mock.patch.object(page, "_start_llm") as start_llm, \
                mock.patch.object(engine, "start", wraps=engine.start) as engine_start:
            self.send(page, "да")
            start_llm.assert_called_once_with(None)
            engine_start.assert_not_called()

        # Текущий интерфейс состояния чата: ConversationLog (то, что уйдёт модели) и сохранённая история.
        self.assertEqual(page._log.llm_messages()[-1], {"role": "user", "content": "да"})
        stored = history.recent_chat_messages(10)
        self.assertEqual([(r["role"], r["text"]) for r in stored][-1], ("user", "да"))
        self.assertEqual(page._card_widgets, {})
        self.assertEqual(history.exec_card_count(), 0)
        self.assertFalse(page._controller.is_running())

    def test_results_stay_after_page_is_hidden_and_shown(self):
        page, _ = self.make_page()
        self.send(page, "```python\nprint(1)\n```")
        self.send(page, "да")
        card_id = next(iter(page._card_widgets))
        self.pump(lambda: page._card_widgets[card_id].view.state == "success")
        page.hide()
        page.show()
        self.assertEqual(page._card_widgets[card_id].view.state, "success")


if __name__ == "__main__":
    unittest.main()
