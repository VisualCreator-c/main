import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from jarvisai.chat.file_attachments import file_path, save_file_copy, stage_file, with_file_context


class FileAttachmentTests(unittest.TestCase):
    def test_zip_content_is_previewed_without_unpacking_and_original_stays_available(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "Notes.zip"
            with zipfile.ZipFile(source, "w") as archive:
                archive.writestr("../readme.md", "Краткая заметка")
            payload = source.read_bytes()
            attachment = stage_file(root / "files", str(source))
            source.unlink()
            self.assertEqual(attachment.kind, "archive")
            context = with_file_context("Что внутри?", (attachment,))
            self.assertIn("Краткая заметка", context)
            self.assertIn("Notes.zip", context)
            self.assertFalse((root / "readme.md").exists())
            saved = root / "copy.zip"
            save_file_copy(file_path(root / "files", attachment.key), saved)
            self.assertEqual(saved.read_bytes(), payload)

    def test_opaque_and_seven_zip_files_preserve_original_bytes(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            for filename, payload in [("document.unknown", b"\0\xff\xfe"), ("formatted.7z", b"7z\0\x12\xaa")]:
                source = root / filename
                source.write_bytes(payload)
                with patch("jarvisai.chat.file_attachments._seven_zip_preview", return_value=("", False)):
                    attachment = stage_file(root / "files", str(source))
                self.assertEqual((attachment.kind, attachment.preview), ("binary", ""))
                self.assertEqual(file_path(root / "files", attachment.key).read_bytes(), payload)
