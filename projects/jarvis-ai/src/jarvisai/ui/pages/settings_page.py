"""Настройки этапа 2: язык, внешний вид и производительность — всё работает сразу и
сохраняется. Остальные разделы (голос, управление, контекст, модели) появятся с этапами 4–7."""
from __future__ import annotations


from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QColorDialog, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from jarvisai.audio import synth
from jarvisai.licensing.tiers import LIMITS, Tier, chat_context_presets
from jarvisai.settings.paths import app_data_dir, installation_dir
from jarvisai.settings.schema import ACCENT_PRESETS, MAX_SNOW_DENSITY, MIN_SNOW_DENSITY, AppSettings
from jarvisai.voice.max_voice import MAX_VOICES
from jarvisai.voice.neural import NEURAL_VOICES
from jarvisai.voice.tts import VOICE_PACKS, pack_download_url, voice_pack_name, voice_tier
from jarvisai.ui import theme
from jarvisai.ui.animations.engine import ECO_FPS
from jarvisai.ui.custom_theme_editor import CustomThemeEditor
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.voice_install_dialog import VoiceInstallDialog
from jarvisai.ui.widgets import HotkeyEdit, SwitchBox, ScrollSafeComboBox, ScrollSafeSlider, ui_font


_SECTIONS = {
    "appearance": {"settings.appearance"},
    "voice": {"settings.voice", "settings.sounds"},
    "ai": {"nav.chat", "settings.performance", "settings.workflow_memory", "dev.ctx.title"},
}


