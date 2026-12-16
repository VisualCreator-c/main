"""ИИ-чат JarvisAI: встроенные локальные модели, независимая история, анализ кода и запуск через чат (этап 6.4C).

В поле ввода кнопка «Отправить» и отдельная кнопка диктовки. Запуск кода подтверждается обычным сообщением
(«да» / «нет» / «отмена»), никаких отдельных кнопок запуска или подтверждения нет.
"""
from __future__ import annotations

import math
import logging
import time
import threading
from collections import OrderedDict
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QObject, QSignalBlocker, Signal, QTimer
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QMenu, QSizePolicy, QTextEdit, QToolButton, QPlainTextEdit, QProgressBar, QInputDialog, QPushButton, QScrollArea, QVBoxLayout, QWidget, QListView,
                               QApplication, QStyledItemDelegate, QStyle, QStyleOptionViewItem)

from jarvisai.chat.cancellation import ChatCancellation, ChatCancelled
from jarvisai.chat.code_flow import CodeChatController, ExecutionCard, RouteResult
from jarvisai.chat.code_flow.view import split_message_segments
from jarvisai.chat.dictation_diagnostics import DictationDiagnostics
from jarvisai.chat.conversation import KIND_CHAT, KIND_ERROR, KIND_SERVICE, ConversationLog, failure_key
from jarvisai.chat.file_attachments import (MAX_FILES_PER_MESSAGE, file_path, restore_files, save_file_copy, stage_file,
                                            with_file_context)
from jarvisai.chat.generation import ChatResult, CONTEXT_TOKENS
from jarvisai.chat.local_models import COMPUTE_MODES, MODEL_CATALOG, LocalModelManager, LocalModelError
from jarvisai.chat.progress import progress_percent
from jarvisai.chat.vision import MAX_IMAGES_PER_MESSAGE, PROJECTORS
from jarvisai.chat.thinking import INTERVAL_MS, ThinkingDots, thinking_text
from jarvisai.licensing.tiers import Tier
from jarvisai.settings.schema import ChatSettings, PerformanceSettings
from jarvisai.system.monitor import ChatProcessMonitor, format_percent
from jarvisai.ui import theme
from jarvisai.ui.chat_image import model_images, preview_image
from jarvisai.ui.pages.exec_card import ExecutionCardWidget, mono_font
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import style_send_button, ui_font, ScrollSafeComboBox
from jarvisai.ui.icons import make_icon
from PySide6.QtGui import QColor, QIcon, QPalette, QPixmap, QTextOption, QTextDocument

log = logging.getLogger(__name__)


_PLAN_ROLE = Qt.ItemDataRole.UserRole + 1


class ModelRowDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index) -> None:
        plan = index.data(_PLAN_ROLE)
        if not plan:
            super().paint(painter, option, index)
            return
        row = QStyleOptionViewItem(option)
        self.initStyleOption(row, index)
        label = row.text
        row.text = ""
        style = row.widget.style() if row.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, row, painter, row.widget)
        content = row.rect.adjusted(12, 0, -12, 0)
        enabled = bool(index.flags() & Qt.ItemFlag.ItemIsEnabled)
        selected = bool(row.state & QStyle.StateFlag.State_Selected)
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        color = (row.palette.color(role) if enabled else
                 QApplication.palette().color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text))
        painter.save()
        painter.setPen(color)
        painter.setFont(row.font)
        label_rect = content.adjusted(0, 0, -row.fontMetrics.horizontalAdvance(plan) - 16, 0)
        painter.drawText(label_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         row.fontMetrics.elidedText(label, Qt.TextElideMode.ElideRight, max(0, label_rect.width())))
        painter.drawText(content, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, plan)
        painter.restore()


class ModelPicker(ScrollSafeComboBox):
    """Style the popup container too, so the system palette cannot add white edges."""

    def showPopup(self) -> None:
        view = self.view()
        visible = min(self.count(), self.maxVisibleItems())
        if visible:
            height = sum(view.sizeHintForRow(i) for i in range(visible)) + 2 * view.frameWidth() + 12
            view.setFixedHeight(height)
        super().showPopup()
        popup = self.view().window()
        popup.setObjectName("modelPickerPopup")
        popup.setStyleSheet(
            f"#modelPickerPopup {{ background: palette(base);"
            f" border: 1px solid {theme.css_rgba(theme.EDGE, .65)}; }}")


class _WorkerSignals(QObject):
    result = Signal(str, object)
    # Stage 6.4H: byte counters exceed 2 GiB (Jarvis Pro ≈2.5 GB). Signal(int) is a C int32 and raised
    # OverflowError, aborting the install; `object` carries exact Python integers (no truncation).
    progress = Signal(str, object, object)


def should_submit(key_is_enter: bool, shift: bool) -> bool:
    """Composer rule: Enter sends, Shift+Enter inserts a newline (pure function, tested without Qt)."""
    return bool(key_is_enter and not shift)


class ComposerEdit(QPlainTextEdit):
    """Multiline input: Enter sends the message, Shift+Enter adds a new line."""
    submit_requested = Signal()
    image_pasted = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from jarvisai.ui.spelling import SpellingOverlay

        self._spelling = SpellingOverlay(self)

    def canInsertFromMimeData(self, source) -> bool:
        return source.hasImage() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source) -> None:
        if source.hasImage():
            self.image_pasted.emit(source.imageData())
        else:
            super().insertFromMimeData(source)

    def keyPressEvent(self, event) -> None:
        key = event.key()
        is_enter = key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if should_submit(is_enter, shift):
            event.accept()
            self.submit_requested.emit()
            return
        super().keyPressEvent(event)


