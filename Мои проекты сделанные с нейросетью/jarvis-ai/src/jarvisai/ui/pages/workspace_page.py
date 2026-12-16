"""Единое рабочее пространство Jarvis: голосовая колонка + чат команд.

Широкий экран: правый чат плавно сворачивается/разворачивается без пересоздания
JarvisChatPage; голосовая область занимает освобождённое пространство.
Узкий экран: существующий переключатель «Голос | Чат»; состояние раскрытия
широкого режима сохраняется независимо от активной узкой вкладки.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, QRect, QTimer, Qt, Signal, QVariantAnimation
from PySide6.QtGui import QCursor, QPainter
from PySide6.QtWidgets import (QLayout, QBoxLayout, QFrame, QHBoxLayout, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)

from jarvisai.ui import theme
from jarvisai.ui.icons import make_icon
from jarvisai.ui.pages.home import HomePage
from jarvisai.ui.pages.jarvis_chat_page import JarvisChatPage
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import ui_font

WIDE_MIN = 900
HUB_MIN, HUB_MAX = 400, 480
QT_WIDGET_MAX = 16777215
CHAT_ANIMATION_MS = 320
CHAT_TOGGLE_WIDTH = 32


def layout_mode(width: int) -> str:
    """'wide' — две колонки, 'narrow' — одна колонка с переключателем."""
    return "wide" if width >= WIDE_MIN else "narrow"


def hub_width(total_width: int) -> int:
    return max(HUB_MIN, min(HUB_MAX, int(total_width * 0.40)))


class _ChatChevron(QPushButton):
    """Draw only the chevron and keep the hit area fixed during hover."""

    ICON_SIZE = 24
    HOVER_SCALE = 1.18

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.animations_enabled = True
        self._scale = 1.0
        self._hovered = False
        self._hover = QVariantAnimation(self)
        self._hover.setDuration(150)
        self._hover.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover.valueChanged.connect(self._set_scale)
        self.setObjectName("workspaceChatToggle")
        self.setFixedSize(CHAT_TOGGLE_WIDTH, 52)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setCheckable(True)
        self.setShortcut("Ctrl+Shift+C")
        self.toggled.connect(self._refresh_icon)
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        icon = "chevron_right" if self.isChecked() else "chevron_left"
        self.setIcon(make_icon(icon, self.palette().windowText().color(), self.ICON_SIZE))

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._refresh_icon()

    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        self._animate_hover(True)

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        self._animate_hover(False)

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        # The arrow can slide out from under a stationary pointer with the chat.
        if self.isVisible() and self._hovered:
            self._animate_hover(self.rect().contains(self.mapFromGlobal(QCursor.pos())))

    def _animate_hover(self, hovered: bool) -> None:
        if hovered == self._hovered:
            return
        self._hovered = hovered
        target = self.HOVER_SCALE if hovered else 1.0
        self._hover.stop()
        if self.animations_enabled:
            self._hover.setStartValue(self._scale)
            self._hover.setEndValue(target)
            self._hover.start()
        else:
            self._set_scale(target)

    def _set_scale(self, scale: float) -> None:
        self._scale = scale
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.translate(self.width() / 2, self.height() / 2)
        scale = max(1.10, self._scale) if self.hasFocus() else self._scale
        if self.isDown():
            scale *= 0.94
        painter.scale(scale, scale)
        size = self.ICON_SIZE
        self.icon().paint(painter, QRect(-size // 2, -size // 2, size, size))
        painter.end()


class WorkspacePage(QWidget):
    tab_changed = Signal(str)          # "voice" | "chat" — для узкого режима
    chat_visibility_changed = Signal(bool)   # True = раскрыт на широком экране

    def __init__(self, home: HomePage, chat: JarvisChatPage, tr: QtTranslator,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self.home, self.chat = home, chat
        self._mode = ""
        self._tab = "voice"
        self._chat_expanded = False
        self._chat_animating = False
        self._chat_scroll = None

        self.chat_toggle = _ChatChevron(self)
        self.chat_toggle.clicked.connect(self.toggle_chat)

        self.switch_bar = QFrame(self)
        self.switch_bar.setObjectName("workspaceSwitch")
        self.switch_bar.setStyleSheet(
            f"QFrame#workspaceSwitch {{ background: palette(midlight);"
            f" border: 1px solid {theme.css_rgba(theme.CYAN, 0.28)}; border-radius: 14px; }}")
        bar = QHBoxLayout(self.switch_bar)
        bar.setContentsMargins(6, 6, 6, 6)
        bar.setSpacing(6)
        self._tab_buttons: dict[str, QPushButton] = {}
        for key in ("voice", "chat"):
            b = QPushButton()
            b.setCheckable(True)
            b.setFont(ui_font(14, bold=True))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            b.setMinimumHeight(34)
            b.clicked.connect(lambda _=False, k=key: self.set_tab(k))
            bar.addWidget(b, 1)
            self._tab_buttons[key] = b
        self._style_tabs()

        # Ограничиваем ширину контейнера, а НЕ самого чата: история, черновик,
        # скролл и обработчики сигналов остаются в том же объекте JarvisChatPage.
        self._chat_panel = QWidget(self)
        self._chat_panel.setObjectName("workspaceChatPanel")
        self._chat_panel.setMinimumWidth(0)
        self._chat_panel.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        panel_layout = QVBoxLayout(self._chat_panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)
        # Keep the transcript at its final width while the parent clips it.
        panel_layout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        panel_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        panel_layout.addWidget(chat)

        self._body = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(0)
        self._body.addWidget(home, 4)
        # The arrow follows the panel's left edge as its width animates to or from zero.
        self._body.addWidget(self.chat_toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        self._body.addWidget(self._chat_panel, 6)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        root.addWidget(self.switch_bar)
        root.addLayout(self._body, 1)

        # Один переиспользуемый Qt animator; не создаём таймеров на каждый клик.
        self._chat_animation = QPropertyAnimation(self._chat_panel, b"maximumWidth", self)
        self._chat_animation.setDuration(CHAT_ANIMATION_MS)
        self._chat_animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._chat_animation.valueChanged.connect(self._on_chat_width)
        self._chat_animation.finished.connect(self._finish_chat_animation)
        self._apply_mode("wide")
        self.retranslate()

    @property
    def animations_enabled(self) -> bool:
        return self.chat_toggle.animations_enabled

    @animations_enabled.setter
    def animations_enabled(self, enabled: bool) -> None:
        self.chat_toggle.animations_enabled = enabled

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def tab(self) -> str:
        return self._tab

    @property
    def chat_expanded(self) -> bool:
        """Сохранённое предпочтение для широкого режима (не зависит от узкой вкладки)."""
        return self._chat_expanded

    def set_tab(self, tab: str) -> None:
        if tab not in self._tab_buttons:
            return
        changed = tab != self._tab
        self._tab = tab
        self._sync_visibility()
        if tab == "chat" and self._mode == "narrow":
            self.chat.focus_input()
        if changed:
            self.tab_changed.emit(tab)

    def show_chat(self) -> None:
        if self._mode == "wide":
            self.set_chat_expanded(True)
        self.set_tab("chat")

    def show_voice(self) -> None:
        self.set_tab("voice")

    def toggle_chat(self) -> None:
        """Показывает/скрывает правый чат, не затрагивая его содержимое."""
        if self._mode == "narrow":
            self.set_tab("voice" if self._tab == "chat" else "chat")
        else:
            self.set_chat_expanded(not self._chat_expanded)

    def set_chat_expanded(self, expanded: bool, *, animate: bool = True) -> None:
        expanded = bool(expanded)
        if expanded == self._chat_expanded:
            return
        if self._chat_animating:
            start_width = self._chat_panel.maximumWidth()
            self._chat_animation.stop()
            self._chat_animating = False
        else:
            start_width = self._chat_panel.width() if self._chat_expanded else 0

        if not expanded:
            self._chat_scroll = self.chat.scroll_position()
        self._chat_expanded = expanded
        self._update_toggle()
        self.chat_visibility_changed.emit(expanded)

        if self._mode != "wide":
            # В узком режиме вкладки работают независимо. Смена размера вернёт
            # пользовательское предпочтение для широкого режима.
            return

        self.home.setMaximumWidth(QT_WIDGET_MAX)
        self.home.set_compact(True)
        self._chat_panel.setMinimumWidth(0)
        if expanded:
            self._chat_panel.setMaximumWidth(0 if not start_width else start_width)
            self._chat_panel.show()
        body_width = self._body_width()
        full_width = max(1, body_width - hub_width(body_width))
        target = full_width if expanded else 0
        start_width = max(0, min(int(start_width), QT_WIDGET_MAX))

        if not animate or not self.animations_enabled or not self.isVisible():
            self._finish_chat_animation()
            return
        self.chat.setFixedWidth(full_width)
        self._chat_panel.setFixedWidth(start_width)
        distance = abs(target - start_width)
        self._chat_animation.setDuration(max(120, int(CHAT_ANIMATION_MS * min(1, distance / full_width))))
        self._chat_animation.setStartValue(start_width)
        self._chat_animation.setEndValue(target)
        self._chat_animating = True
        self._chat_animation.start()

    def _body_width(self) -> int:
        return max(0, self.width() - CHAT_TOGGLE_WIDTH)

    def _on_chat_width(self, value) -> None:
        self._chat_panel.setMinimumWidth(int(value))

    def _release_chat_width(self) -> None:
        self.chat.setMinimumWidth(0)
        self.chat.setMaximumWidth(QT_WIDGET_MAX)
        self._chat_panel.setMinimumWidth(0)

    def _finish_chat_animation(self) -> None:
        """Убирает ограничения после анимации, чтобы обычный resize работал без обрезания."""
        self._chat_animating = False
        self._release_chat_width()
        if self._mode != "wide":
            return
        if self._chat_expanded:
            self.home.set_compact(True)
            self.home.setMinimumWidth(HUB_MIN)
            self.home.setMaximumWidth(hub_width(self._body_width()))
            self._chat_panel.setMaximumWidth(QT_WIDGET_MAX)
            self._chat_panel.show()
            if self._chat_scroll is not None:
                scroll = self._chat_scroll
                self._chat_scroll = None
                QTimer.singleShot(0, lambda: self.chat.restore_scroll_position(scroll))
        else:
            self._chat_panel.setMaximumWidth(0)
            self._chat_panel.hide()
            self.home.set_compact(True)
            self.home.setMinimumWidth(0)
            self.home.setMaximumWidth(QT_WIDGET_MAX)

    def _update_toggle(self) -> None:
        opened = self._tab == "chat" if self._mode == "narrow" else self._chat_expanded
        label = self._tr.t("workspace.chat.hide" if opened else "workspace.chat.show")
        self.chat_toggle.setChecked(opened)
        self.chat_toggle.setToolTip(label + " · Ctrl+Shift+C")
        self.chat_toggle.setAccessibleName(label)

    def _style_tabs(self) -> None:
        for key, b in self._tab_buttons.items():
            on = key == self._tab
            b.setChecked(on)
            b.setStyleSheet(
                f"QPushButton {{ color: {theme.text_color(theme.WHITE if on else theme.CYAN_LIGHT)};"
                f" background: {theme.css_rgba(theme.BLUE if on else theme.NAVY, 0.55 if on else 0.0)};"
                f" border: 1px solid {theme.css_rgba(theme.CYAN, 0.7 if on else 0.0)}; border-radius: 10px; }}"
                f"QPushButton:hover {{ background: {theme.css_rgba(theme.BLUE, 0.32)}; }}")

    def _apply_mode(self, mode: str) -> None:
        if self._chat_animating:
            self._chat_animation.stop()
            self._chat_animating = False
        self._release_chat_width()
        self._mode = mode
        wide = mode == "wide"
        self._body.setDirection(QBoxLayout.Direction.LeftToRight)
        self.switch_bar.setVisible(not wide)
        self.home.set_compact(True)
        self.chat.set_compact(wide)
        self.home.setMinimumWidth(HUB_MIN if wide and self._chat_expanded else 0)
        self.home.setMaximumWidth(hub_width(self._body_width()) if wide and self._chat_expanded
                                  else QT_WIDGET_MAX)
        self._chat_panel.setMaximumWidth(QT_WIDGET_MAX if not wide or self._chat_expanded else 0)
        self._sync_visibility()

    def _sync_visibility(self) -> None:
        wide = self._mode == "wide"
        self.home.setVisible(wide or self._tab == "voice")
        self._chat_panel.setVisible((wide and self._chat_expanded) or (not wide and self._tab == "chat"))
        self._style_tabs()
        self._update_toggle()

    def resizeEvent(self, event) -> None:  # noqa: N802
        mode = layout_mode(self.width())
        if self._chat_animating:
            # A resize invalidates the target width. Settle before relayout.
            self._chat_animation.stop()
            self._finish_chat_animation()
        if mode != self._mode:
            self._apply_mode(mode)
        elif mode == "wide" and not self._chat_animating and self._chat_expanded:
            self.home.setMaximumWidth(hub_width(self._body_width()))
        super().resizeEvent(event)

    def retranslate(self) -> None:
        t = self._tr.t
        self._tab_buttons["voice"].setText(t("workspace.tab.voice"))
        self._tab_buttons["chat"].setText(t("workspace.tab.chat"))
        self._update_toggle()
