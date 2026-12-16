"""Точка входа GUI: `python -m jarvisai`."""
from __future__ import annotations

import logging
import os
import sys
import threading

log = logging.getLogger("jarvisai")


def _set_windows_app_id() -> None:
    """Отдельный значок на панели задач (иначе Windows сгруппирует окно с python.exe)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("JarvisAI.App")
    except Exception:
        log.debug("could not set AppUserModelID", exc_info=True)


def _build_licensing():
    """Build one shared LicenseManager/EntitlementService for the subscription UI and Jarvis Core.

    A paid plan is available only after LicenseManager verifies a signed token. No network or account
    registration is required. The returned entitlement gate is shared with the command executor.
    """
    from jarvisai.billing.base import NullBillingProvider
    from jarvisai.entitlements.service import EntitlementService
    from jarvisai.licensing.device import machine_device_id
    from jarvisai.licensing.manager import LicenseManager
    from jarvisai.licensing.store import LicenseStore
    from jarvisai.licensing.tokens import default_keyring
    from jarvisai.settings.paths import app_data_dir
    from jarvisai.subscription.service import SubscriptionService
    from jarvisai.tools.catalog import default_catalog

    keyring = default_keyring()
    device_id = machine_device_id()
    catalog = default_catalog()
    manager = LicenseManager(LicenseStore(app_data_dir() / "license"), keyring, device_id=device_id)
    entitlements = EntitlementService(catalog, manager)
    subscription = SubscriptionService(
        manager, entitlements, keyring, billing=NullBillingProvider(), device_id=device_id, catalog=catalog
    )
    return entitlements, subscription


def _attach_voice(app, window, settings, entitlements, *, enable_hotkey: bool = True) -> None:
    """Собирает голосовую систему этапа 4: Jarvis Core в своём потоке + voice-worker + горячая клавиша."""
    from jarvisai.agent.advanced import AdvancedTasks
    from jarvisai.agent.core import JarvisCore
    from jarvisai.agent.nlu import default_nlu
    from jarvisai.agent.runner import CoreRunner
    from jarvisai.settings.paths import app_data_dir
    from jarvisai.storage.history import HistoryStore
    from jarvisai.tools.builtin import register_builtin
    from jarvisai.tools.registry import ToolRegistry
    from jarvisai.tools.timers import TimerService
    from collections import deque
    from time import monotonic
    from jarvisai.audio.synth import TIMER_MELODY_SECONDS
    from PySide6.QtCore import QTimer
    from jarvisai.ui.voice_bridge import MainThreadPoster, QProcessTransport, WindowVoiceUi, qt_schedule
    from jarvisai.ui.assistant_api import JarvisUIBridge
    from jarvisai.voice.client import WorkerClient, worker_command
    from jarvisai.voice.controller import ConfirmationBroker, VoiceController
    from jarvisai.voice.hotkey import HotkeyManager, default_backend

    poster = MainThreadPoster(app)
    holder: dict = {}
    registry = ToolRegistry()
    timers = TimerService()
    jarvis_ui = JarvisUIBridge(window, poster.post)
    register_builtin(registry, working_directory=lambda: settings.general.working_directory or None,
                     weather_default_location=lambda: settings.general.weather_default_location,
                     jarvis_ui=jarvis_ui, advanced_task=lambda goal: holder["advanced"].run(goal),
                     assistant_tier=entitlements.plan,
                     browser_task_cancelled=lambda: holder["core"]._cancelled(), timers=timers)
    history = HistoryStore(app_data_dir() / "history.db")
    # The same verified entitlement service is shared with the subscription page.
    window.set_entitlement_plan(entitlements.plan())
    broker = ConfirmationBroker(
        on_request=lambda req: poster.post(lambda: holder["c"].on_confirm_request(req)),
        on_resolved=lambda: poster.post(lambda: holder["c"].on_confirm_resolved()))
    def confirm_command(request):
        return broker.confirm(request, cancelled=lambda: holder["core"]._cancelled())

    nlu = default_nlu()
    from jarvisai.apps.runtime import default_app_catalog
    from jarvisai.understanding.appmatch import AppUnderstanding
    app_catalog = default_app_catalog()
    core = JarvisCore(registry, confirm_command, nlu=nlu, history=history,
                      app_understanding=AppUnderstanding(app_catalog.entries),
                      legacy_app_probe=lambda query: app_catalog.resolve_loaded(query).status,
                      context_tokens=settings.context.core_context, gate=entitlements.gate,
                      assistant_tier=entitlements.plan,
                      on_state=lambda st: poster.post(lambda: holder["c"].on_core_state(st)))
    holder["core"] = core

    def planning_model() -> str:
        installed = {str(row["id"]) for row in window.local_models.catalog() if row.get("installed")}
        return next((name for name in ("jarvis-pro", "jarvis-lite", "jarvis-nano") if name in installed), "")

    holder["advanced"] = AdvancedTasks(
        registry, core._exec, core._planner, nlu, confirm_command, window.local_models,
        planning_model, entitlements.gate, core._cancelled,
    )
    from jarvisai.workflows.service import WorkflowService
    from jarvisai.workflows.store import WorkflowStore
    core.refresh_tools()
    workflow_store = WorkflowStore(app_data_dir() / "workflows.db")
    core.workflows = WorkflowService(workflow_store, entitlements.plan, core)
    runner = CoreRunner(core, poster.post, broker.cancel_all)
    window.attach_workflows(core.workflows, runner, lambda: (core.workflows.cancel(), broker.cancel_all()))
    transports: list = []

    def make_transport():
        t = QProcessTransport(worker_command("voice"), app)
        transports[:] = [transport for transport in transports if transport.running()]
        transports.append(t)
        return t

    client = WorkerClient(make_transport, lambda msg: holder["c"].on_worker_message(msg), schedule=qt_schedule)
    hotkey = None
    if enable_hotkey:
        hotkey = HotkeyManager(default_backend(), lambda: poster.post(lambda: holder["c"].toggle()))
    controller = VoiceController(settings=settings, core=core, client=client, runner=runner, broker=broker,
                                 hotkey=hotkey, ui=WindowVoiceUi(window), tr=window._tr, schedule=qt_schedule,
                                 nlu=nlu, voice_plan=entitlements.plan)
    holder["c"] = controller
    announcements = deque(maxlen=32)
    timer_tick = QTimer(window)
    melody_until = 0.0
    pending_melody = False

    def notify_timers():
        nonlocal melody_until, pending_melody
        expired = timers.expired()
        now = monotonic()
        pending_melody |= bool(expired)
        if pending_melody and now >= melody_until and window.can_play_ui_sound():
            pending_melody = False
            if window.play_ui_sound("timer_done"):
                melody_until = now + TIMER_MELODY_SECONDS
        for timer in expired:
            label = f"«{timer.name}»" if timer.name else f"№{timer.number}"
            message = (f"Таймер {label} завершён." if settings.general.language == "ru"
                       else f"Timer {label} is done.")
            window.home.show_notice(message, 10.0)
            window.jarvis_chat.append_command_reply(message, notification=True)
            announcements.append(message)
        window.titlebar.timers.set_timers(timers.remaining())
        if (announcements and not pending_melody and now >= melody_until and window.can_play_ui_sound()
                and controller.announce_timer(announcements[0])):
            announcements.popleft()

    timer_tick.timeout.connect(notify_timers)
    timer_tick.start(250)
    app.aboutToQuit.connect(timer_tick.stop)
    window.attach_history(history, core.clear_history)
    window.attach_core_runner(runner)
    window.attach_voice(controller)
    app.aboutToQuit.connect(controller.shutdown)
    app.aboutToQuit.connect(lambda: [t.finish_blocking() for t in transports])
    controller.start()


def main(argv: list[str] | None = None, *, smoke_test: bool = False) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from jarvisai.diagnostics import events
    logging.getLogger().addHandler(events)
    from jarvisai import __version__
    log.info("JarvisAI %s (%s)", __version__, __file__)
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from jarvisai.audio import synth
    from jarvisai.audio.manager import SoundDeviceBackend, SoundManager
    from jarvisai.licensing.tiers import Tier
    from jarvisai.settings.paths import resource_path, settings_file
    from jarvisai.settings.schema import SettingsStore
    from jarvisai.ui.main_window import MainWindow
    from jarvisai.ui.widgets import ui_font

    store = SettingsStore(settings_file())
    settings = store.load()
    if smoke_test:
        settings.general.voice_control_enabled = False
        settings.sounds.enabled = False
    # Qt's scale factor must be set before constructing QApplication.
    os.environ["QT_SCALE_FACTOR"] = str(settings.appearance.ui_scale / 100.0)
    _set_windows_app_id()
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("JarvisAI")
    icon = QIcon(str(resource_path("jarvisai/assets/JarvisAI.ico")))
    app.setWindowIcon(icon)
    app.setFont(ui_font(13))
    demo = not smoke_test and os.environ.get("JARVISAI_UI_DEMO") == "1"
    entitlements, subscription = None, None
    if not demo:
        try:
            entitlements, subscription = _build_licensing()
        except Exception:  # noqa: BLE001 — a license/storage failure must not prevent ordinary startup
            if smoke_test:
                raise
            log.exception("license subsystem failed to start; running with a safe FREE preview")
            from jarvisai.subscription.service import SubscriptionService
            subscription = SubscriptionService.for_preview()
            entitlements = subscription.entitlements
    sounds = SoundManager(SoundDeviceBackend())
    app.aboutToQuit.connect(sounds.shutdown)
    # синтез всех вариантов звуков (≈0,4 с) — в фоне, чтобы первый звук не заставлял окно «задуматься»
    threading.Thread(target=synth.warm_up, name="sound-warmup", daemon=True).start()
    window = MainWindow(settings, store, demo=demo, tier=Tier.FREE, sounds=sounds,
                        subscription=subscription)
    screen = app.primaryScreen()
    available = screen.availableGeometry() if screen is not None else None
    if available is not None:
        window.setMinimumSize(min(1000, available.width()), min(640, available.height()))
    window.resize(min(1280, available.width()) if available else 1280,
                  min(760, available.height()) if available else 760)
    window.attach_code_execution(entitlements)
    if not demo:                       # в демо-режиме кнопка микрофона по-прежнему перебирает состояния сферы
        _attach_voice(app, window, settings, entitlements, enable_hotkey=not smoke_test)
    window.show()
    if smoke_test:
        from PySide6.QtCore import QTimer

        def report_ready() -> None:
            ready = window.isVisible() and not icon.isNull()
            window.close()
            if ready:
                print("JARVISAI_SMOKE_OK", flush=True)
            app.exit(0 if ready else 1)

        QTimer.singleShot(0, report_ready)
        try:
            return app.exec()
        finally:
            window.history.close()
            window.macros_page.service.store.close()
    if not demo:
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, lambda: window.show_setup(first_launch=True))
    # Check/repair the local OCR in the background (every start, via run.ps1, a shortcut or the
    # executable alike). It never blocks the UI and never installs anything without consent.
    try:
        from jarvisai.ui.ocr_prompt import start_ocr_bootstrap
        start_ocr_bootstrap(app, window, settings.general.language)
    except Exception:  # noqa: BLE001 - OCR preparation must not prevent Jarvis from starting
        log.exception("OCR bootstrap could not be started")
    if demo and os.environ.get("JARVISAI_UI_STATE"):          # run.ps1 -Demo -State listening
        from jarvisai.core.types import AssistantState
        try:
            window.start_in_state(AssistantState(os.environ["JARVISAI_UI_STATE"]))
        except ValueError:
            log.warning("неизвестное состояние JARVISAI_UI_STATE=%s", os.environ["JARVISAI_UI_STATE"])
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