class MessageText(QTextEdit):
    """Selectable text that wraps at the bubble edge, including unbroken strings."""

    def __init__(self, text, *, markdown=False, code=False, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.document().setDocumentMargin(5 if code else 0)
        self.setStyleSheet("QTextEdit { background: transparent; border: none; padding: 0; }")
        if code:
            self.setFont(mono_font())
            self.setStyleSheet("QTextEdit { background: palette(light); border: none; padding: 0; }")
        self.document().documentLayout().documentSizeChanged.connect(self._fit_height)
        if markdown:
            self.document().setMarkdown(text, QTextDocument.MarkdownFeature.MarkdownNoHTML |
                                        QTextDocument.MarkdownFeature.MarkdownDialectGitHub)
        else:
            self.setPlainText(text)
        self._fit_height()

    def _fit_height(self, *_):
        height = math.ceil(self.document().size().height()) + self.height() - self.viewport().height()
        if height > 0 and self.height() != height:
            self.setFixedHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_height()

    def wheelEvent(self, event):
        event.ignore()  # Scroll the conversation.

class _ChatWorker:
    """Daemon worker: no network, model loading, code analysis or runtime probing blocks the Qt thread.

    Code is never executed here: execution itself is started by ``CodeChatController`` (engine thread)."""

    def __init__(self, kind: str, *, manager: LocalModelManager | None = None,
                 controller: CodeChatController | None = None, model: str = "",
                 messages: list[dict[str, str]] | None = None, text: str = "", anchor_id: int | None = None,
                 generation=None, timeout: int = 120, images=(), image_files=(), pasted_image=None,
                 file_paths=(), file_directory: Path | None = None, save_source: Path | None = None,
                 preference_notes: tuple[str, ...] = ()) -> None:
        self.kind, self.manager, self.controller = kind, manager, controller
        self.model, self.messages, self.text, self.timeout = model, messages or [], text, timeout
        self.anchor_id, self.generation = anchor_id, generation
        self.images = images
        self.image_files = image_files
        self.pasted_image = pasted_image
        self.file_paths, self.file_directory, self.save_source = file_paths, file_directory, save_source
        self.preference_notes = preference_notes
        self.cancellation = ChatCancellation() if kind == "chat" else None
        self._transfer_sample = None
        self.transfer_speed = 0.0
        self.signals = _WorkerSignals()
        self.thread = threading.Thread(target=self.run, name=f"jarvis-chat-{kind}", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def _progress(self, stage: str, done: int, total: int) -> None:
        try:
            self._update_transfer_speed(stage, done)
            self.signals.progress.emit(stage, done, total)
        except (OverflowError, RuntimeError, TypeError) as exc:     # progress is cosmetic: never abort an install
            log.warning("progress emit failed (%s); continuing", type(exc).__name__)

    def _update_transfer_speed(self, stage: str, done: int) -> None:
        now = time.monotonic()
        sample = self._transfer_sample
        if sample is None or sample[0] != stage or done < sample[1]:
            self._transfer_sample = (stage, done, now)
            self.transfer_speed = 0.0
        elif now - sample[2] >= 0.5:
            self.transfer_speed = (done - sample[1]) / (now - sample[2])
            self._transfer_sample = (stage, done, now)

    def run(self) -> None:
        details = {}
        try:
            if self.kind == "chat":
                assert self.manager is not None
                chat_ex = getattr(self.manager, "chat_ex", None)
                call = chat_ex if callable(chat_ex) else self.manager.chat
                if isinstance(self.manager, LocalModelManager) and callable(chat_ex):
                    attachments = {"images": model_images(self.images)} if self.images else {}
                    memory = {"preference_notes": self.preference_notes} if self.preference_notes else {}
                    value = chat_ex(self.model, self.messages, self.timeout, self._progress, extended=True,
                                    cancellation=self.cancellation, **attachments, **memory)
                else:
                    value = call(self.model, self.messages, self.timeout, self._progress)
            elif self.kind == "attach_files":
                from jarvisai.ui.chat_image import encode_attachment, read_attachment
                photos, files = [], []
                failed = 0
                if self.pasted_image is not None:
                    photos.append(encode_attachment(self.pasted_image))
                for filename in self.image_files:
                    try:
                        photos.append(read_attachment(filename))
                    except (OSError, ValueError):
                        failed += 1
                for filename in self.file_paths:
                    try:
                        files.append(stage_file(self.file_directory, filename))
                    except (OSError, ValueError):
                        failed += 1
                if failed and not (photos or files):
                    raise ValueError("no selected attachments could be loaded")
                details["failed_count"] = failed
                value = tuple(photos), tuple(files)
            elif self.kind == "save_attachment":
                save_file_copy(self.save_source, Path(self.text))
                value = None
            elif self.kind == "capacity":
                capacity = getattr(self.manager, "context_capacity", None)
                value = capacity(self.model) if capacity else CONTEXT_TOKENS
            elif self.kind == "models":
                assert self.manager is not None
                value = (self.manager.catalog(include_locked=True) if isinstance(self.manager, LocalModelManager)
                         else self.manager.catalog())
            elif self.kind == "custom_model":
                assert isinstance(self.manager, LocalModelManager)
                value = self.manager.link_custom_model(self.text)
            elif self.kind == "install":
                assert self.manager is not None
                value = str(self.manager.install_model(self.model, self._progress))
            elif self.kind == "delete":
                assert self.manager is not None
                self.manager.delete_model(self.model)
                value = self.model
            elif self.kind == "route":
                assert self.controller is not None
                value = self.controller.route(self.text, anchor_id=self.anchor_id)
            elif self.kind == "gen":
                assert self.controller is not None
                value = self.controller.on_generated(self.text, self.generation, anchor_id=self.anchor_id)
            else:
                raise ValueError("unknown chat worker task")
            self.signals.result.emit(self.kind, {"ok": True, "value": value, "ts": time.time(), **details})
        except ChatCancelled:
            self.signals.result.emit(self.kind, {"ok": False})
        except Exception as exc:
            message = str(exc) if isinstance(exc, (LocalModelError, ValueError)) else f"{type(exc).__name__}: {exc}"
            kind = getattr(exc, "kind", None)
            log.warning("chat worker %s failed: %s (%s)", self.kind, type(exc).__name__,
                        getattr(kind, "value", "n/a"))
            self.signals.result.emit(self.kind, {"ok": False, "error": message,
                                                 "error_kind": getattr(kind, "value", "other")})


class ChatPage(QWidget):
    worker_result = Signal(object, str, object)
    worker_progress = Signal(object, str, object, object)     # object, not int: values above 2**31-1 are real
    dictation_requested = Signal()
    dictation_cancelled = Signal()
    clear_history_requested = Signal()
    catalog_updated = Signal()
    settings_changed = Signal(str)
    compute_mode_changed = Signal()
    sound_requested = Signal(str)
    card_event = Signal(object)          # card snapshot from the execution watcher thread (queued to the GUI thread)

    def __init__(self, tr: QtTranslator, settings: ChatSettings, workspace: str | Path,
                 parent: QWidget | None = None, *, model_manager: LocalModelManager | None = None,
                 tier: Tier = Tier.FREE, performance: PerformanceSettings | None = None,
                 file_directory: Path | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._settings = settings
        self._performance = performance or PerformanceSettings()
        self._load_monitor = ChatProcessMonitor()
        self._manager = model_manager or LocalModelManager(Path(workspace).parent / "models", tier=tier)
        self._manager.set_tier(tier)
        if isinstance(self._manager, LocalModelManager):
            self._manager.set_quantization(settings.quantization)
            self._manager.set_compute_mode(self._performance.llm_device)
        self._tier = tier
        self._drafts = {}
        self._chat_jobs = {}  # Insertion order is the local model queue.
        self._measured_context = None
        self._capacity = CONTEXT_TOKENS
        self._capacity_model = ""
        self._capacity_worker = None
        self._context_revision = 0
        self._workspace = Path(workspace)
        self._file_directory = file_directory if file_directory is not None else self._workspace / "chat-files"
        self._voice_diagnostics = DictationDiagnostics(self._workspace.parent / "dictation_diagnostics.json")
        self._dictation_session = None
        self._draft_dictation_session = None
        self._active_dictation_session = None
        self._draft_images = {}
        self._draft_files = {}
        self._sent_images = OrderedDict()  # Preview bytes stay in this session, outside SQLite.
        self._confirmed_projectors = set()
        self._history = None
        self._log = ConversationLog()
        self._workers: set[_ChatWorker] = set()
        self._busy = False
        self._closed = False
        self._dictating = False
        self._catalog_rows: list[dict] = []
        self._catalog_pending = False
        self._card_widgets: dict[str, ExecutionCardWidget] = {}
        self._pending_generation = None
        self._thinking: QLabel | None = None
        self._thinking_dots = ThinkingDots()
        self._thinking_timer: QTimer | None = None     # exactly one timer, created lazily on the GUI thread
        # Stage 6.4C: engine is attached later (needs the shared EntitlementService); without it code is only analysed.
        self._controller = CodeChatController(None, notify=self._post_card_event, lang=lambda: self._tr.lang)
        # Explicit automation requests in the AI-chat use the same authorized
        # CoreRunner as voice commands. Never ask the LLM to claim it executed
        # a workflow or to invent a workflow ID.
        self._workflow_service = None
        self._workflow_runner = None
        self.worker_result.connect(self._worker_result)
        self.worker_progress.connect(self._worker_progress)
        self.card_event.connect(self._on_card_event)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(10)

        hero = QFrame(self)
        hero.setObjectName("llmChatHero")
        hero.setStyleSheet("QFrame#llmChatHero { background: transparent; border: none; }")
        header = QHBoxLayout(hero)
        header.setContentsMargins(2, 4, 2, 4)
        header.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setSpacing(3)
        self._title = QLabel()
        self._title.setFont(ui_font(25, bold=True))
        self._subtitle = QLabel()
        self._subtitle.setWordWrap(True)
        self._subtitle.setStyleSheet(f"color: {theme.text_color(theme.MUTED)}; border: none;")
        title_col.addWidget(self._title)
        self._subtitle.hide()
        header.addLayout(title_col, 1)
        self._status = QLabel()
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status.setStyleSheet(
            f"color: {theme.text_color(theme.CYAN_LIGHT)};"
            f" background: {theme.css_rgba(theme.BLUE, 0.20)};"
            f" border: 1px solid {theme.css_rgba(theme.BLUE_BRIGHT, 0.36)};"
            " border-radius: 11px; padding: 7px 10px;"
        )
        # Status belongs below the model selector, not in a competing header badge.
        self._threads = ScrollSafeComboBox()
        self._threads.setMinimumContentsLength(10)
        self._threads.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._threads.setMaximumWidth(240)
        self._threads.activated.connect(self._select_thread)
        self._new_thread = QPushButton()
        self._new_thread.clicked.connect(self._create_thread)
        header.addWidget(self._threads)
        header.addWidget(self._new_thread)
        self._clear_button = QPushButton()
        chat_menu = QMenu(self._clear_button)
        self._clear_action = chat_menu.addAction("")
        self._clear_action.triggered.connect(self._request_clear_history)
        self._delete_action = chat_menu.addAction("")
        self._delete_action.triggered.connect(self._delete_thread)
        chat_menu.aboutToShow.connect(self._sync_chat_menu)
        self._clear_button.setMenu(chat_menu)
        header.addWidget(self._clear_button, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        root.addWidget(hero)

        model_panel = QFrame(self)
        model_panel.setObjectName("llmModelPanel")
        model_panel.setStyleSheet(
            f"QFrame#llmModelPanel {{ background: palette(midlight);"
            f" border: 1px solid {theme.css_rgba(theme.EDGE, .43)}; border-radius: 12px; }}"
        )
        model_column = QVBoxLayout(model_panel)
        model_column.setContentsMargins(12, 10, 12, 10)
        model_row = QHBoxLayout()
        model_column.addLayout(model_row)
        model_row.setContentsMargins(0, 0, 0, 0)
        model_row.setSpacing(9)
        self._model_label = QLabel()
        self._model_label.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)}; border: none;")
        self._model = ModelPicker()
        self._model.setMinimumWidth(160)
        self._model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._model.setMinimumContentsLength(12)
        self._model.setMaxVisibleItems(6)
        self._model.setView(QListView())
        self._model.setItemDelegate(ModelRowDelegate(self._model))
        self._model.setStyleSheet(
            f"QComboBox {{ background: palette(base);"
            f" color: {theme.text_color(theme.WHITE)}; border: 1px solid {theme.css_rgba(theme.EDGE, .65)};"
            " border-radius: 10px; padding: 9px 31px 9px 14px; }"
            "QComboBox:hover, QComboBox:focus {border-color: #7eade0;}"
            f"QComboBox QAbstractItemView {{ background: palette(base);"
            f" color: {theme.text_color(theme.WHITE)}; selection-background-color: palette(highlight);"
            " border: 1px solid palette(mid); padding: 4px; outline: none; }"
            "QComboBox QAbstractItemView::item { padding: 9px 12px; min-height: 25px; border-radius: 6px; }"
            "QComboBox QAbstractItemView::item:selected { background: palette(highlight); color: palette(highlighted-text); }")
        self._model.setMinimumHeight(38)
        self._download_button = QPushButton()
        self._download_button.clicked.connect(self._install_selected_model)
        self._delete_button = QPushButton()
        self._delete_button.clicked.connect(self._delete_selected_model)
        self._refresh_button = QPushButton()
        self._refresh_button.clicked.connect(lambda: self._refresh_catalog(notice="chat.catalog.refreshed"))
        model_row.addWidget(self._model_label)
        model_row.addWidget(self._model, 2)
        actions = QHBoxLayout()
        actions.addWidget(self._status, 1)
        self._model_tools = QToolButton()
        self._model_tools.setMinimumHeight(38)
        self._model_tools.setCursor(Qt.CursorShape.PointingHandCursor)
        self._model_tools.setStyleSheet("""
            QToolButton { background: palette(button); color: palette(window-text); border: 1px solid palette(mid);
                          padding: 0 13px; border-radius: 9px; font-weight: 600; }
            QToolButton:hover, QToolButton:focus { background: palette(alternate-base); border-color: #77acdf; }
            QToolButton:pressed { background: palette(alternate-base); }
            QToolButton::menu-indicator { image: none; width: 0; }
        """)
        self._model_tools.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self._model_tools)
        menu.setStyleSheet("""
            QMenu { background: palette(base); color: palette(window-text); border: 1px solid palette(mid); padding: 5px; }
            QMenu::item { padding: 9px 18px; border-radius: 5px; }
            QMenu::item:selected { background: palette(alternate-base); }
            QMenu::item:disabled { color: palette(dark); }
            QMenu::separator { height: 1px; margin: 4px 9px; background: palette(mid); }
        """)
        self._model_tools.setMenu(menu)
        self._model_actions = []
        for button in (self._download_button, self._refresh_button, self._delete_button):
            button.setParent(self)
            button.hide()
            if button is self._delete_button:
                menu.addSeparator()
            action = menu.addAction("")
            action.triggered.connect(button.click)
            self._model_actions.append((action, button))
        menu.aboutToShow.connect(self._sync_model_menu)
        model_row.addWidget(self._model_tools)
        model_column.addLayout(actions)

        compute_row = QHBoxLayout()
        compute_row.setSpacing(9)
        self._compute_label = QLabel()
        self._compute_label.setFont(ui_font(13, bold=True))
        self._compute = ScrollSafeComboBox()
        self._compute.setMinimumHeight(32)
        self._compute.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self._compute_label.setBuddy(self._compute)
        self._compute.currentIndexChanged.connect(self._on_compute_mode)
        self._load_label = QLabel()
        self._load_label.setWordWrap(True)
        self._load_label.setStyleSheet("color: palette(window-text); padding-left: 5px;")
        compute_row.addWidget(self._compute_label)
        compute_row.addWidget(self._compute)
        compute_row.addWidget(self._load_label, 1)
        model_column.addLayout(compute_row)
        self._load_timer = QTimer(self)
        self._load_timer.setInterval(1000)
        self._load_timer.timeout.connect(self._refresh_compute_load)
        self._status.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self._status.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)}; border: none; padding: 2px;")

        root.addWidget(model_panel)
        self._model.currentIndexChanged.connect(self._on_model_changed)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setMinimumHeight(140)
        self._scroll.setStyleSheet(
            f"QScrollArea {{ background: palette(light);"
            f" border: 1px solid {theme.css_rgba(theme.EDGE, .44)}; border-radius: 12px; }}"
        )
        self._transcript = QWidget()
        self._messages_layout = QVBoxLayout(self._transcript)
        self._messages_layout.setContentsMargins(12, 12, 12, 12)
        self._messages_layout.setSpacing(10)
        self._welcome = QFrame(self._transcript)
        self._welcome.setObjectName("llmWelcome")
        self._welcome.setStyleSheet("QFrame#llmWelcome { background: transparent; border: none; }")
        welcome_layout = QVBoxLayout(self._welcome)
        welcome_layout.setContentsMargins(22, 20, 22, 20)
        welcome_layout.setSpacing(7)
        self._welcome_title = QLabel()
        self._welcome_title.setFont(ui_font(20, bold=True))
        self._welcome_text = QLabel()
        self._welcome_text.setWordWrap(True)
        self._welcome_text.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)}; border: none;")
        welcome_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._welcome_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._welcome_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome_layout.addWidget(self._welcome_title)
        welcome_layout.addWidget(self._welcome_text)
        self._messages_layout.addWidget(self._welcome, 1)
        self._messages_layout.addStretch(0)
        self._scroll.setWidget(self._transcript)
        self._transcript.setAutoFillBackground(False)
        self._scroll.viewport().setAutoFillBackground(False)
        self._transcript.setAutoFillBackground(False)
        self._scroll.viewport().setAutoFillBackground(False)
        root.addWidget(self._scroll, 1)

        composer = QFrame(self)
        composer.setObjectName("llmComposer")
        composer.setStyleSheet(
            f"QFrame#llmComposer {{ background: palette(midlight);"
            f" border: 1px solid {theme.css_rgba(theme.EDGE, 0.58)}; border-radius: 16px; }}"
        )
        composer_layout = QHBoxLayout(composer)
        composer_layout.setContentsMargins(12, 10, 12, 10)
        composer_layout.setSpacing(8)
        self._input = ComposerEdit()
        self._input.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self._input.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._input.submit_requested.connect(self._send_chat)
        self._input.image_pasted.connect(self._attach_pasted_image)
        self._input.setFixedHeight(72)
        self._input.setTabChangesFocus(True)
        self._input.setStyleSheet(
            f"QPlainTextEdit {{ background: transparent;"
            f" color: {theme.text_color(theme.WHITE)}; border: 1px solid transparent; border-radius: 8px; padding: 4px; }}"
            "QPlainTextEdit:focus { border-color: palette(link); }"
        )
        composer_layout.addWidget(self._input, 1)

        self._mic_button = QPushButton()
        self._mic_button.setIcon(make_icon("mic", QColor(*theme.ICON_BLUE), 20))
        self._mic_button.setMinimumSize(42, 40)
        self._mic_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mic_button.clicked.connect(self._toggle_dictation)
        composer_layout.addWidget(self._mic_button, 0, Qt.AlignmentFlag.AlignBottom)
        self._attach_button = QToolButton()
        self._attach_button.setObjectName("chatAttachImage")
        self._attach_button.setMinimumSize(42, 40)
        self._attach_button.setIcon(make_icon("attachment", QColor(*theme.ICON_BLUE), 20))
        self._attach_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._attach_menu = QMenu(self._attach_button)
        self._attach_action = self._attach_menu.addAction(self._attach_button.icon(), "")
        self._attach_action.triggered.connect(self._pick_attachments)
        self._attach_button.setMenu(self._attach_menu)
        self._attach_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        composer_layout.insertWidget(1, self._attach_button, 0, Qt.AlignmentFlag.AlignBottom)
        self._attachment_panel = QFrame(self)
        self._attachment_panel.setObjectName("chatAttachment")
        attachment_row = QVBoxLayout(self._attachment_panel)
        attachment_row.setContentsMargins(10, 6, 8, 6)
        header = QHBoxLayout()
        self._attachment_label = QLabel()
        header.addWidget(self._attachment_label, 1)
        self._remove_attachment = QToolButton()
        self._remove_attachment.setObjectName("chatRemoveImage")
        self._remove_attachment.clicked.connect(self._discard_attachment)
        header.addWidget(self._remove_attachment)
        attachment_row.addLayout(header)
        self._draft_gallery = QGridLayout()
        self._draft_gallery.setSpacing(6)
        self._draft_gallery.setColumnStretch(5, 1)
        attachment_content = QWidget(self._attachment_panel)
        attachment_content.setLayout(self._draft_gallery)
        attachment_scroll = QScrollArea(self._attachment_panel)
        attachment_scroll.setFrameShape(QFrame.Shape.NoFrame)
        attachment_scroll.setWidgetResizable(True)
        attachment_scroll.setMaximumHeight(145)
        attachment_scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        attachment_scroll.setWidget(attachment_content)
        attachment_row.addWidget(attachment_scroll)
        self._attachment_panel.hide()
        root.addWidget(self._attachment_panel)

        self._dictation_timer = QTimer(self)
        self._dictation_timer.setSingleShot(True)
        self._dictation_timer.timeout.connect(self._dictation_timeout)
        self._send_button = QPushButton()
        style_send_button(self._send_button)
        self._send_icon = self._send_button.icon()
        self._stop_icon = make_icon("stop", QColor(*theme.CYAN_LIGHT), 18)
        self._send_button.setMinimumHeight(40)
        self._send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_button.clicked.connect(self._send_or_stop)
        # Sending is explicit: dictated text remains editable before submission.
        composer_layout.addWidget(self._send_button, 0, Qt.AlignmentFlag.AlignBottom)
        root.addWidget(composer)

        meter = QHBoxLayout()
        self._context_label = QLabel()
        self._context_bar = QProgressBar()
        self._context_bar.setRange(0, 100)
        self._context_bar.setTextVisible(False)
        self._context_bar.setFixedSize(112, 7)
        self._context_bar.setStyleSheet("QProgressBar {border:0; background:palette(mid); border-radius:3px;}"
                                       "QProgressBar::chunk {background:#5196ff; border-radius:3px;}")
        meter.addStretch(1)
        meter.addWidget(self._context_label)
        meter.addWidget(self._context_bar)
        root.addLayout(meter)
        self._history_label = QLabel()
        self._history_label.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
        self._history_label.hide()
        self.retranslate()
        self._set_status("idle")
        self._sweep_timer = QTimer(self)
        self._sweep_timer.setInterval(5000)
        self._sweep_timer.timeout.connect(self._sweep_pending)
        self._sweep_timer.start()
        QTimer.singleShot(0, self._refresh_catalog)

    def retranslate(self) -> None:
        tools_label = "Управление" if self._tr.lang == "ru" else "Manage"
        self._model_tools.setText(tools_label + "   ▾")
        self._model_tools.setAccessibleName(tools_label)
        self._model_tools.setToolTip("Управление моделью" if self._tr.lang == "ru" else "Manage model")
        self._mic_button.setToolTip(self._tr.t("chat.dictation.start"))
        self._mic_button.setAccessibleName(self._tr.t("chat.dictation.start"))
        self._title.setText(self._tr.t("llm_chat.title"))
        self._new_thread.setText("＋ Новый чат" if self._tr.lang == "ru" else "＋ New chat")
        self._threads.setAccessibleName("Выбрать чат" if self._tr.lang == "ru" else "Select chat")
        self._refresh_threads()
        self._subtitle.setText(self._tr.t("llm_chat.subtitle"))
        self._welcome_title.setText(self._tr.t("llm_chat.welcome_title"))
        self._welcome_text.setText(self._tr.t("llm_chat.welcome_text"))
        self._model_label.setText(self._tr.t("llm_chat.model_label"))
        self._compute_label.setText(self._tr.t("chat.compute.label"))
        self._compute.setAccessibleName(self._compute_label.text())
        self._compute.setToolTip(self._tr.t("chat.compute.tip"))
        self._load_label.setToolTip(self._tr.t("chat.compute.metrics_tip"))
        with QSignalBlocker(self._compute):
            self._compute.clear()
            for mode in COMPUTE_MODES:
                self._compute.addItem(self._tr.t(f"chat.compute.{mode}"), mode)
            self._compute.setCurrentIndex(self._compute.findData(self._performance.llm_device))
        self._refresh_compute_load()
        self._input.setPlaceholderText(self._tr.t("llm_chat.input.placeholder"))
        self._send_button.setText(self._tr.t("llm_chat.send"))
        label = self._tr.t("chat.attach.label")
        self._attach_button.setAccessibleName(label)
        self._attach_button.setToolTip(label)
        self._attach_action.setText(f"{label}\t{self._tr.t('chat.attach.browse')}")
        self._remove_attachment.setText(self._tr.t("chat.image.remove_all"))
        self._refresh_attachment()
        self._refresh_threads()
        self._download_button.setText(self._tr.t("chat.download_model"))
        self._delete_button.setText(self._tr.t("chat.delete_model"))
        self._refresh_button.setText(self._tr.t("chat.refresh_models"))
        self._history_label.setText(self._tr.t("llm_chat.history.count").format(count=len(self._log)))
        self._rebuild_model_combo()
        for widget in self._card_widgets.values():
            widget.retranslate()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._closed:
            self._refresh_compute_load()
            self._load_timer.start()

    def hideEvent(self, event) -> None:
        self._load_timer.stop()
        self._load_monitor.close()
        super().hideEvent(event)

    def _on_compute_mode(self) -> None:
        mode = self._compute.currentData()
        if mode not in COMPUTE_MODES or mode == self._performance.llm_device:
            return
        self._performance.llm_device = mode
        if isinstance(self._manager, LocalModelManager):
            self._manager.set_compute_mode(mode)
        self.refresh_context_policy()
        self.compute_mode_changed.emit()
        if self._busy:
            self._catalog_pending = True
        else:
            self._refresh_catalog()
        self.sound_requested.emit("compute_change")
        self._refresh_compute_load()

    def _refresh_compute_load(self) -> None:
        runtime = self._manager.compute_runtime() if isinstance(self._manager, LocalModelManager) else None
        t = self._tr.t
        if runtime is None:
            self._load_monitor.close()
            self._load_label.setText(t("chat.compute.idle"))
            return
        sample = self._load_monitor.sample(runtime.pid, gpu_enabled=runtime.offload is not None)
        parts = [t("chat.compute.running").format(mode=t(f"chat.compute.{runtime.mode}"))]
        if runtime.offload is not None:
            moved, total = runtime.offload
            parts.append(t("chat.compute.layers").format(moved=moved, total=total))
        parts.append(t("chat.compute.load").format(
            cpu=format_percent(sample.cpu, "—"), gpu=format_percent(sample.gpu, "—")))
        if runtime.fallback_from == self._performance.llm_device:
            parts.append(t("chat.compute.fallback").format(mode=t(f"chat.compute.{runtime.fallback_from}")))
        elif runtime.mode != self._performance.llm_device:
            parts.append(t("chat.compute.pending"))
        self._load_label.setText("  ·  ".join(parts))

    def set_tier(self, tier: Tier) -> None:
        self._manager.set_tier(tier)
        self._tier = tier
        self._ensure_thread_access()
        self._refresh_threads()
        self._catalog_pending = True
        self._refresh_pending_catalog()

    def _refresh_pending_catalog(self) -> None:
        if self._catalog_pending and not self._closed:
            self._refresh_catalog()

    def _sync_model_menu(self):
        for action, button in self._model_actions:
            action.setText(button.text())
            action.setEnabled(button.isEnabled() and not self._chat_jobs)

    def _thread_id(self):
        return getattr(self._history, "current_chat_id", 1)

    def _primary_thread_id(self):
        if hasattr(self._history, "primary_chat_id"):
            return self._history.primary_chat_id()
        return 1

    def can_manage_history(self):
        return not (self._busy or self._dictating or self._controller.is_running())

    def _sync_chat_menu(self):
        allowed = self.can_manage_history()
        self._clear_action.setEnabled(allowed)
        self._delete_action.setEnabled(allowed and hasattr(self._history, "delete_chat_thread"))

    def _request_clear_history(self):
        if self.can_manage_history():
            self.clear_history_requested.emit()

    def _delete_thread(self):
        if not self.can_manage_history() or not hasattr(self._history, "delete_chat_thread"):
            return
        owner = self._thread_id()
        ru = self._tr.lang == "ru"
        title = "Удалить чат" if ru else "Delete chat"
        name = dict(self._history.list_chat_threads()).get(owner)
        if name:
            body = f"Удалить «{name}» и всю его историю?" if ru else f'Delete "{name}" and its entire history?'
        else:
            body = "Удалить этот чат и всю его историю?" if ru else "Delete this chat and its entire history?"
        answer = QMessageBox.question(self, title, body,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes or owner != self._thread_id() or not self.can_manage_history():
            return
        try:
            file_keys = self._stored_file_keys(owner)
            next_chat = self._history.delete_chat_thread(owner)
        except Exception:
            log.exception("failed to delete chat")
            QMessageBox.warning(self, title, "Не удалось удалить чат." if ru else "Could not delete the chat.")
            return
        self._drafts.pop(owner, None)
        self._draft_images.pop(owner, None)
        self._delete_files((*file_keys, *(item.key for item in self._draft_files.pop(owner, ()))))
        self._clear_sent_images(owner)
        self._open_thread(next_chat)

    def _can_switch(self):
        return (not self._busy or (self._thread_id() in self._chat_jobs and self._pending_generation is None)) and not (self._dictating or self._controller.is_running())

    def _refresh_threads(self):
        available = self._tier in (Tier.PRO, Tier.MAX) and hasattr(self._history, "list_chat_threads")
        ru = self._tr.lang == "ru"
        self._clear_button.setText("Действия с чатом" if ru else "Chat actions")
        self._clear_action.setText("Очистить историю" if ru else "Clear history")
        self._delete_action.setText("Удалить чат" if ru else "Delete chat")
        self._threads.setVisible(available)
        self._new_thread.setVisible(available)
        if available:
            self._threads.clear()
            for thread_id, title in self._history.list_chat_threads():
                self._threads.addItem(title or ("Основной чат" if self._tr.lang == "ru" else "Main chat"), thread_id)
            self._threads.setCurrentIndex(self._threads.findData(self._history.current_chat_id))

    def _ensure_thread_access(self):
        if self._closed or self._tier != Tier.FREE:
            return
        primary = self._primary_thread_id()
        if self._thread_id() == primary:
            return
        if self._can_switch():
            self._switch_thread(primary)
        else:
            QTimer.singleShot(200, self._ensure_thread_access)

    def _create_thread(self):
        if self._tier == Tier.FREE or not self._can_switch() or not hasattr(self._history, "create_chat_thread"):
            return
        ru = self._tr.lang == "ru"
        title, ok = QInputDialog.getText(self, "Новый чат" if ru else "New chat",
                                         "Название" if ru else "Name")
        if ok and title.strip() and self._tier != Tier.FREE and self._can_switch():
            self._switch_thread(self._history.create_chat_thread(title))

    def _select_thread(self, index):
        thread_id = self._threads.itemData(index)
        if thread_id and self._tier != Tier.FREE and self._can_switch():
            self._switch_thread(thread_id)
        else:
            self._refresh_threads()

    def _switch_thread(self, thread_id):
        if self._history.current_chat_id == thread_id:
            return
        self._drafts[self._history.current_chat_id] = self._input.toPlainText()
        self._history.select_chat_thread(thread_id)
        self._open_thread(thread_id)

    def _open_thread(self, thread_id):
        self.clear_messages()
        self._controller.recover_after_restart()
        self.load_history(self._history.recent_chat_messages(100), self._history.load_exec_cards())
        self._input.setPlainText(self._drafts.get(thread_id, ""))
        self._refresh_attachment()
        self._set_status("idle")
        job = self._chat_jobs.get(thread_id)
        self._set_busy(job is not None)
        if job:
            self._show_chat_job(job)
        self._refresh_threads()
        self._input.setFocus()

    def set_execution_engine(self, engine) -> None:
        """Attach the Stage 6.4B engine (built from the shared EntitlementService). None = analysis only."""
        self._controller.engine = engine

    def set_workflow_runner(self, service, runner) -> None:
        """Wire optional saved-automation execution without changing chat UI.

        The deterministic workflow parser owns routing and licensing. Ordinary
        questions still go to the local LLM; only explicit launch requests are
        dispatched through the serialized Core runner.
        """
        self._workflow_service = service
        self._workflow_runner = runner

    def _is_workflow_request(self, text: str) -> bool:
        service = self._workflow_service
        if service is None or self._workflow_runner is None:
            return False
        try:
            return bool(service.is_run_request(text))
        except Exception:
            log.exception("could not classify chat automation request")
            return False

    def _on_workflow_reply(self, reply) -> None:
        if self._closed:
            return
        self._set_busy(False)
        self._append_message("assistant", str(reply.text), remember=False,
                             kind=KIND_SERVICE if reply.ok else KIND_ERROR)
        if not reply.ok:
            self._set_status("error", str(reply.text))

    @property
    def controller(self) -> CodeChatController:
        return self._controller

    def set_history_store(self, history) -> None:
        self._history = history
        self._controller.store = history
        self._refresh_threads()
        if history is not None:
            if not self._controller.is_running():
                self._controller.recover_after_restart()      # running -> interrupted, unconfirmed -> expired
            self.load_history(history.recent_chat_messages(100), history.load_exec_cards())

    def load_history(self, rows: list[dict], cards: list[dict] | None = None) -> None:
        self._measured_context = None
        self._log.clear()
        self._clear_transcript_widgets()
        by_anchor: dict[int | None, list[ExecutionCard]] = {}
        for item in cards or []:
            try:
                card = ExecutionCard.from_json(str(item.get("payload", "")))
            except (ValueError, TypeError):
                log.warning("skipping unreadable execution card")
                continue
            card.anchor_id = item.get("anchor_id")
            by_anchor.setdefault(card.anchor_id, []).append(card)
        shown_anchors = set()
        for item in rows:
            role, text = str(item.get("role", "")), str(item.get("text", ""))
            kind = str(item.get("kind") or KIND_CHAT)
            if role in {"user", "assistant"}:
                # UI-only rows (kind != "chat") are shown again but never become model context after a restart.
                row_id = item.get("id")
                images = self._sent_images.get((self._thread_id(), row_id), ())
                files = restore_files(item.get("attachments"))
                if role == "user" and text.startswith(("Прикреплено изображение\n", "Image attached\n")):
                    text = text.split("\n", 1)[1]
                self._append_message(role, text, persist=False, kind=kind, metrics=item.get("metrics") or "",
                                     model_id=item.get("model_id") or "", ts=item.get("ts"), images=images,
                                     files=files)
                shown_anchors.add(row_id)
                for card in sorted(by_anchor.get(row_id, []), key=lambda c: c.seq):
                    self._add_card(card)          # restored cards are inert: nothing is ever re-run
        for anchor, group in by_anchor.items():
            if anchor is None:
                for card in group:
                    self._add_card(card)
        self._update_history_count()

    def append_system_message(self, text: str) -> None:
        self._append_message("assistant", text, kind=KIND_SERVICE)

    def clear_messages(self) -> None:
        self._draft_dictation_session = None
        self._active_dictation_session = None
        self._measured_context = None
        self._log.clear()
        self._pending_generation = None
        self._controller.reset()
        self._clear_transcript_widgets()
        self._update_history_count()

    def _clear_transcript_widgets(self) -> None:
        self._end_thinking()
        self._card_widgets.clear()
        while self._messages_layout.count():
            item = self._messages_layout.takeAt(0)
            widget = item.widget()
            if widget is not None and widget is not self._welcome:
                widget.hide()
                widget.deleteLater()
        self._welcome.show()
        self._messages_layout.addWidget(self._welcome, 1)
        self._messages_layout.addStretch(0)

    def _remember(self, role: str, text: str) -> None:
        self._log.add(role, text, KIND_CHAT)
        self._update_history_count()

    def _insert_widget(self, widget: QWidget) -> None:
        if not self._welcome.isHidden():
            self._welcome.hide()
            self._messages_layout.setStretch(self._messages_layout.count() - 1, 1)
        self._messages_layout.insertWidget(max(0, self._messages_layout.count() - 1), widget)

    def _scroll_to_end(self) -> None:
        if self._closed:
            return
        try:
            bar = self._scroll.verticalScrollBar()
            bar.setValue(bar.maximum())
        except RuntimeError:                  # widget already destroyed
            pass

    def _near_bottom(self) -> bool:
        bar = self._scroll.verticalScrollBar()
        return bar.value() >= bar.maximum() - 80

    def _append_message(self, role: str, text: str, *, persist: bool = True, remember: bool = True,
                        kind: str = KIND_CHAT, metrics: str = "", model_id: str = "",
                        ts: float | None = None, images=(), files=()) -> int | None:
        role = "user" if role == "user" else "assistant"
        text = str(text)[:100_000]
        if role == "user":
            kind = KIND_CHAT
        if role == "user":
            self._measured_context = None
        if remember:
            self._log.add(role, with_file_context(text, files), kind)
        bubble = QFrame(self._transcript)
        bubble.setObjectName("chatBubble")
        bg = "palette(shadow)" if role == "user" else "palette(midlight)"
        border = theme.css_rgba(theme.BLUE_BRIGHT, 0.23) if role == "user" else theme.css_rgba(theme.EDGE, 0.28)
        bubble.setStyleSheet(f"QFrame#chatBubble {{ background: {bg}; border: 1px solid {border}; border-radius: 14px; }}")
        layout = QVBoxLayout(bubble)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)
        author = next((spec.title for spec in MODEL_CATALOG if spec.model_id == model_id), "Jarvis")
        if model_id == "custom-gguf":
            author = self._tr.t("chat.custom.title")
        heading = QLabel(self._tr.t("chat.you") if role == "user" else author)
        heading.setFont(ui_font(12, bold=True))
        heading.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)}; border: none;")
        header = QHBoxLayout()
        if ts is None and persist:
            ts = time.time()
        try:
            local_time = datetime.fromtimestamp(ts) if ts is not None else None
        except (TypeError, ValueError, OverflowError, OSError):
            local_time = None
        clock = None
        if local_time is not None:
            clock = QLabel(local_time.strftime("%H:%M"), bubble)
            clock.setObjectName("chatMessageTime")
            clock.setToolTip(local_time.strftime("%d.%m.%Y %H:%M"))
            clock.setFont(ui_font(12))
            clock.setStyleSheet(f"color: {theme.text_color(theme.MUTED)}; border: none;")
            if role == "user":
                header.addWidget(clock, 0, Qt.AlignmentFlag.AlignTop)
        header.addWidget(heading, 0, Qt.AlignmentFlag.AlignTop)
        if metrics:
            # RC29/30 stored the context count alongside timing in the same field.
            parts = (part.strip() for part in metrics.split("·"))
            note = QLabel("   ·   ".join(part for part in parts if not part.startswith(("Контекст ", "Context "))))
            note.setWordWrap(True)
            note.setStyleSheet("color:palette(dark); border:none;")
            header.addWidget(note, 1)
        else:
            header.addStretch()
        if role == "assistant" and clock is not None:
            header.addWidget(clock, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)
        if images:
            gallery = QGridLayout()
            gallery.setSpacing(6)
            gallery.setColumnStretch(3, 1)
            for index, image in enumerate(images):
                preview = self._image_thumbnail(bubble, image, 148, 100)
                gallery.addWidget(preview, index // 3, index % 3, Qt.AlignmentFlag.AlignLeft)
            layout.addLayout(gallery)
        if files:
            gallery = QGridLayout()
            gallery.setSpacing(6)
            gallery.setColumnStretch(2, 1)
            for index, attachment in enumerate(files):
                gallery.addWidget(self._file_button(bubble, attachment), index // 2, index % 2)
            layout.addLayout(gallery)
        for segment_kind, label, body in split_message_segments(text):
            if segment_kind == "code":
                if label:
                    caption = QLabel(label)
                    caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
                    caption.setWordWrap(True)
                    caption.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)}; border: none;")
                    layout.addWidget(caption)
                layout.addWidget(MessageText(body, code=True, parent=bubble))
            else:
                markdown = role == "assistant" and kind == KIND_CHAT
                layout.addWidget(MessageText(body, markdown=markdown, parent=bubble))
        # alignment: user messages on the right, assistant on the left (80% of the width)
        row = QWidget(self._transcript)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        if role == "user":
            row_layout.addStretch(1)
            row_layout.addWidget(bubble, 5)
        else:
            row_layout.addWidget(bubble, 5)
            row_layout.addStretch(1)
        self._insert_widget(row)
        row_id: int | None = None
        if persist and self._history is not None:
            try:
                metadata = {"attachments": [asdict(item) for item in files]} if files else {}
                row_id = self._history.add_chat_message(role, text, kind, metrics=metrics, model_id=model_id,
                                                        ts=ts, **metadata)
                if images and row_id is not None:
                    self._sent_images[(self._thread_id(), row_id)] = images
                    if len(self._sent_images) > 12:
                        self._sent_images.popitem(last=False)
            except Exception:
                log.exception("could not persist local chat message")
        self._update_history_count()
        QTimer.singleShot(0, self._scroll_to_end)
        return row_id

    # ---- execution cards --------------------------------------------------------------------
    def _add_card(self, card: ExecutionCard) -> None:
        widget = ExecutionCardWidget(self._tr, card, self._transcript)
        self._card_widgets[card.card_id] = widget
        self._insert_widget(widget)
        QTimer.singleShot(0, self._scroll_to_end)

    def _update_card(self, card: ExecutionCard) -> None:
        widget = self._card_widgets.get(card.card_id)
        if widget is None:
            return
        stick = self._near_bottom()
        widget.update_card(card)
        if stick:
            QTimer.singleShot(0, self._scroll_to_end)

    def _post_card_event(self, card: ExecutionCard) -> None:
        """Called by the controller from the execution watcher thread: hop to the GUI thread via a signal."""
        if self._closed:
            return
        try:
            self.card_event.emit(card)
        except RuntimeError:                  # the page was destroyed while the program was still finishing
            pass

    def _on_card_event(self, card: ExecutionCard) -> None:
        if not self._closed:
            self._update_card(card)

    def _sweep_pending(self) -> None:
        if self._closed:
            return
        self._threads.setEnabled(self._can_switch())
        self._new_thread.setEnabled(self._can_switch())
        for card in self._controller.sweep():
            self._update_card(card)

    def _update_history_count(self) -> None:
        self._history_label.setText(self._tr.t("llm_chat.history.count").format(count=len(self._log)))

        self._update_meter()

    def _update_meter(self):
        used = self._log.estimated_tokens()
        measured = self._measured_context
        window = self._capacity
        if measured and measured[0] == self._selected_model_id() and measured[2] == window:
            used = measured[1]
            exact = True
        else:
            exact = False
        percent = min(100, round(100 * used / max(1, window)))
        ru = self._tr.lang == "ru"
        name = "Контекст" if ru else "Context"
        capacity = f"{self._capacity:,}".replace(",", " ")
        unit = "токенов" if ru else "tokens"
        prefix = "" if exact else "≈"
        label = f"{name}  {prefix}{used:,} / {capacity} {unit}  ·  {percent}%".replace(",", " ")
        detail = (f"История диалога: примерно {used} токенов. Окно модели: {self._capacity}."
                  if ru else f"Conversation history: about {used} tokens. Model window: {self._capacity}.")
        if exact:
            detail = "Вход и ответ последнего запроса по данным модели." if ru else "Input and output of the last request, reported by the model."
        requested = self._settings.context_tokens if self._tier is not Tier.FREE else 0
        if requested and requested != window:
            wanted = f"{requested:,}".replace(",", " ")
            label += ("  ·  Выбрано " if ru else "  ·  Selected ") + wanted
        if requested:
            model = self._selected_model_id()
            row = next((item for item in self._catalog_rows if item["id"] == model), {})
            native = row.get("model_context_max") or requested
            memory = row.get("context_memory_max")
            allocated_less = exact and window < min(native, requested)
            estimated_shortage = not exact and memory is not None and memory < min(native, requested)
            if allocated_less or estimated_shortage:
                warning = self._tr.t("chat.context.memory_warning")
                label += "  ·  " + warning
                detail += " " + warning
        self._context_label.setText(label)
        self._context_label.setToolTip(detail)
        self._context_bar.setToolTip(detail)
        self._context_bar.setAccessibleName(name)
        self._context_bar.setAccessibleDescription(detail)
        self._context_bar.setValue(percent)

    def _refresh_capacity(self):
        model = self._selected_model_id()
        if model != self._capacity_model:
            self._capacity = CONTEXT_TOKENS
            self._measured_context = None
            self._capacity_model = model
        self._update_meter()
        if model and self._capacity_worker is None:
            self._capacity_worker = _ChatWorker("capacity", manager=self._manager, model=model,
                                               text=self._settings.quantization)
            self._start_worker(self._capacity_worker)

    def set_applied_context(self, model_id: str, capacity: int) -> None:
        # Invalidate probes and chat replies that were started before the runtime change.
        self._context_revision += 1
        self._capacity_worker = None
        self._measured_context = None
        if model_id == self._selected_model_id():
            self._capacity_model = model_id
            self._capacity = capacity
            self._update_meter()
        else:
            self._capacity_model = ""
            self._refresh_capacity()

    def refresh_context_policy(self) -> None:
        self._context_revision += 1
        self._capacity_worker = None
        self._measured_context = None
        self._refresh_capacity()

    def change_quantization(self, value: str) -> bool:
        if self._busy or self._dictating or self._chat_jobs:
            return False
        self._manager.set_quantization(value)
        self._settings.quantization = value
        self._capacity_model = ""
        self._measured_context = None
        self._refresh_catalog()
        return True

    def _selected_model_id(self) -> str:
        return str(self._model.currentData() or "")

    def _on_model_changed(self, _index: int) -> None:
        model_id = self._selected_model_id()
        if model_id:
            self._settings.model_id = model_id
            self.settings_changed.emit(model_id)
        self._refresh_capacity()
        self._update_model_buttons()

    def _rebuild_model_combo(self) -> None:
        if not hasattr(self, "_model"):
            return
        selected = self._settings.model_id
        self._model.blockSignals(True)
        self._model.clear()
        for row in self._catalog_rows:
            status = self._tr.t("chat.model.installed") if row["installed"] else self._tr.t("chat.model.not_installed")
            state = row.get("state")
            if state in {"damaged", "update", "resume"}:
                status = self._tr.t(f"chat.model.state.{state}")
            if row.get("custom"):
                status = self._tr.t("chat.custom.unverified" if row["installed"] else "chat.custom.missing")
            quantization = row.get("quantization")
            title = f"{row['title']} · {quantization}" if quantization else row["title"]
            locked = row.get("locked", False)
            label = f"{title} · {row['size']}" if locked else f"{title} · {status} · {row['size']}"
            self._model.addItem(label, row["id"])
            item_index = self._model.count() - 1
            if locked and row.get("fit") == "impossible":
                self._model.setItemData(item_index, self._tr.t("chat.fit.impossible"), _PLAN_ROLE)
            elif locked and row.get("plan"):
                self._model.setItemData(item_index, row["plan"].upper(), _PLAN_ROLE)
            if locked:
                self._model.model().item(item_index).setEnabled(False)
            description_keys = {
                "jarvis-nano": "chat.model.nano.description",
                "jarvis-lite": "chat.model.lite.description",
                "jarvis-pro": "chat.model.pro.description",
                "jarvis-ultra": "chat.model.ultra.description",
            }
            description_key = description_keys.get(row["id"], "chat.model.nano.description")
            description = self._tr.t(description_key)
            if row.get("image_supported"):
                description += "\n" + self._tr.t("chat.image.model_support")
            if row.get("custom"):
                description = self._tr.t("chat.custom.details").format(
                    arch=row.get("architecture") or "—", size=row["size"],
                    context=row["context_ceiling"] if row.get("context_ceiling") is not None else "—")
            self._model.setItemData(item_index, description, Qt.ItemDataRole.ToolTipRole)
        index = self._model.findData(selected)
        if index < 0 or not self._model.model().item(index).isEnabled():
            index = next((i for i in range(self._model.count()) if self._model.model().item(i).isEnabled()), -1)
        self._model.setCurrentIndex(index)
        self._model.blockSignals(False)
        if self._model.currentData():
            self._settings.model_id = str(self._model.currentData())
        self._refresh_capacity()
        self._update_model_buttons()

    def _update_model_buttons(self) -> None:
        self._threads.setEnabled(self._can_switch())
        self._new_thread.setEnabled(self._can_switch())
        model_id = self._selected_model_id()
        row = next((item for item in self._catalog_rows if item["id"] == model_id), None)
        state = row.get("state") if row else None
        key = f"chat.model.action.{state}" if state in {"update", "damaged", "resume", "installed"} else "chat.download_model"
        self._download_button.setText(self._tr.t(key))
        can_manage = not self._busy and not self._dictating and not self._chat_jobs
        if row and row.get("locked"):
            row = None
        self._compute.setEnabled(can_manage)
        self._download_button.setEnabled(bool(row and can_manage and not row.get("custom")))
        self._delete_button.setText(self._tr.t("chat.custom.detach" if row and row.get("custom") else "chat.delete_model"))
        self._delete_button.setEnabled(bool(row and row.get("removable", row["installed"]) and can_manage))
        # Send stays available without a model: confirmations ("да"/"нет"/"отмена") and code analysis need none.
        job = self._chat_jobs.get(self._thread_id())
        self._send_button.setText(self._tr.t("chat.stop" if job else "llm_chat.send"))
        self._send_button.setIcon(self._stop_icon if job else self._send_icon)
        self._send_button.setEnabled(not job.cancellation.cancelled if job else not self._busy and not self._dictating)
        owner = self._thread_id()
        has_space = (len(self._draft_images.get(owner, ())) < MAX_IMAGES_PER_MESSAGE or
                     len(self._draft_files.get(owner, ())) < MAX_FILES_PER_MESSAGE)
        self._attach_button.setEnabled(not self._busy and not self._dictating and has_space)

    def _refresh_catalog(self, *, error: str = "", notice: str = "") -> None:
        if self._busy or self._dictating or self._closed:
            return
        self._catalog_pending = False
        self._set_busy(True)
        self._set_status("busy", self._tr.t("chat.catalog.checking"))
        worker = _ChatWorker("models", manager=self._manager, text=error)
        worker.notice = notice
        self._start_worker(worker)

    def choose_custom_model(self) -> None:
        if not isinstance(self._manager, LocalModelManager) or self.is_busy() or self._dictating:
            QMessageBox.information(self, self._tr.t("chat.custom.add"), self._tr.t("settings.quantization.busy"))
            return
        filename, _ = QFileDialog.getOpenFileName(self, self._tr.t("chat.custom.add"), "", "GGUF (*.gguf)")
        if not filename:
            return
        if QMessageBox.question(
                self, self._tr.t("chat.custom.add"), self._tr.t("chat.custom.confirm"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self._set_busy(True)
        self._set_status("busy", self._tr.t("chat.catalog.verifying"))
        self._start_worker(_ChatWorker("custom_model", manager=self._manager, text=filename))

    def download_setup_model(self, model_id: str) -> None:
        index = self._model.findData(model_id)
        if index >= 0 and self._model.model().item(index).isEnabled() and not self.is_busy():
            self._model.setCurrentIndex(index)
            self._install_selected_model()

    def _install_selected_model(self) -> None:
        model_id = self._selected_model_id()
        row = next((item for item in self._catalog_rows if item["id"] == model_id), None)
        if not row or row.get("custom") or self._busy or self._chat_jobs:
            return
        message_key = "chat.model.verify.body" if row.get("state") == "installed" else "chat.download_confirm.body"
        message = self._tr.t(message_key).format(title=row["title"], size=row["size"])
        if row.get("locked"):
            return
        if row.get("low_memory"):
            message += "\n\n" + self._tr.t("chat.model.low_memory")
        answer = QMessageBox.question(
            self, self._tr.t("chat.download_confirm.title"), message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._set_busy(True)
        self._set_status("busy", self._tr.t("chat.status.downloading"))
        worker = _ChatWorker("install", manager=self._manager, model=model_id, text=str(row.get("state", "")))
        if worker.text == "installed":
            self._set_status("busy", self._tr.t("chat.catalog.verifying"))
        self._start_worker(worker)

    def _delete_selected_model(self) -> None:
        model_id = self._selected_model_id()
        row = next((item for item in self._catalog_rows if item["id"] == model_id), None)
        if not row or not row.get("removable", row["installed"]) or self._busy:
            return
        answer = QMessageBox.question(
            self, self._tr.t("chat.delete_confirm.title"),
            self._tr.t("chat.custom.detach_confirm" if row.get("custom") else "chat.delete_confirm.body").format(
                title=row["title"]),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._set_busy(True)
            self._start_worker(_ChatWorker("delete", manager=self._manager, model=model_id))

    def _pick_attachments(self) -> None:
        if self._busy or self._dictating:
            return
        filenames, _ = QFileDialog.getOpenFileNames(
            self, self._tr.t("chat.attach.label"), "", self._tr.t("chat.attach.filter"))
        photos, files = [], []
        for filename in filenames:
            group = photos if Path(filename).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} else files
            group.append(filename)
        if len(self._draft_files.get(self._thread_id(), ())) + len(files) > MAX_FILES_PER_MESSAGE:
            self._set_status("error", self._tr.t("chat.file.too_many").format(limit=MAX_FILES_PER_MESSAGE))
            return
        if filenames and self._can_add_images(len(photos)):
            self._begin_attachment(_ChatWorker("attach_files", image_files=tuple(photos), file_paths=tuple(files),
                                               file_directory=self._file_directory))

    def _can_add_images(self, count: int) -> bool:
        if len(self._draft_images.get(self._thread_id(), ())) + count <= MAX_IMAGES_PER_MESSAGE:
            return True
        self._set_status("error", self._tr.t("chat.image.too_many").format(limit=MAX_IMAGES_PER_MESSAGE))
        return False

    def _attach_pasted_image(self, image) -> None:
        if not self._busy and not self._dictating and self._can_add_images(1):
            if isinstance(image, QPixmap):
                image = image.toImage()
            self._begin_attachment(_ChatWorker("attach_files", pasted_image=image))

    def _begin_attachment(self, worker) -> None:
        worker.owner = self._thread_id()
        self._set_busy(True)
        self._set_status("busy", self._tr.t("chat.attach.preparing"))
        self._start_worker(worker)

    def _image_thumbnail(self, parent, attachment, width: int, height: int) -> QToolButton:
        pixmap = QPixmap()
        pixmap.loadFromData(attachment.data)
        thumbnail = pixmap.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation)
        button = QToolButton(parent)
        button.setObjectName("chatImagePreview")
        button.setIcon(QIcon(thumbnail))
        button.setIconSize(thumbnail.size())
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAccessibleName(self._tr.t("chat.image.preview"))
        button.setToolTip(self._tr.t("chat.image.preview"))
        button.clicked.connect(lambda _=False: preview_image(self, attachment, self._tr))
        return button

    def _file_button(self, parent, attachment) -> QToolButton:
        button = QToolButton(parent)
        button.setObjectName("chatFileAttachment")
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setIcon(make_icon("attachment", QColor(*theme.ICON_BLUE), 16))
        button.setText(attachment.name if len(attachment.name) <= 27 else attachment.name[:19] + "…" + attachment.name[-7:])
        size = (f"{attachment.size / (1024 * 1024):.1f} MiB" if attachment.size >= 1024 * 1024
                else f"{attachment.size / 1024:.1f} KiB")
        button.setToolTip(f"{attachment.name} · {size}\n{self._tr.t('chat.file.save')}")
        button.setAccessibleName(attachment.name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _=False: self._save_file(attachment))
        return button

    def _save_file(self, attachment) -> None:
        source = file_path(self._file_directory, attachment.key)
        if not source.is_file():
            self._set_status("error", self._tr.t("chat.file.missing"))
            return
        filename, _ = QFileDialog.getSaveFileName(self, self._tr.t("chat.file.save"), attachment.name)
        if filename:
            self._start_worker(_ChatWorker("save_attachment", text=filename, save_source=source))

    def _refresh_attachment(self) -> None:
        while item := self._draft_gallery.takeAt(0):
            if widget := item.widget():
                widget.hide()
                widget.deleteLater()
        images = self._draft_images.get(self._thread_id(), ())
        files = self._draft_files.get(self._thread_id(), ())
        self._attachment_panel.setVisible(bool(images or files))
        self._attachment_label.setText(self._tr.t("chat.attach.count").format(
            images=len(images), image_limit=MAX_IMAGES_PER_MESSAGE, files=len(files), file_limit=MAX_FILES_PER_MESSAGE))
        for index, image in enumerate(images):
            tile = QWidget(self._attachment_panel)
            row = QHBoxLayout(tile)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(2)
            row.addWidget(self._image_thumbnail(tile, image, 64, 44))
            remove = QToolButton(tile)
            remove.setText("×")
            remove.setToolTip(self._tr.t("chat.image.remove"))
            remove.setAccessibleName(self._tr.t("chat.image.remove"))
            remove.clicked.connect(lambda _=False, selected=index: self._remove_draft_image(selected))
            row.addWidget(remove)
            self._draft_gallery.addWidget(tile, index // 5, index % 5)
        offset = (len(images) + 4) // 5
        for index, attachment in enumerate(files):
            tile = QWidget(self._attachment_panel)
            row = QHBoxLayout(tile)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(2)
            row.addWidget(self._file_button(tile, attachment))
            remove = QToolButton(tile)
            remove.setText("×")
            remove.setAccessibleName(self._tr.t("chat.image.remove"))
            remove.clicked.connect(lambda _=False, selected=index: self._remove_draft_file(selected))
            row.addWidget(remove)
            self._draft_gallery.addWidget(tile, offset + index // 2, index % 2 * 2, 1, 2,
                                          Qt.AlignmentFlag.AlignLeft)

    def _remove_draft_image(self, index: int) -> None:
        owner = self._thread_id()
        images = self._draft_images.get(owner, ())
        self._draft_images[owner] = images[:index] + images[index + 1:]
        self._refresh_attachment()
        self._update_model_buttons()

    def _discard_attachment(self) -> None:
        owner = self._thread_id()
        self._draft_images.pop(owner, None)
        self._delete_files(item.key for item in self._draft_files.pop(owner, ()))
        self._refresh_attachment()
        self._update_model_buttons()

    def _remove_draft_file(self, index: int) -> None:
        owner = self._thread_id()
        files = self._draft_files.get(owner, ())
        self._draft_files[owner] = files[:index] + files[index + 1:]
        self._delete_files((files[index].key,))
        self._refresh_attachment()
        self._update_model_buttons()

    def _stored_file_keys(self, owner) -> tuple[str, ...]:
        keys = getattr(self._history, "chat_file_keys", None)
        return keys(owner) if keys else ()

    def _delete_files(self, keys) -> None:
        for key in keys:
            try:
                file_path(self._file_directory, key).unlink(missing_ok=True)
            except (ValueError, OSError):
                log.warning("could not remove local chat attachment")

    def _clear_sent_images(self, owner) -> None:
        for key in tuple(self._sent_images):
            if key[0] == owner:
                del self._sent_images[key]

    def _send_or_stop(self) -> None:
        worker = self._chat_jobs.get(self._thread_id())
        if worker is None:
            self._send_chat()
            return
        worker.cancellation.cancel()
        self._end_thinking()
        self._update_model_buttons()
        self._set_status("notice", self._tr.t("chat.stopping"))
        if worker.started_at is None:
            self._worker_result(worker, "chat", {"ok": False})

    def _send_chat(self) -> None:
        if self._tier == Tier.FREE and self._thread_id() != self._primary_thread_id():
            self._ensure_thread_access()
            return
        """Single entry point for every typed message (Send button and Enter)."""
        if self._closed:
            return
        text = self._input.toPlainText().strip()
        attachments = self._draft_images.get(self._thread_id(), ())
        files = self._draft_files.get(self._thread_id(), ())
        if (not text and not attachments and not files) or self._busy or self._dictating:
            return
        if attachments or files:
            self._send_attachments(text, attachments, files)
            return
        self.sound_requested.emit("chat_send")
        self._active_dictation_session = self._draft_dictation_session
        self._draft_dictation_session = None
        self._voice_diagnostics.mark(self._active_dictation_session, "submitted")
        self._input.clear()
        exchange = getattr(self._workflow_service, "preference_exchange", None)
        preference = exchange(text) if exchange is not None else None
        if preference is not None:
            self._append_message("user", text)
            self._append_message("assistant", preference.message, kind=KIND_SERVICE)
            return
        # Saved automation execution is NOT a generative LLM response. This
        # short-circuit uses the actual saved record and shared entitlement
        # checks; it never pollutes conversational LLM history with an alleged
        # action result. UI styling, send button and code route stay unchanged.
        if self._is_workflow_request(text):
            # Keep command requests out of the LLM context and persisted chat;
            # ConversationLog intentionally classifies persisted user turns as chat.
            self._append_message("user", text, persist=False, remember=False, kind=KIND_SERVICE)
            self._set_busy(True)
            self._set_status("busy", self._tr.t("llm_chat.checking"))
            try:
                self._workflow_runner.submit(text, self._on_workflow_reply)
            except Exception:
                log.exception("failed to queue chat workflow request")
                self._on_workflow_reply(type("WorkflowError", (), {
                    "ok": False, "text": "Не удалось отправить запрос на выполнение сценария."
                })())
            return
        anchor = self._append_message("user", text, remember=False)     # remembered for the model only if it is chat
        self._set_busy(True)
        self._set_status("busy", self._tr.t("llm_chat.checking"))
        self._start_worker(_ChatWorker("route", controller=self._controller, text=text, anchor_id=anchor))

    def _send_attachments(self, text, images, files) -> None:
        model_id = self._image_model() if images else self._selected_model_id()
        if not model_id:
            return
        if not images and not any(row["id"] == model_id and row.get("installed") and not row.get("locked")
                                  for row in self._catalog_rows):
            self._set_status("error", self._tr.t("chat.model.download_first"))
            return
        default = ("chat.attach.default_mixed" if images and files else "chat.file.default_prompt" if files else
                   "chat.image.default_prompt_many" if len(images) > 1 else "chat.image.default_prompt")
        prompt = text or self._tr.t(default)
        self._input.clear()
        self._draft_files.pop(self._thread_id(), None)
        self._discard_attachment()
        self.sound_requested.emit("chat_send")
        self._append_message("user", prompt, images=images, files=files)
        self._start_llm(images=images, image_prompt=text, model_id=model_id)

    def _image_model(self) -> str | None:
        model_id = self._selected_model_id()
        available = {row["id"]: row for row in self._catalog_rows
                     if row["id"] in PROJECTORS and row.get("installed") and not row.get("locked")}
        if model_id not in available:
            fallback = next(iter(available.values()), None)
            if fallback is None or not isinstance(self._manager, LocalModelManager):
                message = self._tr.t("chat.image.model_required")
                self._set_status("error", message)
                QMessageBox.information(self, self._tr.t("chat.image.download_title"), message)
                return
            answer = QMessageBox.question(
                self, self._tr.t("chat.image.download_title"),
                self._tr.t("chat.image.use_model").format(model=fallback["title"]),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
            if answer != QMessageBox.StandardButton.Yes:
                return
            model_id = fallback["id"]
        if not isinstance(self._manager, LocalModelManager):
            self._set_status("error", self._tr.t("chat.image.model_required"))
            return
        row, projector = available[model_id], PROJECTORS[model_id]
        if not row.get("image_ready") and model_id not in self._confirmed_projectors:
            answer = QMessageBox.question(
                self, self._tr.t("chat.image.download_title"),
                self._tr.t("chat.image.download").format(size=round(projector.minimum_bytes / 1_000_000)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
            self._confirmed_projectors.add(model_id)
        return model_id

    def _apply_route(self, route: RouteResult, text: str, *, remember: bool = True) -> None:
        for card in route.updated:
            self._update_card(card)
        for card in route.cards:
            self._add_card(card)
        if remember and (route.llm or route.cards):
            self._remember("user", route.user_text or text)      # resumed task: full request, not the bare answer
        if route.reply:
            self._append_message("assistant", route.reply, remember=False, kind=KIND_SERVICE)
        if route.llm:
            self._start_llm(route.generation)
        else:
            self._voice_diagnostics.mark(self._active_dictation_session, "routed_without_llm")

    def _start_llm(self, generation=None, *, images=(), image_prompt: str = "", model_id=None) -> None:
        model_id = model_id or self._selected_model_id()
        row = next((item for item in self._catalog_rows if item["id"] == model_id), None)
        if not row or not row["installed"]:
            self._voice_diagnostics.mark(self._active_dictation_session, "not_installed")
            # No blocking dialog during ordinary chat: an inline, actionable message instead.
            key = "chat.custom.missing" if row and row.get("custom") else "chat.model.download_first"
            self._set_status("error", self._tr.t(key))
            key = "chat.custom.missing" if row and row.get("custom") else "chat.err.not_installed"
            self._append_message("assistant", self._tr.t(key), persist=False, remember=False,
                                 kind=KIND_ERROR)
            return
        messages = self._log.llm_messages()
        if generation is not None and messages and messages[-1]["role"] == "user":
            reminder = ("Верни готовый код отдельным блоком с указанием языка. Запуск подтвердит приложение."
                        if self._tr.lang == "ru" else
                        "Return the completed code in a fenced block with a language label. The app will ask before running it.")
            messages[-1]["content"] += "\n\n" + reminder
        self._pending_generation = generation
        self._set_busy(True)
        self._job_title = str(row.get("title") or "")
        notes = getattr(self._workflow_service, "preference_notes", None)
        self._start_worker(_ChatWorker("chat", manager=self._manager, model=model_id, messages=messages,
                                       text=image_prompt, timeout=min(300, self._settings.request_timeout * 2),
                                       images=images, preference_notes=notes() if notes else ()))

    def _thinking_label_text(self) -> str:
        label = thinking_text(self._thinking_dots.name, self._tr.t("llm_chat.thinking_word"),
                             "is thinking", self._tr.lang, self._thinking_dots.dots)
        seconds = int(time.monotonic() - self._thinking_started)
        return f"{label}  ·  {seconds // 60}:{seconds % 60:02d}"

    def _begin_thinking(self, model_title: str) -> None:
        """Show "<model> думает." and start the single 500 ms GUI-thread timer (restarted, never duplicated)."""
        self._end_thinking()
        self._thinking_started = time.monotonic()
        self._thinking_dots.start(model_title)
        label = QLabel(self._thinking_label_text(), self._transcript)
        label.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)}; border: none; padding: 4px 8px;")
        self._thinking = label
        self._insert_widget(label)
        if self._thinking_timer is None:
            self._thinking_timer = QTimer(self)
            self._thinking_timer.setInterval(INTERVAL_MS)
            self._thinking_timer.timeout.connect(self._tick_thinking)
        self._thinking_timer.start()
        QTimer.singleShot(0, self._scroll_to_end)

    def _tick_thinking(self) -> None:
        if self._closed or self._thinking is None or not self._thinking_dots.active:
            self._end_thinking()
            return
        self._thinking_dots.tick()
        try:
            self._thinking.setText(self._thinking_label_text())
        except RuntimeError:                      # label already destroyed (transcript cleared): stop, never leak
            self._end_thinking()

    def _end_thinking(self) -> None:
        """Success, failure, cancellation, clear or shutdown: stop the timer and remove the label."""
        self._thinking_dots.stop()
        if self._thinking_timer is not None:
            try:
                self._thinking_timer.stop()
            except RuntimeError:
                self._thinking_timer = None
        if self._thinking is not None:
            try:
                self._thinking.hide()
                self._thinking.deleteLater()
            except RuntimeError:
                pass
            self._thinking = None

    def _start_worker(self, worker: _ChatWorker) -> None:
        if worker.kind in {"route", "chat"}:
            worker.dictation_session = self._active_dictation_session
            if worker.kind == "chat":
                self._voice_diagnostics.generation(worker.dictation_session, worker.model, self._manager.tier.value)
            else:
                self._voice_diagnostics.mark(worker.dictation_session, "routing")
        self._workers.add(worker)
        worker.signals.result.connect(lambda kind, result, current=worker: self._relay_result(current, kind, result))
        worker.signals.progress.connect(lambda stage, done, total, current=worker: self._relay_progress(current, stage, done, total))
        if worker.kind == "chat":
            worker.owner = self._thread_id()
            worker.title = self._job_title
            worker.started_at = None
            self._chat_jobs[worker.owner] = worker
            self._update_model_buttons()
            if len(self._chat_jobs) > 1:
                self._show_chat_job(worker)
                return
            self._launch_chat_job(worker)
        else:
            worker.start()

    def _launch_chat_job(self, worker):
        worker.started_at = time.monotonic()
        worker.context_revision = self._context_revision
        if worker.owner == self._thread_id():
            self._show_chat_job(worker)
        worker.start()

    def _show_chat_job(self, worker):
        if worker.cancellation.cancelled:
            self._set_status("notice", self._tr.t("chat.stopping"))
        elif worker.started_at is None:
            self._set_status("busy", "В очереди" if self._tr.lang == "ru" else "Queued")
        else:
            self._begin_thinking(worker.title)
            self._thinking_started = worker.started_at

    def _relay_result(self, worker: _ChatWorker, kind: str, result: dict) -> None:
        if self._closed:
            if kind == "attach_files" and result.get("ok"):
                self._delete_files(item.key for item in result["value"][1])
            return
        try:
            self.worker_result.emit(worker, kind, result)
        except RuntimeError:                  # page destroyed while a worker was finishing
            pass

    def _relay_progress(self, worker: _ChatWorker, stage: str, done: object, total: object) -> None:
        if self._closed:
            return
        try:
            self.worker_progress.emit(worker, stage, done, total)
        except RuntimeError:
            pass

    def _worker_progress(self, worker: _ChatWorker, stage: str, done: object, total: object) -> None:
        cancellation = getattr(worker, "cancellation", None)
        if (getattr(worker, "owner", self._thread_id()) != self._thread_id() or worker not in self._workers
                or (cancellation is not None and cancellation.cancelled)):
            return
        percent = progress_percent(done, total)           # exact int arithmetic; None = unknown total
        prefix = self._tr.t("chat.status.downloading") if stage in {"model", "runtime", "vision"} else ""
        stage_key = {"runtime": "chat.status.runtime", "vision": "chat.image.component"}.get(stage, "chat.status.model")
        stage_name = self._tr.t(stage_key)
        detail = f"{prefix} {stage_name}: {percent}%" if percent is not None else f"{prefix} {stage_name}…"
        speed = getattr(worker, "transfer_speed", 0.0)
        if speed > 0 and prefix:
            detail += f" · {speed / 1_000_000:.1f} {self._tr.t('chat.model.mb_per_second')}"
        self._set_status("busy", detail)

    def _set_status(self, key: str, detail: str = "") -> None:
        if key == "idle":
            text = self._tr.t("chat.status.idle")
        elif key == "busy":
            text = self._tr.t("chat.status.busy")
        elif key == "connected":
            text = self._tr.t("chat.status.connected")
        elif key == "notice":
            text = ""
        elif key == "models":
            text = self._tr.t("chat.status.models")
        else:
            text = self._tr.t("chat.status.error")
        self._status.setText(f"{text} {detail}".strip())
        self._status.setVisible(key not in {"idle", "models", "connected"})

    def _toggle_dictation(self) -> None:
        if self._dictating:
            self.cancel_dictation()
            return
        if self._busy:
            return
        self._dictating = True
        self._dictation_partial = ""
        self._dictation_model = self._settings.model_id
        self._dictation_session = self._voice_diagnostics.begin(self._dictation_model, self._manager.tier.value)
        log.info("chat-dictation-start: model=%s", self._dictation_model)
        self._mic_button.setText(self._tr.t("chat.dictation.cancel"))
        self._mic_button.setIcon(make_icon("stop", QColor(*theme.ICON_BLUE), 20))
        self._mic_button.setToolTip(self._tr.t("chat.dictation.cancel"))
        self._mic_button.setAccessibleName(self._tr.t("chat.dictation.cancel"))
        self._send_button.setEnabled(False)
        self._clear_button.setEnabled(False)
        self._model.setEnabled(False)
        self._refresh_button.setEnabled(False)
        self._update_model_buttons()
        self._dictation_timer.start(50_000)
        self._status.setText(self._tr.t("chat.dictation.listening"))
        self._status.show()
        self.dictation_requested.emit()

    def _dictation_timeout(self) -> None:
        if self._dictating:
            self.receive_dictation("", "capture_timeout")
            self.dictation_cancelled.emit()

    def cancel_dictation(self) -> None:
        if self._dictating:
            self._dictating = False
            self._voice_diagnostics.finish(self._dictation_session, "", "cancelled")
            self.dictation_cancelled.emit()
            self._finish_dictation_ui()

    def _finish_dictation_ui(self) -> None:
        self._dictation_timer.stop()
        self._mic_button.setText("")
        self._mic_button.setIcon(make_icon("mic", QColor(*theme.ICON_BLUE), 20))
        self._mic_button.setToolTip(self._tr.t("chat.dictation.start"))
        self._mic_button.setAccessibleName(self._tr.t("chat.dictation.start"))
        self._model.setEnabled(not self._busy)
        self._refresh_button.setEnabled(not self._busy)
        self._clear_button.setEnabled(not self._busy)
        self._update_model_buttons()
        self._set_status("idle")
        QTimer.singleShot(0, self._refresh_pending_catalog)

    def show_dictation_progress(self, text: str, level: float) -> None:
        if not self._dictating or self._closed:
            return
        self._voice_diagnostics.progress(self._dictation_session, text, level)
        if text:
            self._dictation_partial = text
        if self._dictation_partial:
            self._status.setText(self._tr.t("chat.dictation.heard").format(text=self._dictation_partial[-200:]))
        elif level >= 0:
            self._status.setText(self._tr.t("chat.dictation.level").format(level=int(max(0, min(1, level)) * 100)))
        self._status.show()

    def receive_dictation(self, text: str, reason: str = "") -> None:
        if not self._dictating or self._closed:
            return
        self._dictating = False
        self._voice_diagnostics.finish(self._dictation_session, text, reason)
        if text.strip():
            self._draft_dictation_session = self._dictation_session
        log.info("chat-dictation-result: model=%s chars=%d reason=%s",
                 getattr(self, "_dictation_model", self._settings.model_id), len(text.strip()), reason or "recognized")
        self._finish_dictation_ui()
        if text.strip():
            previous = self._input.toPlainText()
            self._input.setPlainText(previous + (" " if previous and not previous[-1].isspace() else "") + text.strip())
            self._input.setFocus()
        elif reason != "cancelled":
            error = {"capture_timeout": "timeout", "no_speech": "silent", "empty": "unclear", "unavailable": "unavailable",
                     "stt_missing": "model", "stt_model_missing": "model", "mic_error": "mic",
                     "mic_not_found": "mic", "mic_denied": "mic", "mic_busy": "mic", "mic_lost": "mic"}.get(reason, "error")
            self._set_status("error", self._tr.t("chat.dictation." + error))

    def is_busy(self) -> bool:
        return self._busy or bool(self._chat_jobs)

    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._mic_button.setEnabled(not busy)
        self._clear_button.setEnabled(not busy)
        self._input.setEnabled(not busy)
        self._model.setEnabled(not busy)
        self._refresh_button.setEnabled(not busy)
        self._update_model_buttons()
        if not busy:
            self._set_status("idle")
            self._input.setFocus()
            if self._catalog_pending:
                QTimer.singleShot(0, self._refresh_pending_catalog)

    def _response_metrics(self, value):
        metrics = []
        if isinstance(value, ChatResult) and value.elapsed_seconds is not None:
            ru = self._tr.lang == "ru"
            metrics.append(("Ответ за " if ru else "Response in ") + f"{value.elapsed_seconds:.1f} " + ("с" if ru else "s"))
            if value.reasoning_seconds is not None:
                metrics.append(("Размышление " if ru else "Reasoning ") + f"{value.reasoning_seconds:.1f} " + ("с" if ru else "s"))
            speed = f"{value.tokens_per_second:.1f}" if value.tokens_per_second is not None else "—"
            if value.rate_is_average:
                speed = ( "За весь запрос " if ru else "Whole request ") + speed
            metrics.append(speed + (" ток/с" if ru else " tok/s"))
        return metrics

    def _worker_result(self, worker: _ChatWorker, kind: str, result: dict) -> None:
        self._workers.discard(worker)
        if kind == "capacity":
            if worker is not self._capacity_worker:
                return
            self._capacity_worker = None
            if worker.model != self._selected_model_id() or worker.text != self._settings.quantization:
                self._refresh_capacity()
            elif result.get("ok") and self._measured_context is None:
                self._capacity = result["value"]
                self._update_meter()
            return
        if kind == "models":
            self._set_busy(False)
            if self._catalog_pending:
                self._refresh_pending_catalog()
                return
            if result.get("ok"):
                self._catalog_rows = list(result.get("value") or [])
                self._rebuild_model_combo()
                self.catalog_updated.emit()
                if getattr(worker, "text", ""):
                    self._set_status("error", worker.text)
                elif not self._catalog_rows:
                    self._set_status("error", self._tr.t("chat.no_models"))
                elif getattr(worker, "notice", ""):
                    self._set_status("notice", self._tr.t(worker.notice))
                else:
                    self._set_status("models", self._tr.t("chat.model_count").format(count=len(self._catalog_rows)))
            else:
                self._set_status("error", str(result.get("error", "")))
            return
        if kind == "attach_files":
            if result.get("ok"):
                images, files = result["value"]
                self._draft_images[worker.owner] = (*self._draft_images.get(worker.owner, ()), *images)
                self._draft_files[worker.owner] = (*self._draft_files.get(worker.owner, ()), *files)
            if worker.owner == self._thread_id():
                self._set_busy(False)
                self._refresh_attachment()
                if result.get("ok"):
                    skipped = result.get("failed_count", 0)
                    if skipped:
                        self._set_status("notice", self._tr.t("chat.attach.skipped").format(count=skipped))
                    else:
                        self._set_status("idle")
                    self.sound_requested.emit("attachment_added")
                else:
                    self._set_status("error", self._tr.t("chat.attach.invalid"))
            return
        if kind == "save_attachment":
            key = "chat.file.saved" if result.get("ok") else "chat.file.save_failed"
            self._set_status("notice" if result.get("ok") else "error", self._tr.t(key))
            return
        if kind == "custom_model":
            self._set_busy(False)
            if result.get("ok"):
                self._settings.custom_model_path = str(result["value"])
                self._settings.model_id = "custom-gguf"
                self.settings_changed.emit("custom-gguf")
                self._refresh_catalog(notice="chat.custom.added")
            else:
                QMessageBox.warning(self, self._tr.t("chat.custom.add"), self._tr.t("chat.custom.incompatible"))
            return
        if kind == "install":
            self._set_busy(False)
            if result.get("ok"):
                self.sound_requested.emit("model_ready")
                notice = {"installed": "chat.catalog.verified", "update": "chat.catalog.updated"}.get(
                    worker.text, "chat.model.installed.message")
                self._refresh_catalog(notice=notice)
            else:
                self._refresh_catalog(error=str(result.get("error", "")))
            return
        if kind == "delete":
            self._set_busy(False)
            if result.get("ok"):
                self._confirmed_projectors.discard(worker.model)
                if worker.model == "custom-gguf":
                    self._settings.custom_model_path = ""
                    self._settings.model_id = "jarvis-nano"
                    self.settings_changed.emit("jarvis-nano")
                self._refresh_catalog(notice="chat.model.deleted")
            else:
                self._set_status("error", str(result.get("error", "")))
            return
        if kind == "route":
            self._set_busy(False)
            value = result.get("value") if result.get("ok") else None
            if isinstance(value, RouteResult):
                self._apply_route(value, worker.text)
            else:                                   # analysis worker crashed: treat as an ordinary message
                log.error("code routing failed: %s", result.get("error", ""))
                self._remember("user", worker.text)
                self._start_llm(None)
            return
        if kind == "chat":
            owner = getattr(worker, "owner", self._thread_id())
            if self._chat_jobs.get(owner) is worker:
                self._chat_jobs.pop(owner)
            cancellation = getattr(worker, "cancellation", None)
            cancelled = cancellation is not None and cancellation.cancelled
            if cancelled:
                self._voice_diagnostics.mark(getattr(worker, "dictation_session", None), "cancelled")
                if getattr(worker, "started_at", None) is not None and self._chat_jobs and not self._closed:
                    self._launch_chat_job(next(iter(self._chat_jobs.values())))
                if owner == self._thread_id():
                    self._pending_generation = None
                    self._end_thinking()
                    self._set_busy(False)
                    self._set_status("notice", self._tr.t("chat.stopped"))
                else:
                    self._update_model_buttons()
                return
            images = getattr(worker, "images", ())
            if images and result.get("ok"):
                for row in self._catalog_rows:
                    if row["id"] == worker.model:
                        row["image_ready"] = True
            if images and not result.get("ok"):
                self._draft_images.setdefault(owner, images)
                if owner == self._thread_id():
                    if not self._input.toPlainText():
                        self._input.setPlainText(worker.text)
                    self._refresh_attachment()
                elif not self._drafts.get(owner):
                    self._drafts[owner] = worker.text
            if self._chat_jobs and not self._closed:
                self._launch_chat_job(next(iter(self._chat_jobs.values())))
            if owner != self._thread_id():
                value = result.get("value", "")
                if result.get("ok"):
                    text = value.text if isinstance(value, ChatResult) else str(value)
                    self._history.add_chat_message("assistant", text, metrics="   ·   ".join(self._response_metrics(value)), model_id=worker.model, thread_id=owner, ts=result.get("ts"))
                    if getattr(value, "truncated", False):
                        self._history.add_chat_message("assistant", self._tr.t("chat.truncated.note"), KIND_SERVICE, thread_id=owner)
                else:
                    error = self._tr.t(failure_key(result.get("error_kind"))).format(error=result.get("error", ""))
                    self._history.add_chat_message("assistant", error, KIND_ERROR, thread_id=owner)
                self._update_model_buttons()
                return
            self.sound_requested.emit("chat_answer" if result.get("ok") else "chat_error")
            self._voice_diagnostics.mark(getattr(worker, "dictation_session", None),
                                         "completed" if result.get("ok") else "generation_failed",
                                         str(result.get("error_kind") or ""))
            self._end_thinking()
            self._set_busy(False)
            generation, self._pending_generation = self._pending_generation, None
            if result.get("ok"):
                value = result.get("value", "")
                text = value.text if isinstance(value, ChatResult) else str(value)
                truncated = bool(getattr(value, "truncated", False))
                metrics = self._response_metrics(value)
                if (isinstance(value, ChatResult) and value.window_tokens
                        and worker.model == self._selected_model_id()
                        and getattr(worker, 'context_revision', 0) == self._context_revision):
                    self._capacity = value.window_tokens
                    if value.used_tokens is not None:
                        self._measured_context = (worker.model, value.used_tokens, value.window_tokens)
                row_id = self._append_message("assistant", text, metrics="   ·   ".join(metrics),
                                              model_id=worker.model, ts=result.get("ts"))
                self._set_status("connected")
                if truncated:
                    self._append_message("assistant", self._tr.t("chat.truncated.note"), remember=False,
                                         kind=KIND_SERVICE)
                    if generation is not None:           # never offer to run code that was cut off
                        self._append_message("assistant", self._tr.t("chat.truncated.no_run"), remember=False,
                                             kind=KIND_SERVICE)
                        return
                if generation is not None:
                    self._set_busy(True)
                    self._set_status("busy", self._tr.t("llm_chat.checking"))
                    self._start_worker(_ChatWorker("gen", controller=self._controller, text=text,
                                                   anchor_id=row_id, generation=generation))
            else:
                error = str(result.get("error", ""))
                self._set_status("error", self._tr.t(failure_key(result.get("error_kind"))).split("\n")[0])
                self._append_message("assistant", self._tr.t(failure_key(result.get("error_kind"))).format(error=error),
                                     persist=False, remember=False, kind=KIND_ERROR)
            return
        if kind == "gen":
            self._set_busy(False)
            value = result.get("value") if result.get("ok") else None
            if isinstance(value, RouteResult):
                self._apply_route(value, worker.text, remember=False)
            else:
                log.error("analysis of generated code failed: %s", result.get("error", ""))
                self._append_message("assistant", self._tr.t("flow.r.error"), remember=False)
            self._set_status("idle")

    def shutdown(self) -> None:
        """Stop the running program, timers and callbacks before the window goes away."""
        self.cancel_dictation()
        for worker in self._chat_jobs.values():
            worker.cancellation.cancel()
        self._closed = True
        self._end_thinking()
        self._delete_files(item.key for files in self._draft_files.values() for item in files)
        self._draft_files.clear()
        self._load_timer.stop()
        self._load_monitor.close()
        try:
            self._sweep_timer.stop()
        except RuntimeError:
            pass
        self._controller.shutdown()
        self._manager.shutdown()
