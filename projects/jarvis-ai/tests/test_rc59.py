"""Regression checks for multimodal requests, everyday commands and customization."""
from base64 import b64decode
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.request import ProxyHandler
import io
import json
import os
import tempfile
import unittest

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import default_nlu
from jarvisai.audio import synth
from jarvisai.chat.local_models import LaunchOptions, LocalModelError, LocalModelManager
from jarvisai.chat.vision import PROJECTORS, Projector, direct_local_opener
from jarvisai.core.types import Risk, ToolResult
from jarvisai.entitlements.service import EntitlementService
from jarvisai.licensing.model import LicenseState
from jarvisai.licensing.tiers import Tier
from jarvisai.settings.schema import AppSettings, SettingsStore
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.catalog import default_catalog
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec

_JPEG = b"\xff\xd8\xffmock image bytes"
_COMPLETION = b'{"choices":[{"message":{"content":"Here is the answer"},"finish_reason":"stop"}]}'


class ImageRuntimeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_image_request_reloads_text_server_and_stays_on_loopback(self):
        calls = []

        def endpoint(request, *, timeout):
            calls.append((request.full_url, json.loads(request.data)))
            return io.BytesIO(_COMPLETION)

        manager = LocalModelManager(self.root, opener=endpoint)
        projector = self.root / "mmproj.gguf"
        manager._active_model, manager._active_filename, manager._port = "jarvis-nano", "model.gguf", 9010
        manager._active_options = LaunchOptions()
        manager._active_context_revision = manager._context_revision
        manager._process = Mock()
        manager._process.poll.return_value = None
        messages = [{"role": "user", "content": "Describe the screenshot."}]
        with patch.object(manager, "_prepare_projector", return_value=projector), \
                patch.object(manager, "_start_server_locked", return_value="http://127.0.0.1:9011") as start:
            result = manager.chat_ex("jarvis-nano", messages, image=_JPEG)
        start.assert_called_once_with("jarvis-nano", None, projector=projector)
        self.assertEqual(result.text, "Here is the answer")
        url, body = calls[0]
        self.assertEqual(url, "http://127.0.0.1:9011/v1/chat/completions")
        content = body["messages"][-1]["content"]
        self.assertEqual(content[1], {"type": "text", "text": "Describe the screenshot."})
        header, encoded = content[0]["image_url"]["url"].split(",", 1)
        self.assertEqual(header, "data:image/jpeg;base64")
        self.assertEqual(b64decode(encoded), _JPEG)

    def test_ten_images_share_one_request_in_attachment_order(self):
        from jarvisai.chat.vision import MAX_IMAGES_PER_MESSAGE

        payloads = tuple(_JPEG + bytes([i]) for i in range(MAX_IMAGES_PER_MESSAGE))
        calls = []

        def endpoint(request, *, timeout):
            calls.append(json.loads(request.data))
            return io.BytesIO(_COMPLETION)

        manager = LocalModelManager(self.root, opener=endpoint)
        manager._active_options = LaunchOptions(n_ctx=4000)
        messages = [{"role": "user", "content": "Describe the screenshots in order."}]
        with (patch.object(manager, "_prepare_projector", return_value=self.root / "mmproj.gguf"),
              patch.object(manager, "_start_server_locked", return_value="http://127.0.0.1:9011")):
            manager.chat_ex("jarvis-nano", messages, images=payloads)
            with self.assertRaises(LocalModelError):
                manager.chat_ex("jarvis-nano", messages, images=payloads + (_JPEG,))
        self.assertEqual(len(calls), 1)
        content = calls[0]["messages"][-1]["content"]
        self.assertEqual(content[-1], {"type": "text", "text": messages[0]["content"]})
        self.assertEqual(tuple(b64decode(photo["image_url"]["url"].split(",", 1)[1])
                               for photo in content[:-1]), payloads)

    def test_projector_is_verified_before_publish_and_reused(self):
        model_id = "jarvis-nano"
        payload = b"GGUF" + b"test-projector"
        spec = Projector("https://example.test/weights", sha256(payload).hexdigest(), len(payload))
        manager = LocalModelManager(self.root)
        with patch.dict(PROJECTORS, {model_id: spec}), patch.object(manager, "_model_is_valid", return_value=True), \
                patch.object(manager, "_download", side_effect=lambda url, dest, *_: dest.write_bytes(payload)) as download:
            dest = manager._prepare_projector(model_id, None)
            self.assertEqual(dest.read_bytes(), payload)
            self.assertEqual(manager._prepare_projector(model_id, None), dest)
            download.assert_called_once()
            dest.write_bytes(b"GGUF" + b"bad")
            download.side_effect = lambda url, part, *_: part.write_bytes(b"GGUF" + b"bad again")
            with self.assertRaises(LocalModelError):
                manager._prepare_projector(model_id, None)
            self.assertFalse(dest.with_suffix(".part").exists())
            self.assertFalse(manager._projector_valid(model_id))

    def test_missing_support_or_invalid_payload_refuses_before_network(self):
        manager = LocalModelManager(self.root, opener=Mock())
        with self.assertRaises(LocalModelError):
            manager.chat_ex("jarvis-lite", [{"role": "user", "content": "image"}], image=_JPEG)
        with self.assertRaises(LocalModelError):
            manager.chat_ex("jarvis-nano", [{"role": "user", "content": "image"}], image=b"<html>")
        manager._opener.assert_not_called()
        opener = direct_local_opener().__self__
        self.assertFalse(any(isinstance(handler, ProxyHandler) and handler.proxies for handler in opener.handlers))
        redirect = next(handler for handler in opener.handlers if hasattr(handler, "redirect_request"))
        self.assertIsNone(redirect.redirect_request(None, None, 302, "", {}, "https://example.test"))


