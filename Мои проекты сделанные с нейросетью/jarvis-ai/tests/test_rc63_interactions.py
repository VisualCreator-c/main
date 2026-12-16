"""Regressions for request cancellation, image interaction, and countdown."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Event, Thread
from urllib.request import Request
from unittest import TestCase
from unittest.mock import Mock, patch

from jarvisai.chat.cancellation import ChatCancellation, ChatCancelled
from jarvisai.tools.timers import TimerService


class RequestCancellationTests(TestCase):
    def test_read_only_history_does_not_stop_command_execution(self):
        from jarvisai.agent.core import JarvisCore
        from jarvisai.agent.runner import CoreRunner
        from jarvisai.storage.history import HistoryStore
        from jarvisai.tools.builtin import register_builtin
        from jarvisai.tools.registry import ToolRegistry

        with TemporaryDirectory() as folder:
            history = HistoryStore(Path(folder) / "history.db")
            registry = ToolRegistry()
            register_builtin(registry)
            core = JarvisCore(registry, lambda _: None, history=history)
            callbacks = Queue()
            runner = CoreRunner(core, lambda callback: callback())
            try:
                history._db.execute("PRAGMA query_only=ON")
                with self.assertLogs("jarvisai.agent.core", level="WARNING"):
                    runner.submit("который час", callbacks.put)
                    reply = callbacks.get(timeout=2)
                self.assertTrue(reply.ok, reply.text)
                self.assertEqual(reply.results[0].message, "local_time")
                history._db.execute("PRAGMA query_only=OFF")
                runner.submit("который час", callbacks.put)
                self.assertTrue(callbacks.get(timeout=2).ok)
                self.assertEqual(history.conversation_count(), 2)
            finally:
                runner.shutdown()
                history.close()

    def test_unexpected_command_failure_allows_next_job(self):
        from jarvisai.agent.core import CoreReply, JarvisCore
        from jarvisai.agent.runner import CoreRunner
        from jarvisai.core.types import AssistantState
        from jarvisai.tools.registry import ToolRegistry

        core = JarvisCore(ToolRegistry(), lambda _: None)
        callbacks = Queue()
        runner = CoreRunner(core, lambda callback: callback())
        try:
            with patch.object(core, "handle", side_effect=(RuntimeError("job failed"), CoreReply("next"))):
                with self.assertLogs("jarvisai.agent.runner", level="ERROR"):
                    runner.submit("show the time", callbacks.put)
                    failed = callbacks.get(timeout=2)
                self.assertFalse(failed.ok)
                self.assertEqual(failed.state, AssistantState.ERROR)
                runner.submit("show the time", callbacks.put)
                self.assertEqual(callbacks.get(timeout=2).text, "next")
        finally:
            runner.shutdown()

    def test_cancel_interrupts_blocked_local_response(self):
        arrived, release = Event(), Event()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                arrived.set()
                release.wait(5)

            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            serving = Thread(target=server.serve_forever, daemon=True)
            serving.start()
            result = Queue()
            token = ChatCancellation()

            def request():
                address = f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
                try:
                    with token.open(Request(address, data=b"{}"), timeout=10) as response:
                        result.put(response.read())
                except Exception as exc:
                    result.put(exc)

            worker = Thread(target=request, daemon=True)
            worker.start()
            try:
                self.assertTrue(arrived.wait(2))
                token.cancel()
                self.assertIsInstance(result.get(timeout=2), ChatCancelled)
            finally:
                release.set()
                server.shutdown()
                serving.join(2)
                worker.join(2)

    def test_cancel_one_queued_jarvis_command_leaves_next_command_intact(self):
        from jarvisai.agent.core import CoreReply, JarvisCore
        from jarvisai.agent.runner import CoreRunner
        from jarvisai.tools.registry import ToolRegistry

        entered, release = Event(), Event()
        core = JarvisCore(ToolRegistry(), lambda _: None)
        callbacks = Queue()
        seen = []

        def handle(text):
            seen.append(text)
            if text == "first":
                entered.set()
                release.wait(3)
            return CoreReply(text)

        with patch.object(core, "_handle", side_effect=handle):
            broker = Mock()
            runner = CoreRunner(core, lambda callback: callback(), broker)
            try:
                runner.submit("first", callbacks.put)
                self.assertTrue(entered.wait(2))
                ticket = runner.submit("second", callbacks.put)
                runner.submit("third", callbacks.put)
                runner.cancel(ticket)
                broker.assert_not_called()
                release.set()
                self.assertEqual(callbacks.get(timeout=2).text, "first")
                self.assertNotEqual(callbacks.get(timeout=2).text, "second")
                self.assertEqual(callbacks.get(timeout=2).text, "third")
                self.assertEqual(seen, ["first", "third"])
            finally:
                release.set()
                runner.shutdown()


class TimerCountdownTests(TestCase):
    def test_remaining_is_sorted_rounded_and_disappears_at_expiry(self):
        clock = Mock(return_value=5.0)
        timers = TimerService(clock)
        timers.start(12, "Second")
        timers.start(4, "First")
        clock.return_value = 7.7
        self.assertEqual([(timer.name, seconds) for timer, seconds in timers.remaining()],
                         [("First", 2), ("Second", 10)])
        clock.return_value = 9
        self.assertEqual([timer.name for timer in timers.expired()], ["First"])
        self.assertEqual([timer.name for timer, _ in timers.remaining()], ["Second"])


class AttachmentAndStopUiTests(TestCase):
    @classmethod
    def setUpClass(cls):
        from unittest import SkipTest
        try:
            from PySide6.QtCore import qVersion
            from PySide6.QtWidgets import QApplication
        except ImportError as exc:
            raise SkipTest("needs real Qt") from exc
        cls.app = QApplication.instance() or QApplication([])

    def make_chat(self):
        from jarvisai.settings.schema import ChatSettings
        from jarvisai.ui.pages.chat_page import ChatPage
        from jarvisai.ui.qt_i18n import QtTranslator
        from tests.qt_cleanup import dispose_window

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with patch.object(ChatPage, "_refresh_catalog", new=lambda self: None):
            page = ChatPage(QtTranslator("ru"), ChatSettings(), Path(folder.name))
        self.addCleanup(dispose_window, page)
        page._catalog_rows = [
            {"id": "jarvis-lite", "title": "Jarvis Lite", "installed": True},
            {"id": "jarvis-nano", "title": "Jarvis Nano", "installed": True, "image_ready": True},
        ]
        page._model.addItem("Lite", "jarvis-lite")
        return page

    def test_file_can_be_previewed_sent_without_text_and_previewed_again(self):
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QMessageBox, QToolButton
        from jarvisai.ui.chat_image import encode_attachment

        page = self.make_chat()
        image = QImage(80, 120, QImage.Format.Format_RGB32)
        image.fill(QColor("red"))
        attachment = encode_attachment(image)
        page._draft_images[page._thread_id()] = (attachment,)
        page._refresh_attachment()
        with patch("jarvisai.ui.pages.chat_page.preview_image") as preview:
            page._attachment_panel.findChild(QToolButton, "chatImagePreview").click()
            preview.assert_called_once_with(page, attachment, page._tr)
        with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
              patch.object(page, "_start_worker") as submit):
            page._send_button.click()
        worker = submit.call_args.args[0]
        self.assertEqual(worker.model, "jarvis-nano")
        self.assertEqual(worker.images, (attachment,))
        self.assertEqual(worker.messages[-1]["content"], page._tr.t("chat.image.default_prompt"))
        self.assertEqual(page._selected_model_id(), "jarvis-lite")
        bubble_image = page._transcript.findChild(QToolButton, "chatImagePreview")
        self.assertIsNotNone(bubble_image)
        with patch("jarvisai.ui.pages.chat_page.preview_image") as preview:
            bubble_image.click()
            preview.assert_called_once_with(page, attachment, page._tr)

    def test_composer_sends_ten_images_omits_old_label_and_blocks_the_eleventh(self):
        from PySide6.QtGui import QColor, QImage
        from PySide6.QtWidgets import QFileDialog, QMessageBox, QToolButton
        from jarvisai.ui.chat_image import encode_attachment
        from jarvisai.ui.pages.chat_page import MessageText

        page = self.make_chat()
        image = QImage(120, 80, QImage.Format.Format_RGB32)
        image.fill(QColor("blue"))
        attachment = encode_attachment(image)
        photos = (attachment,) * 10
        with patch.object(QFileDialog, "getOpenFileNames", return_value=([f"{i}.png" for i in range(10)], "")):
            with patch.object(page, "_start_worker") as submit:
                page._pick_attachments()
            attach = submit.call_args.args[0]
            self.assertEqual(len(attach.image_files), 10)
            page._worker_result(attach, "attach_files", {"ok": True, "value": (photos, ())})
        self.assertFalse(page._can_add_images(1))
        self.assertEqual(page._attachment_label.text(), "Фото 10/10  ·  Файлы 0/10")
        self.assertEqual(len(page._attachment_panel.findChildren(QToolButton, "chatImagePreview")), 10)
        page._input.setPlainText("Опиши картинки")
        with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
              patch.object(page, "_start_worker") as submit):
            page._send_button.click()
        self.assertEqual(submit.call_args.args[0].images, photos)
        self.assertEqual(len(page._transcript.findChildren(QToolButton, "chatImagePreview")), 10)
        self.assertEqual([widget.toPlainText() for widget in page._transcript.findChildren(MessageText)], ["Опиши картинки"])

    def test_mixed_selection_uses_independent_limits_and_preserves_files_in_history(self):
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QFileDialog, QMessageBox, QToolButton
        from jarvisai.chat.file_attachments import file_path
        from jarvisai.storage.history import HistoryStore

        page = self.make_chat()
        history = HistoryStore(page._workspace / "history.db")
        self.addCleanup(history.close)
        page.set_history_store(history)
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(0xff1b3a67)
        photo = page._workspace / "фото.png"
        self.assertTrue(image.save(str(photo)))
        documents = [page._workspace / f"документ-{i}.md" for i in range(10)]
        for i, document in enumerate(documents):
            document.write_text(f"Ключевая заметка {i}", encoding="utf-8")
        selection = [str(photo)] * 10 + [str(doc) for doc in documents]
        excess_files = [str(documents[0])] * 11
        with (patch.object(QFileDialog, "getOpenFileNames", return_value=(excess_files, "")),
              patch.object(page, "_start_worker") as submit):
            page._pick_attachments()
            submit.assert_not_called()
        with patch.object(QFileDialog, "getOpenFileNames", return_value=(selection, "")):
            with patch.object(page, "_start_worker") as submit:
                page._pick_attachments()
            worker = submit.call_args.args[0]
        worker.signals.result.connect(lambda kind, result: page._worker_result(worker, kind, result))
        worker.run()
        self.assertEqual(page._attachment_label.text(), "Фото 10/10  ·  Файлы 10/10")
        self.assertFalse(page._attach_button.isEnabled())
        with (patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes),
              patch.object(page, "_start_worker") as submit):
            page._send_button.click()
        job = submit.call_args.args[0]
        self.assertEqual(len(job.images), 10)
        self.assertIn("Ключевая заметка 0", job.messages[-1]["content"])
        self.assertIn("Ключевая заметка 9", job.messages[-1]["content"])
        self.assertEqual(len(page._transcript.findChildren(QToolButton, "chatFileAttachment")), 10)
        rows = history.recent_chat_messages()
        self.assertEqual(len(rows[0]["attachments"]), 10)
        keys = history.chat_file_keys(history.current_chat_id)
        for i, key in enumerate(keys):
            self.assertEqual(file_path(page._file_directory, key).read_bytes(), documents[i].read_bytes())
        page.load_history(rows)
        self.assertIn("Ключевая заметка 9", page._log.llm_messages()[-1]["content"])

    def test_invalid_attachment_does_not_discard_good_files(self):
        from PySide6.QtWidgets import QFileDialog

        page = self.make_chat()
        missing = page._workspace / "missing.png"
        document = page._workspace / "notes.md"
        document.write_text("Saved notes", encoding="utf-8")
        selection = [str(missing), str(document), str(document.with_name("missing.md"))]
        with (patch.object(QFileDialog, "getOpenFileNames", return_value=(selection, "")),
              patch.object(page, "_start_worker") as submit):
            page._pick_attachments()
        worker = submit.call_args.args[0]
        worker.signals.result.connect(lambda kind, result: page._worker_result(worker, kind, result))
        worker.run()
        self.assertEqual([item.name for item in page._draft_files[page._thread_id()]], ["notes.md"])
        self.assertIn("(2)", page._status.text())
        self.assertTrue(page._send_button.isEnabled())

    def test_files_can_be_sent_without_photos_or_prompt(self):
        from jarvisai.chat.file_attachments import stage_file

        page = self.make_chat()
        document = page._workspace / "example.txt"
        document.write_text("Example file body", encoding="utf-8")
        page._draft_files[page._thread_id()] = (stage_file(page._file_directory, str(document)),)
        with patch.object(page, "_start_worker") as submit:
            page._send_button.click()
        job = submit.call_args.args[0]
        self.assertFalse(job.images)
        self.assertEqual(job.model, "jarvis-lite")
        self.assertIn("Example file body", job.messages[-1]["content"])

    def test_chat_saves_preference_and_passes_it_to_later_llm_requests(self):
        from jarvisai.agent.core import JarvisCore
        from jarvisai.licensing.tiers import Tier
        from jarvisai.tools.registry import ToolRegistry
        from jarvisai.ui.pages.chat_page import MessageText
        from jarvisai.workflows.service import WorkflowService
        from jarvisai.workflows.store import WorkflowStore

        page = self.make_chat()
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        store = WorkflowStore(Path(folder.name) / "workflows.db")
        self.addCleanup(store.close)
        core = JarvisCore(ToolRegistry(), lambda _: None)
        service = WorkflowService(store, lambda: Tier.PRO, core)
        core.workflows = service
        page.set_workflow_runner(service, None)
        page._input.setPlainText("Привет. Мне нравится фильм Гарри Поттер!")
        with patch.object(page, "_start_worker") as submit:
            page._send_button.click()
        submit.assert_not_called()
        self.assertIn("Гарри Поттер", core.handle("Какой фильм мне нравится?").text)
        replies = [widget.toPlainText() for widget in page._transcript.findChildren(MessageText)]
        self.assertEqual(replies[-1], "Запомнил ваше предпочтение.")
        page._remember("user", "Что ещё мне посмотреть?")
        with patch.object(page, "_start_worker") as submit:
            page._start_llm()
        self.assertEqual(submit.call_args.args[0].preference_notes, ("фильм — Гарри Поттер",))

    def test_stop_discards_late_completion_and_resets_send(self):
        from jarvisai.ui.pages.chat_page import _ChatWorker

        page = self.make_chat()
        with patch.object(_ChatWorker, "start", new=lambda self: None):
            page._start_llm()
        worker = page._chat_jobs[page._thread_id()]
        self.assertEqual(page._send_button.text(), page._tr.t("chat.stop"))
        page._send_button.click()
        self.assertTrue(worker.cancellation.cancelled)
        page._worker_result(worker, "chat", {"ok": True, "value": "late response"})
        self.assertFalse(page.is_busy())
        self.assertEqual(page._send_button.text(), page._tr.t("llm_chat.send"))
        self.assertFalse(page._log.llm_messages())