class _Card(QFrame):
    def __init__(self, opacity: float = theme.DEFAULT_PANEL_OPACITY, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.set_opacity(opacity)

    def set_opacity(self, opacity: float, *, light: bool = False) -> None:
        alpha = theme.panel_alpha(0.84, opacity)
        border = theme.css_rgba(theme.EDGE, .68 if light else .15 + .28 * min(1.0, opacity / .6))
        self.setStyleSheet(
            f"#card {{ background: {theme.panel_color('Midlight', alpha)};"
            f" border: 1px solid {border};"
            f" border-radius: 12px; }}")


class SettingsPage(QWidget):
    changed = Signal()
    theme_changed = Signal(str)
    winter_theme_changed = Signal()
    opacity_changed = Signal()
    sphere_appearance_changed = Signal()
    quantization_changed = Signal(str)
    context_applied = Signal(str, int)
    context_preference_changed = Signal(int)
    sound_preview = Signal(str, int)
    sound_preview_stopped = Signal()
    accent_changed = Signal()
    ui_clicked = Signal()
    sound_volume_changed = Signal()
    toggled = Signal(bool)     # любой переключатель: для звука «вкл/выкл»
    voice_test_mic = Signal()
    voice_test_tts = Signal()
    diagnostics_requested = Signal()
    setup_requested = Signal()
    custom_model_requested = Signal()
    voice_refresh = Signal()
    voice_preview = Signal(str)
    voice_stop = Signal()

    def __init__(self, settings: AppSettings, tr: QtTranslator, parent: QWidget | None = None, *,
                 developer_context=None) -> None:
        super().__init__(parent)
        self._s = settings
        self._dev_panel = None
        self._cards: list[_Card] = []
        self._card_sections: dict[_Card, str] = {}
        self._section = "general"
        self._tips: list[tuple[QWidget, str]] = []
        self._tr = tr
        self._texts: list[tuple[object, str]] = []   # (виджет, ключ перевода)
        self._devices: dict = {}
        self._hotkey_status = None
        self._test_state = ""

        inner = QWidget()
        inner.setObjectName("settingsInner")
        inner.setStyleSheet("#settingsInner { background: transparent; }")
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 8, 16)
        col.setSpacing(16)

        title = self._label("settings.title", 28, bold=True)
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch()
        self._search = QLineEdit()
        self._search.setClearButtonEnabled(True)
        self._search.setMaximumWidth(320)
        header.addWidget(self._search, 1)
        self._memory_available = False

        # --- язык ---
        card, lay = self._card("settings.language")
        self._lang = ScrollSafeComboBox()
        self._lang.addItem("Русский", "ru")
        self._lang.addItem("English", "en")
        self._lang.setCurrentIndex(0 if settings.general.language == "ru" else 1)
        self._lang.currentIndexChanged.connect(self._on_language)
        lay.addWidget(self._lang, 0, Qt.AlignmentFlag.AlignLeft)
        setup = QPushButton()
        self._texts.append((setup, "setup.title"))
        setup.clicked.connect(self.setup_requested)
        lay.addWidget(setup, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(card)

        self._build_folders_card(col)

        # --- рабочая директория Jarvis ---
        card, lay = self._card("settings.working_directory")
        self._working_dir = QLineEdit(settings.general.working_directory)
        self._working_dir.setClearButtonEnabled(True)
        self._working_dir.setPlaceholderText(self._tr.t("settings.working_directory.default"))
        self._working_dir.editingFinished.connect(self._on_working_directory)
        self._working_dir_note = self._label("settings.working_directory.hint", 13)
        self._working_dir_note.setWordWrap(True)
        self._working_dir_note.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
        self._working_dir_status = QLabel("")
        self._working_dir_status.setWordWrap(True)
        self._working_dir_status.setFont(ui_font(12))
        self._working_dir_browse = QPushButton()
        self._working_dir_default = QPushButton()
        for button in (self._working_dir_browse, self._working_dir_default):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._working_dir_browse.clicked.connect(self._browse_working_directory)
        self._working_dir_default.clicked.connect(self._reset_working_directory)
        self._texts += [(self._working_dir_browse, "settings.working_directory.browse"),
                        (self._working_dir_default, "settings.working_directory.reset")]
        path_row = QHBoxLayout()
        path_row.addWidget(self._working_dir, 1)
        path_row.addWidget(self._working_dir_browse)
        path_row.addWidget(self._working_dir_default)
        lay.addLayout(path_row)
        lay.addWidget(self._working_dir_note)
        lay.addWidget(self._working_dir_status)
        col.addWidget(card)

        # --- внешний вид ---
        a = settings.appearance
        card, lay = self._card("settings.appearance")
        self._season_choice = ScrollSafeComboBox()
        for season in ("standard", "winter"):
            self._season_choice.addItem("", season)
        self._season_choice.setCurrentIndex(int(a.winter_theme))
        self._season_choice.currentIndexChanged.connect(self._on_season_changed)
        lay.addLayout(self._combo_row("settings.season", self._season_choice))
        theme_label = self._label("settings.theme", 14)
        self._theme_choice = ScrollSafeComboBox()
        for mode in ("dark", "light"):
            self._theme_choice.addItem("", mode)
        self._theme_choice.setCurrentIndex(self._theme_choice.findData(a.theme))
        self._theme_choice.currentIndexChanged.connect(self._on_theme_changed)
        theme_label.setBuddy(self._theme_choice)
        theme_row = QHBoxLayout()
        theme_row.addWidget(theme_label)
        theme_row.addStretch()
        theme_row.addWidget(self._theme_choice)
        lay.addLayout(theme_row)
        self._accent_choice = ScrollSafeComboBox()
        for accent in ACCENT_PRESETS:
            self._accent_choice.addItem("", accent)
        self._accent_choice.setCurrentIndex(self._accent_choice.findData(a.accent))
        self._accent_choice.currentIndexChanged.connect(self._on_accent_changed)
        lay.addLayout(self._combo_row("settings.accent", self._accent_choice))
        self._custom_theme_available = False
        self._custom_theme_summary = QLabel()
        self._custom_theme_summary.setTextFormat(Qt.TextFormat.PlainText)
        self._custom_theme_summary.setWordWrap(True)
        self._custom_theme_summary.setStyleSheet("color: palette(dark);")
        self._custom_theme_button = QPushButton()
        self._custom_theme_button.setEnabled(False)
        self._custom_theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._custom_theme_button.clicked.connect(self._edit_custom_theme)
        self._texts.append((self._custom_theme_button, "settings.custom_theme.title"))
        theme_tools = QHBoxLayout()
        theme_tools.addWidget(self._custom_theme_summary, 1)
        theme_tools.addWidget(self._custom_theme_button)
        lay.addLayout(theme_tools)
        lay.addLayout(self._slider("settings.ui_scale", 80, 150, a.ui_scale,
                                  lambda value: setattr(a, "ui_scale", value), "{}%"))
        scale_note = self._label("settings.ui_scale.tip", 13)
        scale_note.setWordWrap(True)
        lay.addWidget(scale_note)
        lay.addLayout(self._slider("settings.glow", 0, 100, int(a.glow_intensity * 100),
                                   lambda v: setattr(a, "glow_intensity", v / 100.0), "{}%"))
        lay.addLayout(self._slider("settings.anim_speed", 25, 200, int(a.animation_speed * 100),
                                   lambda v: setattr(a, "animation_speed", v / 100.0), "{}%"))
        lay.addLayout(self._slider("settings.panel_opacity", 0, 100, int(a.panel_opacity * 100),
                                   lambda v: setattr(a, "panel_opacity", v / 100.0), "{}%",
                                   on_commit=self.opacity_changed))
        self._sphere_color = QPushButton()
        self._sphere_color.clicked.connect(self._choose_sphere_color)
        self._texts.append((self._sphere_color, "settings.sphere.choose"))
        self._sphere_reset = QPushButton()
        self._sphere_reset.clicked.connect(lambda: self._set_sphere_color(""))
        self._texts.append((self._sphere_reset, "settings.sphere.reset"))
        sphere_row = QHBoxLayout()
        sphere_row.addWidget(self._label("settings.sphere.color", 14), 1)
        sphere_row.addWidget(self._sphere_color)
        sphere_row.addWidget(self._sphere_reset)
        lay.addLayout(sphere_row)
        self._refresh_sphere_swatch()
        lay.addLayout(self._slider("settings.sphere.size", 70, 110, a.sphere_scale,
                                   lambda value: setattr(a, "sphere_scale", value), "{}%",
                                   on_commit=self.sphere_appearance_changed))
        self._rain_choice = self._check("settings.rain", a.digital_rain, lambda v: setattr(a, "digital_rain", v))
        self._particles_choice = self._check("settings.particles", a.particles, lambda v: setattr(a, "particles", v))
        self._snow_choice = self._check("settings.season.snow", a.winter_snow,
                                        lambda v: setattr(a, "winter_snow", v))
        lay.addWidget(self._rain_choice)
        lay.addWidget(self._particles_choice)
        lay.addWidget(self._snow_choice)
        self._snow_density = QWidget()
        snow_row = self._slider("settings.season.snow_density", MIN_SNOW_DENSITY, MAX_SNOW_DENSITY,
                                a.winter_snow_density, lambda v: setattr(a, "winter_snow_density", v),
                                "{}%", on_commit=self.winter_theme_changed)
        snow_row.setContentsMargins(0, 0, 0, 0)
        self._snow_density.setLayout(snow_row)
        self._snow_density.setEnabled(a.winter_snow)
        self._snow_choice.toggled.connect(self._snow_density.setEnabled)
        lay.addWidget(self._snow_density)
        col.addWidget(card)

        card, lay = self._card("nav.chat")
        self._quantization = ScrollSafeComboBox()
        self._quantization.addItem("", "default")
        self._quantization.setItemText(0, tr.t("settings.quantization.default"))
        for quantization in ("Q4_K_M", "Q5_K_M", "Q6_K", "Q8_0"):
            self._quantization.addItem(quantization, quantization)
        self._quantization.setCurrentIndex(max(0, self._quantization.findData(settings.chat.quantization)))
        self._quantization.currentIndexChanged.connect(
            lambda index: self.quantization_changed.emit(self._quantization.itemData(index)))
        lay.addLayout(self._combo_row("settings.quantization", self._quantization))
        self.quantization_note = self._label("settings.quantization.tip", 13)
        self.quantization_note.setWordWrap(True)
        lay.addWidget(self.quantization_note)
        self._context_ceiling = None
        self._context_native = None
        self._chat_context_tier = Tier.FREE
        self.context_choice = ScrollSafeComboBox()
        self.context_choice.activated.connect(
            lambda index: self.context_preference_changed.emit(self.context_choice.itemData(index)))
        lay.addLayout(self._combo_row("settings.chat_context", self.context_choice))
        self.context_note = QLabel()
        self.context_note.setWordWrap(True)
        self.context_note.setFont(ui_font(13))
        lay.addWidget(self.context_note)
        custom = QPushButton()
        self._texts.append((custom, "chat.custom.add"))
        custom.clicked.connect(self.custom_model_requested)
        lay.addWidget(custom, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(card)

        # --- производительность ---
        pf = settings.performance
        card, lay = self._card("settings.performance")
        eco_box = self.eco_box = self._check("settings.eco", pf.eco_mode,
                              lambda v: (setattr(pf, "eco_mode", v), sync_fps_lock()))
        lay.addWidget(eco_box)
        lay.addWidget(self._check("settings.adaptive", pf.adaptive_fps,
                                  lambda v: setattr(pf, "adaptive_fps", v)))
        fps_row = self._slider("settings.fps", 10, 120, pf.fps_limit,
                               lambda v: setattr(pf, "fps_limit", v), "{}")
        fps_label, fps_slider, fps_shown = (fps_row.itemAt(i).widget() for i in range(3))

        def sync_fps_lock() -> None:
            # в режиме экономии частота фиксирована: ползунок серый и недоступен, показываем реальную
            # частоту; сохранённый лимит не трогаем — после выключения режима он вернётся
            locked = pf.eco_mode
            fps_slider.blockSignals(True)
            fps_slider.setValue(min(pf.fps_limit, ECO_FPS) if locked else max(10, min(120, pf.fps_limit)))
            fps_slider.blockSignals(False)
            for w in (fps_label, fps_slider, fps_shown):
                w.setEnabled(not locked)
            fps_shown.setText(str(fps_slider.value()))

        lay.addLayout(fps_row)
        sync_fps_lock()
        lay.addLayout(self._slider("settings.intensity", 0, 100, int(pf.animation_intensity * 100),
                                   lambda v: setattr(pf, "animation_intensity", v / 100.0), "{}%"))
        col.addWidget(card)

        self._build_voice_card(col, settings)

        # --- звуки ---
        snd = settings.sounds
        card, lay = self._card("settings.sounds")
        lay.addWidget(self._check("settings.sound_enabled", snd.enabled, lambda v: setattr(snd, "enabled", v)))
        lay.addWidget(self._check("settings.sound_hover", snd.hover, lambda v: setattr(snd, "hover", v)))
        preview = QPushButton()
        lay.addLayout(self._slider("settings.sound_volume", 0, 100, round(snd.interface_volume * 100),
                                   lambda value: setattr(snd, "interface_volume", value / 100), "{}%",
                                   on_commit=self.sound_volume_changed, live=True))
        preview.clicked.connect(self._show_sound_catalog)
        self._texts.append((preview, "settings.sound_preview"))
        lay.addWidget(preview, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(card)

        # --- TEMPORARY developer-only: Developer Tools -> LLM Context Testing (absent in production builds) ---
        if developer_context is not None and developer_context.enabled:
            from jarvisai.ui.pages.dev_context_card import DevContextPanel
            card, lay = self._card("dev.ctx.title")
            self._dev_panel = DevContextPanel(developer_context, self._tr, lambda: self._s.chat.model_id)
            self._dev_panel.applied.connect(self.context_applied)
            lay.addWidget(self._dev_panel)
            col.addWidget(card)

        self.workflow_memory_card, memory_layout = self._card("settings.workflow_memory")
        self.workflow_memory_button = QPushButton()
        self._texts.append((self.workflow_memory_button, "settings.workflow_memory.open"))
        memory_layout.addWidget(self.workflow_memory_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.workflow_memory_card.hide()
        col.addWidget(self.workflow_memory_card)
        self._empty = self._label("settings.search.empty", 15)
        self._empty.setWordWrap(True)
        col.addWidget(self._empty)
        col.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setWidget(inner)
        inner.setAutoFillBackground(False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 12, 12, 0)
        outer.setSpacing(14)
        outer.addLayout(header)
        section_row = QHBoxLayout()
        self._section_buttons = QButtonGroup(self)
        self._section_buttons.setExclusive(True)
        for name in ("general", "appearance", "voice", "ai"):
            button = QPushButton()
            button.setCheckable(True)
            button.setChecked(name == self._section)
            button.setObjectName("settingsSection")
            button.setStyleSheet("QPushButton:checked { background: palette(alternate-base); border-color: palette(link); font-weight: 600; }")
            self._texts.append((button, "settings.section." + name))
            button.clicked.connect(lambda _checked=False, section=name: self._select_section(section, scroll))
            button.pressed.connect(self.ui_clicked)
            self._section_buttons.addButton(button)
            section_row.addWidget(button)
        section_row.addStretch(1)
        outer.addLayout(section_row)
        outer.addWidget(scroll)
        for button in inner.findChildren(QPushButton):
            button.pressed.connect(self.ui_clicked)
        self._search.textChanged.connect(self._filter_cards)
        self._search.textChanged.connect(lambda: scroll.verticalScrollBar().setValue(0))
        self.retranslate()

    def set_workflow_memory_available(self, available: bool) -> None:
        if available != self._memory_available:
            self._memory_available = available
            self._filter_cards()

    def _select_section(self, section: str, scroll: QScrollArea) -> None:
        self._section = section
        self._search.clear()
        self._filter_cards()
        scroll.verticalScrollBar().setValue(0)

    def _filter_cards(self) -> None:
        words = self._search.text().casefold().split()
        found = False
        for card in self._cards:
            allowed = card is not self.workflow_memory_card or self._memory_available
            if words:
                labels = (self._tr.t(key) for widget, key in self._texts if card.isAncestorOf(widget))
                text = " ".join(labels).casefold()
                visible = allowed and all(word in text for word in words)
            else:
                visible = allowed and self._section == self._card_sections[card]
            card.setVisible(visible)
            found |= visible
        self._empty.setVisible(not found)

    def _refresh_sphere_swatch(self) -> None:
        code = self._s.appearance.sphere_color
        swatch = QPixmap(16, 16)
        swatch.fill(QColor(code) if code else QColor(*theme.BLUE_BRIGHT))
        self._sphere_color.setIcon(QIcon(swatch))
        self._sphere_reset.setEnabled(bool(code))

    def _choose_sphere_color(self) -> None:
        code = self._s.appearance.sphere_color
        color = QColorDialog.getColor(QColor(code) if code else QColor(*theme.BLUE_BRIGHT), self,
                                     self._tr.t("settings.sphere.color"))
        if color.isValid():
            self._set_sphere_color(color.name().upper())

    def _set_sphere_color(self, code: str) -> None:
        self._s.appearance.sphere_color = code
        self._refresh_sphere_swatch()
        self.sphere_appearance_changed.emit()

    def set_custom_theme_available(self, available: bool) -> None:
        self._custom_theme_available = available
        self._sync_appearance_controls()

    def _sync_appearance_controls(self) -> None:
        winter = self._s.appearance.winter_theme
        profile = self._s.appearance.custom_themes.selected() if self._custom_theme_available else None
        key = "hint" if self._custom_theme_available else "locked"
        winter_tip = self._tr.t("settings.season.tip")
        note = winter_tip if winter else self._tr.t(f"settings.custom_theme.{key}")
        self._custom_theme_summary.setText(
            self._tr.t("settings.custom_theme.active").format(name=profile.name) if profile and not winter else note)
        self._custom_theme_button.setEnabled(self._custom_theme_available and not winter)
        self._custom_theme_button.setToolTip(note)
        self._accent_choice.setEnabled(profile is None and not winter)
        key = "settings.custom_theme.accent_in_use" if profile else "settings.accent.tip"
        self._accent_choice.setToolTip(winter_tip if winter else self._tr.t(key))
        for widget in (self._sphere_color, self._sphere_reset, self._rain_choice):
            widget.setEnabled(not winter)
            widget.setToolTip(winter_tip if winter else "")
        self._particles_choice.setVisible(not winter)
        self._snow_choice.setVisible(winter)
        self._snow_density.setVisible(winter)

    def _edit_custom_theme(self) -> None:
        if not self._custom_theme_available or self._s.appearance.winter_theme:
            return
        appearance = self._s.appearance
        dialog = CustomThemeEditor(appearance.custom_themes, appearance.theme, self._tr, self)
        dialog.ui_clicked.connect(self.ui_clicked)
        if dialog.exec() == QDialog.DialogCode.Accepted and self._custom_theme_available:
            appearance.custom_themes = dialog.selection
            self._sync_appearance_controls()
            self.accent_changed.emit()
        dialog.deleteLater()

    def _on_accent_changed(self) -> None:
        self._s.appearance.accent = self._accent_choice.currentData()
        self.accent_changed.emit()

    def _on_theme_changed(self) -> None:
        self._s.appearance.theme = self._theme_choice.currentData()
        self.theme_changed.emit(self._s.appearance.theme)

    def _on_season_changed(self) -> None:
        self._s.appearance.winter_theme = self._season_choice.currentData() == "winter"
        self._sync_appearance_controls()
        self.winter_theme_changed.emit()

    def _build_folders_card(self, column: QVBoxLayout) -> None:
        card, layout = self._card("settings.folders")
        for label_key, folder in (("settings.folders.installation", installation_dir()),
                                  ("settings.folders.data", app_data_dir().resolve())):
            label = self._label(label_key, 14)
            field = QLineEdit(str(folder))
            field.setReadOnly(True)
            field.setToolTip(str(folder))
            field.setCursorPosition(0)
            label.setBuddy(field)
            button = QPushButton()
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _checked=False, path=folder: self._open_folder(path))
            self._texts.append((button, "settings.folders.open"))
            row = QHBoxLayout()
            row.addWidget(field, 1)
            row.addWidget(button)
            layout.addWidget(label)
            layout.addLayout(row)
        diagnostics = QPushButton()
        self._texts.append((diagnostics, "settings.diagnostics.create"))
        diagnostics.clicked.connect(lambda _checked=False: self.diagnostics_requested.emit())
        layout.addWidget(diagnostics, 0, Qt.AlignmentFlag.AlignLeft)
        column.addWidget(card)

    def _open_folder(self, folder: Path) -> None:
        if not folder.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            QMessageBox.warning(self, self._tr.t("settings.folders"),
                                self._tr.t("settings.folders.open_failed").format(path=folder))

    def _on_working_directory(self) -> None:
        raw = self._working_dir.text().strip()
        if raw:
            candidate = Path(raw).expanduser()
            if not candidate.exists() or not candidate.is_dir():
                self._working_dir_status.setText(self._tr.t("settings.working_directory.invalid"))
                return
            raw = str(candidate.resolve())
            self._working_dir.setText(raw)
        self._s.general.working_directory = raw
        self._working_dir_status.setText(self._tr.t("settings.working_directory.saved"))
        self.changed.emit()

    def _browse_working_directory(self) -> None:
        current = self._working_dir.text().strip()
        start = str(Path(current).expanduser()) if current else str(Path.home())
        selected = QFileDialog.getExistingDirectory(self, self._tr.t("settings.working_directory.choose"), start)
        if selected:
            self._working_dir.setText(selected)
            self._on_working_directory()

    def _reset_working_directory(self) -> None:
        self._working_dir.clear()
        self._working_dir_status.setText(self._tr.t("settings.working_directory.default_saved"))
        self._s.general.working_directory = ""
        self.changed.emit()

    # ---- голос ----
    def _combo_row(self, key: str, combo: QComboBox) -> QHBoxLayout:
        label = self._label(key, 14)
        label.setMinimumWidth(200)
        label.setMaximumWidth(280)
        label.setWordWrap(True)
        self._tips.append((label, key + ".tip"))
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        row = QHBoxLayout()
        row.addWidget(label)
        row.addWidget(combo, 1)
        return row

    def _show_sound_catalog(self) -> None:
        t = self._tr.t
        dialog = QDialog(self)
        dialog.setObjectName("soundCatalog")
        dialog.setWindowTitle(t("settings.sound_preview"))
        dialog.setMinimumWidth(460)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(14)
        heading = QLabel(t("settings.sound_preview"))
        heading.setFont(ui_font(20, bold=True))
        layout.addWidget(heading)

        prompt = QLabel(t("sound.catalog.event"))
        events = ScrollSafeComboBox(scroll_popup=True)
        events.setObjectName("soundEvent")
        for event in synth.SOUNDS:
            events.addItem(t(f"sound.event.{event}"), event)
        prompt.setBuddy(events)

        variant_label = QLabel(t("sound.catalog.variant"))
        variants = ScrollSafeComboBox()
        variants.setObjectName("soundVariant")
        variant_label.setBuddy(variants)
        variants.setStyleSheet("QComboBox { min-width: 60px; }")
        fields = QGridLayout()
        fields.setHorizontalSpacing(12)
        fields.setVerticalSpacing(6)
        fields.addWidget(prompt, 0, 0)
        fields.addWidget(variant_label, 0, 1)
        fields.addWidget(events, 1, 0)
        fields.addWidget(variants, 1, 1)
        fields.setColumnStretch(0, 1)
        layout.addLayout(fields)

        status = QLabel(t("sound.catalog.level"))
        status.setObjectName("soundPreviewStatus")
        status.setWordWrap(True)
        status.setStyleSheet("color: palette(dark);")
        layout.addWidget(status)
        controls = QHBoxLayout()
        controls.addStretch(1)
        close = QPushButton(t("sound.catalog.close"))
        close.clicked.connect(dialog.reject)
        stop = QPushButton(t("sound.catalog.stop"))
        stop.setObjectName("soundStop")
        play = QPushButton(t("sound.catalog.play"))
        play.setObjectName("primary")
        play.setDefault(True)
        controls.addWidget(close)
        controls.addWidget(stop)
        controls.addWidget(play)
        layout.addLayout(controls)

        def load_variants() -> None:
            variants.clear()
            for index in range(synth.variant_count(events.currentData())):
                variants.addItem(str(index + 1), index)

        def play_variant() -> None:
            muted = not (self._s.sounds.enabled and self._s.sounds.interface_volume and self._s.general.master_volume)
            status.setText(t("sound.catalog.muted" if muted else "sound.catalog.level"))
            if not muted:
                self.sound_preview.emit(events.currentData(), variants.currentData())

        def stop_variant() -> None:
            self.sound_preview_stopped.emit()
            status.setText(t("sound.catalog.level"))

        events.currentIndexChanged.connect(load_variants)
        play.clicked.connect(play_variant)
        stop.clicked.connect(stop_variant)
        load_variants()
        self._sound_preview_status = status
        try:
            dialog.exec()
        finally:
            self._sound_preview_status = None
            self.sound_preview_stopped.emit()
            dialog.deleteLater()

    def show_sound_preview_status(self, result: str) -> None:
        status = getattr(self, "_sound_preview_status", None)
        if status is not None:
            status.setText(self._tr.t(f"sound.catalog.{result}"))

    def _build_voice_card(self, col: QVBoxLayout, settings: AppSettings) -> None:
        v, g = settings.voice, settings.general
        card, lay = self._card("settings.voice")
        self._voice_enabled = self._check("settings.voice.enabled", g.voice_control_enabled,
                                          lambda b: setattr(g, "voice_control_enabled", b))
        lay.addWidget(self._voice_enabled)
        self._mic = ScrollSafeComboBox()
        self._mic.currentIndexChanged.connect(lambda i: self._on_combo(self._mic, i, "mic_device"))
        lay.addLayout(self._combo_row("settings.voice.mic", self._mic))
        self._out = ScrollSafeComboBox()
        self._out.currentIndexChanged.connect(lambda i: self._on_combo(self._out, i, "output_device"))
        lay.addLayout(self._combo_row("settings.voice.output", self._out))
        self._stt = ScrollSafeComboBox()
        self._stt.currentIndexChanged.connect(lambda i: self._on_combo(self._stt, i, "stt_language"))
        lay.addLayout(self._combo_row("settings.voice.language", self._stt))
        lay.addLayout(self._slider("settings.voice.sensitivity", 0, 100, int(v.mic_sensitivity * 100),
                                   lambda x: setattr(v, "mic_sensitivity", x / 100.0), "{}%"))
        lay.addWidget(self._check("settings.voice.wake", v.wake_word_enabled,
                                  lambda b: setattr(v, "wake_word_enabled", b)))
        lay.addLayout(self._slider("settings.voice.wake_threshold", 0, 100, int(v.wake_threshold * 100),
                                   lambda x: setattr(v, "wake_threshold", x / 100.0), "{}%"))
        # горячая клавиша
        hk_label = self._label("settings.voice.hotkey", 14)
        hk_label.setMinimumWidth(200)
        hk_label.setMaximumWidth(280)
        hk_label.setWordWrap(True)
        self._tips.append((hk_label, "settings.voice.hotkey.tip"))
        self._hotkey = HotkeyEdit()
        self._hotkey.setText(v.hotkey)
        self._hotkey.hotkey_captured.connect(self._on_hotkey)
        self._hotkey.invalid.connect(lambda: self._set_hotkey_label(self._tr.t("voice.hotkey.invalid")))
        self._hotkey_note = QLabel("")
        self._hotkey_note.setFont(ui_font(12))
        self._hotkey_note.setWordWrap(True)
        row = QHBoxLayout()
        row.addWidget(hk_label)
        row.addWidget(self._hotkey)
        row.addWidget(self._hotkey_note, 1)
        lay.addLayout(row)
        self._voice_choices = {}
        for lang in ("ru", "en"):
            combo = ScrollSafeComboBox()
            self._voice_choices[lang] = combo
            combo.currentIndexChanged.connect(lambda index, box=combo, key=lang: self._select_voice(key, box, index))
            row = self._combo_row("settings.voice.reply_" + lang, combo)
            preview = QPushButton()
            self._texts.append((preview, "settings.voice.preview"))
            preview.clicked.connect(lambda checked=False, code=lang: self.voice_preview.emit(code))
            row.addWidget(preview)
            lay.addLayout(row)
        self._pack_choice = ScrollSafeComboBox(scroll_popup=True)
        pack_row = self._combo_row("settings.voice.catalog", self._pack_choice)
        self._download_voice = QPushButton()
        self._download_voice.clicked.connect(self._activate_pack_action)
        pack_row.addWidget(self._download_voice)
        lay.addLayout(pack_row)
        self._pack_choice.currentIndexChanged.connect(self._update_pack_action)
        manage = QPushButton()
        self._texts.append((manage, "settings.voice.manage"))
        manage.clicked.connect(lambda: self._open_voice_url("ms-settings:appsfeatures"))
        lay.addWidget(manage, 0, Qt.AlignmentFlag.AlignRight)
        lay.addLayout(self._slider("settings.voice.tts_rate", 50, 200, int(v.tts_rate * 100),
                                   lambda x: setattr(v, "tts_rate", x / 100.0), "{}%"))
        lay.addLayout(self._slider("settings.voice.tts_volume", 0, 100, int(v.tts_volume * 100),
                                   lambda x: setattr(v, "tts_volume", x / 100.0), "{}%"))
        # проверки
        self._btn_mic = QPushButton()
        self._btn_refresh = QPushButton()
        for b, sig in ((self._btn_mic, self._begin_mic_test),
                       (self._btn_refresh, self.voice_refresh)):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(sig)
        self._texts += [(self._btn_mic, "settings.voice.test_mic"),
                        (self._btn_refresh, "settings.voice.refresh")]
        btns = QHBoxLayout()
        btns.addWidget(self._btn_mic)
        stop = QPushButton()
        self._texts.append((stop, "settings.voice.stop"))
        stop.clicked.connect(self.voice_stop)
        btns.addWidget(stop)
        btns.addWidget(self._btn_refresh)
        btns.addStretch(1)
        lay.addLayout(btns)
        self._test_label = QLabel("")
        self._test_label.setFont(ui_font(13))
        self._test_label.setWordWrap(True)
        self._test_label.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
        lay.addWidget(self._test_label)
        col.addWidget(card)
        self._fill_voice_combos()

    def _item_name(self, item) -> str:
        return str(item.get("name", "")) if isinstance(item, dict) else str(item)

    def _fill_voice_combos(self) -> None:
        """Заполняет списки из последнего ответа воркера, сохраняя выбор из настроек (даже если устройства нет в списке)."""
        v, t, d = self._s.voice, self._tr.t, self._devices
        default = t("settings.voice.default")

        def fill(combo: QComboBox, first: str, items: list[tuple[str, str | None]], current: str | None) -> None:
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(first, None)
            names = [data for _, data in items]
            for text, data in items:
                combo.addItem(text, data)
            if current is not None and current not in names:
                combo.addItem(f"{current} ⚠", current)
            idx = combo.findData(current) if current is not None else 0
            combo.setCurrentIndex(max(0, idx))
            combo.blockSignals(False)

        fill(self._mic, default, [(self._item_name(x), self._item_name(x)) for x in d.get("inputs", [])], v.mic_device)
        fill(self._out, default, [(self._item_name(x), self._item_name(x)) for x in d.get("outputs", [])],
             v.output_device)
        inventory = [x for x in d.get("voices", []) if isinstance(x, dict) and x.get("id")]
        tier = self._chat_context_tier
        installed = {}
        for lang, combo in self._voice_choices.items():
            items = []
            current = v.preferred_voice(lang)
            selected = None
            for x in inventory:
                if x.get("lang") == lang and tier.includes(voice_tier(x["id"], lang)):
                    items.append((x["name"], x["id"]))
                    if name := voice_pack_name(x["id"], lang):
                        installed[(lang, name)] = x["id"]
                    if current in (x["id"], x["name"]):
                        selected = x["id"]
            fill(combo, t("settings.voice.auto"), items, selected)
        prior = self._pack_choice.currentData()
        self._pack_choice.clear()
        for lang, packs in VOICE_PACKS.items():
            for name, plan in packs.items():
                if tier.includes(plan):
                    token_id = installed.get((lang, name))
                    label = f"{name} · {lang.upper()} · {plan.value.upper()}"
                    state = "installed" if token_id else "not_installed"
                    label += " · " + t("settings.voice." + state)
                    self._pack_choice.addItem(label, (lang, name, token_id))
        if not self._pack_choice.count():
            self._pack_choice.addItem(t("settings.voice.pro_packs"), None)
        if prior:
            for index in range(self._pack_choice.count()):
                item = self._pack_choice.itemData(index)
                if item and item[:2] == prior[:2]:
                    self._pack_choice.setCurrentIndex(index)
                    break
        self._update_pack_action()
        self._stt.blockSignals(True)
        self._stt.clear()
        for code, key in (("auto", "settings.voice.lang.auto"), ("ru", "settings.voice.lang.ru"),
                          ("en", "settings.voice.lang.en")):
            self._stt.addItem(t(key), code)
        self._stt.setCurrentIndex(max(0, self._stt.findData(v.stt_language)))
        self._stt.blockSignals(False)

    def _select_voice(self, lang: str, combo: QComboBox, index: int) -> None:
        setattr(self._s.voice, "tts_voice_" + lang, combo.itemData(index) or "")
        self.changed.emit()

    def _update_pack_action(self) -> None:
        item = self._pack_choice.currentData()
        key = "download"
        if item:
            key = "use" if item[2] else "neural_setup" if self._neural_install_args(item[1]) else "download"
        self._download_voice.setText(self._tr.t("settings.voice." + key))
        self._download_voice.setEnabled(item is not None)

    @staticmethod
    def _neural_install_args(name: str) -> list[str]:
        for voice in NEURAL_VOICES:
            if voice.name == name:
                return ["--voice", voice.model_id]
        return ["--max"] if any(voice[0] == name for voice in MAX_VOICES.values()) else []

    def _open_voice_url(self, url: str) -> None:
        if not QDesktopServices.openUrl(QUrl(url)):
            QMessageBox.warning(self, self._tr.t("settings.voice.catalog"), self._tr.t("settings.voice.open_failed"))

    def _activate_pack_action(self) -> None:
        item = self._pack_choice.currentData()
        if item is None:
            return
        lang, name, token_id = item
        if not self._chat_context_tier.includes(VOICE_PACKS[lang][name]):
            return
        if token_id is None:
            arguments = self._neural_install_args(name)
            if arguments:
                dialog = VoiceInstallDialog(self, self._tr, name, arguments)
                dialog.exec()
                if dialog.installed:
                    self.voice_refresh.emit()
                dialog.deleteLater()
            else:
                self._open_voice_url(pack_download_url(lang, name))
            return
        combo = self._voice_choices[lang]
        index = combo.findData(token_id)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _on_combo(self, combo: QComboBox, index: int, attr: str) -> None:
        setattr(self._s.voice, attr, combo.itemData(index))
        self.changed.emit()

    def set_voice_enabled(self, enabled: bool) -> None:
        """Обновляет переключатель микрофона при управлении JarvisAI голосом/API."""
        widget = getattr(self, "_voice_enabled", None)
        if widget is None:
            return
        previous = widget.blockSignals(True)
        try:
            widget.setChecked(bool(enabled))
        finally:
            widget.blockSignals(previous)

    def set_voice_devices(self, payload: dict) -> None:
        self._devices = payload
        self._fill_voice_combos()

    def _on_hotkey(self, text: str) -> None:
        self._s.voice.hotkey = text
        self.changed.emit()

    def _set_hotkey_label(self, text: str) -> None:
        self._hotkey_note.setText(text)

    def set_hotkey_status(self, status) -> None:
        """Результат регистрации: рабочая комбинация показывается в поле; при конфликте — прежняя + пояснение."""
        self._hotkey_status = status
        t = self._tr.t
        if status.text:
            self._hotkey.setText(status.text)
        if status.ok:
            self._set_hotkey_label(t("settings.voice.hotkey_ok").replace("{x}", status.text))
        else:
            self._set_hotkey_label(t(f"voice.hotkey.{status.code}") + (
                f" — {t('settings.voice.hotkey_ok').replace('{x}', status.text)}" if status.text
                else f" — {t('settings.voice.hotkey_none')}"))

    def _begin_mic_test(self) -> None:
        self._test_state = "running"
        self._btn_mic.setEnabled(False)
        self._btn_refresh.setEnabled(False)
        self._test_label.setText(self._tr.t("settings.voice.test_listening"))
        self.voice_test_mic.emit()

    def mic_test_progress(self, text: str) -> None:
        if self._test_state == "running" and text:
            self._test_label.setText(f"{self._tr.t('settings.voice.test_heard')} «{text}»")

    def mic_test_done(self, text: str, peak: float, reason: str) -> None:
        t = self._tr.t
        self._test_state = ""
        self._btn_mic.setEnabled(True)
        self._btn_refresh.setEnabled(True)
        if reason in ("mic_error", "worker"):
            self._test_label.setText(t("settings.voice.test_failed"))
            return
        level = t("settings.voice.test_level").replace("{x}", str(int(round(peak * 100))))
        if reason == "level_only":
            msg = f"{t('settings.voice.test_nomodel')}. {level}"
        elif text:
            msg = f"{t('settings.voice.test_heard')} «{text}». {level}"
        elif peak < 0.08:
            msg = f"{t('settings.voice.test_silent')}. {level}"
        else:
            msg = f"{t('voice.nothing_heard')}. {level}"
        self._test_label.setText(msg)

    # ---- конструкторы строк ----
    def _label(self, key: str, px: int, bold: bool = False) -> QLabel:
        lab = QLabel()
        lab.setFont(ui_font(px, bold=bold))
        self._texts.append((lab, key))
        return lab

    def set_panel_opacity(self, opacity: float) -> None:
        for c in self._cards:
            c.set_opacity(opacity, light=self._s.appearance.theme == "light")

    def _card(self, title_key: str) -> tuple[_Card, QVBoxLayout]:
        card = _Card(self._s.appearance.panel_opacity)
        self._cards.append(card)
        self._card_sections[card] = next((name for name, titles in _SECTIONS.items() if title_key in titles), "general")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(22, 16, 22, 18)
        lay.setSpacing(12)
        head = self._label(title_key, 17, bold=True)
        head.setStyleSheet(f"color: {theme.text_color(theme.WHITE)};")
        lay.addWidget(head)
        return card, lay

    def _check(self, key: str, value: bool, apply: Callable[[bool], None]) -> QCheckBox:
        box = SwitchBox()
        box.setChecked(value)
        box.setFont(ui_font(14))
        box.toggled.connect(lambda v: (apply(bool(v)), self.changed.emit(), self.toggled.emit(bool(v))))
        self._texts.append((box, key))
        self._tips.append((box, key + ".tip"))
        return box

    def _slider(self, key: str, lo: int, hi: int, value: int, apply: Callable[[int], None],
                fmt: str, *, on_commit=None, live: bool = False) -> QHBoxLayout:
        label = self._label(key, 14)
        label.setMinimumWidth(200)
        label.setMaximumWidth(280)
        label.setWordWrap(True)
        self._tips.append((label, key + ".tip"))
        slider = ScrollSafeSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        slider.setValue(max(lo, min(hi, value)))
        shown = QLabel(fmt.format(slider.value()))
        shown.setMinimumWidth(52)
        shown.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        shown.setFont(ui_font(13, bold=True))
        shown.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")

        def on_change(v: int) -> None:
            shown.setText(fmt.format(v))
            apply(v)
            (on_commit if on_commit is not None else self.changed).emit()

        if on_commit is not None and not live:
            slider.setTracking(False)
            slider.sliderMoved.connect(lambda v: shown.setText(fmt.format(v)))
        slider.valueChanged.connect(on_change)
        row = QHBoxLayout()
        row.addWidget(label)
        row.addWidget(slider, 1)
        row.addWidget(shown)
        return row

    # ---- события ----
    def _on_language(self, index: int) -> None:
        code = self._lang.itemData(index)
        self._s.general.language = code
        self._tr.set_language(code)
        self.changed.emit()

    def set_context_ceiling(self, ceiling: int | None, *, native: int | None = None) -> None:
        self._context_ceiling, self._context_native = ceiling, native
        self.update_chat_context_note()

    def set_chat_context_tier(self, tier: Tier) -> None:
        self._chat_context_tier = tier
        self._fill_voice_combos()
        choice = self.context_choice
        choice.clear()
        choice.addItem(self._tr.t("settings.chat_context.auto"), 0)
        for tokens in chat_context_presets(tier):
            choice.addItem(f"{tokens:,}".replace(",", " "), tokens)
        self.restore_chat_context_choice()

    def restore_chat_context_choice(self) -> None:
        self.context_choice.setCurrentIndex(max(0, self.context_choice.findData(self._s.chat.context_tokens)))
        self.update_chat_context_note()

    def update_chat_context_note(self) -> None:
        override = self._dev_panel is not None and self._s.developer.llm_context_override
        manual = LIMITS[self._chat_context_tier].context_configurable
        self.context_choice.setEnabled(bool(override or manual))
        key = "override" if override else "tip" if manual else "free"
        note = self._tr.t("settings.chat_context." + key)
        target = self._s.chat.context_tokens
        memory_warning = False
        if manual and target:
            native = self._context_native
            if native and target > native:
                note += " " + self._tr.t("chat.context.model_limit").format(limit=f"{native:,}".replace(",", " "))
            memory_warning = self._context_ceiling is not None and min(target, native or target) > self._context_ceiling
            if memory_warning:
                note += " " + self._tr.t("settings.chat_context.memory")
        self.context_note.setStyleSheet("color: palette(bright-text);" if memory_warning else "")
        self.context_note.setText(note)

    def developer_context_busy(self) -> bool:
        return self._dev_panel is not None and self._dev_panel.is_busy()

    def refresh_developer_context(self) -> None:
        if self._dev_panel is not None:
            self._dev_panel.refresh()

    def shutdown_developer_context(self) -> None:
        if self._dev_panel is not None:
            self._dev_panel.shutdown()

    def retranslate(self) -> None:
        self.set_chat_context_tier(self._chat_context_tier)
        self.context_choice.setAccessibleName(self._tr.t("settings.chat_context"))
        self._quantization.setItemText(0, self._tr.t("settings.quantization.default"))
        if self._dev_panel is not None:
            self._dev_panel.retranslate()
        self._fill_voice_combos()
        self._working_dir.setPlaceholderText(self._tr.t("settings.working_directory.default"))
        if self._hotkey_status is not None:
            self.set_hotkey_status(self._hotkey_status)
        for widget, key in self._texts:
            widget.setText(self._tr.t(key))
        for widget, key in self._tips:           # подсказка есть не у каждого пункта
            tip = self._tr.t(key)
            widget.setToolTip("" if tip == key else tip)
        self._sync_appearance_controls()
        self._accent_choice.setAccessibleName(self._tr.t("settings.accent"))
        for index, accent in enumerate(ACCENT_PRESETS):
            self._accent_choice.setItemText(index, self._tr.t(f"settings.accent.{accent}"))
        self._theme_choice.setAccessibleName(self._tr.t("settings.theme"))
        for index in range(self._theme_choice.count()):
            mode = self._theme_choice.itemData(index)
            self._theme_choice.setItemText(index, self._tr.t(f"settings.theme.{mode}"))
        self._season_choice.setAccessibleName(self._tr.t("settings.season"))
        for index in range(self._season_choice.count()):
            season = self._season_choice.itemData(index)
            self._season_choice.setItemText(index, self._tr.t(f"settings.season.{season}"))
        search_label = self._tr.t("settings.search")
        self._search.setPlaceholderText(search_label)
        self._search.setAccessibleName(search_label)
        self._filter_cards()
