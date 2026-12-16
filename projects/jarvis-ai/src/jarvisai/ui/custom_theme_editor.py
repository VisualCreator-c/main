"""Edit, preview and apply appearance profiles without changing live settings until saved."""
from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)

from jarvisai.settings.custom_themes import DIRECTIONS, CustomTheme, CustomThemes
from jarvisai.ui import theme
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.theme_color_dialog import ExpandableDialog, ThemeColorDialog
from jarvisai.ui.widgets import ScrollSafeComboBox, ui_font


def _swatch(code: str) -> QIcon:
    pixmap = QPixmap(18, 18)
    pixmap.fill(QColor(code))
    return QIcon(pixmap)


class _Preview(QWidget):
    def __init__(self, mode: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._mode = mode
        self.profile: CustomTheme | None = None
        self.setMinimumHeight(128)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self.profile is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.background_brush(
            self.profile.colors, self.profile.direction, self.width(), self.height(), self._mode,
        ))
        painter.drawRoundedRect(self.rect(), 9, 9)
        painter.setBrush(QColor(self.profile.accent))
        painter.drawRoundedRect(15, self.height() - 27, 36, 12, 4, 4)


class CustomThemeEditor(ExpandableDialog):
    ui_clicked = Signal()

    def __init__(self, saved: CustomThemes, mode: str, tr: QtTranslator, parent: QWidget) -> None:
        super().__init__(parent, tr)
        self._tr = tr
        self._themes = dict(saved.themes)
        self._active = saved.active
        self.setWindowTitle(self._text("title"))
        self.setMinimumSize(590, 480)
        if screen := self.screen():
            available = screen.availableGeometry()
            self.resize(min(820, available.width() - 48), min(650, available.height() - 72))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel(self._text("title"))
        title.setFont(ui_font(20, bold=True))
        header = QHBoxLayout()
        header.addWidget(title, 1)
        header.addWidget(self.fullscreen_button)
        layout.addLayout(header)
        self._profiles = ScrollSafeComboBox()
        self._profiles.setAccessibleName(self._text("select"))
        self._new = self._button("new", self._create)
        self._delete = self._button("delete", self._remove_profile)
        profiles = QHBoxLayout()
        profiles.addWidget(self._profiles, 1)
        profiles.addWidget(self._new)
        profiles.addWidget(self._delete)
        layout.addLayout(profiles)
        self._hint = QLabel(self._text("standard_note"))
        self._hint.setWordWrap(True)
        layout.addWidget(self._hint)

        self._editor = QWidget(self)
        editor = QVBoxLayout(self._editor)
        editor.setContentsMargins(0, 0, 0, 0)
        editor.setSpacing(10)
        fields = QFormLayout()
        self._name = QLineEdit()
        self._name.setMaxLength(80)
        self._name.textEdited.connect(self._rename)
        self._accent = self._button("accent", self._edit_accent)
        self._accent.setAccessibleName(self._text("accent"))
        self._direction = ScrollSafeComboBox()
        for direction in DIRECTIONS:
            self._direction.addItem(self._text(direction), direction)
        self._direction.currentIndexChanged.connect(self._change_direction)
        fields.addRow(self._text("name"), self._name)
        fields.addRow(self._text("accent"), self._accent)
        fields.addRow(self._text("direction"), self._direction)
        editor.addLayout(fields)
        self._preview = _Preview(mode, self._editor)
        self._preview.setAccessibleName(self._text("preview"))
        editor.addWidget(self._preview, 1)

        colors_label = QLabel(self._text("colors"))
        colors_label.setFont(ui_font(14, bold=True))
        editor.addWidget(colors_label)
        stops = QHBoxLayout()
        self._colors = QListWidget()
        self._colors.setAccessibleName(self._text("colors"))
        self._colors.setMinimumHeight(108)
        self._colors.setUniformItemSizes(True)
        self._colors.setStyleSheet(
            "QListWidget { border: 1px solid palette(mid); border-radius: 8px; background: palette(base); }"
            "QListWidget::item { padding: 5px 7px; }"
        )
        self._colors.currentRowChanged.connect(self._sync_color_buttons)
        self._colors.itemDoubleClicked.connect(lambda _item: self._edit_color())
        stops.addWidget(self._colors, 1)
        actions = QVBoxLayout()
        self._add_color_button = self._button("add_color", self._add_color)
        self._edit_color_button = self._button("edit_color", self._edit_color)
        self._remove_color_button = self._button("remove_color", self._remove_color)
        self._up = self._button("up", lambda: self._move(-1))
        self._down = self._button("down", lambda: self._move(1))
        for button in (self._add_color_button, self._edit_color_button, self._remove_color_button):
            actions.addWidget(button)
        order = QHBoxLayout()
        order.addWidget(self._up)
        order.addWidget(self._down)
        actions.addLayout(order)
        actions.addStretch()
        stops.addLayout(actions)
        editor.addLayout(stops, 1)
        layout.addWidget(self._editor, 1)

        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(self._button("cancel", self.reject))
        self._apply = self._button("apply", self.accept)
        self._apply.setObjectName("primary")
        footer.addWidget(self._apply)
        layout.addLayout(footer)

        self._profiles.currentIndexChanged.connect(self._select)
        self._reload_profiles()

    @property
    def selection(self) -> CustomThemes:
        return CustomThemes(self._active, dict(self._themes))

    def _text(self, key: str) -> str:
        return self._tr.t("settings.custom_theme." + key)

    def _button(self, key: str, action) -> QPushButton:
        button = QPushButton(self._text(key))
        button.setAutoDefault(False)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.pressed.connect(self.ui_clicked)
        button.clicked.connect(action)
        return button

    def _reload_profiles(self) -> None:
        self._profiles.blockSignals(True)
        self._profiles.clear()
        self._profiles.addItem(self._text("standard"), "")
        for key, profile in self._themes.items():
            self._profiles.addItem(profile.name, key)
        self._profiles.setCurrentIndex(max(0, self._profiles.findData(self._active)))
        self._profiles.blockSignals(False)
        self._select()

    def _select(self) -> None:
        self._active = self._profiles.currentData() or ""
        profile = self._themes.get(self._active)
        self._editor.setVisible(profile is not None)
        self._hint.setVisible(profile is None)
        self._delete.setEnabled(profile is not None)
        self._apply.setEnabled(profile is None or bool(profile.name))
        if profile is not None:
            self._name.setText(profile.name)
            self._direction.blockSignals(True)
            self._direction.setCurrentIndex(self._direction.findData(profile.direction))
            self._direction.blockSignals(False)
            self._show_profile()
            self._fill_colors()

    def _create(self) -> None:
        stem = self._text("default_name")
        names = {profile.name.casefold() for profile in self._themes.values()}
        name = stem
        number = 2
        while name.casefold() in names:
            name = f"{stem} {number}"
            number += 1
        self._active = uuid4().hex
        self._themes[self._active] = CustomTheme(name, "#2796FF", ("#11151C", "#18304C"), "vertical")
        self._reload_profiles()
        self._name.setFocus()
        self._name.selectAll()

    def _remove_profile(self) -> None:
        del self._themes[self._active]
        self._active = ""
        self._reload_profiles()

    def _rename(self, text: str) -> None:
        name = text.strip()
        if name:
            self._update(name=name)
            self._profiles.setItemText(self._profiles.currentIndex(), name)
        self._apply.setEnabled(bool(name))

    def _change_direction(self) -> None:
        self._update(direction=self._direction.currentData())

    def _update(self, **fields) -> None:
        self._themes[self._active] = replace(self._themes[self._active], **fields)
        self._show_profile()

    def _show_profile(self) -> None:
        profile = self._themes[self._active]
        self._accent.setText(profile.accent)
        self._accent.setIcon(_swatch(profile.accent))
        self._preview.profile = profile
        self._preview.update()

    def _pick_color(self, initial: str) -> str | None:
        dialog = ThemeColorDialog(initial, self._tr, self)
        return dialog.color if dialog.exec() == QDialog.DialogCode.Accepted else None

    def _edit_accent(self) -> None:
        if color := self._pick_color(self._themes[self._active].accent):
            self._update(accent=color)

    def _fill_colors(self, row: int = 0) -> None:
        self._colors.clear()
        for code in self._themes[self._active].colors:
            self._colors.addItem(QListWidgetItem(_swatch(code), code))
        self._colors.setCurrentRow(row)
        self._colors.scrollToItem(self._colors.currentItem())
        self._sync_color_buttons()

    def _sync_color_buttons(self) -> None:
        row = self._colors.currentRow()
        count = self._colors.count()
        self._edit_color_button.setEnabled(row >= 0)
        self._remove_color_button.setEnabled(row >= 0 and count > 1)
        self._up.setEnabled(row > 0)
        self._down.setEnabled(0 <= row < count - 1)

    def _add_color(self) -> None:
        colors = self._themes[self._active].colors
        if color := self._pick_color(colors[-1]):
            self._update(colors=(*colors, color))
            self._fill_colors(len(colors))

    def _edit_color(self) -> None:
        row = self._colors.currentRow()
        colors = list(self._themes[self._active].colors)
        if row >= 0 and (color := self._pick_color(colors[row])):
            colors[row] = color
            self._update(colors=tuple(colors))
            self._fill_colors(row)

    def _remove_color(self) -> None:
        row = self._colors.currentRow()
        colors = list(self._themes[self._active].colors)
        del colors[row]
        self._update(colors=tuple(colors))
        self._fill_colors(min(row, len(colors) - 1))

    def _move(self, step: int) -> None:
        row = self._colors.currentRow()
        target = row + step
        colors = list(self._themes[self._active].colors)
        colors[row], colors[target] = colors[target], colors[row]
        self._update(colors=tuple(colors))
        self._fill_colors(target)

    def accept(self) -> None:
        if self._apply.isEnabled():
            super().accept()
