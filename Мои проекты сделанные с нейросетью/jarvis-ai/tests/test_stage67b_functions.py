from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import default_nlu
from jarvisai.chat.local_models import LocalModelError, LocalModelManager
from jarvisai.core.types import ToolResult
from jarvisai.entitlements.service import EntitlementService
from jarvisai.licensing.model import LicenseState
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import PathPolicy
from jarvisai.storage.history import HistoryStore
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import ToolRegistry
from jarvisai.tools.text_files import MAX_BYTES, read_file, write_file
from jarvisai.tools.timers import TimerService
from jarvisai.workflows.limits import quota_worsens, validate_workflow_lines


class FreeCommandsTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.timers = TimerService(lambda: self.now)
        self.history = HistoryStore()
        self.addCleanup(self.history.close)
        self.clipboard = Mock()
        reg = ToolRegistry()
        self.gate = EntitlementService(default_catalog(), SimpleNamespace(status=lambda: SimpleNamespace(
            plan=Tier.FREE, state=LicenseState.FREE)))
        register_builtin(reg, timers=self.timers, jarvis_ui=self.clipboard)
        self.core = JarvisCore(reg, lambda _: None, assistant_tier=lambda: Tier.FREE,
                              gate=self.gate.gate, history=self.history)

    def test_timer_lifecycle_using_actual_monotonic_deadlines(self):
        self.assertTrue(self.core.handle("таймер на 1 час 30 минут под названием чай").ok)
        self.assertTrue(self.core.handle("set a timer for 20 seconds named oven").ok)
        self.assertTrue(self.core.handle("отмени таймер").needs_input)
        self.assertTrue(self.core.handle("чай").ok)
        self.now = 16.2
        self.assertEqual(self.timers.inspect("oven").data["seconds"], 4)
        self.now = 20
        self.assertEqual([item.name for item in self.timers.expired()], ["oven"])
        self.assertEqual(self.timers.expired(), ())
        self.assertFalse(self.core.handle("cancel the timer").ok)

    def test_invalid_timer_durations_do_not_start(self):
        for phrase in ("таймер 0 секунд", "таймер -5 минут", "таймер на 9 суток", "таймер на 200 часов"):
            with self.subTest(phrase=phrase):
                self.assertEqual(self.core.handle(phrase).results[-1].error_code, "timer_invalid")
        self.assertFalse(self.timers.inspect().ok)

    def test_clipboard_payload_stays_out_of_context_actions_and_spoken_reply(self):
        private = "SECRET Пункт 1\nи второй   "
        self.clipboard.return_value = ToolResult.success("clipboard_written")
        with self.assertLogs("jarvisai", level="INFO") as logs:
            result = self.core.handle("скопируй в буфер: " + private)
            self.assertTrue(result.ok)
            self.clipboard.assert_called_once_with("clipboard_set", private)
            self.clipboard.return_value = ToolResult.success("clipboard_read", chars=len(private),
                                                             private_preview=private)
            reply = self.core.handle("what's in the clipboard")
        self.assertNotIn("SECRET", "\n".join(logs.output))
        self.assertTrue(reply.ok)
        self.assertEqual(reply.private_preview, private)
        self.assertNotIn("SECRET", reply.text)
        self.assertNotIn("SECRET", str(self.history.recent_actions()))
        stored = self.history._db.execute("SELECT text FROM core_entries").fetchall()
        self.assertNotIn("SECRET", repr(stored))

    def test_nlu_preserves_clipboard_and_windows_file_command_arguments(self):
        nlu = default_nlu()
        path = r"C:\Users\Иван\Documents\Мой проект\Заметки.txt"
        item, = nlu.parse(f'запиши в файл "{path}" текст: Строка 1\nСтрока 2')
        self.assertEqual((item.name, item.slots), ("files.write_file", {"path": path,
                          "content": "Строка 1\nСтрока 2"}))
        self.assertEqual(nlu.parse("set a timer for one hour and ten minutes")[0].slots["seconds"], 4200)

    def test_long_windows_path_and_downgrade_do_not_truncate(self):
        command = ("открой файл " + "C:\\Users\\Иван\\Documents\\" +
                   "Рабочие документы\\" * 7 + "Материалы.txt")
        validate_workflow_lines([command], Tier.PRO)
        existing = "я" * 200
        self.assertFalse(quota_worsens(existing, existing[:-1], 15, 180))
        self.assertTrue(quota_worsens(existing, existing + "я", 15, 180))


class TextFilesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.user = self.root / "users"
        self.user.mkdir()
        self.system = self.user / "protected"
        self.system.mkdir()
        self.policy = PathPolicy(protected=[self.system], user_roots=[self.user])

    def read(self, name):
        return read_file(str(self.user / name), (self.user,), self.policy)

    def write(self, name, content):
        return write_file(str(self.user / name), content, (self.user,), self.policy)

    def test_verified_new_file_and_no_overwrite(self):
        self.assertTrue(self.write("note.txt", "Сохрани меня\n").ok)
        self.assertEqual(self.read("note.txt").data["private_preview"], "Сохрани меня\n")
        self.assertEqual(self.write("note.txt", "Overwrite").error_code, "file_exists")
        self.assertEqual((self.user / "note.txt").read_text(encoding="utf-8"), "Сохрани меня\n")

    def test_encoding_and_boundary_checks(self):
        (self.user / "old.txt").write_bytes("Русский текст".encode("cp1251"))
        self.assertEqual(self.read("old.txt").data["private_preview"], "Русский текст")
        (self.user / "large.txt").write_bytes(b"a" * (MAX_BYTES + 1))
        self.assertEqual(self.read("large.txt").error_code, "file_too_large")
        (self.user / "binary.txt").write_bytes(b"A\x01\x00B")
        self.assertEqual(self.read("binary.txt").error_code, "file_not_text")
        self.assertEqual(self.write("../escape.txt", "data").error_code, "file_path_invalid")
        self.assertEqual(self.write("protected/no.txt", "data").error_code, "file_path_denied")
        self.assertEqual(write_file(str(self.root / "out.txt"), "data", (self.user,), self.policy).error_code,
                         "file_path_denied")

    def test_link_to_outside_cannot_be_used_for_read_or_write(self):
        external = self.root / "elsewhere"
        external.mkdir()
        (external / "secret.txt").write_text("outside")
        try:
            (self.user / "link").symlink_to(external, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertEqual(self.read("link/secret.txt").error_code, "file_path_denied")
        self.assertEqual(self.write("link/new.txt", "data").error_code, "file_path_denied")
        self.assertFalse((external / "new.txt").exists())


def gguf_fixture():
    def string(value):
        raw = value.encode()
        return struct.pack("<Q", len(raw)) + raw

    return (b"GGUF" + struct.pack("<IQQ", 3, 1, 2) +
            string("general.architecture") + struct.pack("<I", 8) + string("llama") +
            string("llama.context_length") + struct.pack("<II", 4, 4096))


class CustomModelTests(unittest.TestCase):
    def test_link_metadata_and_missing_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "My Model.gguf"
            path.write_bytes(gguf_fixture())
            manager = LocalModelManager(Path(root) / "managed", Tier.FREE)
            self.assertEqual(manager.link_custom_model(str(path)), str(path.resolve()))
            row = next(item for item in manager.catalog() if item["id"] == "custom-gguf")
            self.assertEqual((row["architecture"], row["context_ceiling"], row["installed"]), ("llama", 4096, True))
            self.assertEqual(manager.model_path("custom-gguf"), path.resolve())
            path.rename(path.with_suffix(".moved"))
            row = next(item for item in manager.catalog() if item["id"] == "custom-gguf")
            self.assertEqual(row["state"], "missing")
            self.assertFalse(row["installed"])

    def test_invalid_model_does_not_replace_link_and_detach_keeps_original(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "good.gguf"
            path.write_bytes(gguf_fixture())
            broken = Path(root) / "broken.gguf"
            broken.write_bytes(b"not a model")
            manager = LocalModelManager(Path(root) / "managed", Tier.PRO, custom_model_path=str(path))
            with self.assertRaises(LocalModelError):
                manager.link_custom_model(str(broken))
            self.assertEqual(manager.model_path("custom-gguf"), path)
            manager.delete_model("custom-gguf")
            self.assertTrue(path.is_file())
            self.assertNotIn("custom-gguf", [item["id"] for item in manager.catalog()])
