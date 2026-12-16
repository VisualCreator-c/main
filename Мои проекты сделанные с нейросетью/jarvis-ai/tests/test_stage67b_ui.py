"""Qt coverage for first-launch state, clipboard handling and workflow pasting."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from jarvisai.models.suitability import GIB
from jarvisai.settings.schema import SettingsStore
from jarvisai.storage.history import HistoryStore

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QMimeData, QUrl, qVersion
    from PySide6.QtWidgets import QApplication
except ImportError:
    qVersion = None

if qVersion is not None:
    from jarvisai.ui.main_window import MainWindow
    from jarvisai.ui.pages.chat_page import ChatPage
    from jarvisai.ui.pages.workflow_editor import WorkflowEditor
    from jarvisai.ui.setup_dialog import SetupDialog
    from jarvisai.voice.phase import VoicePhase
    from tests.qt_cleanup import dispose_window


@unittest.skipUnless(qVersion is not None, "Real PySide6 unavailable")
class Stage67BUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make_window(self, store):
        with patch("jarvisai.settings.paths.app_data_dir", return_value=store._path.parent), \
                patch.object(ChatPage, "_refresh_catalog", new=lambda page: None):
            window = MainWindow(store.load(), store)
        self.addCleanup(dispose_window, window)
        return window

    def test_first_launch_can_be_skipped_and_manually_reopened(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = SettingsStore(Path(folder.name) / "settings.json")
        window = self.make_window(store)
        window.chat._catalog_rows = [{
            "id": "jarvis-nano", "title": "Jarvis Nano", "fit": "recommended", "size": "834 MB", "installed": False,
        }, {
            "id": "jarvis-ultra", "title": "Jarvis Ultra", "size": "8 GB", "installed": False, "locked": True,
        }]
        window.local_models.machine_profile = Mock(return_value=SimpleNamespace(
            hardware=SimpleNamespace(ram_total=8 * GIB, primary_gpu=None),
        ))
        window.show_setup(first_launch=True)
        dialog = window._setup_dialog
        self.assertIsInstance(dialog, SetupDialog)
        dialog.next_button.click()
        self.assertIn("Jarvis Nano", dialog.model_choice.currentText())
        self.assertEqual(dialog.model_choice.findData("jarvis-ultra"), -1)
        dialog.next_button.click()
        window._level = 0.36
        dialog._refresh()
        self.assertEqual(dialog.level.value(), 36)
        dialog.on_voice_phase(VoicePhase.WAKE_ACK_PROCESSING)
        self.assertEqual(dialog.wake_status.text(), window._tr.t("setup.wake_ok"))
        dialog.reject()
        self.assertIsNone(window._setup_dialog)
        self.assertTrue(store.load().general.setup_completed)

        reopened = self.make_window(store)
        with patch.object(reopened.chat, "_refresh_catalog"):
            reopened.show_setup(first_launch=True)
            self.assertIsNone(reopened._setup_dialog)
            reopened.settings_page.setup_requested.emit()
            self.assertIsInstance(reopened._setup_dialog, SetupDialog)
            reopened._setup_dialog.reject()

    def test_clipboard_types_verified_write_and_private_ui_preview(self):
        mime = QMimeData()
        clipboard = Mock()
        clipboard.mimeData.return_value = mime
        action = MainWindow._clipboard_action
        with patch.object(QApplication, "clipboard", return_value=clipboard):
            self.assertEqual(action(None, "clipboard_get", "").error_code, "clipboard_empty")
            mime.setUrls([QUrl.fromLocalFile("/tmp/file.txt")])
            self.assertEqual(action(None, "clipboard_get", "").error_code, "clipboard_not_text")
            clipboard.text.return_value = "other"
            self.assertEqual(action(None, "clipboard_set", "my text").error_code, "clipboard_unverified")
            clipboard.text.return_value = "my text"
            self.assertTrue(action(None, "clipboard_set", "my text").ok)
            mime.setUrls([])
            mime.setText("preview")
            private = "Личное · " * 500
            clipboard.text.return_value = private
            result = action(None, "clipboard_get", "")
            self.assertEqual(result.data["private_preview"], private[:2000])

        with tempfile.TemporaryDirectory() as folder:
            history = HistoryStore()
            self.addCleanup(history.close)
            window = self.make_window(SettingsStore(Path(folder) / "settings.json"))
            window.jarvis_chat.set_history_store(history)
            window.jarvis_chat.append_private_preview(result.data["private_preview"])
            self.assertEqual(history.recent_jarvis_chat_messages(20), [])

    def test_editor_pastes_long_windows_path_and_rejects_overflow(self):
        editor = WorkflowEditor()
        self.addCleanup(editor.close)
        editor.set_limits(15, 180)
        mime = QMimeData()
        line = "открой " + "C:\\Users\\Example\\Documents\\" + "Проект\\" * 15 + "Заметки.txt"
        mime.setText(line)
        editor.insertFromMimeData(mime)
        self.assertEqual(editor.toPlainText(), line)
        editor.selectAll()
        mime.setText("x" * 181)
        editor.insertFromMimeData(mime)
        self.assertEqual(editor.toPlainText(), line)
