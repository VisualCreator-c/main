from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import NLU
from jarvisai.agent.planner import Planner
from jarvisai.core.types import Risk
from jarvisai.security.policy import Channel, PathPolicy
from jarvisai.storage.history import HistoryStore, redact_args
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import ToolRegistry


class FileCreationNluTests(unittest.TestCase):
    def setUp(self):
        self.nlu = NLU()

    def test_russian_create_empty_file(self):
        intent = self.nlu.parse_clause("создай файл notes.txt")
        self.assertEqual(intent.name, "files.create_file")
        self.assertEqual(intent.slots, {"content": "", "location": "working", "file_name": "notes.txt"})

    def test_russian_file_body_preserves_multiple_lines(self):
        utterance = '''создай файл main.py с таким текстом:
print("Hello")
print(2 + 2)'''
        intent = self.nlu.parse(utterance)[0]
        self.assertEqual(intent.name, "files.create_file")
        self.assertEqual(intent.slots["file_name"], "main.py")
        self.assertEqual(intent.slots["content"], 'print("Hello")\nprint(2 + 2)')

    def test_file_body_preserves_first_line_indentation(self):
        utterance = '''создай файл app.py с содержимым:
    def main():
        print('ok')'''
        intent = self.nlu.parse(utterance)[0]
        self.assertEqual(intent.slots["content"], "    def main():\n        print('ok')")

    def test_working_folder_destination_alias(self):
        intent = self.nlu.parse_clause("создай файл local.txt в текущей папке")
        self.assertEqual(intent.slots["file_name"], "local.txt")
        self.assertEqual(intent.slots["location"], "working")

    def test_named_user_folder_destination(self):
        intent = self.nlu.parse_clause("создай файл note.txt в папке Документы")
        self.assertEqual(intent.slots["file_name"], "note.txt")
        self.assertEqual(intent.slots["location"], "documents")

    def test_file_body_keeps_final_newline(self):
        utterance = 'создай файл script.py с содержимым:\nprint("ok")\n'
        intent = self.nlu.parse(utterance)[0]
        self.assertEqual(intent.slots["content"], 'print("ok")\n')

    def test_create_file_command_with_wake_word_prefix(self):
        intent = self.nlu.parse("Джарвис, создай файл wake-note.txt")[0]
        self.assertEqual(intent.name, "files.create_file")
        self.assertEqual(intent.slots["file_name"], "wake-note.txt")

    def test_russian_add_text_to_file_phrase(self):
        intent = self.nlu.parse_clause("создай файл todo.txt и добавь туда хлеб, молоко")
        self.assertEqual(intent.name, "files.create_file")
        self.assertEqual(intent.slots["file_name"], "todo.txt")
        self.assertEqual(intent.slots["content"], "хлеб, молоко")

    def test_russian_create_file_with_content_and_location(self):
        intent = self.nlu.parse_clause('создай текстовый файл "отчёт.md" в документах с содержимым Привет, мир!')
        self.assertEqual(intent.name, "files.create_file")
        self.assertEqual(intent.slots["file_name"], "отчёт.md")
        self.assertEqual(intent.slots["location"], "documents")
        self.assertEqual(intent.slots["content"], "Привет, мир!")

    def test_english_create_file_with_content(self):
        intent = self.nlu.parse_clause('create a new file "hello.py" with content print("hello") on the desktop')
        self.assertEqual(intent.name, "files.create_file")
        self.assertEqual(intent.slots["file_name"], "hello.py")
        self.assertEqual(intent.slots["content"], 'print("hello")')
        self.assertEqual(intent.slots["location"], "desktop")

    def test_documents_dot_txt_is_not_misread_as_location(self):
        intent = self.nlu.parse_clause("создай файл documents.txt")
        self.assertEqual(intent.slots["file_name"], "documents.txt")
        self.assertEqual(intent.slots["location"], "working")

    def test_missing_name_requests_clarification(self):
        intent = self.nlu.parse_clause("создай файл на рабочем столе")
        self.assertEqual(intent.name, "files.create_file")
        self.assertNotIn("file_name", intent.slots)
        planned = Planner(ToolRegistry()).plan(intent)
        self.assertEqual(getattr(planned, "slot", None), "file_name")


class FileCreationToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "Desktop").mkdir()
        (self.tmp / "Documents").mkdir()
        self.policy = PathPolicy(protected=[self.tmp / "Protected"], user_roots=[self.tmp])
        self.registry = ToolRegistry()
        register_builtin(self.registry, home=self.tmp, policy=self.policy)
        self.core = JarvisCore(self.registry, lambda _request: Channel.UI)

    def test_create_file_from_core_with_utf8_content(self):
        reply = self.core.handle("создай файл заметка.txt с текстом Привет, мир!")
        target = self.tmp / "заметка.txt"
        self.assertTrue(reply.ok, reply.text)
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_text(encoding="utf-8"), "Привет, мир!")
        self.assertIn("заметка.txt", reply.text)

    def test_create_file_from_core_with_wake_word_prefix(self):
        reply = self.core.handle("Джарвис, создай файл wake.txt")
        target = self.tmp / "wake.txt"
        self.assertTrue(reply.ok, reply.text)
        self.assertTrue(target.is_file())

    def test_create_file_from_core_preserves_multiline_source(self):
        body = 'print("hello")\nprint(2 + 2)\n'
        reply = self.core.handle("создай файл script.py с таким текстом:\n" + body)
        target = self.tmp / "script.py"
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual(target.read_text(encoding="utf-8"), body)

    def test_create_empty_file_on_desktop(self):
        reply = self.core.handle("создай файл пустой.txt на рабочем столе")
        target = self.tmp / "Desktop" / "пустой.txt"
        self.assertTrue(reply.ok, reply.text)
        self.assertTrue(target.is_file())
        self.assertEqual(target.read_bytes(), b"")

    def test_create_file_on_documents_with_exact_content(self):
        reply = self.core.handle("создай файл notes.md в документах с содержимым Первая строка\nВторая строка")
        target = self.tmp / "Documents" / "notes.md"
        self.assertTrue(reply.ok, reply.text)
        self.assertEqual(target.read_text(encoding="utf-8"), "Первая строка\nВторая строка")

    def test_existing_file_is_never_overwritten(self):
        target = self.tmp / "existing.txt"
        target.write_text("original", encoding="utf-8")
        result = self.registry.get("files.create_file").handler(name="existing.txt", content="replacement")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "exists")
        self.assertEqual(target.read_text(encoding="utf-8"), "original")

    def test_existing_symlink_is_never_followed_or_overwritten(self):
        original = self.tmp / "original.txt"
        original.write_text("preserve", encoding="utf-8")
        link = self.tmp / "alias.txt"
        try:
            link.symlink_to(original)
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation is unavailable on this platform")
        result = self.registry.get("files.create_file").handler(name="alias.txt", content="replace")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "exists")
        self.assertTrue(link.is_symlink())
        self.assertEqual(original.read_text(encoding="utf-8"), "preserve")

    def test_traversal_and_windows_invalid_names_are_rejected(self):
        handler = self.registry.get("files.create_file").handler
        for name in ("../escape.txt", "..\\escape.txt", "a/b.txt", "CON.txt", "bad?.txt", ""):
            with self.subTest(name=name):
                result = handler(name=name, content="x")
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, "invalid_args")
        self.assertFalse((self.tmp.parent / "escape.txt").exists())

    def test_content_size_is_limited_by_utf8_bytes(self):
        handler = self.registry.get("files.create_file").handler
        result = handler(name="large.txt", content="x" * (512 * 1024 + 1))
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_args")
        # Multi-byte text is limited by its encoded size, not just Python character count.
        result = handler(name="unicode-large.txt", content="я" * (512 * 1024))
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_args")
        self.assertFalse((self.tmp / "large.txt").exists())
        self.assertFalse((self.tmp / "unicode-large.txt").exists())

    def test_binary_document_and_media_extensions_are_rejected(self):
        handler = self.registry.get("files.create_file").handler
        for filename in ("report.pdf", "document.docx", "image.png", "archive.zip", "program.exe"):
            with self.subTest(filename=filename):
                result = handler(name=filename, content="plain text")
                self.assertFalse(result.ok)
                self.assertEqual(result.error_code, "not_supported")
                self.assertFalse((self.tmp / filename).exists())

    def test_null_bytes_are_rejected(self):
        result = self.registry.get("files.create_file").handler(name="bad.txt", content="hello\x00world")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "invalid_args")

    def test_protected_destination_is_denied(self):
        protected_home = self.tmp / "Protected"
        protected_home.mkdir()
        registry = ToolRegistry()
        register_builtin(registry, home=self.tmp, working_directory=protected_home,
                         policy=PathPolicy(protected=[protected_home], user_roots=[self.tmp]))
        denied = registry.get("files.create_file").handler(
            name="blocked.txt", content="no", location="working")
        self.assertFalse(denied.ok)
        self.assertEqual(denied.error_code, "denied")
        self.assertFalse((protected_home / "blocked.txt").exists())

    def test_custom_working_directory_requires_confirmation(self):
        external = self.tmp.parent / (self.tmp.name + "_external")
        external.mkdir(exist_ok=True)
        registry = ToolRegistry()
        register_builtin(registry, home=self.tmp, working_directory=external,
                         policy=PathPolicy(protected=[], user_roots=[self.tmp]))
        spec = registry.get("files.create_file")
        risk = spec.effective_risk({"name": "external.txt", "content": "x", "location": "working"})
        self.assertEqual(risk, Risk.CONFIRM)

    def test_registry_catalog_audit_contains_implemented_file_creation(self):
        manifest = default_catalog().get("files.create_file")
        self.assertIsNotNone(manifest)
        self.assertEqual(manifest.min_plan.value, "free")
        self.assertIn("files.write", {permission.value for permission in manifest.permissions})
        self.assertEqual(default_catalog().audit(self.registry), [])

    def test_action_history_redacts_file_content(self):
        self.assertEqual(redact_args("files.create_file", {"name": "a.txt", "content": "private text"}),
                         {"name": "a.txt", "content": "<12 симв.>"})
        history = HistoryStore()
        try:
            core = JarvisCore(self.registry, lambda _request: Channel.UI, history=history)
            reply = core.handle("создай файл privacy.txt с текстом PRIVATE_CONTENT_123")
            self.assertTrue(reply.ok, reply.text)
            actions = history.recent_actions()
            self.assertEqual(len(actions), 1)
            self.assertEqual(actions[0]["tool"], "files.create_file")
            logged_args = json.loads(actions[0]["args"])
            self.assertEqual(logged_args["content"], "<19 симв.>")
            self.assertNotIn("PRIVATE_CONTENT_123", actions[0]["args"])
        finally:
            history.close()


if __name__ == "__main__":
    unittest.main()
