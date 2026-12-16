"""Stage 6.6A: animated right-hand command chat, no loss of state.

Default run uses the repository's fake Qt to check our state transitions.
The offscreen tests run with real PySide6, if available; no microphone,
LLM, Windows automation or desktop interaction is required.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path


def real_qt_available() -> bool:
    module = sys.modules.get("PySide6")
    if module is not None:
        return not getattr(module, "_JARVIS_FAKE", False)
    try:
        return importlib.util.find_spec("PySide6") is not None
    except (ImportError, ValueError):
        return False


REAL_QT = real_qt_available()
_installed_stub = False


def setUpModule():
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


from jarvisai.settings.schema import AppSettings, SettingsStore  # noqa: E402
from tests.qt_cleanup import dispose_window, final_flush  # noqa: E402

real_qt_only = unittest.skipUnless(REAL_QT, "requires real PySide6 (offscreen)")


class CollapsibleWorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if REAL_QT:
            from PySide6.QtWidgets import QApplication
            from jarvisai.ui.theme import app_stylesheet
            cls.app = QApplication.instance() or QApplication([])
            cls.app.setStyleSheet(app_stylesheet())

    @classmethod
    def tearDownClass(cls):
        final_flush()

    def make(self):
        from jarvisai.ui.main_window import MainWindow
        tmp = Path(tempfile.mkdtemp())
        win = MainWindow(AppSettings(), SettingsStore(tmp / "s.json"))
        win._on_gui_thread = lambda: True
        win.resize(1280, 760)
        self.addCleanup(dispose_window, win)
        return win

    def wait_until(self, condition, timeout=2.0):
        from PySide6.QtTest import QTest
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(condition(), "animation/layout did not settle before deadline")

    def test_toggle_reuses_the_same_command_chat_instance(self):
        win = self.make()
        ws, chat = win.workspace, win.jarvis_chat
        self.assertIs(ws.chat, chat)
        self.assertFalse(ws.chat_expanded)
        if REAL_QT:
            self.assertIs(ws._chat_panel.layout().itemAt(0).widget(), chat)
        ws.set_chat_expanded(False, animate=False)
        self.assertFalse(ws.chat_expanded)
        self.assertIs(ws.chat, chat)
        ws.set_chat_expanded(True, animate=False)
        self.assertTrue(ws.chat_expanded)
        self.assertIs(ws.chat, chat)
        if REAL_QT:
            self.assertIs(win.chat, win.stack.widget(1))  # Local LLM separate

    def test_repeated_requests_are_idempotent(self):
        win = self.make()
        ws = win.workspace
        ws.set_chat_expanded(True, animate=False)
        self.assertTrue(ws.chat_expanded)
        ws.set_chat_expanded(False, animate=False)
        ws.set_chat_expanded(False, animate=False)
        self.assertFalse(ws.chat_expanded)
        ws.set_chat_expanded(True, animate=False)
        self.assertTrue(ws.chat_expanded)

    def test_narrow_tabs_do_not_reset_wide_user_preference(self):
        win = self.make()
        ws = win.workspace
        ws.set_chat_expanded(False, animate=False)
        ws._apply_mode("narrow")
        ws.show_chat()
        self.assertEqual(ws.tab, "chat")
        self.assertFalse(ws.chat_expanded)
        ws.show_voice()
        ws._apply_mode("wide")
        self.assertFalse(ws.chat_expanded)
        ws.show_chat()                # explicit navigation to chat opens the panel
        self.assertTrue(ws.chat_expanded)

    def test_resize_and_tab_changes_preserve_messages(self):
        win = self.make()
        ws = win.workspace
        win.jarvis_chat._messages[:] = [{"role": "user", "content": "test"}]
        ws.set_chat_expanded(False, animate=False)
        ws._apply_mode("narrow")
        ws.show_chat()
        ws._apply_mode("wide")
        ws.set_chat_expanded(True, animate=False)
        self.assertEqual(win.jarvis_chat.message_count, 1)

    def test_animation_is_reused_and_does_not_create_a_voice_state_machine(self):
        from jarvisai.ui.pages.workspace_page import CHAT_ANIMATION_MS
        win = self.make()
        ws = win.workspace
        self.assertGreaterEqual(CHAT_ANIMATION_MS, 200)
        self.assertLessEqual(CHAT_ANIMATION_MS, 350)
        animation = ws._chat_animation
        ws.set_chat_expanded(False, animate=False)
        ws.set_chat_expanded(True, animate=False)
        self.assertIs(ws._chat_animation, animation)
        self.assertFalse(ws._chat_animating)
        self.assertIsNotNone(win.home.mic)

    @real_qt_only
    def test_real_qt_click_fully_collapses_and_reopens(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        win = self.make()
        win.show()
        QApplication.processEvents()
        ws = win.workspace
        self.assertEqual(ws.mode, "wide")
        self.assertFalse(ws.chat.isVisibleTo(ws))
        ws.set_chat_expanded(True, animate=False)
        QApplication.processEvents()
        self.assertTrue(ws.chat.isVisibleTo(ws))
        self.assertEqual(ws.chat_toggle.geometry().right() + 1, ws._chat_panel.geometry().left())
        self.assertLessEqual(abs(ws.chat_toggle.geometry().center().y() - ws.rect().center().y()), 1)
        ws.chat_toggle.click()
        self.assertFalse(ws.chat_expanded)
        self.wait_until(lambda: not ws._chat_animating and
                        ws.chat_toggle.geometry().right() == ws.width() - 1)
        self.assertFalse(ws._chat_panel.isVisibleTo(ws))
        self.assertEqual(ws.chat_toggle.geometry().right(), ws.width() - 1)
        self.assertGreater(ws.home.width(), 600)
        self.assertIn("Показать", ws.chat_toggle.accessibleName())
        ws.chat_toggle.click()
        self.wait_until(lambda: not ws._chat_animating and
                        ws.chat_toggle.geometry().right() + 1 == ws._chat_panel.geometry().left())
        self.assertTrue(ws._chat_panel.isVisibleTo(ws))
        self.assertEqual(ws.chat_toggle.geometry().right() + 1, ws._chat_panel.geometry().left())
        self.assertTrue(ws.chat.isVisibleTo(ws))
        self.assertLessEqual(ws.home.width(), 480)
        self.assertIn("Скрыть", ws.chat_toggle.accessibleName())

    @real_qt_only
    def test_real_qt_fast_reverse_has_one_active_animation(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        win = self.make()
        win.show()
        QApplication.processEvents()
        ws = win.workspace
        ws.set_chat_expanded(True, animate=False)
        QApplication.processEvents()
        anim = ws._chat_animation
        ws.chat_toggle.click()       # start closing
        QTest.qWait(50)
        ws.chat_toggle.click()       # reverse during animation
        # A loaded offscreen event loop can delay animation timer delivery.
        # Wait for completion with a deadline rather than asserting a precise
        # wall-clock frame schedule; a stuck animation still fails below.
        self.wait_until(lambda: not ws._chat_animating)
        self.assertIs(ws._chat_animation, anim)
        self.assertTrue(ws.chat_expanded)
        self.assertTrue(ws.chat.isVisibleTo(ws))
        self.assertFalse(ws._chat_animating)

    @real_qt_only
    def test_real_qt_messages_draft_and_scroll_survive_collapse(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from jarvisai.ui.pages.workspace_page import CHAT_ANIMATION_MS
        win = self.make()
        win.show()
        QApplication.processEvents()
        chat, ws = win.jarvis_chat, win.workspace
        ws.set_chat_expanded(True, animate=False)
        for number in range(30):
            chat.append_command_reply("Response %02d: %s" % (number, "hello " * 18))
        chat._input.setPlainText("Мой незаконченный черновик")
        bar = chat._scroll.verticalScrollBar()
        for _ in range(100):
            if bar.maximum() > 0:
                break
            QTest.qWait(10)
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum() // 2)
        before, count = bar.value(), chat.message_count
        ws.set_chat_expanded(False)
        QTest.qWait(CHAT_ANIMATION_MS + 90)
        ws.set_chat_expanded(True)
        QTest.qWait(CHAT_ANIMATION_MS + 90)
        QTest.qWait(30)               # allow queued scroll restoration
        self.assertEqual(chat.message_count, count)
        self.assertEqual(chat._input.toPlainText(), "Мой незаконченный черновик")
        self.assertEqual(bar.value(), min(before, bar.maximum()))

    @real_qt_only
    def test_chat_width_stays_stable_during_motion_and_resize_releases_it(self):
        from PySide6.QtTest import QTest
        win = self.make()
        win.show()
        self.app.processEvents()
        ws = win.workspace
        ws.set_chat_expanded(True, animate=False)
        self.app.processEvents()
        ws.chat_toggle.click()
        # Drive Qt's clock explicitly so rendering load cannot skip sampled frames.
        ws._chat_animation.pause()
        ws._chat_animation.setCurrentTime(40)
        self.app.processEvents()
        text_width = ws.chat.width()
        panel_width = ws._chat_panel.maximumWidth()
        ws._chat_animation.setCurrentTime(100)
        self.app.processEvents()
        self.assertEqual(ws.chat.width(), text_width)
        self.assertLess(ws._chat_panel.maximumWidth(), panel_width)
        win.resize(1100, 760)
        self.app.processEvents()
        self.assertFalse(ws._chat_animating)
        ws.show_chat()
        self.app.processEvents()
        self.assertLess(ws.chat.minimumWidth(), text_width)
        self.assertEqual(ws.chat.maximumWidth(), 16777215)

    @real_qt_only
    def test_zero_motion_setting_skips_animation(self):
        win = self.make()
        win.show()
        self.app.processEvents()
        win._settings.performance.animation_intensity = 0
        win._on_settings_changed()
        win.workspace.chat_toggle.click()
        self.assertFalse(win.workspace._chat_animating)
        self.assertTrue(win.workspace._chat_panel.isVisibleTo(win.workspace))

    def test_original_palette_is_preserved(self):
        from jarvisai.ui import theme
        self.assertEqual(
            (theme.NAVY_DEEP, theme.NAVY, theme.BLUE, theme.BLUE_BRIGHT,
             theme.CYAN, theme.CYAN_LIGHT, theme.WHITE),
            ((1, 8, 26), (2, 20, 52), (20, 110, 255), (40, 150, 255),
             (60, 200, 255), (155, 232, 255), (234, 248, 255)),
        )

    @real_qt_only
    def test_full_resources_fit_without_overlapping_title_or_mic(self):
        from PySide6.QtCore import QPoint, QRect
        win = self.make()
        win.show()
        for size in ((1000, 640), (1280, 760), (1672, 941)):
            win.resize(*size)
            self.app.processEvents()
            home = win.home
            resources = home.resources
            for widget in (*resources._bars.values(), *resources._subs.values()):
                self.assertTrue(widget.isVisibleTo(home))
            resource_rect = QRect(resources.mapTo(home, QPoint()), resources.size())
            title_rect = QRect(home.title.mapTo(home, QPoint()), home.title.size())
            self.assertFalse(resource_rect.intersects(title_rect))
            self.assertFalse(home.sphere.geometry().intersects(home.mic.geometry()))
            self.assertTrue(home.rect().contains(resource_rect))

    @real_qt_only
    def test_compact_llm_composer_keeps_conversation_visible(self):
        win = self.make()
        win.resize(1000, 640)
        win.show()
        win.sidebar.select_page(1)
        self.app.processEvents()
        self.assertLessEqual(win.chat._input.height(), 80)
        self.assertGreaterEqual(win.chat._scroll.height(), 140)
        self.assertTrue(win.chat._send_button.isVisibleTo(win.chat))

    @real_qt_only
    def test_subscription_cards_fit_at_minimum_window_size(self):
        win = self.make()
        win.resize(1000, 640)
        win.show()
        win.sidebar.select_page(3)
        self.app.processEvents()
        self.app.processEvents()
        page = win.subscription_page
        self.assertEqual(page._scroll.horizontalScrollBar().maximum(), 0)
        for card in page.card_widgets.values():
            self.assertLessEqual(card.geometry().right(), page._cards_host.width() - 1)

    @real_qt_only
    def test_command_composer_shift_enter_and_enter(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        win = self.make()
        chat = win.jarvis_chat
        chat.command_requested.disconnect()
        sent = []
        chat.command_requested.connect(sent.append)
        chat.set_command_available(True)
        chat._input.setPlainText("test")
        chat._input.moveCursor(chat._input.textCursor().MoveOperation.End)
        QTest.keyClick(chat._input, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(sent, [])
        self.assertIn("\n", chat._input.toPlainText())
        QTest.keyClick(chat._input, Qt.Key.Key_Return)
        self.assertEqual(sent, ["test"])
        self.assertEqual(chat._input.toPlainText(), "")

    @real_qt_only
    def test_clear_hides_removed_rows_before_deferred_qt_deletion(self):
        win = self.make()
        win.show()
        for index, chat in enumerate((win.jarvis_chat, win.chat)):
            win.sidebar.select_page(index)
            if index == 0:
                win.workspace.show_chat()
                chat.append_command_reply("Old message")
            else:
                chat.append_system_message("Old message")
            self.app.processEvents()
            rows = [chat._messages_layout.itemAt(i).widget() for i in range(chat._messages_layout.count())]
            rows = [row for row in rows if row is not None and row is not chat._welcome]
            self.assertTrue(rows)
            chat.clear_messages()
            self.assertTrue(chat._welcome.isVisible())
            self.assertTrue(all(row.isHidden() for row in rows))

    @real_qt_only
    def test_heading_stays_centered_with_chat_closed(self):
        from PySide6.QtCore import QPoint
        win = self.make()
        win.resize(1920, 1029)
        win.show()
        win.workspace.set_chat_expanded(False, animate=False)
        self.app.processEvents()
        title = win.home.title
        center = title.mapTo(win.home, QPoint(title.width() // 2, 0)).x()
        self.assertLessEqual(abs(center - win.home.width() // 2), 2)


if __name__ == "__main__":
    unittest.main()
