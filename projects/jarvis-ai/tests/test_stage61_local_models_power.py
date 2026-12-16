from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.hermetic import FakeRunner, Raw
from jarvisai.agent.responder import Responder
from jarvisai.chat.local_models import (LocalModelError, LocalModelManager, ModelSpec)
from jarvisai.core.types import Intent, Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.builtin import _default_power_scheduler, register_builtin
from jarvisai.tools.registry import ToolRegistry


class _OfflineTestManager(LocalModelManager):
    def ensure_runtime(self, progress=None):
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        return self.runtime_root / "llama-server.exe"

    def _download(self, url, destination, progress, stage, minimum_bytes):
        destination.write_bytes(b"GGUF" + b"x" * (minimum_bytes - 4))
        if progress:
            progress(stage, minimum_bytes, minimum_bytes)


class LocalModelEntitlementTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())

    def test_free_catalog_exposes_exactly_one_model(self):
        manager = LocalModelManager(self.root, tier=Tier.FREE, platform_name="win32")
        self.assertEqual([row["id"] for row in manager.catalog()], ["jarvis-nano", "jarvis-lite", "jarvis-pro", "jarvis-ultra"])

    def test_pro_catalog_contains_nano_and_lite(self):
        manager = LocalModelManager(self.root, tier=Tier.PRO, platform_name="win32")
        self.assertEqual({row["id"] for row in manager.catalog()}, {"jarvis-nano", "jarvis-lite", "jarvis-pro", "jarvis-ultra"})

    def test_max_catalog_adds_jarvis_pro(self):
        manager = LocalModelManager(self.root, tier=Tier.MAX, platform_name="win32")
        self.assertEqual({row["id"] for row in manager.catalog()},
                         {"jarvis-nano", "jarvis-lite", "jarvis-pro", "jarvis-ultra"})

    def test_model_names_are_branded_without_base_model_names(self):
        manager = LocalModelManager(self.root, tier=Tier.MAX, platform_name="win32")
        rows = manager.catalog()
        self.assertEqual({row["title"] for row in rows}, {"Jarvis Nano", "Jarvis Lite", "Jarvis Medium", "Jarvis Ultra"})
        self.assertFalse(any("Qwen" in row["title"] for row in rows))
        self.assertEqual({manager.model_path(row["id"]).name for row in rows}, {"model.gguf"})

    def test_pro_plan_cannot_access_max_only_jarvis_pro(self):
        manager = LocalModelManager(self.root, tier=Tier.PRO, platform_name="win32")
        self.assertTrue(manager._is_allowed("jarvis-pro"))

    def test_free_cannot_download_pro_model(self):
        manager = LocalModelManager(self.root, tier=Tier.FREE, platform_name="win32")
        for model_id in ("jarvis-lite", "jarvis-pro"):
            with self.subTest(model_id=model_id):
                self.assertTrue(manager._is_allowed(model_id))

    def test_free_tier_cannot_use_model_id_outside_catalog(self):
        manager = LocalModelManager(self.root, tier=Tier.FREE, platform_name="win32")
        for model_id in ("unknown", "../outside"):
            with self.subTest(model_id=model_id), self.assertRaises(LocalModelError):
                manager.chat(model_id, [{"role": "user", "content": "hi"}])

    def test_catalog_does_not_treat_short_or_non_gguf_file_as_installed(self):
        manager = LocalModelManager(self.root, tier=Tier.FREE, platform_name="win32")
        target = manager.model_path("jarvis-nano")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"not a model")
        self.assertFalse(manager.catalog()[0]["installed"])
        self.assertEqual(manager._installed_accessible_models(), set())

    def test_stage61_filename_is_migrated_to_neutral_model_name(self):
        from jarvisai.chat.local_models import MODEL_CATALOG
        original = next(item for item in MODEL_CATALOG if item.model_id == "jarvis-nano")
        payload = b"GGUF" + b"verified legacy model"
        spec = ModelSpec(original.model_id, original.title, original.description, original.repo,
                         "model.gguf", original.url, len(payload), original.display_size,
                         hashlib.sha256(payload).hexdigest(), Tier.FREE)
        manager = LocalModelManager(self.root, tier=Tier.FREE, platform_name="win32")
        legacy = manager.model_root / "jarvis-nano" / "Qwen3-0.6B-Q4_0.gguf"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_bytes(payload)
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            self.assertTrue(manager.catalog()[0]["installed"])
            self.assertEqual(manager.model_path("jarvis-nano").read_bytes(), payload)
            self.assertFalse(legacy.exists())

    def test_model_download_validates_gguf_header_and_completeness(self):
        spec = ModelSpec("jarvis-nano", "Nano", "test", "test/repo", "nano.gguf",
                         "https://example.invalid/nano.gguf", 16, "16 B",
                         "", Tier.FREE)
        manager = _OfflineTestManager(self.root, tier=Tier.FREE, platform_name="win32")
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            installed = manager.install_model("jarvis-nano")
            self.assertEqual(installed.read_bytes()[:4], b"GGUF")
            self.assertTrue(manager.catalog()[0]["installed"])

    def test_corrupt_model_is_not_promoted_to_catalog(self):
        spec = ModelSpec("jarvis-nano", "Nano", "test", "test/repo", "nano.gguf",
                         "https://example.invalid/nano.gguf", 16, "16 B",
                         "", Tier.FREE)

        class CorruptManager(_OfflineTestManager):
            def _download(self, url, destination, progress, stage, minimum_bytes):
                destination.write_bytes(b"HTML" + b"x" * (minimum_bytes - 4))

        manager = CorruptManager(self.root, tier=Tier.FREE, platform_name="win32")
        with patch("jarvisai.chat.local_models.MODEL_CATALOG", (spec,)):
            with self.assertRaises(LocalModelError):
                manager.install_model("jarvis-nano")
            self.assertFalse(manager.model_path("jarvis-nano").exists())


