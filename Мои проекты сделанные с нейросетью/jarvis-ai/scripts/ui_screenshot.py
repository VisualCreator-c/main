"""Снимок интерфейса без показа окна (offscreen) — для проверки внешнего вида.

    python scripts/ui_screenshot.py [--state listening] [--page 0|1|2|3] [--out shot.png]
                                    [--size 1672x941] [--lang ru|en]
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", default="idle",
                    choices=["idle", "listening", "thinking", "acting", "speaking", "error"])
    ap.add_argument("--page", type=int, default=0, choices=[0, 1, 2, 3])
    ap.add_argument("--out", default="jarvis_ui.png")
    ap.add_argument("--size", default="1672x941")
    ap.add_argument("--lang", default="ru", choices=["ru", "en"])
    args = ap.parse_args()
    w, h = (int(v) for v in args.size.lower().split("x"))

    os.environ["JARVISAI_HOME"] = tempfile.mkdtemp()
    from PySide6.QtWidgets import QApplication

    from jarvisai.core.types import AssistantState
    from jarvisai.settings.schema import AppSettings, SettingsStore
    from jarvisai.system.monitor import ResourceMonitor
    from jarvisai.ui.main_window import MainWindow
    from jarvisai.ui.theme import app_stylesheet
    from jarvisai.ui.widgets import ui_font

    app = QApplication([])
    app.setFont(ui_font(13))
    app.setStyleSheet(app_stylesheet())
    settings = AppSettings()
    settings.general.language = args.lang
    win = MainWindow(settings, SettingsStore(Path(os.environ["JARVISAI_HOME"]) / "s.json"))
    win.resize(w, h)
    win.show()
    win.sidebar.select_page(args.page)
    state = AssistantState(args.state)
    win.set_assistant_state(state)
    win.set_level(0.7 if state in (AssistantState.LISTENING, AssistantState.SPEAKING) else None)
    win.advance(120, 1 / 30, cursor=(0.72, 0.30))
    win.home.update_resources(ResourceMonitor().sample(), 30.0)
    app.processEvents()
    ok = win.grab().save(args.out)
    print(("Сохранено: " if ok else "НЕ удалось сохранить: ") + args.out)
    # Dispose Qt objects before interpreter teardown (worker pools and timers).
    from PySide6.QtCore import QCoreApplication, QEvent
    win.close()
    app.processEvents()
    win.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
