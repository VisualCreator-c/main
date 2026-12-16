"""TEMPORARY developer-only panel: Developer Tools -> LLM Context Testing.

All decisions live in the Qt-free ``jarvisai.context_testing`` package; this widget only renders a CardVM and
runs the slow operations (hardware probes, model restart) on a worker thread.
"""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from jarvisai.context_testing.presenter import CardVM, apply_message, build_card
from jarvisai.context_testing.service import ApplyStatus, ContextTestingService
from jarvisai.ui import theme
from jarvisai.ui.qt_i18n import QtTranslator
from jarvisai.ui.widgets import ScrollSafeSlider, ui_font


class _Job(QThread):
    done = Signal(object)

    def __init__(self, fn: Callable[[], object], parent=None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            self.done.emit(("ok", self._fn()))
        except Exception as exc:  # never let a worker crash the app
            self.done.emit(("error", exc))


class DevContextPanel(QWidget):
    applied = Signal(str, int)

    def __init__(self, service: ContextTestingService, tr: QtTranslator, model_id: Callable[[], str],
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._svc, self._tr, self._model_id = service, tr, model_id
        self._job: _Job | None = None
        self._vm: CardVM | None = None
        self._syncing = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self._warning = self._text(12, theme.css_rgba(theme.CYAN_LIGHT, 0.85))
        self._model = self._text(13)
        self._hw = self._text(13)
        self._ctx = self._text(13)
        self._notes = self._text(12, "palette(bright-text)")
        self._status = self._text(13, "palette(link)")
        for w in (self._warning, self._model, self._hw, self._ctx, self._notes):
            lay.addWidget(w)
        self._preset_row = QHBoxLayout()
        self._preset_buttons: dict[int, QPushButton] = {}
        lay.addLayout(self._preset_row)
        ctrl = QHBoxLayout()
        self._slider = ScrollSafeSlider(Qt.Orientation.Horizontal)
        self._spin = QSpinBox()
        self._spin.setSingleStep(1000)
        self._slider.valueChanged.connect(self._on_slider)
        self._spin.valueChanged.connect(self._on_spin)
        ctrl.addWidget(self._slider, 1)
        ctrl.addWidget(self._spin)
        lay.addLayout(ctrl)
        btns = QHBoxLayout()
        self._apply = QPushButton()
        self._refresh = QPushButton()
        for b in (self._apply, self._refresh):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
        self._apply.clicked.connect(self._on_apply)
        self._refresh.clicked.connect(lambda: self.refresh(hardware=True))
        btns.addWidget(self._apply)
        btns.addWidget(self._refresh)
        btns.addStretch(1)
        lay.addLayout(btns)
        lay.addWidget(self._status)
        self.retranslate()
        self.refresh(hardware=True)

    def _text(self, px: int, color: str | None = None) -> QLabel:
        lab = QLabel()
        lab.setWordWrap(True)
        lab.setFont(ui_font(px))
        if color:
            lab.setStyleSheet(f"color: {color};")
        return lab

    def _t(self, key: str) -> str:
        return self._tr.t(key)

    def retranslate(self) -> None:
        self._warning.setText(self._t("dev.ctx.warning"))
        self._apply.setText(self._t("dev.ctx.apply"))
        self._refresh.setText(self._t("dev.ctx.refresh"))
        if self._vm is not None:
            self._render(self._svc.view(self._model_id()))

    # ---- rendering
    def _render(self, view, selected: int | None = None) -> None:
        vm = build_card(view, self._tr.t, selected if selected is not None else (self._spin.value() if self._vm else None))
        self._vm = vm
        self._model.setText("\n".join(vm.model_lines))
        self._hw.setText("\n".join(vm.hardware_lines))
        self._ctx.setText("\n".join(vm.context_lines))
        self._notes.setText("\n".join(vm.warnings))
        for b in self._preset_buttons.values():
            self._preset_row.removeWidget(b)
            b.hide()
            b.deleteLater()
        self._preset_buttons = {}
        for p in vm.presets:
            b = QPushButton(p.label)
            b.setEnabled(p.enabled and not self._busy())
            b.setToolTip(p.tooltip)
            b.clicked.connect(lambda _=False, v=p.tokens: self._select(v))
            self._preset_row.addWidget(b)
            self._preset_buttons[p.tokens] = b
        self._syncing = True
        self._slider.setRange(vm.slider_min_k, vm.slider_max_k)
        self._spin.setRange(vm.spin_min, vm.spin_max)
        self._spin.setValue(vm.initial)
        self._slider.setValue(max(vm.slider_min_k, min(vm.slider_max_k, vm.initial // 1000)))
        self._syncing = False
        for w in (self._slider, self._spin):
            w.setEnabled(vm.can_apply and not self._busy())
        self._apply.setEnabled(vm.can_apply and not self._busy())

    def is_busy(self) -> bool:
        return self._busy()

    def _busy(self) -> bool:
        return self._job is not None and self._job.isRunning()

    def _select(self, tokens: int) -> None:
        self._spin.setValue(tokens)

    def _on_slider(self, k: int) -> None:
        if not self._syncing:
            self._syncing = True
            self._spin.setValue(min(self._spin.maximum(), k * 1000))
            self._syncing = False

    def _on_spin(self, value: int) -> None:
        if not self._syncing:
            self._syncing = True
            self._slider.setValue(max(self._slider.minimum(), min(self._slider.maximum(), value // 1000)))
            self._syncing = False

    # ---- actions
    def refresh(self, hardware: bool = False) -> None:
        if self._busy():
            return
        model = self._model_id()
        self._status.setText(self._t("dev.ctx.working"))

        def job():
            if hardware:
                self._svc.refresh_hardware()
            return self._svc.view(model)

        self._start(job, lambda r: self._on_view(r))

    def _on_view(self, result) -> None:
        self._status.setText("")
        if result[0] == "ok":
            self._render(result[1])

    def _on_apply(self) -> None:
        if self._busy():
            return
        model, value = self._model_id(), self._spin.value()
        self._status.setText(self._t("dev.ctx.working"))
        for w in (self._apply, self._slider, self._spin):
            w.setEnabled(False)
        self._start(lambda: (model, self._svc.apply(model, value)), self._on_applied)

    def _on_applied(self, result) -> None:
        if result[0] == "ok":
            model, res = result[1]
            if res.status is ApplyStatus.APPLIED and res.active_context is not None:
                self.applied.emit(model, res.active_context)
            self._status.setText(apply_message(res, self._tr.t))
            self._render(self._svc.view(self._model_id()),
                         selected=res.requested if res.status is ApplyStatus.APPLIED else res.previous_working or None)
        else:
            self._status.setText(str(result[1]))
            self._render(self._svc.view(self._model_id()))

    def _start(self, fn, on_done) -> None:
        job = _Job(fn, self)
        job.done.connect(on_done)
        self._job = job
        job.start()

    def shutdown(self) -> None:
        if self._job is not None and self._job.isRunning():
            self._job.wait(2000)