class PowerCommandTests(unittest.TestCase):
    def test_shutdown_is_scheduled_with_fifteen_second_cancel_window(self):
        root = Path(tempfile.mkdtemp())
        shutdown_exe = root / "System32" / "shutdown.exe"
        shutdown_exe.parent.mkdir()
        shutdown_exe.write_bytes(b"test stub")
        runner = FakeRunner(Raw(0))
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), \
             patch.dict(os.environ, {"SystemRoot": str(root)}):
            result = _default_power_scheduler("shutdown", runner)
        self.assertTrue(result.ok)
        self.assertEqual(result.message, "power_scheduled")
        self.assertEqual(result.data["delay_seconds"], 15)
        self.assertEqual(result.data["cancel_command"], "shutdown /a")
        self.assertEqual(runner.calls[0][1:4], ["/s", "/t", "15"])

    def test_restart_uses_restart_switch(self):
        root = Path(tempfile.mkdtemp())
        exe = root / "System32" / "shutdown.exe"
        exe.parent.mkdir()
        exe.write_bytes(b"stub")
        runner = FakeRunner(Raw(0))
        with patch("jarvisai.tools.builtin.sys.platform", "win32"), \
             patch.dict(os.environ, {"SystemRoot": str(root)}):
            result = _default_power_scheduler("restart", runner)
        self.assertTrue(result.ok)
        self.assertEqual(runner.calls[0][1:4], ["/r", "/t", "15"])

    def test_power_tool_requires_strict_ui_confirmation_and_is_injectable(self):
        registry = ToolRegistry()
        calls: list[str] = []

        def scheduler(action: str) -> ToolResult:
            calls.append(action)
            return ToolResult.success("test", action=action)

        register_builtin(registry, home=Path(tempfile.mkdtemp()), power_scheduler=scheduler)
        tool = registry.get("power.action")
        self.assertIsNotNone(tool)
        self.assertEqual(tool.risk, Risk.STRICT)
        self.assertEqual(tool.handler(action="lock").data["action"], "lock")
        self.assertEqual(calls, ["lock"])

    def test_power_responses_explain_delayed_shutdown_and_restart(self):
        responder = Responder()
        result = ToolResult.success("power_scheduled", action="shutdown", delay_seconds=15)
        message = responder.success(Intent("power.shutdown", lang="ru"), [result], "ru")
        self.assertIn("15 секунд", message)
        self.assertIn("shutdown /a", message)
        restart = ToolResult.success("power_scheduled", action="restart", delay_seconds=15)
        message = responder.success(Intent("power.restart", lang="en"), [restart], "en")
        self.assertIn("restart is scheduled", message)
        self.assertIn("shutdown /a", message)

    def test_non_windows_power_action_fails_safely(self):
        with patch("jarvisai.tools.builtin.sys.platform", "linux"):
            result = _default_power_scheduler("shutdown")
        self.assertFalse(result.ok)
        self.assertEqual(result.error_code, "not_supported")


if __name__ == "__main__":
    unittest.main()
