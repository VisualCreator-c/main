from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from jarvisai.voice.neural import NEURAL_VOICES, model_path
from jarvisai.voice.piper_session import PiperSession


class PiperSessionTests(unittest.TestCase):
    def test_prepared_model_serves_multiple_requests_in_the_same_process(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            voice = NEURAL_VOICES[0]
            loads = model_path(root, voice).with_suffix(".loads")
            loads.parent.mkdir()
            (root / "piper.py").write_text(
                "from pathlib import Path\n"
                "class SynthesisConfig:\n"
                "    def __init__(self, length_scale): self.scale = length_scale\n"
                "class PiperVoice:\n"
                "    @classmethod\n"
                "    def load(cls, path):\n"
                "        with Path(path).with_suffix('.loads').open('a') as f: f.write('load\\n')\n"
                "        return cls()\n"
                "    def synthesize_wav(self, text, wav, syn_config):\n"
                "        wav.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))\n"
                "        wav.writeframes(b'\\01\\00' * len(text))\n",
                encoding="utf-8",
            )

            def playback(path, volume, output, stop):
                with wave.open(str(path), "rb") as audio:
                    frames.append(audio.getnframes())
                return "completed"

            frames = []
            session = PiperSession(root)
            try:
                with (patch.dict(os.environ, {"PYTHONPATH": str(root)}),
                      patch("jarvisai.voice.piper_session.piper_python", return_value=Path(sys.executable)),
                      patch("jarvisai.voice.piper_session._play_wave", side_effect=playback),
                      patch("jarvisai.voice.piper_session.speak_neural") as fallback):
                    session.prepare(voice)
                    process = session._process
                    self.assertEqual(session.speak(voice, "Говорите", 1.0, 0.5, None, threading.Event()), "completed")
                    self.assertEqual(session.speak(voice, "Слушаю вас", 1.2, 0.5, None, threading.Event()), "completed")
                    self.assertIs(session._process, process)
                    fallback.assert_not_called()
                self.assertEqual(loads.read_text().splitlines(), ["load"])
                self.assertEqual(frames, [8, 10])
            finally:
                session.close()


class SpellingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtCore import qVersion
            from PySide6.QtWidgets import QApplication
        except ImportError as exc:
            raise unittest.SkipTest("needs real Qt") from exc
        cls.app = QApplication.instance() or QApplication([])

    def test_ignores_code_and_urls_and_counts_emoji_as_two_qt_units(self):
        from jarvisai.ui.spelling import spelling_ranges

        text = "🚀 прочитанно wrngword `прочитанно` https://example.org/wrngword\n```\nпрочитанно\n```"
        with patch("jarvisai.ui.spelling.windows_misspellings", return_value={"wrngword"}) as provider:
            ranges = spelling_ranges(text)
        self.assertEqual(ranges, [(3, 13), (14, 22)])
        self.assertEqual(provider.call_args.args[0], {"ru": ("прочитанно",), "en": ("wrngword",)})

    def test_both_chats_use_a_red_wave_for_the_reported_typo(self):
        from PySide6.QtCore import QEventLoop, QTimer
        from PySide6.QtGui import QTextCharFormat
        from jarvisai.settings.schema import ChatSettings
        from jarvisai.ui.pages.chat_page import ChatPage
        from jarvisai.ui.pages.jarvis_chat_page import JarvisChatPage
        from jarvisai.ui.qt_i18n import QtTranslator
        from tests.qt_cleanup import dispose_window

        with (tempfile.TemporaryDirectory() as folder, patch.object(ChatPage, "_refresh_catalog", new=lambda self: None),
              patch("jarvisai.ui.spelling.windows_misspellings", return_value=set())):
            translator = QtTranslator("ru")
            pages = ChatPage(translator, ChatSettings(), Path(folder)), JarvisChatPage(translator)
            try:
                for page in pages:
                    page._input.setPlainText("Уже прочитанно")
                wait = QEventLoop()
                QTimer.singleShot(400, wait.quit)
                wait.exec()
                for page in pages:
                    marks = page._input.extraSelections()
                    self.assertEqual([mark.cursor.selectedText() for mark in marks], ["прочитанно"])
                    self.assertEqual(marks[0].format.underlineStyle(), QTextCharFormat.UnderlineStyle.WaveUnderline)
                pages[0].shutdown()
            finally:
                for page in pages:
                    dispose_window(page)
