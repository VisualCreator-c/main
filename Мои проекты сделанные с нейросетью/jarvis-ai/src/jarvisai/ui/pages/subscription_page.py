"""Текущий тариф, управление локальной лицензией и каталог тарифов JarvisAI."""
from __future__ import annotations

from typing import Callable
import sys
import json
import logging
from pathlib import Path
from jarvisai import build_flags

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QToolButton, QVBoxLayout, QWidget)

from jarvisai.chat.local_models import MODEL_CATALOG
from jarvisai.execution.engine import CODE_EXEC_TOOL_ID
from jarvisai.licensing.tiers import Tier
from jarvisai.subscription import presenter as pr
from jarvisai.subscription.service import Badge, Outcome, Snapshot, SubscriptionService
from jarvisai.ui import theme
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import ui_font

DIM = (140, 150, 165)
BADGE_COLOR = {
    Badge.FREE: theme.CYAN, Badge.ACTIVE: theme.CYAN_LIGHT, Badge.TRIAL: theme.CYAN_LIGHT,
    Badge.OFFLINE: theme.CYAN_LIGHT, Badge.TEST: theme.GOLD, Badge.GRACE: theme.GOLD,
    Badge.PAST_DUE: theme.GOLD, Badge.CANCELLED: theme.GOLD, Badge.EXPIRED: theme.ALERT,
    Badge.REVOKED: theme.ALERT, Badge.ERROR: theme.ALERT,
}
TIER_ACCENT = {Tier.FREE: theme.CYAN, Tier.PRO: theme.BLUE_BRIGHT, Tier.MAX: theme.GOLD}


def _qt_confirm(parent: QWidget | None, title: str, body: str, yes: str, no: str) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(title)
    box.setText(body)
    ok_btn = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
    cancel_btn = box.addButton(no, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel_btn)         # по умолчанию — безопасный вариант
    box.setEscapeButton(cancel_btn)
    box.exec()
    return box.clickedButton() is ok_btn


