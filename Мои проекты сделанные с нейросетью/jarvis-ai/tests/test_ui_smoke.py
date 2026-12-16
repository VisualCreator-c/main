"""Дымовой тест интерфейса. С настоящим PySide6 — offscreen, с отрисовкой в картинку;
без него — на заглушках (проверяет только наш Python-код, см. tests/fake_qt.py)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import PySide6.QtWidgets  # noqa: F401
    REAL_QT = True
except ImportError:
    REAL_QT = False
    from tests import fake_qt
    fake_qt.install()

if REAL_QT:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from jarvisai.audio.manager import SoundManager  # noqa: E402
from jarvisai.core.types import AssistantState  # noqa: E402
from jarvisai.licensing.tiers import Tier  # noqa: E402
from jarvisai.settings.schema import AppSettings, SettingsStore  # noqa: E402
from jarvisai.system.monitor import ResourceSnapshot  # noqa: E402


from tests.qt_cleanup import dispose_window, final_flush


class _Rect:
    def __init__(self, l, t, r, b):
        self._v = (l, t, r, b)

    def left(self): return self._v[0]
    def top(self): return self._v[1]
    def right(self): return self._v[2]
    def bottom(self): return self._v[3]


class _FakePaintEvent:
    """Событие с настоящим прямоугольником: исполняет циклы отбора дождя и частиц."""

    def __init__(self, rect): self._rect = rect
    def rect(self): return self._rect
    def region(self): return None


def _show_event():
    """Настоящее QShowEvent: Qt проверяет тип аргумента в QWidget.showEvent."""
    from PySide6.QtGui import QShowEvent
    return QShowEvent()


class _RecordingBackend:
    def __init__(self): self.starts = 0
    def start(self, render): self.starts += 1
    def stop(self): pass


class UiSmokeTests(unittest.TestCase):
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

    def setUp(self):
        # PySide6 печатает и ПРОГЛАТЫВАЕТ исключения из paintEvent и других виртуальных методов:
        # перехватываем их, чтобы тест падал, а не молча «проходил».
        self._qt_errors = []
        self._old_hook = sys.excepthook
        sys.excepthook = lambda t, v, tb: self._qt_errors.append(f"{t.__name__}: {v}")

    def tearDown(self):
        sys.excepthook = self._old_hook
        self.assertEqual(self._qt_errors, [], "исключения внутри обработчиков Qt")

    def make(self, demo=False, sounds=None, **perf):
        from jarvisai.ui.main_window import MainWindow
        self.tmp = Path(tempfile.mkdtemp())
        settings = AppSettings()
        for k, v in perf.items():
            setattr(settings.performance, k, v)
        win = MainWindow(settings, SettingsStore(self.tmp / "s.json"), demo=demo, sounds=sounds)
        win.resize(1280, 760)
        self.addCleanup(dispose_window, win)
        return win

    @unittest.skipUnless(REAL_QT, "the catalog is a native Qt dialog")
    def test_sound_catalog_offers_every_variant(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QComboBox, QDialog, QPushButton
        from jarvisai.audio import synth

        win = self.make()
        page = win.settings_page
        played = []
        page.sound_preview.connect(lambda name, index: played.append((name, index)))

        errors = []

        def inspect():
            dialog = page.findChild(QDialog, "soundCatalog")
            try:
                events = dialog.findChild(QComboBox, "soundEvent")
                variants = dialog.findChild(QComboBox, "soundVariant")
                self.assertEqual(events.count(), len(synth.SOUNDS))
                for index in range(events.count()):
                    events.setCurrentIndex(index)
                    self.assertEqual(variants.count(), synth.variant_count(events.currentData()))
                events.setCurrentIndex(events.findData("hover"))
                variants.setCurrentIndex(1)
                dialog.findChild(QPushButton, "primary").click()
            except AssertionError as exc:
                errors.append(exc)
            finally:
                dialog.reject()

        QTimer.singleShot(0, inspect)
        page._show_sound_catalog()
        self.assertFalse(errors, errors)
        self.assertEqual(played, [("hover", 1)])

    @unittest.skipUnless(REAL_QT, "diagnostic export needs real Qt")
    def test_diagnostics_button_creates_report_after_confirmation(self):
        from unittest.mock import patch
        from zipfile import ZipFile
        from PySide6.QtCore import QStandardPaths
        from PySide6.QtWidgets import QMessageBox, QPushButton

        win = self.make(demo=True)
        button = next(b for b in win.settings_page.findChildren(QPushButton)
                      if b.text() == win._tr.t("settings.diagnostics.create"))
        with patch.object(QStandardPaths, "writableLocation", return_value=str(self.tmp)), patch.object(
                QMessageBox, "question", side_effect=[QMessageBox.StandardButton.No,
                                                     QMessageBox.StandardButton.Yes]), patch.object(
                win.settings_page, "_open_folder") as opened:
            button.click()
            self.assertFalse(list(self.tmp.glob("JarvisAI_Diagnostics_*.zip")))
            button.click()
            opened.assert_called_once_with(self.tmp)
        with ZipFile(next(self.tmp.glob("JarvisAI_Diagnostics_*.zip"))) as archive:
            self.assertEqual(set(archive.namelist()), {"system.json", "events.json"})

    def test_window_constructs_with_all_parts(self):
        win = self.make()
        self.assertTrue(win.engine.config.animated)
        self.assertEqual(win.engine.assistant_state, AssistantState.IDLE)
        self.assertIsNotNone(win.jarvis_chat)
        self.assertIsNotNone(win.chat)

    def test_paid_plan_hides_upgrade_card_and_refreshes_model_tier(self):
        win = self.make()
        self.assertTrue(win.sidebar._show_pro)
        win.set_entitlement_plan(Tier.MAX)
        self.assertFalse(win.sidebar._show_pro)
        self.assertEqual(win.local_models.tier, Tier.MAX)
        self.assertEqual([row["title"] for row in win.local_models.catalog()],
                         ["Jarvis Nano", "Jarvis Lite", "Jarvis Medium", "Jarvis Ultra"])

    def test_set_state_reaches_engine(self):
        win = self.make()
        win.set_assistant_state(AssistantState.LISTENING)
        self.assertEqual(win.engine.assistant_state, AssistantState.LISTENING)

    def test_mic_without_voice_backend_does_not_fake_listening(self):
        win = self.make(demo=False)
        win._on_mic_clicked()
        self.assertEqual(win.engine.assistant_state, AssistantState.IDLE)

    def test_demo_mode_cycles_states_in_order(self):
        win = self.make(demo=True)
        seen = []
        for _ in range(6):
            win._on_mic_clicked()
            seen.append(win.engine.assistant_state)
        self.assertEqual(seen, [AssistantState.LISTENING, AssistantState.THINKING,
                                AssistantState.ACTING, AssistantState.SPEAKING,
                                AssistantState.ERROR, AssistantState.IDLE])

    @unittest.skipUnless(REAL_QT, "settings search needs real Qt signals")
    def test_search_matches_settings_and_respects_memory_access(self):
        page = self.make().settings_page
        page._search.setText(page._tr.t("settings.ui_scale"))
        self.assertEqual(sum(not card.isHidden() for card in page._cards), 1)
        page._search.setText(page._tr.t("settings.workflow_memory"))
        self.assertFalse(page._empty.isHidden())
        page.set_workflow_memory_available(True)
        self.assertFalse(page.workflow_memory_card.isHidden())
        self.assertTrue(page._empty.isHidden())
        page.set_workflow_memory_available(False)
        page._search.clear()
        self.assertTrue(page.workflow_memory_card.isHidden())
        self.assertTrue(page._empty.isHidden())

    @unittest.skipUnless(REAL_QT, "theme switching needs real Qt signals and palette")
    def test_custom_theme_is_visible_in_light_mode_and_settings_sections_can_be_searched(self):
        from PySide6.QtGui import QColor
        from jarvisai.settings.custom_themes import CustomTheme, CustomThemes
        from jarvisai.ui.theme import background_brush

        win = self.make()
        win.set_entitlement_plan(Tier.PRO)
        page = win.settings_page
        page._season_choice.setCurrentIndex(page._season_choice.findData("standard"))
        colors = ("#29294A", "#522418", "#103C41")
        win._settings.appearance.custom_themes = CustomThemes("test", {
            "test": CustomTheme("Моя тема", "#6537cc", colors, "horizontal"),
        })
        page._theme_choice.setCurrentIndex(page._theme_choice.findData("light"))
        self.assertEqual(win.bg._custom_background, (colors, "horizontal"))
        brush = background_brush(colors, "horizontal", 300, 200, "light")
        result = brush.gradient()
        self.assertGreater(len({color.name() for _, color in result.stops()}), 2)
        for code, (_, stop) in zip(colors, result.stops()):
            self.assertAlmostEqual(stop.hslHue(), QColor(code).hslHue(), delta=2)
        self.assertLess(self.app.palette().window().color().lightness(), 210)
        page._section_buttons.buttons()[1].click()
        self.assertEqual(page._section, "appearance")
        self.assertTrue(all(page._card_sections[card] == "appearance" for card in page._cards if not card.isHidden()))
        page._search.setText(page._tr.t("settings.voice.mic"))
        self.assertTrue(any(page._card_sections[card] == "voice" for card in page._cards if not card.isHidden()))

    @unittest.skipUnless(REAL_QT, "theme switching needs real Qt signals and palette")
    def test_appearance_theme_applies_and_saves(self):
        win = self.make()
        win.show()
        self.app.processEvents()
        combo = win.settings_page._theme_choice
        self.assertEqual(combo.currentData(), "dark")
        self.assertLess(win.palette().window().color().lightness(), 128)
        combo.setCurrentIndex(combo.findData("light"))
        self.assertGreater(win.palette().window().color().lightness(), 128)
        self.assertGreater(win.sidebar.palette().window().color().lightness(), 128)
        self.assertTrue(win.bg._light)
        win._save()
        self.assertEqual(win._store.load().appearance.theme, "light")
        combo.setCurrentIndex(combo.findData("dark"))
        self.assertLess(win.palette().window().color().lightness(), 128)
        self.assertFalse(win.bg._light)

    @unittest.skipUnless(REAL_QT, "season switching needs real Qt signals and palette")
    def test_new_year_can_be_enabled_and_restores_saved_custom_theme(self):
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QApplication, QSlider
        from jarvisai.settings.custom_themes import CustomTheme, CustomThemes
        from jarvisai.ui import theme

        win = self.make()
        page = win.settings_page
        choice = page._season_choice
        self.assertEqual(choice.currentData(), "winter")
        self.assertTrue(win.bg._winter)
        self.assertTrue(choice.isEnabled())  # FREE can enable the seasonal theme.
        choice.setCurrentIndex(choice.findData("standard"))
        win.set_entitlement_plan(Tier.PRO)
        look = win._settings.appearance
        colors = ("#221C39", "#183142")
        look.custom_themes = CustomThemes("test", {"test": CustomTheme("Личный", "#AA7788", colors, "horizontal")})
        look.sphere_color = "#6644DD"
        win._on_accent_changed()
        app = QApplication.instance()
        before = app.palette().color(QPalette.ColorRole.Link).name()

        choice.setCurrentIndex(choice.findData("winter"))
        self.assertTrue(win.bg._winter)
        self.assertTrue(win.titlebar._logo._winter)
        self.assertFalse(win.titlebar._logo._winter_icon.isNull())
        self.assertEqual(win.home.sphere._color, theme.WINTER_ACCENT)
        self.assertIsNone(win.bg._custom_background)
        self.assertFalse(page._custom_theme_button.isEnabled())
        self.assertFalse(page._snow_choice.isHidden())
        self.assertFalse(page._snow_density.isHidden())
        page._snow_density.findChild(QSlider).setValue(175)
        self.assertEqual(look.winter_snow_density, 175)
        self.assertTrue(page._particles_choice.isHidden())
        self.assertNotEqual(app.palette().color(QPalette.ColorRole.Link).name(), before)
        page._snow_choice.setChecked(False)
        self.assertFalse(page._snow_density.isEnabled())
        self.assertFalse(win.engine.config.particle_count)
        win._save()
        saved = win._store.load().appearance
        self.assertTrue(saved.winter_theme)
        self.assertFalse(saved.winter_snow)
        self.assertEqual(saved.winter_snow_density, 175)
        self.assertEqual(saved.custom_themes, look.custom_themes)

        choice.setCurrentIndex(choice.findData("standard"))
        self.assertFalse(win.bg._winter)
        self.assertEqual(win.bg._custom_background, (colors, "horizontal"))
        self.assertEqual(win.home.sphere._color, "#6644DD")
        self.assertEqual(app.palette().color(QPalette.ColorRole.Link).name(), before)
        self.assertTrue(page._custom_theme_button.isEnabled())
        self.assertTrue(page._snow_choice.isHidden())
        self.assertTrue(page._snow_density.isHidden())
        self.assertFalse(page._particles_choice.isHidden())
        self.assertTrue(win.engine.config.particle_count)
        self.assertTrue(win.engine.config.rain_columns)
        win._save()
        self.assertFalse(win._store.load().appearance.winter_theme)

    @unittest.skipUnless(REAL_QT, "compute controls need real Qt signals")
    def test_chat_compute_choice_persists_and_reports_actual_runtime(self):
        from unittest.mock import patch

        from jarvisai.chat.local_models import ComputeRuntime
        from jarvisai.system.monitor import ProcessLoad

        win = self.make()
        self.assertIsNone(win.settings_page._dev_panel)
        self.assertIsNotNone(win.settings_page.context_choice)
        chat = win.chat
        self.assertEqual(chat._compute.count(), 3)
        chat._compute.setCurrentIndex(chat._compute.findData("hybrid"))
        self.assertEqual(win._settings.performance.llm_device, "hybrid")
        win._save()
        self.assertEqual(win._store.load().performance.llm_device, "hybrid")
        with patch.object(win.local_models, "compute_runtime",
                          return_value=ComputeRuntime(123, "gpu", (27, 27))), patch.object(
                chat._load_monitor, "sample", return_value=ProcessLoad(12.0, 72.0)):
            chat._refresh_compute_load()
        self.assertIn("12%", chat._load_label.text())
        self.assertIn("72%", chat._load_label.text())
        self.assertIn("27 из 27", chat._load_label.text())
        self.assertIn("следующим сообщением", chat._load_label.text())

    @unittest.skipUnless(REAL_QT, "context controls need real Qt")
    def test_manual_context_choice_follows_plan_and_persists(self):
        from unittest.mock import patch

        win = self.make()
        choice = win.settings_page.context_choice
        self.assertFalse(choice.isEnabled())
        self.assertEqual(choice.count(), 1)
        win.set_entitlement_plan(Tier.PRO)
        self.assertTrue(choice.isEnabled())
        self.assertGreaterEqual(choice.findData(64000), 0)
        self.assertGreaterEqual(choice.findData(4000), 0)
        win.settings_page.set_context_ceiling(32000)
        self.assertGreaterEqual(choice.findData(98000), 0)
        row = choice.findData(64000)
        self.assertGreaterEqual(row, 0)
        with patch.object(win.chat, "is_busy", return_value=False), patch.object(
                win.settings_page, "developer_context_busy", return_value=False):
            choice.setCurrentIndex(row)
            choice.activated.emit(row)
        self.assertEqual(win._settings.chat.context_tokens, 64000)
        self.assertIn("не поместится", win.settings_page.context_note.text())
        win._save()
        self.assertEqual(win._store.load().chat.context_tokens, 64000)
        win.set_entitlement_plan(Tier.FREE)
        self.assertFalse(choice.isEnabled())
        self.assertEqual(choice.currentData(), 0)
        self.assertEqual(win._settings.chat.context_tokens, 64000)

    @unittest.skipUnless(REAL_QT, "chevron palette needs real Qt")
    def test_chat_chevron_updates_when_switching_theme(self):
        win = self.make()
        button = win.workspace.chat_toggle
        checked = button.isChecked()

        def icon_lightness():
            image = button.icon().pixmap(48, 48).toImage()
            return max((color.lightness() for y in range(image.height()) for x in range(image.width())
                        if (color := image.pixelColor(x, y)).alpha() > 200), default=0)

        self.assertGreater(icon_lightness(), 220)
        combo = win.settings_page._theme_choice
        combo.setCurrentIndex(combo.findData("light"))
        self.app.processEvents()
        self.assertLess(icon_lightness(), 100)
        self.assertEqual(button.isChecked(), checked)

    @unittest.skipUnless(REAL_QT, "render the actual panel brushes")
    def test_panel_opacity_across_pages(self):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QFrame, QStyle, QStyleOption
        win = self.make()
        win.show()
        win.chat._append_message("assistant", "Reply", model_id="jarvis-lite", persist=False)
        panels = (win.chat.findChild(QFrame, "llmComposer"), win.chat.findChild(QFrame, "chatBubble"),
                  win.jarvis_chat.findChild(QFrame, "jarvisComposer"), win.subscription_page._current_panel,
                  next(w for w in win.macros_page.findChildren(QFrame) if w.property("automationPanel")))
        for mode in ("light", "dark"):
            win._settings.appearance.theme = mode
            for opacity in (0, .6, 1):
                win._settings.appearance.panel_opacity = opacity
                win._apply_panel_opacity()
                self.app.processEvents()
                for panel in panels:
                    image = QImage(panel.size(), QImage.Format.Format_ARGB32)
                    image.fill(Qt.GlobalColor.transparent)
                    painter = QPainter(image)
                    option = QStyleOption()
                    option.initFrom(panel)
                    panel.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, panel)
                    painter.end()
                    alpha = image.pixelColor(image.width() // 2, image.height() // 2).alpha()
                    with self.subTest(mode=mode, opacity=opacity, panel=panel.objectName()):
                        if opacity == .6:
                            self.assertTrue(0 < alpha < 255)
                        else:
                            self.assertEqual(alpha, int(opacity * 255))

    @unittest.skipUnless(REAL_QT, "message headings need Qt")
    def test_chat_history_remembers_actual_answer_model(self):
        from PySide6.QtWidgets import QLabel
        from jarvisai.storage.history import HistoryStore
        win = self.make()
        path = self.tmp / "history.sqlite"
        history = HistoryStore(path)
        for model in ("jarvis-nano", "jarvis-lite", "jarvis-pro", ""):
            history.add_chat_message("assistant", "Reply", model_id=model)
        history.close()
        history = HistoryStore(path)
        self.addCleanup(history.close)
        win.chat.load_history(history.recent_chat_messages(), [])
        labels = {label.text() for label in win.chat.findChildren(QLabel)}
        self.assertTrue({"Jarvis Nano", "Jarvis Lite", "Jarvis Medium", "Jarvis"} <= labels)

    @unittest.skipUnless(REAL_QT, "message times and locked entries need Qt")
    def test_ai_chat_shows_saved_times_and_locked_models(self):
        from datetime import datetime
        from PySide6.QtWidgets import QFrame, QLabel
        from jarvisai.storage.history import HistoryStore
        from jarvisai.ui.pages.chat_page import _PLAN_ROLE

        win = self.make()
        history = HistoryStore(self.tmp / "chat-times.sqlite")
        self.addCleanup(history.close)
        history.add_chat_message("user", "Question", ts=datetime(2026, 11, 28, 23, 10).timestamp())
        history.add_chat_message("assistant", "Answer", model_id="jarvis-nano",
                                 ts=datetime(2026, 11, 28, 23, 11).timestamp())
        chat = win.chat
        chat.load_history(history.recent_chat_messages(), [])
        bubbles = chat.findChildren(QFrame, "chatBubble")
        for bubble, position, clock in zip(bubbles, (0, -1), ("23:10", "23:11")):
            header = bubble.layout().itemAt(0).layout()
            index = position if position >= 0 else header.count() - 1
            label = header.itemAt(index).widget()
            self.assertIsInstance(label, QLabel)
            self.assertEqual(label.text(), clock)
        self.assertEqual(len(bubbles), 2)
        chat._catalog_rows = win.local_models.catalog(include_locked=True)
        chat._rebuild_model_combo()
        models = chat._model
        ultra = models.findData("jarvis-ultra")
        self.assertGreaterEqual(ultra, 0)
        row = next(r for r in chat._catalog_rows if r["id"] == "jarvis-ultra")
        self.assertEqual(models.model().item(ultra).isEnabled(), not row["locked"])
        if not row["locked"]:
            self.assertIsNone(models.itemData(ultra, _PLAN_ROLE))
        elif row.get("fit") == "impossible":
            self.assertEqual(models.itemData(ultra, _PLAN_ROLE), win._tr.t("chat.fit.impossible"))
        self.assertEqual(models.currentData(), "jarvis-nano")

    def test_settings_change_is_applied_and_sanitized(self):
        win = self.make()
        win._settings.performance.eco_mode = True
        win._settings.performance.fps_limit = 9999
        win._on_settings_changed()
        self.assertLessEqual(win.engine.config.fps, 20)
        self.assertEqual(win._settings.performance.fps_limit, 120)

    def test_resource_snapshot_na_values_accepted(self):
        win = self.make()
        win.home.update_resources(ResourceSnapshot(None, None, None, None, None, None), None)
        win.home.update_resources(ResourceSnapshot(12.0, 34.0, 5.4, 16.0, "GPU", 8.0), 30.0)

    def test_language_switch_retranslates(self):
        win = self.make()
        win._settings.general.language = "en"
        win._tr.set_language("en")
        win._retranslate()

    def test_advance_without_timer(self):
        win = self.make()
        win.advance(10, cursor=(0.8, 0.2))
        self.assertGreater(win.engine.state.focus[0], 0.5)

    @unittest.skipIf(REAL_QT, "с настоящим Qt отрисовку проверяет grab() ниже")
    def test_paint_code_paths_execute(self):
        """На заглушке исполняем весь код отрисовки: ловим ошибки в нашей арифметике и массивах."""
        win = self.make()
        win.advance(30, cursor=(0.6, 0.4))
        for state in AssistantState:
            win.set_assistant_state(state)
            win.set_level(0.8)
            win.advance(40)
            win.bg.last_paint_ms = win.home.sphere.last_paint_ms = 0.0
            win.bg.advance()
            win.bg.paintEvent(_FakePaintEvent(_Rect(0, 0, 1280, 760)))      # полный кадр
            win.bg.paintEvent(_FakePaintEvent(_Rect(300, 100, 900, 700)))   # только область сферы
            win.home.sphere.paintEvent(None)
            self.assertGreater(win.bg.last_paint_ms, 0.0, "advance не дошёл до конца")
            self.assertGreater(win.home.sphere.last_paint_ms, 0.0, "paintEvent сферы не дошёл до конца")
            win.home.mic.paintEvent(None)
            win.bottom.led.paintEvent(None)
            win.home.paintEvent(None)
        win.home.update_resources(ResourceSnapshot(12.0, 34.0, 5.4, 16.0, "GPU", 8.0), 30.0)
        win.home.resources.paintEvent(None)
        win.bottom.meter.set_level(0.5)
        win.bottom.meter.paintEvent(None)
        for btn in win.sidebar._buttons:
            btn.paintEvent(None)

    def test_tick_runs_for_every_state_and_page(self):
        """_tick — наш код, вызывается напрямую (исключения в нём не проглатываются Qt)."""
        win = self.make(demo=True)
        for page in (0, 1, 2, 3, 0):
            win.sidebar.select_page(page)
            for _ in range(8):
                win._tick()
        for _ in range(7):
            win._on_mic_clicked()
            for _ in range(5):
                win._tick()

    def test_sphere_layer_is_cached_between_frames(self):
        """Дорогой слой сферы пересобирается не каждый кадр: при тех же параметрах — из кэша."""
        win = self.make()
        win.advance(10)
        sphere = win.home.sphere
        sphere.paintEvent(None)
        n = sphere.layer_renders
        sphere.paintEvent(None)
        sphere.paintEvent(None)
        self.assertEqual(sphere.layer_renders, n)             # ничего не менялось — пересборок нет
        win.advance(60, dt=1 / 30)                            # сфера повернулась — слой обязан обновиться
        sphere.paintEvent(None)
        self.assertGreater(sphere.layer_renders, n)

    def test_background_base_is_rebuilt_only_when_something_changed(self):
        win = self.make(demo=False)
        win.advance(5)
        bg = win.bg
        bg.advance()
        n = bg.base_rebuilds
        bg.advance()
        bg.advance()
        self.assertEqual(bg.base_rebuilds, n)                 # курсор и состояние не менялись
        win.engine.step(1.0 / 30, (0.95, 0.05), 0.0)          # курсор ушёл далеко
        for _ in range(60):
            win.engine.step(1.0 / 30, (0.95, 0.05), 0.0)
        bg.advance()
        self.assertGreater(bg.base_rebuilds, n)

    def test_state_changes_play_matching_sounds(self):
        backend = _RecordingBackend()
        clock = [0.0]
        snd = SoundManager(backend, volume=0.8, clock=lambda: clock[0])
        win = self.make(demo=True, sounds=snd)
        played = []
        real_play = snd.play
        snd.play = lambda name, gain=1.0, **kw: (played.append(name), real_play(name, gain, **kw))[1]
        for state in (AssistantState.LISTENING, AssistantState.THINKING, AssistantState.ACTING,
                      AssistantState.IDLE, AssistantState.ERROR, AssistantState.IDLE):
            clock[0] += 1.0
            win.set_assistant_state(state)
        self.assertEqual(played, ["listen_start", "listen_stop", "success", "error"])
        self.assertGreater(backend.starts, 0)

    def test_voice_capture_and_speech_interrupt_ui_sounds(self):
        from jarvisai.voice.phase import VoicePhase

        win = self.make(sounds=SoundManager(_RecordingBackend()))
        self.assertTrue(win.play_ui_sound("boot"))
        win.set_voice_phase(VoicePhase.COMMAND_LISTENING)
        self.assertFalse(win.play_ui_sound("dialog_open"))
        self.assertFalse(win.sounds._mixer.active())
        win.set_voice_phase(VoicePhase.RESPONSE_SPEAKING)
        self.assertFalse(win.play_ui_sound("hover"))
        win.set_voice_phase(VoicePhase.STANDBY)
        self.assertTrue(win.play_ui_sound("dialog_open"))

    @unittest.skipUnless(REAL_QT, "the countdown runs in the native title bar")
    def test_title_bar_countdown_updates_all_active_timers_across_pages(self):
        from jarvisai.tools.timers import TimerService

        win = self.make()
        current = [0.0]
        timers = TimerService(lambda: current[0])
        badge = win.titlebar.timers
        self.assertTrue(badge.isHidden())
        timers.start(3603, "Длинный таймер")
        timers.start(8, "Чай & лимон")
        badge.set_timers(timers.remaining())
        self.assertFalse(badge.isHidden())
        self.assertIn("00:08", badge.text())
        self.assertIn("+1", badge.text())
        short, long = badge.menu().actions()
        self.assertIn("Чай && лимон", short.text())
        self.assertIn("01:00:03", long.text())
        current[0] += 2
        win._on_page(2)
        badge.set_timers(timers.remaining())
        self.assertFalse(badge.isHidden())
        self.assertIn("00:06", badge.text())
        self.assertIs(short, badge.menu().actions()[0])
        current[0] = 8.0
        self.assertEqual(timers.expired()[0].name, "Чай & лимон")
        badge.set_timers(timers.remaining())
        self.assertIn("59:55", badge.text())
        timers.cancel("Длинный таймер")
        badge.set_timers(timers.remaining())
        self.assertTrue(badge.isHidden())

    def test_boot_sound_plays_once_on_first_show(self):
        win = self.make()
        played = []
        win.sounds.play = lambda name, gain=1.0, **kw: played.append(name)
        win._apply_timers = lambda: None
        win.showEvent(_show_event())
        win.showEvent(_show_event())
        self.assertEqual(played.count("boot"), 1)

    def test_sound_settings_apply_live_and_toggle_can_silence(self):
        win = self.make(sounds=SoundManager(_RecordingBackend()))
        win._settings.sounds.enabled = False
        win._on_settings_changed()
        self.assertFalse(win.sounds.play("click"))
        win._settings.sounds.enabled = True
        win._on_settings_changed()
        self.assertTrue(win.sounds.play("notify"))

    @unittest.skipUnless(REAL_QT, "requires real window visibility and timers")
    def test_idle_audio_stream_released_while_window_is_hidden(self):
        from unittest.mock import Mock
        from jarvisai.audio.manager import IDLE_CLOSE_SECONDS

        time = [0.0]
        backend = Mock()
        backend.set_device.return_value = False
        manager = SoundManager(backend, clock=lambda: time[0])
        win = self.make(sounds=manager)
        win.show()
        self.app.processEvents()
        self.assertTrue(backend.start.called)
        win.hide()
        self.app.processEvents()
        self.assertFalse(win._res_timer.isActive())
        self.assertTrue(win._sound_idle_timer.isActive())
        manager._mixer.render(100_000)
        win._sound_idle_timer.timeout.emit()
        time[0] += IDLE_CLOSE_SECONDS + 0.1
        win._sound_idle_timer.timeout.emit()
        backend.stop.assert_called_once()

    def test_navigation_and_actions_trigger_sounds(self):
        win = self.make()
        played = []
        win.sounds.play = lambda name, gain=1.0, **kw: played.append(name)
        win._on_page(2)                       # Stage 6.4G: 0 рабочее пространство, 1 ИИ-чат, 2 настройки, 3 подписка
        win._on_page(2)                       # та же страница — без повторного звука
        win._on_page(1)
        win._on_page(0)
        win._on_mic_clicked()
        self.assertEqual(played, ["nav_settings", "nav_chat", "nav_home", "denied"])

    def test_volume_slider_sets_master_volume_and_saves_it(self):
        """Нижний ползунок раньше менял только число в настройках и ничего не слышалось."""
        snd = SoundManager(_RecordingBackend(), volume=0.8)
        win = self.make(sounds=snd)
        win._on_volume(0.25)
        self.assertAlmostEqual(snd.master, 0.25)
        self.assertAlmostEqual(win._settings.general.master_volume, 0.25)
        win._on_volume(0.0)
        self.assertEqual(snd.master, 0.0)
        self.assertFalse(snd.play("click"))                 # громкость 0 — тишина
        win._on_volume(0.9)
        self.assertTrue(snd.play("click"))

    def test_volume_change_gives_audible_feedback_that_climbs_in_pitch(self):
        backend = _RecordingBackend()
        clock = [0.0]
        snd = SoundManager(backend, volume=0.8, clock=lambda: clock[0])
        win = self.make(sounds=snd)
        picked = []
        real_play = snd.play
        snd.play = lambda name, gain=1.0, **kw: (picked.append((name, kw.get("variant"))),
                                                 real_play(name, gain, **kw))[1]
        for v in (0.1, 0.5, 1.0):
            clock[0] += 1.0
            win._on_volume(v)
        variants = [var for name, var in picked if name == "volume_tick"]
        self.assertEqual(len(variants), 3)
        self.assertEqual(variants, sorted(variants))
        self.assertLess(variants[0], variants[-1])

    def test_master_volume_from_settings_is_applied_at_start(self):
        from jarvisai.ui.main_window import MainWindow
        settings = AppSettings()
        settings.general.master_volume = 0.35
        snd = SoundManager(_RecordingBackend())
        win = MainWindow(settings, SettingsStore(Path(tempfile.mkdtemp()) / "s.json"), sounds=snd)
        self.addCleanup(dispose_window, win)
        self.assertAlmostEqual(snd.master, 0.35)

    def test_panel_opacity_setting_reaches_every_panel(self):
        win = self.make()
        got = {}
        win.home.resources.set_opacity = lambda v: got.__setitem__("resources", v)
        win.settings_page.set_panel_opacity = lambda v: got.__setitem__("settings", v)
        win.sidebar.set_opacity = lambda v: got.__setitem__("sidebar", v)
        win._settings.appearance.panel_opacity = 0.3
        win._on_settings_changed()
        self.assertEqual(got, {"resources": 0.3, "settings": 0.3, "sidebar": 0.3})

    def test_every_settings_tooltip_exists_in_both_languages(self):
        from jarvisai.i18n.strings import STRINGS
        tips = [k for k in STRINGS["ru"] if k.endswith(".tip")]
        self.assertGreaterEqual(len(tips), 10)
        for k in tips:
            self.assertTrue(STRINGS["en"].get(k), k)

    @unittest.skipUnless(REAL_QT, "нужен настоящий PySide6")
    def test_bottom_bar_shows_volume_percent(self):
        win = self.make()
        win.bottom._on_slider(37)
        self.assertEqual(win.bottom._vol_text.text(), "37%")
        win.bottom.set_volume(0.5)
        self.assertEqual(win.bottom._vol_text.text(), "50%")

    def test_resource_values_are_tinted_only_when_load_is_high(self):
        win = self.make()
        panel = win.home.resources
        panel._tint("cpu", 40.0)
        self.assertEqual(panel._levels["cpu"], 0)
        panel._tint("cpu", 80.0)
        self.assertEqual(panel._levels["cpu"], 1)
        panel._tint("cpu", 95.0)
        self.assertEqual(panel._levels["cpu"], 2)
        panel._tint("cpu", None)
        self.assertEqual(panel._levels["cpu"], 0)

    @unittest.skipUnless(REAL_QT, "resource label fonts need real Qt")
    def test_gpu_and_cpu_percentages_use_the_same_regular_font(self):
        panel = self.make().home.resources
        cpu, gpu = (panel._values[key] for key in ("cpu", "gpu"))
        for compact in (False, True):
            panel.set_compact(compact)
            for load, level in ((33.0, 0), (80.0, 1), (95.0, 2), (33.0, 0)):
                panel._tint("gpu", load)
                self.assertEqual(panel._levels["gpu"], level)
                self.assertFalse(gpu.font().bold())
                self.assertEqual(gpu.font().weight(), cpu.font().weight())
                self.assertEqual(gpu.font().pointSizeF(), cpu.font().pointSizeF())

    def test_log_button_opens_dialog_with_rows_from_history(self):
        import jarvisai.ui.main_window as mw
        seen = {}
        class _Dlg:
            def __init__(self, tr, rows, parent=None): seen["rows"] = rows
            def set_clear_callback(self, callback): seen["clear"] = callback
            def exec(self): return 0
            def deleteLater(self): pass
        class _Hist:
            def clear_actions(self): pass
            def recent_actions(self, n): return [{"ts": 0, "tool": "web.search", "ok": True, "message": "Готово"}]
        old = mw.ActionLogDialog
        mw.ActionLogDialog = _Dlg
        try:
            win = self.make()
            win._show_log()
            self.assertEqual(seen["rows"], [])               # ядро не подключено — журнал пуст
            win.history = _Hist()
            win._show_log()
            self.assertEqual(seen["rows"][0]["tool"], "web.search")
        finally:
            mw.ActionLogDialog = old

    def test_panel_alpha_scales_around_default(self):
        from jarvisai.ui import theme
        self.assertAlmostEqual(theme.panel_alpha(0.62, theme.DEFAULT_PANEL_OPACITY), 0.62)
        self.assertLess(theme.panel_alpha(0.62, 0.2), theme.panel_alpha(0.62, 0.6))
        self.assertLess(theme.panel_alpha(0.62, 0.6), theme.panel_alpha(0.62, 1.0))
        self.assertLessEqual(theme.panel_alpha(0.7, 1.0), 1.0)

    def test_window_buttons_have_their_own_sounds(self):
        win = self.make()
        played = []
        win.sounds.play = lambda name, gain=1.0, **kw: played.append(name)
        for method in ("showMinimized", "showMaximized", "showNormal"):      # настоящее окно не трогаем
            setattr(win, method, lambda: None)
        win._minimize()
        win.isMaximized = lambda: False
        win._toggle_maximize()
        win.isMaximized = lambda: True
        win._toggle_maximize()
        self.assertEqual(played, ["win_minimize", "win_maximize", "win_restore"])

    def test_demo_can_start_in_a_given_state_and_continue_the_cycle(self):
        win = self.make(demo=True)
        win.start_in_state(AssistantState.THINKING)
        self.assertEqual(win.engine.assistant_state, AssistantState.THINKING)
        win._on_mic_clicked()
        self.assertEqual(win.engine.assistant_state, AssistantState.ACTING)

    def test_background_skips_redraw_when_nothing_moves(self):
        win = self.make(sounds=SoundManager(_RecordingBackend()))
        win._settings.appearance.winter_theme = False
        win._settings.appearance.digital_rain = False
        win._settings.appearance.particles = False
        win._on_settings_changed()
        win.advance(2)
        self.assertFalse(win.bg.advance(), "фон без дождя и частиц и с неизменным слоем не должен просить перерисовку")

    def test_background_requests_redraw_while_rain_moves(self):
        win = self.make()
        win._settings.appearance.winter_theme = False
        win._on_settings_changed()
        win.advance(2)
        self.assertTrue(win.bg.advance())

    def test_high_fps_setting_keeps_sphere_dirty_rect_small(self):
        win = self.make()
        rect = win.home.sphere.dirty_rect()
        self.assertGreater(rect.width(), 0)
        self.assertLessEqual(rect.width(), win.home.sphere.width())
        self.assertLessEqual(rect.height(), win.home.sphere.height())

    @unittest.skipUnless(REAL_QT, "нужен настоящий PySide6")
    def test_render_produces_non_blank_image(self):
        win = self.make()
        win.advance(30, cursor=(0.7, 0.3))
        win.home.sphere.last_paint_ms = 0.0
        img = win.grab().toImage()
        self.assertEqual((img.width(), img.height()), (1280, 760))
        colors = {img.pixelColor(x, y).rgb() for x in range(0, 1280, 80) for y in range(0, 760, 60)}
        self.assertGreater(len(colors), 20)
        # last_paint_ms выставляется в самом конце: фон — в advance (его исключения не проглатываются),
        # сфера — в paintEvent (его исключения Qt проглатывает, поэтому проверяем по значению)
        self.assertGreater(win.bg.last_paint_ms, 0.0, "фон не дорисован")
        self.assertGreater(win.home.sphere.last_paint_ms, 0.0, "сфера не дорисована")

    @unittest.skipUnless(REAL_QT, "нужен настоящий PySide6")
    def test_render_all_pages_states_and_languages(self):
        from PySide6.QtWidgets import QApplication
        win = self.make()
        win.show()
        QApplication.processEvents()
        try:
            for lang in ("ru", "en"):
                win._settings.general.language = lang
                win._tr.set_language(lang)
                for page in (0, 1, 2, 3):
                    win.sidebar.select_page(page)
                    for state in AssistantState:
                        win.set_assistant_state(state)
                        win.set_level(0.6)
                        win.advance(3)
                        QApplication.processEvents()
                        self.assertFalse(win.grab().isNull())
            win.sidebar.toggle_collapsed()
            QApplication.processEvents()
            self.assertFalse(win.grab().isNull())
            win.home.update_resources(ResourceSnapshot(None, None, None, None, None, None), None)
            win.sidebar.select_page(0)
            self.assertFalse(win.grab().isNull())
        finally:
            win.close()




@unittest.skipUnless(REAL_QT, "нужен настоящий PySide6")
class EcoLocksFpsSliderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def _page(self, **perf):
        from PySide6.QtWidgets import QCheckBox, QSlider
        from jarvisai.ui.pages.settings_page import SettingsPage
        from jarvisai.ui.qt_i18n import QtTranslator
        st = AppSettings()
        for k, v in perf.items():
            setattr(st.performance, k, v)
        tr = QtTranslator("ru")
        page = SettingsPage(st, tr)
        fps = next(x for x in page.findChildren(QSlider) if x.minimum() == 10 and x.maximum() == 120)
        eco = next(c for c in page.findChildren(QCheckBox) if c.text() == tr.t("settings.eco"))
        return st, fps, eco

    def test_slider_enabled_when_eco_off(self):
        st, fps, eco = self._page(fps_limit=90)
        self.assertTrue(fps.isEnabled())
        self.assertEqual(fps.value(), 90)

    def test_eco_disables_slider_keeps_saved_limit(self):
        st, fps, eco = self._page(fps_limit=90)
        eco.setChecked(True)
        self.assertFalse(fps.isEnabled())
        self.assertEqual(fps.value(), 20)
        self.assertEqual(st.performance.fps_limit, 90)
        eco.setChecked(False)
        self.assertTrue(fps.isEnabled())
        self.assertEqual(fps.value(), 90)

    def test_starts_locked_if_eco_saved_on(self):
        st, fps, eco = self._page(fps_limit=60, eco_mode=True)
        self.assertFalse(fps.isEnabled())


@unittest.skipUnless(REAL_QT, "нужен настоящий PySide6")
class SettingsControlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def make_page(self):
        from jarvisai.ui.pages.settings_page import SettingsPage
        from jarvisai.ui.qt_i18n import QtTranslator
        page = SettingsPage(AppSettings(), QtTranslator("ru"))
        self.addCleanup(dispose_window, page)
        return page

    def test_panel_opacity_applies_once_when_drag_ends(self):
        from PySide6.QtWidgets import QSlider
        page = self.make_page()
        commits = []
        page.opacity_changed.connect(lambda: commits.append(page._s.appearance.panel_opacity))
        slider = next(w for w in page.findChildren(QSlider) if not w.hasTracking())
        slider.setSliderDown(True)
        for value in (59, 52, 48, 33):
            slider.setSliderPosition(value)
        self.assertEqual(commits, [])
        self.assertEqual(page._s.appearance.panel_opacity, .6)
        slider.setSliderDown(False)
        self.assertEqual(commits, [.33])

    def test_wheel_leaves_all_settings_values_unchanged(self):
        from PySide6.QtCore import QPoint, QPointF, Qt
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtWidgets import QComboBox

        page = self.make_page()
        page.set_voice_devices({
            "inputs": [f"Microphone {i}" for i in range(40)],
            "outputs": ["Speakers"],
            "voices": [{"name": "Voice", "id": "test", "lang": "en"}],
        })
        page.resize(840, 480)
        page.show()

        def wheel(widget):
            event = QWheelEvent(QPointF(10, 10), QPointF(widget.mapToGlobal(QPoint(10, 10))),
                                QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                                Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
            self.app.sendEvent(widget, event)

        combos = page.findChildren(QComboBox)
        self.assertEqual(len(combos), 12)
        for combo in combos:
            before = combo.currentIndex()
            wheel(combo)
            self.assertEqual(combo.currentIndex(), before)

        page._mic.showPopup()
        self.app.processEvents()
        view = page._mic.view()
        scrollbar = view.verticalScrollBar()
        self.assertGreater(scrollbar.maximum(), scrollbar.minimum())
        before = scrollbar.value()
        wheel(view.viewport())
        wheel(scrollbar)
        self.assertEqual(scrollbar.value(), before)
        page._mic.hidePopup()

        packs = page._pack_choice
        packs.setMaxVisibleItems(4)
        for index in range(80):
            packs.addItem(f"Voice pack {index}")
        packs.setCurrentIndex(0)
        packs.showPopup()
        self.app.processEvents()
        view = packs.view()
        self.assertGreater(view.verticalScrollBar().maximum(), 0)
        view.verticalScrollBar().setValue(0)
        wheel(view.viewport())
        self.assertGreater(view.verticalScrollBar().value(), 0)
        self.assertEqual(packs.currentIndex(), 0)
        packs.hidePopup()

    def test_pro_voice_catalog_refresh_updates_status_and_retains_selected_pack(self):
        from unittest.mock import patch

        page = self.make_page()
        free_packs = page._pack_choice
        free_names = [free_packs.itemData(index)[1] for index in range(free_packs.count())]
        self.assertIn("Tatiana", free_names)
        self.assertNotIn("Cori Neural", free_names)
        page.set_chat_context_tier(Tier.PRO)
        packs = page._pack_choice
        names = [packs.itemData(index)[1] for index in range(packs.count())]
        self.assertIn("Tatiana", names)
        self.assertIn("Cori Neural", names)
        packs.setCurrentIndex(names.index("Cori Neural"))
        self.assertIn("Не установлен", packs.currentText())
        with patch("jarvisai.ui.pages.settings_page.VoiceInstallDialog") as factory:
            factory.return_value.installed = True
            refreshed = []
            page.voice_refresh.connect(lambda: refreshed.append(True))
            page._activate_pack_action()
            factory.return_value.exec.assert_called_once_with()
        self.assertEqual(factory.call_args.args[3], ["--voice", "en_GB-cori-high"])
        self.assertEqual(refreshed, [True])

        token = "piper:en_GB-cori-high"
        page.set_voice_devices({"voices": [{"id": token, "lang": "en", "name": "Cori Neural"}]})
        self.assertEqual(packs.currentData(), ("en", "Cori Neural", token))
        self.assertTrue(packs.currentText().endswith("Установлен"))
        page._activate_pack_action()
        self.assertEqual(page._s.voice.preferred_voice("en"), token)
        page.set_chat_context_tier(Tier.FREE)
        self.assertEqual(page._voice_choices["en"].findData(token), -1)
        self.assertEqual(page._s.voice.preferred_voice("en"), token)

    def test_immediate_microphone_failure_reenables_retry(self):
        page = self.make_page()
        page.voice_test_mic.connect(lambda: page.mic_test_done("", 0.0, "worker"))
        page._btn_mic.click()
        self.assertTrue(page._btn_mic.isEnabled())
        self.assertEqual(page._test_label.text(), page._tr.t("settings.voice.test_failed"))


class ActionLogFormatTests(unittest.TestCase):
    def test_row_is_formatted_with_status(self):
        from jarvisai.i18n.strings import Translator
        from jarvisai.ui.dialogs import format_action
        tr = type("T", (), {"t": staticmethod(Translator("ru").t)})()
        line = format_action({"ts": 0, "tool": "files.create_folder", "ok": False, "message": "Не удалось"}, tr)
        self.assertIn("files.create_folder", line)
        self.assertIn("ошибка", line)
        self.assertIn("Не удалось", line)

if __name__ == "__main__":
    unittest.main()
