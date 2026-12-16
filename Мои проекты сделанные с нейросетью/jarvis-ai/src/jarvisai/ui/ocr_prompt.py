"""Thin Qt glue for the background OCR preparation (see vision/ocr_setup.py).

Only standard message boxes are used: the visual design of the application is
not touched. The worker thread waits for the user's answer; the UI thread never
waits for the network.
"""
from __future__ import annotations

import logging
import os
import threading

log = logging.getLogger(__name__)

_TEXT = {
    "ru": {
        "title": "JarvisAI — распознавание текста (OCR)",
        "ask": ("Для чтения текста в окнах с нестандартной отрисовкой JarvisAI нужен локальный OCR.\n\n"
                "Предлагается: {plan}.\n\nСкриншоты никуда не отправляются. Установка из официальных "
                "источников, без скрытого повышения прав: если Windows запросит разрешение, "
                "подтвердите его сами. Продолжить?"),
        "done": "OCR подготовлен и прошёл самопроверку.",
    },
    "en": {
        "title": "JarvisAI — text recognition (OCR)",
        "ask": ("JarvisAI needs a local OCR engine to read text in custom-drawn windows.\n\n"
                "Proposed: {plan}.\n\nScreenshots are never uploaded. Official sources only and no silent "
                "elevation: if Windows asks for permission, approve it yourself. Continue?"),
        "done": "OCR is ready and passed its self-test.",
    },
}
_STATUS_EN = {
    "offline": "No internet access: OCR components were not installed. Other JarvisAI features keep working.",
    "declined": "OCR setup was postponed. Other JarvisAI features keep working.",
    "needs_manual_engine": "Tesseract could not be installed automatically. Install it from the official page and restart.",
    "failed": "OCR preparation did not finish. Details are in the OCR diagnostics file.",
}


def start_ocr_bootstrap(app, window, language: str = "ru") -> object | None:
    """Start the background check; returns the bootstrap object (or None if disabled)."""
    if os.environ.get("JARVISAI_SKIP_OCR_SETUP") == "1" or os.environ.get("JARVISAI_UI_DEMO") == "1":
        return None
    from PySide6.QtWidgets import QMessageBox

    from jarvisai.ui.voice_bridge import MainThreadPoster
    from jarvisai.vision.ocr_setup import OcrBootstrap

    lang = language if language in _TEXT else "ru"
    texts = _TEXT[lang]
    poster = MainThreadPoster(app)

    def consent(plan) -> bool:
        answer = {"yes": False}
        done = threading.Event()

        def ask() -> None:
            try:
                reply = QMessageBox.question(
                    window, texts["title"], texts["ask"].format(plan=plan.describe()),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                answer["yes"] = reply == QMessageBox.StandardButton.Yes
            finally:
                done.set()

        poster.post(ask)
        done.wait(timeout=600)
        return answer["yes"]

    holder: dict = {}

    def show(result) -> None:
        boot = holder.get("boot")
        if boot is None or not boot.should_notify(result):
            return
        message = result.message if lang == "ru" else (
            texts["done"] if result.ok else _STATUS_EN.get(result.status, result.message))
        if result.manual_url:
            message += "\n" + result.manual_url
        poster.post(lambda: QMessageBox.information(window, texts["title"], message))

    boot = OcrBootstrap(consent, show)
    holder["boot"] = boot
    boot.start()
    return boot