class _Panel(QFrame):
    """Панель в стиле JarvisAI: тёмно-синяя заливка, тонкая голубая рамка."""

    def __init__(self, accent: tuple[int, int, int] = theme.CYAN, strong: bool = False,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("subPanel")
        a = 0.75 if strong else 0.3
        self.setStyleSheet(
            f"#subPanel {{ background: palette(midlight);"
            f" border: 1px solid {theme.css_rgba(accent, a * 0.65)}; border-radius: 12px; }}")


def _label(text: str = "", px: int = 14, bold: bool = False, color: tuple[int, int, int] | None = None,
           wrap: bool = True) -> QLabel:
    lab = QLabel(text)
    lab.setTextFormat(Qt.TextFormat.PlainText)
    lab.setFont(ui_font(px, bold=bold))
    lab.setWordWrap(wrap)
    if color is not None:
        lab.setStyleSheet(f"color: {theme.text_color(color)};")
    return lab


def _style_chip(chip: QLabel, color: tuple[int, int, int]) -> None:
    """Значок статуса: цвет + текст (цвет не единственный носитель смысла)."""
    chip.setFont(ui_font(12, bold=True))
    chip.setStyleSheet(
        f"color: {theme.text_color(color)}; background: {theme.css_rgba(color, 0.14)};"
        f" border: 1px solid {theme.css_rgba(color, 0.28)}; border-radius: 10px; padding: 2px 10px;")
    chip.setAlignment(Qt.AlignmentFlag.AlignCenter)


class SubscriptionPage(QWidget):
    ui_clicked = Signal()
    plan_changed = Signal(object)          # Tier — действующий план изменился (активация/деактивация/срок)
    checkout_requested = Signal(object)    # Tier — только при настоящем провайдере и подключённом обработчике

    def __init__(self, tr: QtTranslator, service: SubscriptionService, *,
                 confirm: Callable[[str, str], bool] | None = None,
                 clipboard_text: Callable[[], str] | None = None,
                 on_checkout: Callable[[Tier], None] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tr, self._svc = tr, service
        self._confirm_fn = confirm
        self._clipboard_fn = clipboard_text or (lambda: QApplication.clipboard().text())
        self._on_checkout = on_checkout
        self._snap: Snapshot | None = None
        self._last_plan: Tier | None = None
        self._busy = False
        self._last_outcome: Outcome | None = None
        self._cards: list[QWidget] = []
        self._card_cols = 0
        self.card_widgets: dict[Tier, QFrame] = {}
        self.checkout_buttons: list[tuple[Tier, QPushButton]] = []     # пусто, пока нет настоящего провайдера

        inner = QWidget()
        inner.setObjectName("subInner")
        inner.setStyleSheet("#subInner { background: transparent; }")
        col = QVBoxLayout(inner)
        col.setContentsMargins(24, 20, 24, 24)
        col.setSpacing(16)

        self._title = _label(px=28, bold=True, wrap=False)
        col.addWidget(self._title)

        # --- ошибка чтения статуса (скрыта, пока всё хорошо)
        self._error_panel = _Panel(theme.ALERT)
        el = QVBoxLayout(self._error_panel)
        el.setContentsMargins(18, 14, 18, 14)
        self._error_title = _label(px=15, bold=True, color=theme.ALERT)
        self._error_body = _label(px=13)
        self._error_retry = QPushButton()
        self._error_retry.setCursor(Qt.CursorShape.PointingHandCursor)
        self._error_retry.clicked.connect(self.refresh)
        for w in (self._error_title, self._error_body):
            el.addWidget(w)
        el.addWidget(self._error_retry, 0, Qt.AlignmentFlag.AlignLeft)
        self._error_panel.setVisible(False)
        col.addWidget(self._error_panel)

        # --- текущий план
        self._current_panel = _Panel(theme.CYAN, strong=True)
        cl = QVBoxLayout(self._current_panel)
        cl.setContentsMargins(22, 14, 22, 14)
        cl.setSpacing(5)
        self._cur_heading = _label(px=13, color=theme.CYAN_LIGHT, wrap=False)
        head = QHBoxLayout()
        self._cur_plan = _label(px=27, bold=True, wrap=False)
        head.addWidget(self._cur_plan)
        self._cur_badge = _label(px=12, bold=True, wrap=False)
        head.addWidget(self._cur_badge)
        head.addStretch(1)
        cl.addWidget(self._cur_heading)
        cl.addLayout(head)
        self._cur_remaining = _label(px=21, bold=True)
        self._cur_remaining.setObjectName("subscriptionRemaining")
        self._cur_deadline = _label(px=13, color=theme.CYAN_LIGHT)
        self._cur_activation = _label()
        self._cur_offline = _label(px=13, color=theme.CYAN_LIGHT)
        for label in (self._cur_remaining, self._cur_deadline, self._cur_activation, self._cur_offline):
            cl.addWidget(label)
        col.addWidget(self._current_panel)

        # --- лицензия
        self._lic_panel = _Panel(theme.CYAN)
        ll = QVBoxLayout(self._lic_panel)
        ll.setContentsMargins(22, 18, 22, 18)
        ll.setSpacing(10)
        self._lic_title = _label(px=20, bold=True, wrap=False)
        self._keys_notice = _label(px=13, color=theme.GOLD)
        self._token_label = _label(px=13, color=theme.CYAN_LIGHT)
        self._token = QPlainTextEdit()
        self._token.setFont(ui_font(13))
        self._token.setFixedHeight(64)
        self._token.setTabChangesFocus(True)         # Tab переводит фокус дальше, а не вставляет табуляцию
        self._token_label.setBuddy(self._token)
        self._token.setStyleSheet(
            f"QPlainTextEdit {{ background: palette(base);"
            f" border: 1px solid {theme.css_rgba(theme.EDGE, 0.65)}; border-radius: 10px; padding: 6px; }}"
            f"QPlainTextEdit:focus {{ border: 1px solid {theme.css_rgba(theme.CYAN_LIGHT, 1)}; }}")
        self._paste_btn = QPushButton()
        self._activate_btn = QPushButton()
        self._activate_btn.setObjectName("primary")
        self._deactivate_btn = QPushButton()
        for b in (self._paste_btn, self._activate_btn, self._deactivate_btn):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            b.pressed.connect(self.ui_clicked)
        self._paste_btn.clicked.connect(self._on_paste)
        self._activate_btn.clicked.connect(self._on_activate)
        self._deactivate_btn.clicked.connect(self._on_deactivate)
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        btn_row.addWidget(self._paste_btn)
        btn_row.addWidget(self._activate_btn)
        self._result = _label(px=14)
        self._result.setAccessibleName("license result")
        self._result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._result.setVisible(False)
        for w in (self._lic_title, self._keys_notice, self._token_label, self._token):
            ll.addWidget(w)
        ll.addLayout(btn_row)
        ll.addWidget(self._result)
        ll.addWidget(self._deactivate_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self._plans_title = _label(px=20, bold=True)
        col.addWidget(self._plans_title)
        self._cards_host = QWidget()
        self._cards_grid = QGridLayout(self._cards_host)
        self._cards_grid.setContentsMargins(0, 0, 0, 0)
        self._cards_grid.setSpacing(12)
        col.addWidget(self._cards_host)
        self._payment_note = _label(px=13, color=theme.CYAN_LIGHT)
        col.addWidget(self._payment_note)
        col.addWidget(self._lic_panel)

        self._preview_title = _label(px=16, bold=True)
        self._preview_note = _label(px=13, color=theme.CYAN_LIGHT)
        self._preview_buttons = []
        if build_flags.BUILD_CHANNEL == "development" and not getattr(sys, "frozen", False):
            col.addWidget(self._preview_title)
            col.addWidget(self._preview_note)
            keys_path = Path(__file__).resolve().parents[2] / "licensing" / "ui_preview_keys.json"
            try:
                keys = json.loads(keys_path.read_text(encoding="utf-8"))
                if not isinstance(keys, dict):
                    raise ValueError("preview keys must be an object")
            except (OSError, ValueError) as exc:
                logging.getLogger(__name__).warning("Preview keys unavailable: %s", exc)
                keys = {}
            preview_tiers = tuple(Tier) if build_flags.SHOW_MAX_TIER else (Tier.FREE, Tier.PRO)
            preview_tokens = {tier: keys[tier.value] for tier in preview_tiers if tier is not Tier.FREE
                              and isinstance(keys.get(tier.value), str) and keys[tier.value].startswith("JARVIS1.")}
            for tier in (Tier.FREE, *preview_tokens) if preview_tokens else ():
                row = QHBoxLayout()
                row.addWidget(_label(tier.value.upper(), 14, bold=True))
                row.addStretch(1)
                button = QPushButton()
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.pressed.connect(self.ui_clicked)
                if tier is Tier.FREE:
                    button.clicked.connect(self._on_deactivate)
                else:
                    button.clicked.connect(lambda _=False, value=preview_tokens[tier]: self._fill_preview_key(value))
                self._preview_buttons.append((tier, button))
                row.addWidget(button)
                col.addLayout(row)

        # --- диагностика (свёрнута)
        self._diag_toggle = QToolButton()
        self._diag_toggle.setCheckable(True)
        self._diag_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self._diag_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._diag_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._diag_toggle.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._diag_toggle.setStyleSheet(
            f"QToolButton {{ background: transparent; border: none; color: {theme.text_color(theme.CYAN_LIGHT)};"
            " font-size: 14px; padding: 4px; }")
        self._diag_toggle.toggled.connect(self._on_diag_toggled)
        self._diag_hint = _label(px=12, color=DIM)
        self._diag_text = QPlainTextEdit()
        self._diag_text.setReadOnly(True)
        self._diag_text.setStyleSheet(self._token.styleSheet())
        self._diag_text.setFont(ui_font(12))
        self._diag_text.setFixedHeight(220)
        self._diag_text.setAccessibleName("technical details")
        self._diag_hint.setVisible(False)
        self._diag_text.setVisible(False)
        col.addWidget(self._diag_toggle, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(self._diag_hint)
        col.addWidget(self._diag_text)
        col.addStretch(1)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setWidget(inner)
        inner.setAutoFillBackground(False)
        self._scroll.viewport().setAutoFillBackground(False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._scroll)

        self.setTabOrder(self._token, self._paste_btn)
        self.setTabOrder(self._paste_btn, self._activate_btn)
        self.setTabOrder(self._activate_btn, self._deactivate_btn)
        self.setTabOrder(self._deactivate_btn, self._diag_toggle)

        self._access_timer = QTimer(self)
        self._access_timer.setInterval(30_000)
        self._access_timer.timeout.connect(self.refresh)
        self.refresh()

    # ------------------------------------------------------------------ публичное
    def retranslate(self) -> None:
        self._render()

    def set_service(self, service: SubscriptionService) -> None:
        self._svc = service
        self.refresh()

    @property
    def snapshot(self) -> Snapshot | None:
        return self._snap

    def refresh(self) -> None:
        """Перечитывает статус у LicenseManager (срок, отзыв) и перерисовывает страницу."""
        self._snap = self._svc.snapshot()
        self._render()
        plan = self._snap.plan
        previous, self._last_plan = self._last_plan, plan
        if previous is not None and plan != previous:
            self.plan_changed.emit(plan)

    # ------------------------------------------------------------------ события Qt
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()                      # вернулись на страницу — статус мог измениться (срок истёк)
        self._access_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._access_timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._layout_cards()

    # ------------------------------------------------------------------ отрисовка
    def _t(self, key: str) -> str:
        return self._tr.t(key)

    def _render(self) -> None:
        snap = self._snap
        if snap is None:
            return
        t = self._t
        self._title.setText(t("sub.title"))

        # ошибка чтения статуса: честно и без блокировок
        self._error_panel.setVisible(bool(snap.error))
        self._error_title.setText(t("sub.error.title"))
        self._error_body.setText(t("sub.error.body").format(detail=snap.error))
        self._error_retry.setText(t("sub.error.retry"))

        self._render_current(snap)
        self._render_license(snap)
        self._render_cards(snap)
        self._render_diag()
        self._preview_title.setText(t("sub.preview.title"))
        self._preview_note.setText(t("sub.preview.note" if self._preview_buttons else "sub.preview.empty"))
        for tier, button in self._preview_buttons:
            button.setText(t("sub.preview.free" if tier is Tier.FREE else "sub.preview.fill"))
            button.setAccessibleName(f"{tier.value.upper()}: {button.text()}")

    def _fill_preview_key(self, token: str) -> None:
        self._token.setPlainText(token)
        QApplication.clipboard().setText(token)
        self._scroll.ensureWidgetVisible(self._lic_panel)
        self._token.setFocus()

    def _render_current(self, snap: Snapshot) -> None:
        t = self._t
        txt = pr.PlanStatusText(snap, t)
        self._cur_heading.setText(t("sub.current.title"))
        self._cur_plan.setText(txt.plan)
        accent = TIER_ACCENT[snap.plan]
        self._cur_plan.setStyleSheet(f"color: {theme.text_color(accent)};")
        self._cur_badge.setText(txt.badge)
        _style_chip(self._cur_badge, BADGE_COLOR[txt.badge_kind])
        self._cur_badge.setVisible(snap.badge not in (Badge.FREE, Badge.EXPIRED))
        self._cur_activation.setText(t("sub.activation.none") if snap.badge is Badge.EXPIRED else txt.activation)
        self._cur_remaining.setText(txt.remaining)
        self._cur_remaining.setVisible(bool(txt.remaining))
        self._cur_deadline.setText(txt.deadline)
        self._cur_deadline.setVisible(bool(txt.deadline))
        self._cur_offline.setText(txt.offline)
        self._cur_offline.setVisible(snap.offline == "recheck_due")
        self._current_panel.setStyleSheet(
            f"#subPanel {{ background: palette(midlight);"
            f" border: 1px solid {theme.css_rgba(theme.EDGE, 0.50)}; border-left: 3px solid {theme.css_rgba(accent, 0.85)}; border-radius: 12px; }}")

    def _render_cards(self, snap: Snapshot) -> None:
        t = self._t
        self._plans_title.setText(t("sub.summary.plans"))
        checkout_enabled = pr.checkout_visible(snap.billing, self._on_checkout is not None)
        self._payment_note.setText(t("sub.summary.payment"))
        self._payment_note.setVisible(not checkout_enabled)
        for card in self._cards:
            card.hide()
            self._cards_grid.removeWidget(card)
            card.deleteLater()
        self._cards, self.card_widgets = [], {}
        self.checkout_buttons = []
        execution_plan = self._svc.entitlements.tool_min_plan(CODE_EXEC_TOOL_ID)
        for tier in (tuple(Tier) if build_flags.SHOW_MAX_TIER else (Tier.FREE, Tier.PRO)):
            current = tier is snap.plan
            accent = TIER_ACCENT[tier]
            frame = _Panel(accent, strong=current)
            lay = QVBoxLayout(frame)
            lay.setContentsMargins(20, 18, 20, 18)
            lay.setSpacing(10)
            title = pr.plan_label(tier, t)
            marker = QFrame(frame)
            marker.setFixedSize(30, 3)
            marker.setStyleSheet(f"background: {theme.css_rgba(accent, .9)}; border-radius: 1px;")
            lay.addWidget(marker)
            heading = QHBoxLayout()
            heading.addWidget(_label(title, 25, bold=True, wrap=False))
            heading.addStretch(1)
            if current:
                current_label = _label(t("sub.badge.current"), 12, bold=True, wrap=False)
                _style_chip(current_label, accent)
                heading.addWidget(current_label)
            lay.addLayout(heading)

            lay.addWidget(_label(t(f"sub.detail.{tier.value}"), 14, color=theme.MUTED))
            lay.addSpacing(5)
            count = 7 if tier is Tier.PRO else 3
            features = [t(f"sub.feature.{tier.value}.{number}") for number in range(1, count + 1)]
            if execution_plan is not None and tier.includes(execution_plan):
                features.append(t("sub.summary.run_code"))
            for feature in features:
                row = QHBoxLayout()
                row.setSpacing(8)
                mark = _label("+" if tier is Tier.PRO else "✓", 15, bold=True, color=accent, wrap=False)
                mark.setFixedWidth(16)
                mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
                row.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
                row.addWidget(_label(feature, 14), 1)
                lay.addLayout(row)

            lay.addStretch(1)
            if tier is Tier.MAX:
                model_box = QFrame(frame)
                model_box.setObjectName("planModels")
                model_box.setStyleSheet("QFrame#planModels { background: palette(alternate-base); border-radius: 8px; }")
                model_layout = QVBoxLayout(model_box)
                model_layout.setContentsMargins(10, 8, 10, 8)
                model_layout.setSpacing(4)
                models = ", ".join(spec.title for spec in MODEL_CATALOG if tier.includes(spec.min_plan))
                model_layout.addWidget(_label(t("sub.summary.models"), 12, color=theme.MUTED))
                model_layout.addWidget(_label(models or t("sub.current.none"), 13, bold=True))
                lay.addWidget(model_box)
            if checkout_enabled and tier.rank > snap.plan.rank:
                buy = QPushButton(t("sub.card.checkout").format(plan=title))
                buy.setObjectName("primary")
                buy.setCursor(Qt.CursorShape.PointingHandCursor)
                buy.clicked.connect(lambda _checked=False, chosen=tier: self._checkout(chosen))
                self.checkout_buttons.append((tier, buy))
                lay.addWidget(buy)
            self._cards.append(frame)
            self.card_widgets[tier] = frame
        self._card_cols = 0
        self._layout_cards()

    def _layout_cards(self) -> None:
        cols = min(pr.columns_for_width(self.width()), len(self._cards))
        if cols == self._card_cols and self._cards_grid.count() == len(self._cards):
            return
        self._card_cols = cols
        for w in self._cards:
            self._cards_grid.removeWidget(w)
        for i, w in enumerate(self._cards):
            span = cols if cols == 2 and i == len(self._cards) - 1 and i % cols == 0 else 1
            self._cards_grid.addWidget(w, i // cols, i % cols, 1, span)
            w.setVisible(True)
        for c in range(3):
            self._cards_grid.setColumnStretch(c, 1 if c < cols else 0)

    def _render_license(self, snap: Snapshot) -> None:
        t = self._t
        self._lic_title.setText(t("sub.lic.title"))
        notice = ""
        if snap.keyring_size == 0:
            notice = t("sub.summary.no_keys")
        elif not snap.production_keys and not snap.activated:
            notice = t("sub.summary.test_keys")
        self._keys_notice.setText(notice)
        self._keys_notice.setVisible(bool(notice))
        self._token_label.setText(t("sub.lic.token_label"))
        self._token.setAccessibleName(self._token_label.text())
        self._token.setPlaceholderText(t("sub.lic.token_ph"))
        self._paste_btn.setText(t("sub.lic.paste"))
        self._activate_btn.setText(t("sub.summary.replace" if snap.can_deactivate else "sub.lic.activate"))
        for control in (self._token_label, self._token, self._paste_btn, self._activate_btn):
            control.setVisible(snap.keyring_size > 0)
        self._deactivate_btn.setText(t("sub.summary.remove"))
        self._deactivate_btn.setToolTip(t("sub.lic.deactivate_note"))
        self._deactivate_btn.setVisible(snap.can_deactivate)
        if self._last_outcome is not None:
            self._show_outcome(self._last_outcome)

    def _render_diag(self) -> None:
        t = self._t
        self._diag_toggle.setText(t("sub.diag.title"))
        self._diag_hint.setText(t("sub.diag.hint"))
        if self._diag_toggle.isChecked():
            rows = self._svc.diagnostics()
            self._diag_text.setPlainText("\n".join(f"{k}: {v}" for k, v in rows))

    # ------------------------------------------------------------------ действия
    def _confirm(self, title_key: str, body_key: str) -> bool:
        t = self._t
        if self._confirm_fn is not None:
            return bool(self._confirm_fn(t(title_key), t(body_key)))
        return _qt_confirm(self, t(title_key), t(body_key), t("sub.confirm.yes"), t("sub.confirm.no"))

    def _show_outcome(self, out: Outcome) -> None:
        self._last_outcome = out
        text = self._t(out.message_key)
        color = theme.CYAN_LIGHT if out.ok else theme.ALERT
        self._result.setText(("✓ " if out.ok else "✕ ") + text)
        self._result.setStyleSheet(f"color: {theme.text_color(color)};")
        self._result.setVisible(True)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        for b in (self._paste_btn, self._activate_btn, self._deactivate_btn):
            b.setEnabled(not busy)
        if busy:
            self._result.setText(self._t("sub.loading"))
            self._result.setStyleSheet(f"color: {theme.text_color(theme.CYAN_LIGHT)};")
            self._result.setVisible(True)

    def _run(self, action: Callable[[], Outcome]) -> Outcome | None:
        if self._busy:
            self._show_outcome(Outcome(False, "busy"))
            return None
        self._set_busy(True)
        try:
            out = action()
        finally:
            self._set_busy(False)
        self._show_outcome(out)
        return out

    def _on_paste(self) -> None:
        try:
            text = self._clipboard_fn()
        except Exception:                              # noqa: BLE001 — буфер обмена недоступен
            text = ""
        if text:
            self._token.setPlainText(text.strip())
        self._token.setFocus()

    def _token_text(self) -> str:
        return self._token.toPlainText().strip()

    def _on_activate(self) -> None:
        token = self._token_text()
        if not token:
            self._show_outcome(Outcome(False, "empty"))
            return
        snap = self._snap
        if snap is not None and snap.can_deactivate and not self._confirm(
                "sub.confirm.replace.title", "sub.confirm.replace.body"):
            return
        out = self._run(lambda: self._svc.activate(token))
        if out is not None and out.ok:
            self._token.clear()                        # ключ после успешной активации на экране не оставляем
        self.refresh()

    def _on_deactivate(self) -> None:
        if not self._confirm("sub.confirm.deactivate.title", "sub.confirm.deactivate.body"):
            return
        self._run(self._svc.deactivate)
        self.refresh()

    def _checkout(self, tier: Tier) -> None:
        if self._on_checkout is None:
            return
        self.checkout_requested.emit(tier)
        self._on_checkout(tier)

    def _on_diag_toggled(self, on: bool) -> None:
        self._diag_toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self._diag_hint.setVisible(on)
        self._diag_text.setVisible(on)
        self._render_diag()


__all__ = ["SubscriptionPage"]
