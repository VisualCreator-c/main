"""Stage 6.4G — единое рабочее пространство и анимации центральной кнопки по фазам голоса.

Без реального PySide6 окно строится на заглушке (tests/fake_qt.py): проверяется наш Python-код, но не рисование.
Тесты с пометкой real_qt_only выполняются только с настоящим PySide6 (offscreen). Микрофон, TTS, LLM и рабочий
стол не используются.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

def _real_qt_available() -> bool:
    mod = sys.modules.get("PySide6")
    if mod is not None:                       # уже загружен: настоящий Qt или заглушка другого модуля
        return not getattr(mod, "_JARVIS_FAKE", False)
    try:
        return importlib.util.find_spec("PySide6") is not None
    except (ImportError, ValueError):
        return False


REAL_QT = _real_qt_available()
_installed_stub = False
VV = WP = None                                # jarvisai.ui.* импортируются в setUpModule (после установки заглушки)


def setUpModule():
    """Заглушка Qt ставится здесь (не при импорте), чтобы не сбивать определение Qt в соседних модулях."""
    global _installed_stub, VV, WP
    if REAL_QT:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    elif "PySide6" not in sys.modules:
        from tests import fake_qt
        fake_qt.install()
        _installed_stub = True
    VV = importlib.import_module("jarvisai.ui.voice_visuals")
    WP = importlib.import_module("jarvisai.ui.pages.workspace_page")


def tearDownModule():
    if _installed_stub:
        for name in [n for n in sys.modules if n == "PySide6" or n.startswith("PySide6.")
                     or n.startswith("jarvisai.ui")]:
            del sys.modules[name]


from jarvisai.core.types import AssistantState as S  # noqa: E402
from jarvisai.settings.schema import AppSettings, SettingsStore  # noqa: E402
from jarvisai.voice.phase import VoicePhase as V  # noqa: E402
from tests.qt_cleanup import dispose_window, final_flush  # noqa: E402

real_qt_only = unittest.skipUnless(REAL_QT, "needs real PySide6 (offscreen)")
CANONICAL = [V.STANDBY, V.WAKE_ACK_PROCESSING, V.ACK_SPEAKING, V.COMMAND_LISTENING,
             V.COMMAND_PROCESSING, V.RESPONSE_SPEAKING, V.ERROR]


class VisualMappingTests(unittest.TestCase):                                         # 13
    def test_every_phase_has_exactly_one_animation(self):
        self.assertEqual(set(VV.PHASE_ANIMATION), set(CANONICAL))
        for phase in V:
            self.assertIn(VV.animation_for(phase), VV.ButtonAnimation)

    def test_required_states_are_visually_distinct(self):
        anims = [VV.PHASE_ANIMATION[p] for p in CANONICAL]
        self.assertEqual(len(set(anims)), len(anims))
        self.assertNotEqual(VV.PHASE_ANIMATION[V.WAKE_ACK_PROCESSING], VV.PHASE_ANIMATION[V.COMMAND_PROCESSING])
        self.assertNotEqual(VV.PHASE_ANIMATION[V.WAKE_ACK_PROCESSING], VV.PHASE_ANIMATION[V.COMMAND_LISTENING])
        self.assertNotEqual(VV.PHASE_ANIMATION[V.ACK_SPEAKING], VV.PHASE_ANIMATION[V.COMMAND_LISTENING])

    def test_spec_names_are_aliases_of_canonical_phases(self):
        self.assertIs(V.IDLE, V.STANDBY)
        self.assertIs(V.WAKE_WORD_STANDBY, V.STANDBY)
        self.assertIs(V.ACKNOWLEDGEMENT_SPEAKING, V.ACK_SPEAKING)

    def test_standby_is_calm_and_needs_no_frames(self):
        self.assertIs(VV.animation_for(V.STANDBY, S.IDLE), VV.ButtonAnimation.CALM)
        self.assertNotIn(VV.ButtonAnimation.CALM, VV.NEEDS_FRAMES)
        for phase in CANONICAL[1:]:
            self.assertIn(VV.PHASE_ANIMATION[phase], VV.NEEDS_FRAMES)

    def test_demo_mode_falls_back_to_assistant_state(self):
        self.assertIs(VV.animation_for(V.STANDBY, S.LISTENING), VV.ButtonAnimation.LISTEN_WAVE)
        self.assertIs(VV.animation_for(V.STANDBY, S.THINKING), VV.ButtonAnimation.COMMAND_ORBIT)

    def test_ack_preparation_never_looks_like_command_listening_on_sphere(self):
        self.assertIsNot(VV.engine_state_for(V.WAKE_ACK_PROCESSING, S.LISTENING), S.LISTENING)
        self.assertIs(VV.engine_state_for(V.ACK_SPEAKING, S.LISTENING), S.SPEAKING)
        self.assertIs(VV.engine_state_for(V.COMMAND_LISTENING, S.LISTENING), S.LISTENING)
        self.assertIs(VV.engine_state_for(V.STANDBY, S.IDLE), S.IDLE)

    def test_layout_rules(self):
        self.assertEqual(WP.layout_mode(WP.WIDE_MIN), "wide")
        self.assertEqual(WP.layout_mode(WP.WIDE_MIN - 1), "narrow")
        for w in (300, 900, 1400, 4000):
            self.assertTrue(WP.HUB_MIN <= WP.hub_width(w) <= WP.HUB_MAX)


class WindowCase(unittest.TestCase):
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
        self._errors = []
        self._old_hook = sys.excepthook
        sys.excepthook = lambda t, v, tb: self._errors.append(f"{t.__name__}: {v}")

    def tearDown(self):
        sys.excepthook = self._old_hook
        self.assertEqual(self._errors, [], "исключения внутри обработчиков Qt")

    def make(self):
        from jarvisai.ui.main_window import MainWindow
        tmp = Path(tempfile.mkdtemp())
        win = MainWindow(AppSettings(), SettingsStore(tmp / "s.json"))
        win._on_gui_thread = lambda: True            # заглушка Qt не умеет сравнивать потоки
        win.resize(1280, 760)
        self.addCleanup(dispose_window, win)
        return win


class AnimationLifecycleTests(WindowCase):
    def test_phase_drives_button_and_sphere(self):                                  # 13
        win = self.make()
        mic = win.home.mic
        expect = {p: VV.PHASE_ANIMATION[p] for p in CANONICAL}
        for phase in CANONICAL:
            win.set_voice_phase(phase)
            self.assertIs(mic.visual, expect[phase], phase)
        win.set_voice_phase(V.STANDBY)

    def test_wake_processing_overrides_listening_state_in_ui(self):                 # 2, 13
        win = self.make()
        win.set_voice_phase(V.WAKE_ACK_PROCESSING)          # фаза приходит раньше «грубого» состояния
        win.set_assistant_state(S.LISTENING)
        self.assertIsNot(win.engine.assistant_state, S.LISTENING)
        self.assertIs(win.home.mic.visual, VV.ButtonAnimation.PROCESSING_RING)
        win.set_voice_phase(V.ACK_SPEAKING)
        self.assertIs(win.engine.assistant_state, S.SPEAKING)
        win.set_voice_phase(V.COMMAND_LISTENING)
        self.assertIs(win.engine.assistant_state, S.LISTENING)
        self.assertIs(win.home.mic.visual, VV.ButtonAnimation.LISTEN_WAVE)

    def test_animation_restarts_on_transition(self):                                # 14
        win = self.make()
        mic = win.home.mic
        win.set_voice_phase(V.WAKE_ACK_PROCESSING)
        mic._spin, mic._anim_t = 1.7, 3.3
        win.set_voice_phase(V.ACK_SPEAKING)
        self.assertEqual((mic._spin, mic._anim_t), (0.0, 0.0))

    def test_standby_button_is_not_repainted_by_frame_ticks(self):                  # 14
        win = self.make()
        mic = win.home.mic
        updates = []
        mic.update = lambda *a: updates.append(1)
        mic._hover = 0.0
        for _ in range(5):
            mic.tick(0.1, 1 / 30)
        self.assertEqual(updates, [])
        win.set_voice_phase(V.WAKE_ACK_PROCESSING)
        updates.clear()
        for _ in range(5):
            mic.tick(0.1, 1 / 30)
        self.assertEqual(len(updates), 5)
        win.set_voice_phase(V.STANDBY)                      # анимация остановлена
        updates.clear()
        for _ in range(5):
            mic.tick(0.1, 1 / 30)
        self.assertEqual(updates, [])

    def test_frames_come_only_from_the_shared_window_timer(self):                   # 14
        win = self.make()
        mic = win.home.mic
        self.assertFalse(any(isinstance(v, type(win._timer)) and v is not win._timer
                             for v in vars(mic).values()), "у кнопки не должно быть своих таймеров")
        for phase in CANONICAL:
            win.set_voice_phase(phase)
            for _ in range(3):
                win._tick()

    def test_phase_text_for_ack_states(self):
        win = self.make()
        win.set_voice_phase(V.WAKE_ACK_PROCESSING)
        self.assertEqual(win.home.mic._title, win._tr.t("mic.phase.wake_ack"))
        win.set_voice_phase(V.STANDBY)
        self.assertEqual(win.home.mic._title, win._tr.t("mic.start"))

    def test_microphone_level_feeds_listening_wave_only_through_set_level(self):
        win = self.make()
        win.set_level(0.8)
        self.assertAlmostEqual(win.home.mic._level, 0.8)
        win.set_level(None)
        self.assertEqual(win.home.mic._level, 0.0)


class ThreadSafetyTests(WindowCase):
    def test_off_thread_phase_goes_through_qt_signal_not_widgets(self):             # 15
        win = self.make()
        sent = []

        class Rec:
            def emit(self, value): sent.append(value)
        win._voice_phase_signal = Rec()
        win._on_gui_thread = lambda: False
        win.set_voice_phase(V.COMMAND_PROCESSING)
        self.assertEqual(sent, [V.COMMAND_PROCESSING])
        self.assertIs(win.home._phase, V.STANDBY)           # виджеты из чужого потока не тронуты
        win._on_gui_thread = lambda: True
        win.set_voice_phase(V.COMMAND_PROCESSING)
        self.assertIs(win.home._phase, V.COMMAND_PROCESSING)

    def test_window_voice_ui_adapter_forwards_phase(self):
        from jarvisai.ui.voice_bridge import WindowVoiceUi
        win = self.make()
        WindowVoiceUi(win).set_voice_phase(V.ACK_SPEAKING)
        self.assertIs(win._voice_phase, V.ACK_SPEAKING)


class UnifiedWorkspaceTests(WindowCase):
    def test_one_workspace_contains_main_menu_and_command_chat(self):               # 16, 17
        win = self.make()
        self.assertIs(win.workspace.home, win.home)
        self.assertIs(win.workspace.chat, win.jarvis_chat)
        self.assertEqual(len(win.sidebar._buttons), 5)       # нет отдельной страницы «Jarvis — Чат»

    def test_chat_messages_survive_layout_changes(self):                            # 16
        win = self.make()
        win.jarvis_chat._messages[:] = [{"role": "user", "content": "Открой браузер"},
                                        {"role": "assistant", "content": "Готово"}]
        win.workspace._apply_mode("narrow")
        win.workspace.show_chat()
        win.workspace._apply_mode("wide")
        self.assertEqual(win.jarvis_chat.message_count, 2)

    @real_qt_only
    def test_chat_history_loads_and_survives_layout_changes_with_real_qt(self):     # 16
        win = self.make()
        win.jarvis_chat.load_history([{"role": "user", "text": "Открой браузер"},
                                      {"role": "assistant", "text": "Готово"}])
        self.assertEqual(win.jarvis_chat.message_count, 2)
        win.workspace._apply_mode("narrow")
        win.workspace._apply_mode("wide")
        self.assertEqual(win.jarvis_chat.message_count, 2)

    def test_chat_commands_still_reach_core_runner(self):                           # 16
        win = self.make()
        got = []

        class Runner:
            def submit(self, text, cb): got.append(text)
        win.attach_core_runner(Runner())
        win._run_jarvis_command("Открой браузер")
        self.assertEqual(got, ["Открой браузер"])

    def test_main_menu_features_remain(self):                                       # 17
        win = self.make()
        win.home.show_transcript("открой браузер", False)
        win.home.show_transcript("открой браузер", True)
        win.home.show_reply("Готово")
        win.home.show_notice("Не услышал команду")
        win.home.set_idle_hint("mic.hint.voice_off")
        for attr in ("sphere", "mic", "resources", "title", "subtitle"):
            self.assertTrue(hasattr(win.home, attr), attr)
        self.assertTrue(win.assistant_action("navigate", "jarvis").ok)
        self.assertTrue(win.assistant_action("navigate", "home").ok)
        self.assertTrue(win.assistant_action("navigate", "settings").ok)
        self.assertTrue(win.assistant_action("navigate", "subscription").ok)

    def test_narrow_mode_tabs_open_chat_without_new_window(self):
        win = self.make()
        ws = win.workspace
        ws._apply_mode("narrow")
        self.assertEqual((ws.mode, ws.tab), ("narrow", "voice"))
        ws.show_chat()
        self.assertEqual(ws.tab, "chat")
        ws.show_voice()
        self.assertEqual(ws.tab, "voice")
        ws.set_tab("nonsense")
        self.assertEqual(ws.tab, "voice")

    @real_qt_only
    def test_responsive_layout_with_real_qt(self):
        from PySide6.QtWidgets import QApplication
        win = self.make()
        win.show()
        QApplication.processEvents()
        ws = win.workspace
        self.assertEqual(ws.mode, "wide")
        self.assertTrue(ws.home.isVisibleTo(ws))
        self.assertFalse(ws.chat.isVisibleTo(ws))
        win.resize(1000, 640)
        QApplication.processEvents()
        self.assertEqual(ws.mode, "narrow")
        self.assertTrue(ws.home.isVisibleTo(ws))
        self.assertFalse(ws.chat.isVisibleTo(ws))
        ws.show_chat()
        self.assertTrue(ws.chat.isVisibleTo(ws))
        self.assertFalse(win.grab().isNull())


if __name__ == "__main__":
    unittest.main()