class DesktopCommandTests(unittest.TestCase):
    def test_samples_recognized_and_negation_not_run(self):
        samples = {
            "Джарвис, мне нужно открыть Блокнот": "app.open",
            "Помоги мне переключиться на окно Discord": "window.switch",
            "Какие приложения сейчас открыты": "window.list",
            "Что у меня сейчас открыто?": "window.active_info",
            "How much battery is left?": "system.info",
            "Сколько свободного места на диске?": "system.info",
            "Сними текущее окно": "system.screenshot",
            "Проверь, запущен ли Steam": "workflow.check_app",
            "Не переноси Блокнот на правую половину": "unknown",
        }
        for phrase, expected in samples.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(default_nlu().parse(phrase)[0].name, expected)

    def test_battery_reports_reading_or_missing_sensor(self):
        registry = ToolRegistry()
        register_builtin(registry)
        core = JarvisCore(registry, lambda _: None, assistant_tier=lambda: Tier.FREE)
        with patch("psutil.sensors_battery", return_value=SimpleNamespace(percent=42.0, power_plugged=True)):
            self.assertIn("42%", core.handle("Сколько осталось заряда?").text)
        with patch("psutil.sensors_battery", return_value=None):
            result = core.handle("Покажи заряд батареи")
            self.assertFalse(result.ok)
            self.assertEqual(result.results[0].error_code, "battery_unavailable")

    def test_pro_arranges_two_windows_and_reuses_target_free_cannot(self):
        tier = Tier.FREE
        registry = ToolRegistry()
        moves = []
        for side in ("left", "right"):
            registry.register(ToolSpec(
                "window.tile_" + side, "tile", (Param("name", str),), Risk.SAFE,
                lambda name, side=side: (moves.append((side, name)), ToolResult.success("tiled"))[1]))
        gate = EntitlementService(default_catalog(), SimpleNamespace(status=lambda: SimpleNamespace(
            plan=tier, state=LicenseState.FREE)))
        core = JarvisCore(registry, lambda _: None, assistant_tier=lambda: tier, gate=gate.gate)
        self.assertFalse(core.handle("Размести Steam и Блокнот рядом").ok)
        self.assertFalse(core.handle("Перемести Steam в левую половину").ok)
        self.assertEqual(moves, [])
        tier = Tier.PRO
        self.assertTrue(core.handle("Размести Steam и Блокнот рядом").ok)
        self.assertEqual(moves, [("left", "steam"), ("right", "notepad")])
        self.assertTrue(core.handle("Перемести его в левую половину").ok)
        self.assertEqual(moves[-1], ("left", "notepad"))


class CustomizationTests(unittest.TestCase):
    def test_settings_migrate_and_persist(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            path.write_text('{"appearance":{"theme":"light"},"sounds":{"enabled":true}}')
            store = SettingsStore(path)
            settings = store.load()
            self.assertEqual((settings.appearance.accent, settings.sounds.interface_volume), ("blue", 1.0))
            settings.appearance.accent = "teal"
            settings.sounds.interface_volume = .37
            store.save(settings)
            loaded = store.load()
            self.assertEqual((loaded.appearance.accent, loaded.sounds.interface_volume), ("teal", .37))

    def test_new_cues_have_bounded_output_and_distinct_variants(self):
        for event in ("click", "listen_start", "attachment_added", "timer_done"):
            samples = [synth.get(event, i) for i in range(synth.variant_count(event))]
            self.assertGreaterEqual(len(samples), 3)
            for sound in samples:
                if event == "timer_done":
                    self.assertAlmostEqual(len(sound) / synth.SAMPLE_RATE, synth.TIMER_MELODY_SECONDS, places=3)
                else:
                    self.assertLess(len(sound) / synth.SAMPLE_RATE, .43)
                self.assertLessEqual(abs(sound).max(), .40)
                self.assertEqual(float(abs(sound[[0, -1]]).max()), 0.0)
            self.assertNotEqual(samples[0].tobytes(), samples[1].tobytes())


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import qVersion
except ImportError:
    qVersion = None


@unittest.skipUnless(qVersion is not None, "Real PySide6 is unavailable")
class ImageComposerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_encode_oversize_dimensions_then_submit_instead_of_command_route(self):
        from PySide6.QtGui import QColor, QImage
        from jarvisai.ui.chat_image import encode_attachment
        from jarvisai.ui.pages.chat_page import ChatPage
        from jarvisai.ui.qt_i18n import QtTranslator
        from tests.qt_cleanup import dispose_window

        original = QImage(2048, 512, QImage.Format.Format_ARGB32)
        original.fill(QColor("#e79646"))
        attachment = encode_attachment(original)
        preview = QImage.fromData(attachment.data)
        self.assertEqual((preview.width(), preview.height()), (1024, 256))
        with tempfile.TemporaryDirectory() as folder, patch.object(ChatPage, "_refresh_catalog", new=lambda self: None):
            page = ChatPage(QtTranslator("ru"), AppSettings().chat, folder)
            self.addCleanup(dispose_window, page)
            page._catalog_rows = [{"id": "jarvis-nano", "installed": True, "image_ready": True}]
            page._model.addItem("Nano", "jarvis-nano")
            page._draft_images[page._thread_id()] = (attachment,)
            page._input.setPlainText("Что на картинке?")
            with patch.object(page, "_start_worker") as submit:
                page._send_chat()
            worker = submit.call_args.args[0]
            self.assertEqual(worker.kind, "chat")
            self.assertEqual(worker.images[0].data, attachment.data)
            self.assertEqual(worker.messages[-1]["content"], "Что на картинке?")
            self.assertNotIn(page._thread_id(), page._draft_images)
