import logging
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from jarvisai import diagnostics
from jarvisai.chat.local_models import LocalModelManager
from jarvisai.context_testing.hardware import HardwareInfo


class DiagnosticPrivacyTests(unittest.TestCase):
    def test_export_is_bounded_and_drops_free_text(self):
        events = diagnostics.DiagnosticEvents()
        secret = "JARVIS1.xxxxx; PRIVATE CHAT TEXT; CLIPBOARD CONTENT"
        for number in range(1000):
            events.handle(logging.LogRecord("jarvisai.voice.worker", logging.ERROR, "/user/name", number,
                                            "%s", (secret,), None))
        with TemporaryDirectory() as tmp, patch.object(diagnostics, "events", events), patch.object(
                diagnostics.HardwareDetector, "detect", return_value=HardwareInfo(1000, 500)):
            folder = Path(tmp)
            manager = LocalModelManager(folder/"models")
            path = diagnostics.write_report(folder, {"mic": diagnostics.device_name(secret)}, manager)
            self.assertLess(path.stat().st_size, 128 * 1024)
            with ZipFile(path) as z:
                data = b"".join(z.read(k) for k in z.namelist())
                for marker in (b"JARVIS1", b"PRIVATE CHAT", b"CLIPBOARD", b"/user/name"):
                    self.assertNotIn(marker, data)
            self.assertEqual(len(events.snapshot()), 512)
