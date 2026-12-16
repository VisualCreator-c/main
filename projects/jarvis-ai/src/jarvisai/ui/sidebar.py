"""Боковая панель: четыре раздела (Jarvis — единое рабочее пространство, ИИ-чат, настройки, подписка), сворачивание до иконок, карточка Pro (только во Free)."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QPainter, QPalette, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from jarvisai.ui import theme
from jarvisai.ui.icons import icon_pixmap
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import ALIGN_LEFT_VCENTER, IconButton, ui_font

EXPANDED_W = 228
COLLAPSED_W = 76


class NavButton(QPushButton):
    hovered = Signal()

    def __init__(self, icon_name: str, tooltip_key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon = icon_name
        self._title = ""
        self._sub = ""
        self._collapsed = False
        self._hover = False
        self.custom_accent: QColor | None = None
        self._hover_t = 0.0                       # 0..1: плавное появление подсветки при наведении
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(180)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fade.valueChanged.connect(self._on_fade)
        self.setCheckable(True)
        # Four navigation destinations must fit alongside the upgrade card in the minimum window.
        self.setFixedHeight(47)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_texts(self, title: str, sub: str) -> None:
        self._title, self._sub = title, sub
        self.setAccessibleName(title)
        self.setToolTip(title if self._collapsed else title + "\n" + sub)
        self.update()

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = collapsed
        self.setToolTip(self._title if collapsed else self._title + "\n" + self._sub)
        self.update()

    def _on_fade(self, value) -> None:
        self._hover_t = float(value)
        self.update()

    def _fade_to(self, target: float) -> None:
        self._fade.stop()
        self._fade.setStartValue(self._hover_t)
        self._fade.setEndValue(target)
        self._fade.start()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.hovered.emit()
        self._fade_to(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._fade_to(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(3, 3, self.width() - 6, self.height() - 6)
        on = self.isChecked()
        h = max(self._hover_t, 1.0 if self.hasFocus() else 0.0)
        if on or h > 0.01:
            accent = QColor(self.custom_accent) if self.custom_accent else QColor(*theme.BLUE_BRIGHT)
            accent.setAlpha(52 if on else int(30 * h))
            p.setBrush(accent)
            if self.hasFocus():
                p.setPen(QPen(self.palette().color(QPalette.ColorRole.Link), 1))
            else:
                p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(r, 9, 9)
        if on:                                    # светлая «планка» слева у текущего раздела
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.palette().color(QPalette.ColorRole.Link))
            p.drawRoundedRect(QRectF(r.left() + 1.5, r.center().y() - 10, 3, 20), 1.75, 1.75)
        icon_size = 24
        ix = r.center().x() - icon_size / 2 if self._collapsed else r.left() + 18
        p.drawPixmap(int(ix), int(r.center().y() - icon_size / 2),
                     icon_pixmap(self._icon, icon_size, self.palette().color(QPalette.ColorRole.WindowText if on else QPalette.ColorRole.Dark)))
        if not self._collapsed:
            left = r.left() + 18 + icon_size + 16
            width = int(r.right() - left - 10)
            p.setFont(ui_font(15, bold=on))
            p.setPen(self.palette().color(QPalette.ColorRole.WindowText))
            title = QFontMetrics(p.font()).elidedText(self._title, Qt.TextElideMode.ElideRight, width)
            p.drawText(QRectF(left, r.top(), width, r.height()), ALIGN_LEFT_VCENTER, title)
        p.end()


class ProCard(QFrame):
    upgrade_clicked = Signal()

    def __init__(self, tr: QtTranslator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self.setObjectName("proCard")
        self.set_opacity(theme.DEFAULT_PANEL_OPACITY)
        self._title = QLabel()
        self._title.setFont(ui_font(13, bold=True))
        self._title.setStyleSheet(f"color: {theme.text_color(theme.GOLD)};")
        self._btn = QPushButton()
        self._btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn.clicked.connect(self.upgrade_clicked)
        self._benefit = QLabel()
        self._benefit.setWordWrap(True)
        self._benefit.setStyleSheet("color: palette(dark);")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(6)
        lay.addWidget(self._title)
        lay.addWidget(self._benefit)
        lay.addWidget(self._btn)
        self.retranslate()

    def set_opacity(self, opacity: float) -> None:
        self.setStyleSheet(
            f"#proCard {{ background: {theme.panel_color('Button', theme.panel_alpha(0.7, opacity))};"
            " border: none; border-radius: 12px; }")

    def retranslate(self) -> None:
        self._title.setText("JarvisAI PRO")
        self._benefit.setText(self._tr.t("sidebar.pro_benefit"))
        self._btn.setText(self._tr.t("sidebar.explore_pro"))


class Sidebar(QFrame):
    page_requested = Signal(int)
    pro_requested = Signal()
    collapse_finished = Signal()
    collapse_toggled = Signal(bool)     # True — панель свёрнута (для звука)
    hovered = Signal()

    def __init__(self, tr: QtTranslator, show_pro: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr = tr
        self._collapsed = False
        self.setObjectName("sidebar")
        self.set_opacity(theme.DEFAULT_PANEL_OPACITY)
        self.setFixedWidth(EXPANDED_W)
        self._buttons = [NavButton("home", "nav.home"), NavButton("chat", "nav.ai_chat"),
                         NavButton("gear", "nav.settings"), NavButton("crown", "nav.subscription"),
                         NavButton("terminal", "workspace.automation")]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 14, 12, 12)
        lay.setSpacing(8)
        for i, b in enumerate(self._buttons):
            b.clicked.connect(lambda _=False, idx=i: self._select(idx))
            b.hovered.connect(self.hovered)
        for idx in (0, 1, 4, 2):
            lay.addWidget(self._buttons[idx])
        lay.addStretch(1)
        self._pro = ProCard(tr)
        self._pro.upgrade_clicked.connect(self.pro_requested)
        self._pro.setVisible(show_pro)
        self._pro_mini = IconButton("crown", theme.GOLD, 28)
        self._pro_mini.clicked.connect(self.pro_requested)
        self._pro_mini.setVisible(False)
        self._show_pro = show_pro
        lay.addWidget(self._pro)
        lay.addWidget(self._pro_mini, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self._buttons[3])
        self._collapse_btn = QPushButton()
        self._collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._collapse_btn.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._collapse_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; text-align: left; padding: 8px 10px;"
            " border-radius: 10px; }"
            f"QPushButton:hover {{ background: {theme.css_rgba(theme.CYAN, 0.15)}; }}")
        self._collapse_btn.clicked.connect(self.toggle_collapsed)
        lay.addWidget(self._collapse_btn)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(280)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(lambda v: self.setFixedWidth(int(v)))
        self._anim.finished.connect(self.collapse_finished)
        self._buttons[0].setChecked(True)
        self.retranslate()

    def set_custom_accent(self, code: str | None) -> None:
        accent = QColor(code) if code else None
        for button in self._buttons:
            if button.custom_accent != accent:
                button.custom_accent = accent
                button.update()

    def set_opacity(self, opacity: float) -> None:
        self.setStyleSheet(
            f"#sidebar {{ background: {theme.panel_color('Window', theme.panel_alpha(0.55, opacity))};"
            f" border: 1px solid {theme.css_rgba(theme.CYAN, 0.07 + 0.13 * min(1.0, opacity / 0.6))};"
            f" border-radius: 14px; }}")
        pro = getattr(self, "_pro", None)
        if pro is not None:
            pro.set_opacity(opacity)

    def set_upgrade_visible(self, visible: bool) -> None:
        """Show the upgrade card only while the account is on the Free plan."""
        self._show_pro = bool(visible)
        self._pro.setVisible(self._show_pro and not self._collapsed)
        self._pro_mini.setVisible(self._show_pro and self._collapsed)

    def set_active_page(self, idx: int) -> None:
        for i, button in enumerate(self._buttons):
            button.setChecked(i == idx)

    def _select(self, idx: int) -> None:
        self.set_active_page(idx)
        self.page_requested.emit(idx)

    def select_page(self, idx: int) -> None:
        self._select(idx)

    def toggle_collapsed(self) -> None:
        self._collapsed = not self._collapsed
        for b in self._buttons:
            b.set_collapsed(self._collapsed)
        self._pro.setVisible(self._show_pro and not self._collapsed)
        self._pro_mini.setVisible(self._show_pro and self._collapsed)
        self._anim.stop()
        self._anim.setStartValue(self.width())
        self._anim.setEndValue(COLLAPSED_W if self._collapsed else EXPANDED_W)
        self._anim.start()
        self.retranslate()
        self.collapse_toggled.emit(self._collapsed)

    def retranslate(self) -> None:
        t = self._tr.t
        keys = [("nav.home", "nav.home.sub"),
                ("nav.ai_chat", "nav.ai_chat.sub"), ("nav.settings", "nav.settings.sub"),
                ("nav.subscription", "nav.subscription.sub"), ("workspace.automation", "nav.automation.sub")]
        for b, (k, ks) in zip(self._buttons, keys):
            b.set_texts(t(k), t(ks))
        self._pro.retranslate()
        self._pro_mini.setToolTip(t("pro.title"))
        label = t("nav.expand") if self._collapsed else t("nav.collapse")
        self._collapse_btn.setText("" if self._collapsed else "   " + label)
        self._collapse_btn.setToolTip(label)
        self._collapse_btn.setIcon(QIcon(icon_pixmap(
            "chevron_right" if self._collapsed else "chevron_left", 20, QColor(*theme.ICON_BLUE))))
        self._collapse_btn.setIconSize(QSize(20, 20))
