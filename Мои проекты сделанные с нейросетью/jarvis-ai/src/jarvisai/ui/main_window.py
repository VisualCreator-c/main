"""Главное окно JarvisAI: безрамочное, с единым таймером анимации.

Производительность:
* таймер точный (PreciseTimer + timeBeginPeriod(1) на Windows) — иначе потолок ≈64 кадра/с;
* частоту кадров задаёт политика (policy.py): лимит из настроек — потолок, в простое ≈24 FPS,
  при взаимодействии полная; окна самого приложения (диалоги) «неактивными» не считаются;
* каждый тик — это перерисовка и композиция окна системой (на Windows — работа видеокарты, даже при
  рисовании на CPU), поэтому лишние кадры стоят GPU: лимит из ползунка, в простое 20,
  при движении мыши 45; если нечему двигаться, окно не перерисовывается вовсе;
* сфера обновляется на своей частоте и только в своём прямоугольнике, фон — реже (каждый N-й кадр);
  частицы и дождь двигаются на накопленное время;
* таймер останавливается при сворачивании, при intensity = 0 анимации выключены полностью.
JARVISAI_PERF=1 печатает в консоль замеры (FPS, мс на кадр, пересборки кэшей, качество).
"""
from __future__ import annotations

import logging
import math
import os
from time import perf_counter

from PySide6.QtCore import QEvent, QThread, QTimer, Qt, Signal
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QStackedWidget, QVBoxLayout, QWidget

from jarvisai.audio.manager import NullBackend, SoundManager
from jarvisai.core.executor import ConfirmationRequest
from jarvisai.core.types import AssistantState, Risk, ToolResult
from jarvisai.licensing.tiers import Tier, chat_context_presets
from jarvisai.settings.custom_themes import CUSTOM_THEMES_FEATURE
from jarvisai.settings.schema import AppSettings, SettingsStore
from jarvisai.system.monitor import ResourceMonitor
from jarvisai.ui import theme, win_timer
from jarvisai.ui.animations.background import BackgroundWidget
from jarvisai.ui.animations.engine import AnimationConfig, AnimationEngine
from jarvisai.ui.animations.policy import FramePlan, plan_frames
from jarvisai.ui.bottom_bar import BottomBar
from jarvisai.ui.dialogs import ActionLogDialog, ConfirmDialog
from jarvisai.ui.pages.chat_page import ChatPage
from jarvisai.ui.pages.jarvis_chat_page import JarvisChatPage
from jarvisai.ui.pages.workspace_page import WorkspacePage
from jarvisai.ui.voice_visuals import engine_state_for
from jarvisai.voice.phase import VoicePhase
from jarvisai.chat.local_models import LocalModelManager
from jarvisai.ui.pages.home import HomePage
from jarvisai.ui.pages.settings_page import SettingsPage
from jarvisai.ui.pages.subscription_page import SubscriptionPage
from jarvisai.subscription.service import Badge, SubscriptionService
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.sidebar import Sidebar
from jarvisai.ui.title_bar import TitleBar

log = logging.getLogger(__name__)
PERF_REPORT_SECONDS = 3.0
PLAN_REFRESH_SECONDS = 0.25
SUBSCRIPTION_NOTICE_MS = 12_000
GRIP = 6
CORNER = 14
# Stage 6.4G: «Jarvis — Главное меню» и «Jarvis — Чат» объединены в одно рабочее пространство (страница 0).
PAGE_WORKSPACE, PAGE_AI_CHAT, PAGE_SETTINGS, SUBSCRIPTION_PAGE = 0, 1, 2, 3
_PAGE_SOUNDS = {PAGE_WORKSPACE: "nav_home", PAGE_AI_CHAT: "nav_chat", PAGE_SETTINGS: "nav_settings",
                SUBSCRIPTION_PAGE: "nav_subscription", 4: "nav_automation"}
_TIER_KEYS = {Tier.FREE: "app.tier.free", Tier.PRO: "app.tier.pro", Tier.MAX: "app.tier.max"}
_DEMO_CYCLE = [AssistantState.LISTENING, AssistantState.THINKING, AssistantState.ACTING,
               AssistantState.SPEAKING, AssistantState.ERROR, AssistantState.IDLE]


