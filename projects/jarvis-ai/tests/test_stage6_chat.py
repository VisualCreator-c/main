from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from jarvisai.chat.code_runner import RestrictedPythonRunner
from jarvisai.settings.schema import AppSettings, SettingsStore
from jarvisai.storage.history import HistoryStore


class RestrictedPythonRunnerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()) / "workspace"
        self.runner = RestrictedPythonRunner(self.root)

    def test_print_and_safe_standard_library(self):
        result = self.runner.run("import math\nprint(math.sqrt(144))")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.output.strip(), "12.0")

    def test_file_access_is_confined_to_workspace(self):
        result = self.runner.run('open("result.txt", "w").write("hello")\nprint(open("result.txt").read())')
        self.assertTrue(result.ok, result.error)
        self.assertEqual((self.root / "result.txt").read_text(encoding="utf-8"), "hello")
        escaped = self.runner.run('open("../outside.txt", "w").write("no")')
        self.assertFalse(escaped.ok)
        self.assertFalse((self.root.parent / "outside.txt").exists())

    def test_system_import_and_private_attribute_are_rejected(self):
        for code in ("import os", "print((1).__class__)", 'print("{0.__class__}".format(1))',
                     "from math import __loader__ as loader", "from string import Formatter"):
            with self.subTest(code=code):
                result = self.runner.run(code)
                self.assertFalse(result.ok)

    def test_timeout_terminates_child(self):
        result = self.runner.run("while True:\n    pass", timeout_s=1.0)
        self.assertFalse(result.ok)
        self.assertTrue(result.duration_limited)


class ChatHistoryAndSettingsTests(unittest.TestCase):
    def test_chat_messages_persist_and_clear(self):
        history = HistoryStore(Path(tempfile.mkdtemp()) / "history.db")
        history.add_chat_message("user", "hello")
        history.add_chat_message("assistant", "world")
        rows = history.recent_chat_messages()
        self.assertEqual([r["role"] for r in rows], ["user", "assistant"])
        self.assertEqual(history.chat_message_count(), 2)
        history.clear_chat_messages()
        self.assertEqual(history.chat_message_count(), 0)
        history.close()

    def test_jarvis_and_llm_chat_histories_are_isolated(self):
        history = HistoryStore(Path(tempfile.mkdtemp()) / "history.db")
        history.add_chat_message("user", "hello model")
        history.add_jarvis_chat_message("user", "open browser")
        history.add_jarvis_chat_message("assistant", "browser opened")
        self.assertEqual([r["text"] for r in history.recent_chat_messages()], ["hello model"])
        self.assertEqual([r["text"] for r in history.recent_jarvis_chat_messages()],
                         ["open browser", "browser opened"])
        history.clear_chat_messages()
        self.assertEqual(history.chat_message_count(), 0)
        self.assertEqual(history.jarvis_chat_message_count(), 2)
        history.clear_jarvis_chat_messages()
        self.assertEqual(history.jarvis_chat_message_count(), 0)
        history.close()

    def test_chat_settings_roundtrip(self):
        path = Path(tempfile.mkdtemp()) / "settings.json"
        store = SettingsStore(path)
        settings = AppSettings()
        settings.chat.model_id = "jarvis-lite"
        settings.chat.request_timeout = 90
        store.save(settings)
        loaded = store.load()
        self.assertEqual(loaded.chat.model_id, "jarvis-lite")
        self.assertEqual(loaded.chat.request_timeout, 90)

        settings.chat.model_id = "jarvis-pro"
        store.save(settings)
        self.assertEqual(store.load().chat.model_id, "jarvis-pro")

    def test_legacy_ollama_settings_are_ignored_and_default_to_nano(self):
        path = Path(tempfile.mkdtemp()) / "settings.json"
        path.write_text(
            '{"chat":{"ollama_url":"http://127.0.0.1:11434","ollama_model":"custom-model"}}',
            encoding="utf-8",
        )
        loaded = SettingsStore(path).load()
        self.assertEqual(loaded.chat.model_id, "jarvis-nano")
        self.assertFalse(hasattr(loaded.chat, "ollama_url"))


if __name__ == "__main__":
    unittest.main()
