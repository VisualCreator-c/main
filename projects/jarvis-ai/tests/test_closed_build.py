import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from jarvisai.settings.paths import app_data_dir, resource_path
from jarvisai.voice.client import worker_command

guard = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/check_test_package.py"))


class ClosedBuildTests(unittest.TestCase):
    def test_signing_material_and_preview_tokens_rejected(self):
        for entry in ("assets/UI_preview_KEYS.json", "keys/test.private.pem", "tools/license_tool.py",
                      "jarvisai.licensing.dev_issuer", "jarvisai.licensing.issuer",
                      "keys/dev-ui-preview-2026.pub.json"):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                guard["check_names"]([entry])
        guard["check_names"](["jarvisai/licensing/public_keys/closed-test.pub.json"])

    def test_frozen_worker_and_user_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            data, bundle = Path(tmp)/"profile", Path(tmp)/"install"
            with patch.object(sys, "frozen", True, create=True), patch.object(sys, "_MEIPASS", str(bundle), create=True), patch.dict("os.environ", JARVISAI_HOME=str(data)):
                self.assertEqual(resource_path("models/vosk"), bundle/"models/vosk")
                self.assertEqual(app_data_dir(), data)
                self.assertEqual(worker_command(), [sys.executable, "--worker", "voice"])

    def test_model_fit_on_reference_machines(self):
        from jarvisai.context_testing.hardware import HardwareInfo, GpuInfo
        from jarvisai.models.suitability import MachineProfile, suitability, GIB
        for ram, vram, model, size, disk, expected in (
            (8, 0, "jarvis-nano", 1, 20, "recommended"),
            (8, 0, "jarvis-pro", 4, 20, "discouraged"),
            (16, 6, "jarvis-pro", 4, 20, "recommended"),
            (16, 6, "jarvis-ultra", 5, 20, "slow"),
            (32, 12, "jarvis-ultra", 5, 20, "recommended"),
            (32, 12, "jarvis-lite", 2, 1, "impossible"),
        ):
            with self.subTest(ram=ram, vram=vram, model=model, disk=disk):
                gpu = (GpuInfo("GPU", "nvidia", vram*GIB, vram*GIB, "test"),) if vram else ()
                machine = MachineProfile(HardwareInfo(ram*GIB, (ram-2)*GIB, gpu), disk*GIB)
                self.assertEqual(suitability(machine, model, size*GIB), expected)