class ResizeGrip(QWidget):
    """Невидимая полоса у края окна: изменение размера делегируется системе."""

    def __init__(self, edges: Qt.Edge, cursor: Qt.CursorShape, parent: QWidget) -> None:
        super().__init__(parent)
        self._edges = edges
        self.setCursor(cursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self.window().windowHandle()
            if handle is not None:
                handle.startSystemResize(self._edges)


class MainWindow(QWidget):
    _voice_phase_signal = Signal(object)      # из чужого потока → слот в потоке окна (очередь событий Qt)

    def __init__(self, settings: AppSettings, store: SettingsStore, demo: bool = False,
                 tier: Tier = Tier.FREE, sounds: SoundManager | None = None,
                 subscription: SubscriptionService | None = None) -> None:
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setWindowTitle("JarvisAI")
        self.setMinimumSize(1000, 640)
        self._settings, self._store, self._demo = settings, store, demo
        appearance = settings.appearance
        self._panel_palette = (appearance.theme, appearance.panel_opacity, appearance.accent,
                               None, appearance.winter_theme)
        theme.apply(QApplication.instance(), *self._panel_palette)
        self.subscription = subscription or SubscriptionService.for_preview()
        # The displayed plan is derived only from the verified shared subscription service.
        try:
            tier = self.subscription.snapshot().plan
        except Exception:  # noqa: BLE001 — license failures must never unlock a paid tier
            log.exception("could not read subscription plan; falling back to FREE")
            tier = Tier.FREE
        self._tier = tier
        self._tr = QtTranslator(settings.general.language)
        self.engine = AnimationEngine(AnimationConfig.from_settings(settings))
        self._level = 0.0
        self._assistant_state = AssistantState.IDLE
        self._voice_phase = VoicePhase.STANDBY
        self._demo_idx = -1
        self._last = perf_counter()
        self._t0 = self._last
        self._frame_no = 0
        self._acc_dt = 0.0                       # накопленное время для частиц и дождя
        self._plan = FramePlan(fps=max(1, settings.performance.fps_limit), bg_every=1)
        self._plan_t = 0.0
        self._last_cursor: tuple[float, float] | None = None
        self._last_interaction = self._last
        self._booted = False
        self._page = 0
        self.sounds = sounds or SoundManager(NullBackend())
        self.history = None            # HistoryStore ядра (ставит app.py); пока None — журнал пуст
        self._clear_history_callback = None
        self._core_runner = None
        self._jarvis_ticket = None
        self.voice = None              # VoiceController (attach_voice); None — голос не подключён (демо, снимки)
        self._confirm_dialog: ConfirmDialog | None = None
        snd = settings.sounds
        self.sounds.configure(snd.enabled, snd.interface_volume, snd.hover)      # громкость — только общая (нижний ползунок)
        self.sounds.set_master(settings.general.master_volume)
        self.sounds.set_output_device(settings.voice.output_device)
        self._perf_on = os.environ.get("JARVISAI_PERF") == "1"
        self._perf = {"ticks": 0, "tick_ms": 0.0, "t0": self._last, "layers": 0, "bases": 0}

        self.bg = BackgroundWidget(self.engine, self)
        self.content = QWidget(self)
        tier_key = "app.tier.max" if tier is Tier.MAX else ("app.tier.pro" if tier is Tier.PRO else "app.tier.free")
        self.titlebar = TitleBar(self._tr, tier_key)
        self.sidebar = Sidebar(self._tr, show_pro=tier is Tier.FREE)
        self.home = HomePage(self.engine, self._tr, settings.appearance.panel_opacity)
        from jarvisai.settings.paths import app_data_dir
        self.local_models = LocalModelManager(app_data_dir() / "models", tier=tier,
                                             custom_model_path=settings.chat.custom_model_path)
        # Repair an interrupted runtime installation from the previous session (file system only, no exe is run).
        try:
            import threading
            threading.Thread(target=self.local_models.recover_runtime, name="runtime-recovery", daemon=True).start()
        except Exception:
            log.debug("runtime recovery could not be started", exc_info=True)
        self.jarvis_chat = JarvisChatPage(self._tr)
        self.jarvis_chat.clear_history_requested.connect(self._clear_jarvis_chat_history)
        self.jarvis_chat.command_requested.connect(lambda _: self.play_ui_sound("command_send"))
        self.jarvis_chat.command_requested.connect(self._run_jarvis_command)
        self.jarvis_chat.stop_requested.connect(self._stop_jarvis_response)
        self.chat = ChatPage(self._tr, settings.chat, app_data_dir() / "code_workspace",
                             model_manager=self.local_models, tier=tier, performance=settings.performance,
                             file_directory=app_data_dir() / "chat-files")
        self.chat.clear_history_requested.connect(self._clear_chat_history)
        self.chat.settings_changed.connect(self._on_chat_settings_changed)
        self.chat.compute_mode_changed.connect(lambda: self._save_timer.start(500))
        self.chat.sound_requested.connect(self.play_ui_sound)
        from jarvisai.context_testing.service import ContextTestingService
        self.context_testing = ContextTestingService(settings, self.local_models, busy_check=self.chat.is_busy)
        self.local_models.set_compute_context_provider(
            lambda model, mode: self.context_testing.chat_launch_options_for(
                model, developer_override=False, compute_mode=mode))
        self.local_models.context_limit_provider = self.context_testing.limits_for_mode
        self.settings_page = SettingsPage(settings, self._tr)
        self.chat.catalog_updated.connect(self._update_context_choices)
        self.chat.compute_mode_changed.connect(self._update_context_choices)
        self.settings_page.diagnostics_requested.connect(self._export_diagnostics)
        self.settings_page.custom_model_requested.connect(self.chat.choose_custom_model)
        self.settings_page.setup_requested.connect(self.show_setup)
        self._setup_dialog = None
        self.settings_page.set_chat_context_tier(tier)
        self._sync_theme_entitlement()
        self.subscription_page = SubscriptionPage(self._tr, self.subscription)
        self.subscription_page.plan_changed.connect(self._on_plan_changed)
        self.workspace = WorkspacePage(self.home, self.jarvis_chat, self._tr)
        self.workspace.chat_visibility_changed.connect(
            lambda shown: self.play_ui_sound("command_panel_open" if shown else "command_panel_close"))
        self.workspace.tab_changed.connect(self._on_workspace_tab)
        self.workspace.animations_enabled = self._settings.performance.animation_intensity > 0
        from jarvisai.ui.pages.macros_page import MacrosPage
        self.macros_page = MacrosPage(self._tr)
        self.macros_page.sound_requested.connect(self.play_ui_sound)
        self.macros_page.back_button.clicked.connect(lambda: self.sidebar.select_page(0))
        self.settings_page.workflow_memory_button.clicked.connect(self._show_workflow_memory)
        self.stack = QStackedWidget()
        for page in (self.workspace, self.chat, self.settings_page, self.subscription_page, self.macros_page):
            self.stack.addWidget(page)
        self.bottom = BottomBar(self._tr, settings.general.master_volume)
        self._apply_panel_opacity()

        root = QVBoxLayout(self.content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.titlebar)
        body = QHBoxLayout()
        body.setContentsMargins(16, 0, 16, 4)
        body.setSpacing(16)
        body.addWidget(self.sidebar)
        self._expiry_notice = QLabel()
        self._expiry_notice.setObjectName("subscriptionExpiryNotice")
        self._expiry_notice.setWordWrap(True)
        self._expiry_notice.setStyleSheet(
            "QLabel#subscriptionExpiryNotice { background: palette(midlight); color: palette(window-text);"
            " border: 1px solid palette(mid); border-left: 3px solid palette(bright-text);"
            " border-radius: 9px; padding: 9px 13px; }")
        self._expiry_notice.hide()
        self._expiry_timer = QTimer(self)
        self._expiry_timer.setSingleShot(True)
        self._expiry_timer.timeout.connect(self._hide_subscription_expiry)
        pages = QVBoxLayout()
        pages.setSpacing(8)
        pages.addWidget(self._expiry_notice)
        pages.addWidget(self.stack, 1)
        body.addLayout(pages, 1)
        root.addLayout(body, 1)
        root.addWidget(self.bottom)
        self.bg.lower()

        self._grips = self._make_grips()

        self.titlebar.minimize_requested.connect(self._minimize)
        self.titlebar.maximize_toggle_requested.connect(self._toggle_maximize)
        self.titlebar.close_requested.connect(self.close)
        self.sidebar.page_requested.connect(self._on_page)
        self.sidebar.pro_requested.connect(self._show_pro)
        self.bottom.log_requested.connect(self._show_log)
        self.sidebar.collapse_finished.connect(self._sync_anchor)
        self.sidebar.collapse_toggled.connect(
            lambda c: self.play_ui_sound("menu_collapse" if c else "menu_expand", pan=-0.6))
        self.sidebar.hovered.connect(lambda: self.play_ui_sound("hover", pan=-0.5))
        self.home.mic.hovered.connect(lambda: self.play_ui_sound("hover"))
        self.settings_page.sound_preview.connect(self._preview_sound)
        self.settings_page.sound_preview_stopped.connect(self.sounds.stop_preview)
        self.settings_page.ui_clicked.connect(lambda: self.play_ui_sound("click"))
        self.subscription_page.ui_clicked.connect(lambda: self.play_ui_sound("click"))
        self.settings_page.toggled.connect(
            lambda on: self.play_ui_sound("toggle_on" if on else "toggle_off"))
        self.home.mic_clicked.connect(self._on_mic_clicked)
        self.settings_page.changed.connect(self._on_settings_changed)
        self.settings_page.opacity_changed.connect(self._on_opacity_changed)
        self.settings_page.sphere_appearance_changed.connect(self._on_sphere_appearance_changed)
        self.settings_page.quantization_changed.connect(self._on_quantization_changed)
        self.settings_page.theme_changed.connect(self._on_theme_changed)
        self.settings_page.winter_theme_changed.connect(self._on_winter_theme_changed)
        self.settings_page.accent_changed.connect(self._on_accent_changed)
        self.settings_page.sound_volume_changed.connect(self._on_sound_volume_changed)
        self.settings_page.context_applied.connect(self._on_context_applied)
        self.settings_page.context_preference_changed.connect(self._on_context_preference_changed)
        self.chat.dictation_requested.connect(self._start_chat_dictation)
        self.chat.dictation_cancelled.connect(lambda: self.voice and self.voice.cancel_dictation())
        self.settings_page.voice_test_mic.connect(self._test_microphone)
        self.settings_page.voice_preview.connect(lambda lang: self.voice and self.voice.test_speech(lang))
        self.settings_page.voice_stop.connect(lambda: self.voice and self.voice.stop_speaking())
        self.settings_page.voice_test_tts.connect(lambda: self.voice and self.voice.test_speech())
        self.settings_page.voice_refresh.connect(lambda: self.voice and self.voice.request_devices())
        self.bottom.volume_changed.connect(self._on_volume)
        self._tr.changed.connect(self._retranslate)
        self._voice_phase_signal.connect(self._apply_voice_phase)

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)   # без этого потолок ≈64 FPS на Windows
        self._timer.timeout.connect(self._tick)
        self._res_timer = QTimer(self)
        self._res_timer.timeout.connect(self._sample_resources)
        self._sound_idle_timer = QTimer(self)
        self._sound_idle_timer.timeout.connect(self.sounds.idle_check)
        self._sound_idle_timer.start(1000)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._save)
        self._monitor = ResourceMonitor()
        self._retranslate()

    # ---------- публичный интерфейс для следующих этапов ----------
    def set_assistant_state(self, state: AssistantState) -> None:
        self._assistant_state = state
        self._apply_visual_state()

    def set_voice_phase(self, phase: VoicePhase) -> None:
        """Фаза голосового диалога от VoiceController. Из потока GUI применяется сразу, из любого другого —
        через сигнал Qt (очередь событий главного потока): виджеты из чужих потоков не трогаются."""
        if self._on_gui_thread():
            self._apply_voice_phase(phase)
        else:
            self._voice_phase_signal.emit(phase)

    @staticmethod
    def _on_gui_thread() -> bool:
        app = QApplication.instance()
        return app is None or QThread.currentThread() == app.thread()

    def _apply_voice_phase(self, phase: VoicePhase) -> None:
        if self._setup_dialog is not None:
            self._setup_dialog.on_voice_phase(phase)
        self._voice_phase = phase
        self.home.set_voice_phase(phase)
        self.jarvis_chat.set_voice_response_active(
            phase in (VoicePhase.COMMAND_PROCESSING, VoicePhase.RESPONSE_SPEAKING)
        )
        self._apply_visual_state()

    def _apply_visual_state(self) -> None:
        """Единственное место, где фаза и грубое состояние превращаются в вид сферы/кнопки/индикаторов."""
        state = engine_state_for(self._voice_phase, self._assistant_state)
        if not self._demo and not self.can_play_ui_sound():
            self.sounds.interrupt()
        self._play_state_sound(self.engine.assistant_state, state)
        self.engine.set_state(state)
        self.home.set_assistant_state(self._assistant_state)
        self.bottom.set_assistant_state(state, self._demo)
        self._refresh_static()

    def assistant_action(self, action: str, target: str = "") -> ToolResult:
        """Whitelisted API для голосового управления собственным окном JarvisAI.

        Вызывается только через JarvisUIBridge в главном Qt-потоке.
        """
        action = str(action or "").strip().casefold()
        if action in {"clipboard_get", "clipboard_set"}:
            return self._clipboard_action(action, target)
        target = str(target or "").strip().casefold()
        if action == "navigate":
            pages = {"home": PAGE_WORKSPACE, "jarvis": PAGE_WORKSPACE, "commands": PAGE_WORKSPACE,
                     "chat": PAGE_AI_CHAT, "ai_chat": PAGE_AI_CHAT, "llm": PAGE_AI_CHAT, "settings": PAGE_SETTINGS,
                     "subscription": SUBSCRIPTION_PAGE, "plans": SUBSCRIPTION_PAGE}
            if target not in pages:
                return ToolResult.failure("invalid_args", "unknown JarvisAI page")
            if self.isMinimized():
                self.showNormal()
            self.sidebar.select_page(pages[target])
            if target in ("jarvis", "commands"):
                self.workspace.show_chat()          # в узком режиме сразу открываем чат команд
            elif target == "home":
                self.workspace.show_voice()
            self.raise_()
            self.activateWindow()
            return ToolResult.success("jarvis_page_opened", page=target)
        if action == "window":
            if target == "show":
                self.showNormal()
                self.raise_()
                self.activateWindow()
            elif target == "minimize":
                self.showMinimized()
            elif target == "maximize":
                self.showMaximized()
            elif target == "restore":
                self.showNormal()
                self.raise_()
                self.activateWindow()
            else:
                return ToolResult.failure("invalid_args", "unknown JarvisAI window action")
            return ToolResult.success("jarvis_window_action", action=target)
        if action == "voice":
            if target not in {"on", "off"}:
                return ToolResult.failure("invalid_args", "voice target must be on or off")
            if self.voice is None:
                return ToolResult.failure("not_supported", "voice controller is not attached")
            enabled = target == "on"
            self._settings.general.voice_control_enabled = enabled
            self.settings_page.set_voice_enabled(enabled)
            self._on_settings_changed()
            return ToolResult.success("jarvis_voice_changed", enabled=enabled)
        return ToolResult.failure("not_supported", "unknown JarvisAI UI action")

    def _clipboard_action(self, action: str, text: str) -> ToolResult:
        clipboard = QApplication.clipboard()
        if action == "clipboard_set":
            if not text or len(text) > 100_000:
                return ToolResult.failure("clipboard_invalid")
            clipboard.setText(text)
            if clipboard.text() != text:
                return ToolResult.failure("clipboard_unverified")
            return ToolResult.success("clipboard_written")
        mime = clipboard.mimeData()
        if mime is None or not mime.formats():
            return ToolResult.failure("clipboard_empty")
        if not mime.hasText() or (mime.hasUrls() and any(url.isLocalFile() for url in mime.urls())):
            return ToolResult.failure("clipboard_not_text")
        value = clipboard.text()
        if not value:
            return ToolResult.failure("clipboard_empty")
        return ToolResult.success("clipboard_read", chars=len(value), private_preview=value[:2000])

    def show_private_command_preview(self, text: str) -> None:
        self.jarvis_chat.append_private_preview(text)
        self.sidebar.select_page(PAGE_WORKSPACE)
        self.workspace.show_chat()

    def attach_voice(self, controller) -> None:
        """Подключает голосовой контроллер (этап 4): кнопка микрофона, настройки и закрытие окна работают через него."""
        self.voice = controller
        controller.dictation_result = self.chat.receive_dictation
        controller.dictation_progress = self.chat.show_dictation_progress
        self.home.set_idle_hint("mic.hint")

    def set_voice_status(self, key: str) -> None:
        self.bottom.set_voice_status(key)
        hint = {"off": "mic.hint.voice_off", "ready": "mic.hint.wake_off"}.get(key)
        self.home.set_idle_hint(hint or ("mic.hint.wake_off" if key.startswith("error.") else "mic.hint"))

    def show_confirmation(self, req: ConfirmationRequest, voice_possible: bool) -> None:
        """Окно подтверждения: STRICT подтверждается только им; CONFIRM — им или голосом."""
        self.close_confirmation()
        dlg = ConfirmDialog(self._tr, req.description or req.tool, req.risk == Risk.STRICT, voice_possible, self)
        dlg.answered.connect(lambda ok: self.voice and self.voice.confirmation_answered_in_ui(ok))
        self._confirm_dialog = dlg
        self.play_ui_sound("dialog_open")
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def close_confirmation(self) -> None:
        dlg, self._confirm_dialog = self._confirm_dialog, None
        if dlg is not None:
            dlg.close_silently()

    def start_in_state(self, state: AssistantState) -> None:
        """Демо-режим: запуск сразу в нужном состоянии (дальше кнопка продолжает цикл с него)."""
        if state in _DEMO_CYCLE:
            self._demo_idx = _DEMO_CYCLE.index(state)
        self.set_assistant_state(state)

    def _on_workspace_tab(self, tab: str) -> None:
        if self.workspace.mode == "narrow":
            self.play_ui_sound("command_panel_open" if tab == "chat" else "command_panel_close")

    def can_play_ui_sound(self) -> bool:
        return self._voice_phase is VoicePhase.STANDBY and self._assistant_state not in (
            AssistantState.LISTENING, AssistantState.SPEAKING
        )

    def play_ui_sound(self, cue: str, **options) -> bool:
        return self.can_play_ui_sound() and self.sounds.play(cue, **options)

    def _preview_sound(self, cue: str, variant: int) -> None:
        played = self.play_ui_sound(cue, variant=variant, preview=True)
        self.settings_page.show_sound_preview_status(
            "playing" if played else "voice_busy" if not self.can_play_ui_sound() else "unavailable")

    def _play_state_sound(self, prev: AssistantState, new: AssistantState) -> None:
        if new == prev:
            return
        if self._demo:
            if new == AssistantState.LISTENING:
                self.sounds.play("listen_start")
            elif prev == AssistantState.LISTENING:
                self.sounds.play("listen_stop")
            elif new == AssistantState.IDLE and prev == AssistantState.ACTING:
                self.sounds.play("success")
        if new == AssistantState.ERROR:
            self.play_ui_sound("error")

    def set_level(self, level: float | None) -> None:
        """Уровень микрофона 0..1 (из голосового процесса); None — микрофон не работает."""
        self._level = 0.0 if level is None else level
        self.home.set_level(level)
        self.bottom.meter.set_level(level)

    def advance(self, frames: int, dt: float = 1 / 30,
                cursor: tuple[float, float] | None = None) -> None:
        """Прокрутка анимации без таймера (скриншоты, тесты)."""
        for _ in range(frames):
            self.engine.step(dt, cursor, self._level)
        self._sync_anchor()
        self.bg.advance()
        self.bg.update()
        self.home.sphere.update()

    # ---------- анимация и таймеры ----------
    def _cursor_norm(self) -> tuple[float, float] | None:
        pos = self.mapFromGlobal(QCursor.pos())
        w, h = max(1, self.width()), max(1, self.height())
        if 0 <= pos.x() <= w and 0 <= pos.y() <= h:
            return pos.x() / w, pos.y() / h
        return None

    def _demo_level(self, now: float) -> float:
        if not self._demo or self.engine.assistant_state not in (AssistantState.LISTENING,
                                                                 AssistantState.SPEAKING):
            return 0.0
        t = now - self._t0
        return abs(math.sin(t * 7.0) * math.sin(t * 2.3)) * 0.9 + 0.05

    def _speaking_level(self, now: float) -> float:
        """Пока ассистент говорит, SAPI не отдаёт уровень звука, поэтому сфера «дышит» по синтетической огибающей
        (это анимация, а не измерение). В остальных состояниях — настоящий уровень микрофона."""
        if self.engine.assistant_state != AssistantState.SPEAKING:
            return self._level
        t = now - self._t0
        return abs(math.sin(t * 6.0) * math.sin(t * 1.9)) * 0.7 + 0.1

    def _current_plan(self) -> FramePlan:
        cfg = self.engine.config
        return plan_frames(
            limit=cfg.fps, adaptive=cfg.adaptive, state=self.engine.assistant_state,
            on_home=self.stack.currentIndex() == 0,
            # QApplication.activeWindow(): активно ЛЮБОЕ окно приложения (в т. ч. диалог «Улучшить»);
            # None — пользователь ушёл в другую программу
            app_active=QApplication.activeWindow() is not None,
            since_interaction=perf_counter() - self._last_interaction)

    def _tick(self) -> None:
        t_start = perf_counter()
        dt, self._last = t_start - self._last, t_start
        on_home = self.stack.currentIndex() == 0
        if on_home:
            self._sync_anchor()
        cursor = self._cursor_norm()
        if cursor != self._last_cursor:                    # мышь двигается — это взаимодействие
            self._last_cursor = cursor
            self._last_interaction = t_start
        if t_start - self._plan_t >= PLAN_REFRESH_SECONDS:
            self._plan_t = t_start
            new = self._current_plan()
            if new.fps != self._plan.fps:
                self._apply_timers()
            self._plan = new
        every = self._plan.bg_every if on_home else 1
        # цена кадра для регулятора качества: сфера каждый кадр + фон, поделённый на частоту его тиков
        cost = self.bg.cost_ms / every + (self.home.sphere.last_paint_ms if on_home else 0.0)
        level = self._demo_level(t_start) if self._demo else self._speaking_level(t_start)
        self._frame_no += 1
        self._acc_dt += dt
        bg_tick = every == 1 or self._frame_no % every == 0
        st = self.engine.step(dt, cursor, level, cost, field_dt=self._acc_dt if bg_tick else 0.0)
        if bg_tick:
            self._acc_dt = 0.0
        if self._demo:
            self.bottom.meter.set_level(level if self.engine.assistant_state in (
                AssistantState.LISTENING, AssistantState.SPEAKING) else None)
        if bg_tick and self.bg.advance():          # нечему двигаться — окно не перерисовываем
            self.bg.update()
        if on_home:
            self.home.sphere.update(self.home.sphere.dirty_rect())   # только прямоугольник сферы
            self.home.mic.tick(st.sphere.pulse, dt)
        self.bottom.led.set_pulse(st.sphere.pulse)
        if self._perf_on:
            self._report_perf(t_start)

    def _report_perf(self, t_start: float) -> None:
        pf = self._perf
        pf["ticks"] += 1
        pf["tick_ms"] += (perf_counter() - t_start) * 1000.0
        if t_start - pf["t0"] >= PERF_REPORT_SECONDS and pf["ticks"]:
            st, span = self.engine.state, t_start - pf["t0"]
            layers, bases = self.home.sphere.layer_renders, self.bg.base_rebuilds
            log.info("perf: fps=%.0f (план %d, фон каждый %d-й, тиков/с %.0f)  tick=%.2f мс  фон: подготовка %.2f + "
                     "рисование %.2f мс  сфера=%.2f мс  пересборок/с: слой сферы %.0f, база фона %.0f  "
                     "качество=%.2f",
                     st.fps or 0.0, self._plan.fps, self._plan.bg_every, pf["ticks"] / span,
                     pf["tick_ms"] / pf["ticks"],
                     self.bg.last_paint_ms, self.bg.paint_ms, self.home.sphere.last_paint_ms,
                     (layers - pf["layers"]) / span, (bases - pf["bases"]) / span, st.quality)
            pf.update(ticks=0, tick_ms=0.0, t0=t_start, layers=layers, bases=bases)

    def _refresh_static(self) -> None:
        """Перерисовка без таймера (анимации выключены или окно скрыто)."""
        if not self._timer.isActive():
            self.engine.step(0.0, None, self._level)
            self.bg.advance()
            self.bg.update()
            self.home.sphere.update()

    def _apply_timers(self) -> None:
        cfg = self.engine.config
        visible = self.isVisible() and not self.isMinimized()
        if visible and cfg.animated:
            self._plan = self._current_plan()
            interval = max(1, round(1000 / self._plan.fps))
            if not self._timer.isActive() or self._timer.interval() != interval:
                win_timer.begin_high_res_timer()
                self._last = perf_counter()
                self._timer.start(interval)
        else:
            self._timer.stop()
            win_timer.end_high_res_timer()
            self.engine.pause()
        if visible:
            if not self._res_timer.isActive():
                self._sample_resources()
                self._res_timer.start(1000)
        else:
            self._res_timer.stop()

    def _sync_anchor(self) -> None:
        """Привязывает кольца, гало и «платформу» фона к реальному положению сферы и кнопки."""
        w, h = max(1, self.width()), max(1, self.height())
        sphere, mic = self.home.sphere, self.home.mic
        c = sphere.mapTo(self, sphere.rect().center())
        m = mic.mapTo(self, mic.rect().center())
        self.bg.set_anchor(c.x() / w, c.y() / h, sphere.nominal_radius(), m.x() / w, m.y() / h)

    def _sample_resources(self) -> None:
        try:
            snap = self._monitor.sample()
        except Exception:
            log.exception("resource sampling failed")
            return
        self.home.update_resources(snap, self.engine.state.fps)

    # ---------- обработчики ----------
    def _on_page(self, idx: int) -> None:
        if idx == 4 and self._tier is Tier.FREE:
            self.sidebar.select_page(SUBSCRIPTION_PAGE)
            return
        if idx == 4 and (self.macros_page.service is None or not self.macros_page.service.allowed()):
            self.sidebar.select_page(0)
            return
        if idx != 1:
            self.chat.cancel_dictation()
        if idx != self._page:                       # повторный клик по той же странице — без звука
            self._page = idx
            self.play_ui_sound(_PAGE_SOUNDS.get(idx, "switch"))
        self.sidebar.set_active_page(idx)
        self.stack.setCurrentIndex(idx)
        self.bg.set_home_decoration(idx == 0)
        self._apply_timers()
        QTimer.singleShot(0, self._sync_anchor)
        self._refresh_static()

    def attach_history(self, history, clear_callback=None) -> None:
        """Connect persistent local chat history and the Core history reset callback."""
        self.history = history
        self._clear_history_callback = clear_callback
        self.chat.set_history_store(history)
        self.jarvis_chat.set_history_store(history)

    def attach_code_execution(self, entitlements) -> None:
        """Connect the Stage 6.4B engine to the AI chat. Uses the SHARED EntitlementService (CODE_EXEC rules,
        offline license validation); without a usable service the chat only analyses code and never runs it."""
        engine = None
        if entitlements is not None:
            try:
                from jarvisai.chat.code_flow.setup import build_execution_engine
                from jarvisai.settings.paths import app_data_dir
                engine = build_execution_engine(entitlements, app_data_dir())
            except Exception:
                log.exception("code execution engine could not be created")
        self.chat.set_execution_engine(engine)

    def attach_workflows(self, service, runner, cancel) -> None:
        self.macros_page.attach(service, runner, cancel)
        self.chat.set_workflow_runner(service, runner)
        self._refresh_workflow_access()
        self._workflow_access_timer = QTimer(self)
        self._workflow_access_timer.setInterval(1000)
        self._workflow_access_timer.timeout.connect(self._refresh_workflow_access)
        self._workflow_access_timer.start()

    def _refresh_workflow_access(self) -> None:
        allowed = self._tier is not Tier.FREE and self.macros_page.service is not None and self.macros_page.service.allowed()
        self.settings_page.set_workflow_memory_available(allowed)
        if not allowed and self.stack.currentIndex() == 4:
            self.sidebar.select_page(0)

    def attach_core_runner(self, runner) -> None:
        """Attach the same serialized command runner used by voice control."""
        self._core_runner = runner
        self.jarvis_chat.set_command_available(runner is not None)

    def _run_jarvis_command(self, text: str) -> None:
        if self._core_runner is None:
            self.jarvis_chat.append_command_reply(self._tr.t("chat.command_unavailable"))
            return
        def done(reply):
            ticket, self._jarvis_ticket = self._jarvis_ticket, None
            if ticket is not None and ticket.is_set():
                self.jarvis_chat.append_command_reply(self._tr.t("chat.stopped"))
                return
            self.jarvis_chat.append_command_reply(reply.text)
            if reply.results:
                self.play_ui_sound("success" if reply.ok else "error")
            if reply.private_preview:
                self.show_private_command_preview(reply.private_preview)
        self._jarvis_ticket = self._core_runner.submit(text, done)

    def _stop_jarvis_response(self) -> None:
        if self._jarvis_ticket is not None:
            self._core_runner.cancel(self._jarvis_ticket)
        elif self.voice is not None:
            self.voice.emergency_stop()

    def _update_context_choices(self):
        selected = self._settings.chat.model_id
        mode = self._settings.performance.llm_device
        row = next((r for r in self.chat._catalog_rows if r["id"] == selected and r.get("mode") == mode), {})
        self.settings_page.set_context_ceiling(row.get("context_memory_max"),
                                               native=row.get("model_context_max"))

    def _on_chat_settings_changed(self, model_id: str) -> None:
        self._settings.chat.model_id = model_id
        self._update_context_choices()
        self._save_timer.start(500)
        self.settings_page.refresh_developer_context()

    def set_entitlement_plan(self, tier: Tier) -> None:
        """Refresh all plan-dependent UI and model permissions after license validation."""
        tier = Tier(tier)
        self._tier = tier
        self.titlebar.set_tier_key(_TIER_KEYS[tier])
        self.sidebar.set_upgrade_visible(tier is Tier.FREE)
        self._refresh_workflow_access()
        self.macros_page.refresh()
        self.settings_page.set_chat_context_tier(tier)
        self._sync_theme_entitlement()
        self._apply_panel_opacity()
        self.chat.set_tier(tier)  # forwards the change to LocalModelManager (server is stopped if locked)

    def show_setup(self, *, first_launch: bool = False) -> None:
        if first_launch and self._settings.general.setup_completed:
            return
        if self._setup_dialog is not None:
            self._setup_dialog.raise_()
            return
        from jarvisai.ui.setup_dialog import SetupDialog
        dialog = self._setup_dialog = SetupDialog(self)

        def finish():
            self._settings.general.setup_completed = True
            self._save()
            self._setup_dialog = None
            dialog.deleteLater()

        dialog.finished.connect(finish)
        dialog.show()

    def _export_diagnostics(self) -> None:
        from jarvisai.diagnostics import device_name, write_report
        from PySide6.QtCore import QStandardPaths
        t = self._tr.t
        title = t("settings.diagnostics.create")
        if QMessageBox.question(self, title, t("settings.diagnostics.contents"),
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        desktop = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
        if not desktop:
            QMessageBox.warning(self, title, t("settings.diagnostics.failed"))
            return
        from pathlib import Path
        from jarvisai.chat.local_models import MODEL_CATALOG
        s = self._settings
        plan = self.subscription.snapshot()
        devices = self.settings_page._devices
        snapshot = {"plan": plan.plan.value, "license_status": plan.badge.value,
                    "voice_worker": self.voice.client.state if self.voice else "stopped",
                    "mic": device_name(s.voice.mic_device), "output": device_name(s.voice.output_device),
                    "mode_selected": s.performance.llm_device, "context_selected": s.chat.context_tokens,
                    "selected_model": next((m.model_id for m in MODEL_CATALOG if m.model_id == s.chat.model_id), None)}
        for key in ("inputs", "outputs"):
            snapshot[key] = [device_name(self.settings_page._item_name(item)) for item in devices.get(key, [])[:64]]
        try:
            path = write_report(Path(desktop), snapshot, self.local_models)
        except Exception:
            log.exception("diagnostics export failed")
            QMessageBox.warning(self, title, t("settings.diagnostics.failed"))
            return
        self.settings_page._open_folder(path.parent)

    def _on_plan_changed(self, tier: Tier) -> None:
        self.set_entitlement_plan(tier)

    def _clear_chat_history(self) -> None:
        """Clear only the local LLM chat; Jarvis Core history remains untouched."""
        owner = getattr(self.history, "current_chat_id", None)
        if not self.chat.can_manage_history():
            return
        answer = QMessageBox.question(
            self, self._tr.t("llm_chat.clear_title"), self._tr.t("llm_chat.clear_body"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if (answer != QMessageBox.StandardButton.Yes or not self.chat.can_manage_history()
                or owner != getattr(self.history, "current_chat_id", None)):
            return
        try:
            if self.history is not None:
                keys = self.chat._stored_file_keys(owner)
                self.history.clear_chat_messages()
                self.chat._delete_files(keys)
            self.chat._clear_sent_images(owner)
            self.chat.clear_messages()
        except Exception:
            log.exception("failed to clear local model chat history")
            QMessageBox.warning(self, self._tr.t("llm_chat.clear_title"),
                                self._tr.t("chat.history.clear_failed"))

    def _clear_jarvis_chat_history(self) -> None:
        """Clear the visible Core conversation and its context without touching the LLM chat."""
        answer = QMessageBox.question(
            self, self._tr.t("jarvis_chat.clear_title"), self._tr.t("jarvis_chat.clear_body"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            if self._clear_history_callback is not None:
                self._clear_history_callback()
            if self.history is not None:
                self.history.clear_jarvis_chat_messages()
            self.jarvis_chat.clear_messages()
        except Exception:
            log.exception("failed to clear Jarvis Core chat history")
            QMessageBox.warning(self, self._tr.t("jarvis_chat.clear_title"),
                                self._tr.t("chat.history.clear_failed"))

    def _show_workflow_memory(self) -> None:
        page = self.macros_page
        if page.service is None or not page.service.allowed():
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(self._tr.t("settings.workflow_memory"))
        dialog.setObjectName("macrosPage")
        dialog.setStyleSheet(page.styleSheet() + "#macrosPage { background: palette(window); }")
        dialog.resize(780, 480)
        QVBoxLayout(dialog).addWidget(page.memory_panel)
        page.memory_panel.show()
        page.refresh()
        try:
            dialog.exec()
        finally:
            page.memory_panel.hide()
            page.memory_panel.setParent(page)
            dialog.deleteLater()

    def _show_log(self) -> None:
        rows = self.history.recent_actions(100) if self.history is not None else []
        self.play_ui_sound("dialog_open")
        dialog = ActionLogDialog(self._tr, rows, self)
        if self.history is not None:
            dialog.set_clear_callback(self.history.clear_actions)
        page = self.macros_page
        workflow_history = page.service is not None and page.service.allowed()
        if workflow_history:
            dialog.set_workflow_history(page.history_panel, page.styleSheet())
            page.refresh()
        try:
            dialog.exec()
        finally:
            if workflow_history:
                page.history_panel.hide()
                page.history_panel.setParent(page)
            dialog.deleteLater()
        self.play_ui_sound("dialog_close")

    def _show_pro(self) -> None:
        """The upgrade card navigates to the real subscription page (no obsolete purchase dialog)."""
        self.sidebar.select_page(SUBSCRIPTION_PAGE)

    def _start_chat_dictation(self) -> None:
        if self.voice is None:
            self.chat.receive_dictation("", "worker")
        else:
            self.voice.start_dictation()

    def _test_microphone(self) -> None:
        if self.voice is None:
            self.settings_page.mic_test_done("", 0.0, "worker")
            return
        self.voice.test_microphone()

    def _on_mic_clicked(self) -> None:
        if self.voice is not None and not self._demo:
            if self._voice_phase in (VoicePhase.COMMAND_PROCESSING, VoicePhase.RESPONSE_SPEAKING):
                self.voice.emergency_stop()
            else:
                self.voice.toggle()
            return
        if not self._demo:
            self.play_ui_sound("denied")
            self.home.show_notice(self._tr.t("mic.unavailable"))
            return
        self._demo_idx = (self._demo_idx + 1) % len(_DEMO_CYCLE)
        self.set_assistant_state(_DEMO_CYCLE[self._demo_idx])

    def _sync_theme_entitlement(self) -> None:
        required = self.subscription.entitlements.feature_min_plan(CUSTOM_THEMES_FEATURE)
        self._custom_theme_available = required is not None and self._tier.includes(required)
        self.settings_page.set_custom_theme_available(self._custom_theme_available)

    def _apply_panel_opacity(self) -> None:
        appearance = self._settings.appearance
        winter = appearance.winter_theme
        profile = appearance.custom_themes.selected() if self._custom_theme_available and not winter else None
        v = appearance.panel_opacity
        accent = profile.accent if profile else None
        palette = (appearance.theme, v, appearance.accent, accent, winter)
        self.bg.set_theme(appearance.theme, winter)
        if profile is None:
            self.bg.set_custom_background()
        else:
            self.bg.set_custom_background(profile.colors, profile.direction)
        if palette != self._panel_palette:
            theme.apply(QApplication.instance(), *palette)
            self._panel_palette = palette
        self.sidebar.set_custom_accent(theme.WINTER_ACCENT if winter else accent)
        self.titlebar.set_winter_theme(winter)
        self._apply_sphere_appearance()
        self.home.resources.set_opacity(v)
        self.settings_page.set_panel_opacity(v)
        self.sidebar.set_opacity(v)

    def _apply_sphere_appearance(self) -> None:
        appearance = self._settings.appearance
        color = theme.WINTER_ACCENT if appearance.winter_theme else appearance.sphere_color
        self.home.sphere.set_appearance(color, appearance.sphere_scale)

    def _on_sphere_appearance_changed(self) -> None:
        self._apply_sphere_appearance()
        self._sync_anchor()
        self._refresh_static()
        self._save_timer.start(500)

    def _on_opacity_changed(self) -> None:
        self._apply_panel_opacity()
        self._save_timer.start(500)

    def _on_context_applied(self, model_id: str, capacity: int) -> None:
        self.chat.set_applied_context(model_id, capacity)
        self.settings_page.update_chat_context_note()
        self._save_timer.start(500)

    def _on_context_preference_changed(self, tokens: int) -> None:
        if tokens and tokens not in chat_context_presets(self._tier):
            self.settings_page.restore_chat_context_choice()
            return
        if self.chat.is_busy() or self.settings_page.developer_context_busy():
            self.settings_page.restore_chat_context_choice()
            self.settings_page.context_note.setText(self._tr.t("settings.quantization.busy"))
            return
        self._settings.chat.context_tokens = tokens
        self._settings.developer.llm_context_override = 0
        self.local_models.invalidate_context()
        self.chat.refresh_context_policy()
        self.settings_page.update_chat_context_note()
        self.settings_page.refresh_developer_context()
        self._save_timer.start(500)

    def _on_quantization_changed(self, value: str) -> None:
        note = self.settings_page.quantization_note
        if self.chat.change_quantization(value):
            note.setText(self._tr.t("settings.quantization.tip"))
            self._save_timer.start(500)
            return
        combo = self.settings_page._quantization
        combo.blockSignals(True)
        combo.setCurrentIndex(combo.findData(self._settings.chat.quantization))
        combo.blockSignals(False)
        note.setText(self._tr.t("settings.quantization.busy"))

    def _on_sound_volume_changed(self) -> None:
        settings = self._settings.sounds
        self.sounds.configure(settings.enabled, settings.interface_volume, settings.hover)
        self._save_timer.start(500)

    def _on_accent_changed(self) -> None:
        self._apply_panel_opacity()
        self._save_timer.start(500)

    def _on_theme_changed(self, _mode: str) -> None:
        self._apply_panel_opacity()
        self._save_timer.start(500)

    def _on_winter_theme_changed(self) -> None:
        self.engine.set_config(AnimationConfig.from_settings(self._settings))
        self._apply_panel_opacity()
        self._refresh_static()
        self._save_timer.start(500)

    def _on_settings_changed(self) -> None:
        self._settings.sanitize()
        self.workspace.animations_enabled = self._settings.performance.animation_intensity > 0
        snd = self._settings.sounds
        self.sounds.configure(snd.enabled, snd.interface_volume, snd.hover)
        self.sounds.set_output_device(self._settings.voice.output_device)
        self.engine.set_config(AnimationConfig.from_settings(self._settings))
        self._apply_panel_opacity()
        if self.voice is not None:
            self.voice.apply_settings()
        self._timer.stop()           # заставляет _apply_timers пересчитать интервал под новый лимит FPS
        self._last_interaction = perf_counter()
        self._apply_timers()
        self._refresh_static()
        self._save_timer.start(500)

    def _on_volume(self, volume: float) -> None:
        """Нижний ползунок — ОБЩАЯ громкость: действует на звуки интерфейса сразу (в том числе на уже
        играющие), а на голос ассистента — когда он появится. Звук-«ступенька» растёт по высоте."""
        self._settings.general.master_volume = volume
        self.sounds.set_master(volume)
        self.play_ui_sound("volume_tick", gain=1.3, pan=0.55, variant=min(7, int(volume * 8.0)))
        self._save_timer.start(500)

    def _save(self) -> None:
        try:
            self._store.save(self._settings)
        except OSError:
            log.exception("could not save settings")

    def _show_subscription_expiry(self) -> None:
        snap = self.subscription.snapshot()
        if snap.badge is not Badge.EXPIRED or not snap.license_id:
            return
        if not self._store.claim_subscription_expiry(snap.issuer, snap.license_id, snap.expires_at):
            return
        self._expiry_notice.show()
        self._expiry_timer.start(SUBSCRIPTION_NOTICE_MS)

    def _hide_subscription_expiry(self) -> None:
        self._expiry_notice.hide()
        QTimer.singleShot(0, lambda: (self._sync_anchor(), self.bg.update()))

    def _retranslate(self) -> None:
        self.setWindowTitle(self._tr.t("app.name"))
        self.titlebar.retranslate()
        self.sidebar.retranslate()
        self.home.retranslate()
        self.jarvis_chat.retranslate()
        self.workspace.retranslate()
        self.chat.retranslate()
        self.settings_page.retranslate()
        self.subscription_page.retranslate()
        self._expiry_notice.setText(self._tr.t("sub.notice.expired"))
        self.macros_page.retranslate()
        self.bottom.retranslate()

    # ---------- окно ----------
    def _minimize(self) -> None:
        self.play_ui_sound("win_minimize", pan=0.7)
        self.showMinimized()

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.play_ui_sound("win_restore", pan=0.7)
            self.showNormal()
        else:
            self.play_ui_sound("win_maximize", pan=0.7)
            self.showMaximized()

    def _make_grips(self) -> list[tuple[ResizeGrip, str]]:
        E, C = Qt.Edge, Qt.CursorShape
        spec = [(E.LeftEdge, C.SizeHorCursor, "l"), (E.RightEdge, C.SizeHorCursor, "r"),
                (E.TopEdge, C.SizeVerCursor, "t"), (E.BottomEdge, C.SizeVerCursor, "b"),
                (E.LeftEdge | E.TopEdge, C.SizeFDiagCursor, "tl"),
                (E.RightEdge | E.BottomEdge, C.SizeFDiagCursor, "br"),
                (E.RightEdge | E.TopEdge, C.SizeBDiagCursor, "tr"),
                (E.LeftEdge | E.BottomEdge, C.SizeBDiagCursor, "bl")]
        return [(ResizeGrip(e, c, self), k) for e, c, k in spec]

    def _place_grips(self) -> None:
        w, h, g, c = self.width(), self.height(), GRIP, CORNER
        geo = {"l": (0, c, g, h - 2 * c), "r": (w - g, c, g, h - 2 * c),
               "t": (c, 0, w - 2 * c, g), "b": (c, h - g, w - 2 * c, g),
               "tl": (0, 0, c, c), "tr": (w - c, 0, c, c),
               "bl": (0, h - c, c, c), "br": (w - c, h - c, c, c)}
        for grip, key in self._grips:
            grip.setGeometry(*geo[key])
            grip.setVisible(not self.isMaximized())
            grip.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802
        self.bg.setGeometry(0, 0, self.width(), self.height())
        self.content.setGeometry(0, 0, self.width(), self.height())
        self._place_grips()
        QTimer.singleShot(0, self._sync_anchor)
        super().resizeEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._booted:
            self._booted = True
            self.play_ui_sound("boot")
            self._show_subscription_expiry()
        self._apply_timers()
        QTimer.singleShot(0, self._sync_anchor)

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._apply_timers()

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() in (QEvent.Type.ActivationChange, QEvent.Type.WindowStateChange):
            self.titlebar.set_maximized(self.isMaximized())
            self._place_grips()
            self._apply_timers()
        super().changeEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.macros_page.service is not None:
            self.macros_page.stop()
        self._timer.stop()
        self._res_timer.stop()
        self._sound_idle_timer.stop()
        win_timer.end_high_res_timer()
        self.close_confirmation()
        if self.voice is not None:
            self.voice.shutdown()
        self.sounds.shutdown()
        self.chat.shutdown()
        self.settings_page.shutdown_developer_context()
        self._save()
        super().closeEvent(event)
