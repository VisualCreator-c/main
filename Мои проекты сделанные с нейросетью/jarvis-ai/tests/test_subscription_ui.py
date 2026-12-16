"""Stage 5.2: страница «Подписка» и её встраивание в окно. С настоящим PySide6 — offscreen; без него — на
заглушке Qt (tests/fake_qt.py): тогда проверяется наш Python-код (потоки действий, диалоги подтверждения,
состояние страницы), но не отрисовка. Проверки внешнего вида помечены @real_qt_only.

Приложения не запускаются, сайты не открываются, ввод не синтезируется, платежи не вызываются: диалоги
подтверждения, буфер обмена и «оформление» подменены; платёжный провайдер — заглушка.
"""
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path

import importlib.util  # noqa: E402


def _real_qt_available() -> bool:
    mod = sys.modules.get("PySide6")
    if mod is not None:                       # уже загружен: настоящий или заглушка другого тестового модуля
        return not getattr(mod, "_JARVIS_FAKE", False)
    try:
        return importlib.util.find_spec("PySide6") is not None
    except (ImportError, ValueError):
        return False


REAL_QT = _real_qt_available()
_installed_stub = False


def setUpModule():
    """Заглушку Qt ставим только здесь (не при импорте), чтобы не влиять на определение Qt в соседних модулях."""
    global _installed_stub
    if REAL_QT:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    elif "PySide6" not in sys.modules:
        from tests import fake_qt
        fake_qt.install()
        _installed_stub = True


def tearDownModule():
    if _installed_stub:                       # убираем за собой: соседние модули ставят свою заглушку сами
        for name in [n for n in sys.modules if n == "PySide6" or n.startswith("PySide6.")
                     or n.startswith("jarvisai.ui")]:
            del sys.modules[name]


from jarvisai.billing.base import NullBillingProvider  # noqa: E402
from jarvisai.entitlements.service import EntitlementService  # noqa: E402
from jarvisai.licensing.tiers import Tier  # noqa: E402
from jarvisai.licensing.tokens import KeyRing  # noqa: E402
from jarvisai.settings.schema import AppSettings, SettingsStore  # noqa: E402
from jarvisai.subscription.presenter import fmt_date  # noqa: E402
from jarvisai.subscription.service import Badge, SubscriptionService  # noqa: E402
from jarvisai.tools.catalog import default_catalog  # noqa: E402
from tests.license_helpers import Env, T0, make_issuer  # noqa: E402
from tests.qt_cleanup import dispose_window, final_flush  # noqa: E402
from tests.test_subscription import FailingManager, make_service, pro_token  # noqa: E402

real_qt_only = unittest.skipUnless(REAL_QT, "needs real PySide6 (offscreen)")
SUBSCRIPTION_PAGE = 3     # Stage 6.4G: Jarvis-чат объединён с главной, страниц четыре


class Confirm:
    """Подмена диалога подтверждения: запоминает вопросы, отвечает заранее заданным значением."""

    def __init__(self, answer: bool = True) -> None:
        self.answer, self.calls = answer, []

    def __call__(self, title: str, body: str) -> bool:
        self.calls.append((title, body))
        return self.answer


class SubscriptionUiBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if REAL_QT:
            from PySide6.QtWidgets import QApplication
            from jarvisai.ui.theme import app_stylesheet
            cls.app = QApplication.instance() or QApplication([])
            cls.app.setStyleSheet(app_stylesheet())

    @classmethod
    def tearDownClass(cls):
        final_flush()

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self._qt_errors = []
        self._old_hook = sys.excepthook
        sys.excepthook = lambda t, v, tb: self._qt_errors.append(f"{t.__name__}: {v}")
        self.env = Env()
        self.addCleanup(self.env.close)

    def tearDown(self):
        sys.excepthook = self._old_hook
        self.assertEqual(self._qt_errors, [], "исключения внутри обработчиков Qt")

    def page(self, service=None, lang="en", confirm=None, clipboard=None, on_checkout=None):
        from jarvisai.ui.pages.subscription_page import SubscriptionPage
        from jarvisai.ui.qt_i18n import QtTranslator
        self.tr = QtTranslator(lang)
        self.confirm = confirm or Confirm(True)
        self.svc = service or make_service(self.env)
        page = SubscriptionPage(self.tr, self.svc, confirm=self.confirm,
                                clipboard_text=clipboard or (lambda: ""), on_checkout=on_checkout)
        self.addCleanup(dispose_window, page)
        return page

    def with_token(self, page, token):
        page._token_text = lambda: token          # под заглушкой Qt текстовое поле ничего не хранит


class NavigationTests(SubscriptionUiBase):
    def window(self, **kw):
        from jarvisai.ui.main_window import MainWindow
        tmp = Path(tempfile.mkdtemp())
        win = MainWindow(AppSettings(), SettingsStore(tmp / "s.json"), **kw)
        win.resize(1280, 760)
        self.addCleanup(dispose_window, win)
        return win

    def test_sidebar_has_subscription_item_and_navigation_works(self):
        win = self.window()
        self.assertEqual(len(win.sidebar._buttons), 5)     # Stage 6.4G: Jarvis + AI-чат + настройки + подписка
        # под заглушкой Qt сигналы не соединены, поэтому обработчик окна вызываем напрямую
        go = win.sidebar.select_page if REAL_QT else win._on_page
        go(SUBSCRIPTION_PAGE)
        self.assertEqual(win._page, SUBSCRIPTION_PAGE)
        go(0)
        self.assertEqual(win._page, 0)

    @real_qt_only
    def test_navigation_shows_the_subscription_widget(self):
        win = self.window()
        win.sidebar.select_page(SUBSCRIPTION_PAGE)
        self.assertIs(win.stack.currentWidget(), win.subscription_page)
        self.assertEqual(win.stack.count(), 5)

    @real_qt_only
    def test_expiry_notice_is_timed_and_only_shown_after_first_launch(self):
        from PySide6.QtTest import QTest
        from jarvisai.ui.main_window import MainWindow, SUBSCRIPTION_NOTICE_MS

        service = make_service(self.env)
        self.assertTrue(service.activate(pro_token(self.env, days=5, grace_days=0)).ok)
        self.env.clock.advance(days=6)
        win = self.window(subscription=service)
        self.assertTrue(win._expiry_notice.isHidden())
        win.show()
        self.assertTrue(win._expiry_notice.isVisible())
        self.assertEqual(win._expiry_timer.interval(), SUBSCRIPTION_NOTICE_MS)
        win.sidebar.select_page(SUBSCRIPTION_PAGE)
        self.assertTrue(win._expiry_notice.isVisible())
        win._expiry_timer.start(20)
        QTest.qWait(100)
        self.assertTrue(win._expiry_notice.isHidden())
        win.hide()
        win.show()
        self.assertTrue(win._expiry_notice.isHidden())

        win._store.save(AppSettings())
        reopened = MainWindow(win._store.load(), win._store, subscription=service)
        self.addCleanup(dispose_window, reopened)
        reopened.show()
        self.assertTrue(reopened._expiry_notice.isHidden())

    def test_upgrade_card_opens_the_page_instead_of_a_popup(self):
        import jarvisai.ui.main_window as mw
        self.assertFalse(hasattr(mw, "ProDialog"))
        win = self.window()
        requested = []
        win.sidebar.select_page = requested.append       # сигнал sidebar→окно проверяется в настоящем Qt выше
        win._show_pro()
        self.assertEqual(requested, [SUBSCRIPTION_PAGE])

    def test_window_without_real_service_is_free_and_does_not_touch_user_data(self):
        win = self.window()
        s = win.subscription.snapshot()
        self.assertEqual((s.plan, s.keyring_size), (Tier.FREE, 0))
        self.assertEqual(win._tier, Tier.FREE)

    def test_window_with_verified_license_shows_paid_tier_and_hides_upgrade_card(self):
        svc = make_service(self.env)
        svc.activate(pro_token(self.env, Tier.PRO))
        win = self.window(subscription=svc)
        self.assertEqual(win._tier, Tier.PRO)
        self.assertFalse(win.sidebar._show_pro)
        self.assertEqual(win.titlebar._tier_key, "app.tier.pro")

    def test_plan_change_updates_badge_and_upgrade_card(self):
        win = self.window()
        win._on_plan_changed(Tier.MAX)
        self.assertEqual((win.titlebar._tier_key, win.sidebar._show_pro), ("app.tier.max", False))
        self.assertEqual(win.local_models.tier, Tier.MAX)
        win._on_plan_changed(Tier.FREE)
        self.assertEqual((win.titlebar._tier_key, win.sidebar._show_pro), ("app.tier.free", True))
        self.assertEqual(win.local_models.tier, Tier.FREE)

    def test_startup_shows_no_dialog_and_all_free_pages_still_switch(self):
        win = self.window()
        for page in (0, 1, 2, SUBSCRIPTION_PAGE, 0):
            win.sidebar.select_page(page)
            for _ in range(3):
                win._tick()
        self.assertEqual(win._page, 0)

    @real_qt_only
    def test_language_switch_retranslates_page_and_sidebar(self):
        win = self.window()
        win._tr.set_language("ru")
        self.assertEqual(win.subscription_page._title.text(), "Подписка")
        win._tr.set_language("en")
        self.assertEqual(win.subscription_page._title.text(), "Subscription")


    @real_qt_only
    def test_custom_theme_follows_license_and_applies_through_settings(self):
        from unittest.mock import patch
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QDialog
        from jarvisai.ui.custom_theme_editor import CustomThemeEditor

        service = make_service(self.env)
        window = self.window(subscription=service)
        page = window.settings_page
        page._season_choice.setCurrentIndex(page._season_choice.findData("standard"))
        button = page._custom_theme_button
        defaults = tuple(window._panel_palette)
        self.assertFalse(button.isEnabled())
        service.activate(pro_token(self.env, Tier.PRO))
        window.subscription_page.refresh()
        self.assertTrue(button.isEnabled())
        self.assertEqual(window._panel_palette, defaults)

        def edit(editor):
            editor._new.click()
            editor._name.setText("Океан")
            editor._name.textEdited.emit("Океан")
            editor._direction.setCurrentIndex(editor._direction.findData("horizontal"))
            with patch.object(editor, "_pick_color", side_effect=["#083E49", "#44B4AE"]):
                editor._add_color_button.click()
                editor._accent.click()
            editor._up.click()
            editor._apply.click()

        def exec_editor(editor):
            QTimer.singleShot(0, lambda: edit(editor))
            return QDialog.exec(editor)

        with patch.object(CustomThemeEditor, "exec", exec_editor):
            button.click()
        self.assertEqual(window.bg._custom_background, (("#11151C", "#083E49", "#18304C"), "horizontal"))
        self.assertEqual(window._settings.appearance.custom_themes.selected().name, "Океан")
        self.assertNotEqual(window.palette().color(QPalette.ColorRole.Link).name(), "#9be8ff")
        service.deactivate()
        window.subscription_page.refresh()
        self.assertFalse(button.isEnabled())
        self.assertIsNone(window.bg._custom_background)
        self.assertEqual(window._panel_palette, defaults)
        self.assertIsNotNone(window._settings.appearance.custom_themes.selected())
        service.activate(pro_token(self.env, Tier.PRO))
        window.subscription_page.refresh()
        self.assertEqual(window.bg._custom_background[1], "horizontal")


class CurrentPlanAndCardsTests(SubscriptionUiBase):
    def test_free_page_state(self):
        page = self.page()
        s = page.snapshot
        self.assertEqual((s.plan, s.badge, s.activated), (Tier.FREE, Badge.FREE, False))
        self.assertEqual(set(page.card_widgets), {Tier.FREE, Tier.PRO})
        self.assertEqual(page.checkout_buttons, [])

    def test_confirm_never_called_just_by_opening_the_page(self):
        self.page()
        self.assertEqual(self.confirm.calls, [])

    def test_paid_plan_only_after_verified_license(self):
        page = self.page()
        self.assertEqual(page.snapshot.plan, Tier.FREE)
        self.svc.activate(pro_token(self.env, Tier.PRO))
        page.refresh()
        self.assertEqual((page.snapshot.plan, page.snapshot.badge), (Tier.PRO, Badge.TEST))

    @real_qt_only
    def test_remaining_time_updates_when_entering_grace(self):
        page = self.page(lang="ru")
        self.assertTrue(page._cur_remaining.isHidden())
        self.svc.activate(pro_token(self.env, days=10, grace_days=5))
        self.env.clock.advance(days=8)
        page.refresh()
        self.assertFalse(page._cur_remaining.isHidden())
        self.assertEqual(page._cur_remaining.text(), "Осталось 2 д. 0 ч.")
        self.assertIn("Подписка действует до", page._cur_deadline.text())
        self.env.clock.advance(days=4)
        page.refresh()
        self.assertIn("осталось 3 д. 0 ч.", page._cur_remaining.text())
        self.assertIn("Льготный период заканчивается", page._cur_deadline.text())
        self.env.clock.advance(days=3)
        page.refresh()
        self.assertTrue(page._cur_remaining.isHidden())

    def test_max_plan_has_no_upgrade_buttons(self):
        self.svc = make_service(self.env)
        self.svc.activate(pro_token(self.env, Tier.MAX))
        page = self.page(service=self.svc)
        self.assertEqual(page.snapshot.plan, Tier.MAX)
        self.assertEqual(page.checkout_buttons, [])

    @real_qt_only
    def test_cards_show_pro_benefits_without_list_of_models_and_translate(self):
        from PySide6.QtWidgets import QLabel
        page = self.page(lang="ru")
        for tier, card in page.card_widgets.items():
            labels = [label.text() for label in card.findChildren(QLabel)]
            self.assertNotIn("Модели в ИИ-чате", labels)
            if tier is Tier.PRO:
                self.assertGreaterEqual(labels.count("+"), 7)
                self.assertIn("Свои цвета и градиенты оформления", labels)
        self.tr.set_language("en")
        page.retranslate()
        self.assertEqual(page._plans_title.text(), "JarvisAI plans")

    @real_qt_only
    def test_real_widgets_show_expected_text_without_comparison_table(self):
        from PySide6.QtWidgets import QTableWidget
        page = self.page()
        page.resize(1100, 800)
        self.assertEqual(page._cur_plan.text(), "FREE")
        self.assertEqual(page.findChildren(QTableWidget), [])
        self.assertTrue(page._error_panel.isHidden())
        self.assertTrue(page._diag_text.isHidden())                             # диагностика свёрнута
        self.assertFalse(page._deactivate_btn.isVisibleTo(page))                # нечего деактивировать
        self.assertFalse(page.grab().isNull())

    @real_qt_only
    def test_cards_reflow_with_width(self):
        from tests.qt_cleanup import flush_events
        page = self.page()
        # Скрытый виджет получает resizeEvent только при показе (Qt откладывает его: WA_PendingResizeEvent),
        # поэтому без show() раскладка карточек не пересчитывается — это особенность теста, а не страницы.
        page.show()
        flush_events()
        for width, cols in ((1200, 2), (800, 2), (500, 1)):
            page.resize(width, 700)
            flush_events()
            self.assertEqual(page.width(), width, "окно не должно ужиматься/растягиваться платформой")
            self.assertEqual(page._card_cols, cols, f"width={width}")

    @real_qt_only
    def test_keyboard_navigation_setup(self):
        from PySide6.QtCore import Qt
        page = self.page()
        self.assertTrue(page._token.tabChangesFocus())
        for w in (page._paste_btn, page._activate_btn, page._diag_toggle):
            self.assertEqual(w.focusPolicy(), Qt.FocusPolicy.StrongFocus)


class ActivationFlowTests(SubscriptionUiBase):
    def test_successful_activation_changes_plan_and_clears_nothing_on_failure(self):
        page = self.page()
        self.with_token(page, pro_token(self.env))
        page._on_activate()
        self.assertTrue(page._last_outcome.ok)
        self.assertEqual(page.snapshot.plan, Tier.PRO)
        self.assertEqual(self.confirm.calls, [])                  # первая активация — без лишнего вопроса

    def test_invalid_key_shows_error_and_keeps_free(self):
        page = self.page()
        self.with_token(page, "definitely not a key")
        page._on_activate()
        self.assertEqual((page._last_outcome.ok, page._last_outcome.code), (False, "malformed"))
        self.assertEqual(page.snapshot.plan, Tier.FREE)

    def test_empty_input_is_reported_without_calling_the_manager(self):
        page = self.page()
        calls = []
        orig = self.svc.activate
        self.svc.activate = lambda t: calls.append(t) or orig(t)
        self.with_token(page, "")
        page._on_activate()
        self.assertEqual((page._last_outcome.code, calls), ("empty", []))

    def test_replacing_a_license_asks_for_confirmation_and_respects_refusal(self):
        self.svc = make_service(self.env)
        self.svc.activate(pro_token(self.env, Tier.PRO, seq=1))
        page = self.page(service=self.svc, confirm=Confirm(False))
        calls = []
        orig = self.svc.activate
        self.svc.activate = lambda t: calls.append(t) or orig(t)
        self.with_token(page, pro_token(self.env, Tier.MAX, seq=2))
        page._on_activate()
        self.assertEqual(len(self.confirm.calls), 1)
        self.assertIn("Replace", self.confirm.calls[0][0])
        self.assertEqual(calls, [])                                # отказ: менеджер не вызывался
        self.assertEqual(page.snapshot.plan, Tier.PRO)
        self.confirm.answer = True
        page._on_activate()
        self.assertEqual(len(calls), 1)
        self.assertEqual(page.snapshot.plan, Tier.MAX)

    def test_failed_replacement_leaves_current_license_untouched(self):
        self.svc = make_service(self.env)
        self.svc.activate(pro_token(self.env, Tier.PRO))
        page = self.page(service=self.svc)
        other, _ = make_issuer(kid="other-key")
        self.with_token(page, other.issue(license_id="z", plan=Tier.MAX, issued_at=T0, duration_days=30))
        page._on_activate()
        self.assertEqual((page._last_outcome.ok, page._last_outcome.code), (False, "unknown_key"))
        self.assertEqual(page.snapshot.plan, Tier.PRO)

    def test_expired_license_uses_free_status_without_a_permanent_warning(self):
        self.svc = make_service(self.env)
        self.svc.activate(pro_token(self.env, days=5, grace_days=0))
        self.env.clock.advance(days=6)
        page = self.page(service=self.svc)
        self.assertEqual((page.snapshot.plan, page.snapshot.badge), (Tier.FREE, Badge.EXPIRED))
        self.assertTrue(page.snapshot.can_deactivate)  # expired license can be replaced
        if REAL_QT:
            from PySide6.QtWidgets import QPushButton
            self.assertTrue(page._cur_badge.isHidden())
            self.assertEqual(page._cur_activation.text(), self.tr.t("sub.activation.none"))
            self.assertNotIn("Enter PRO key", [b.text() for b in page.card_widgets[Tier.PRO].findChildren(QPushButton)])
            self.assertFalse(page._token.isHidden())

    def test_revoked_license_state_is_displayed(self):
        self.svc = make_service(self.env)
        self.svc.activate(pro_token(self.env))
        self.env.manager.apply_revocation(self.env.issuer.revoke("lic-1", T0))
        page = self.page(service=self.svc)
        self.assertEqual((page.snapshot.plan, page.snapshot.badge), (Tier.FREE, Badge.REVOKED))

    def test_missing_public_keys_message_is_shown(self):
        svc = SubscriptionService.for_preview()
        page = self.page(service=svc)
        other, _ = make_issuer(kid="any")
        self.with_token(page, other.issue(license_id="q", plan=Tier.PRO, issued_at=T0, duration_days=30))
        page._on_activate()
        self.assertEqual(page._last_outcome.code, "no_public_keys")
        self.assertEqual(page.snapshot.keyring_size, 0)
        self.assertEqual(page.snapshot.plan, Tier.FREE)

    def test_offline_validity_is_shown_for_recheck_due(self):
        self.svc = make_service(self.env)
        self.svc.activate(pro_token(self.env, days=120, recheck_after_days=30))
        self.env.clock.advance(days=45)
        page = self.page(service=self.svc)
        self.assertEqual((page.snapshot.badge, page.snapshot.offline), (Badge.OFFLINE, "recheck_due"))

    def test_second_action_while_busy_is_rejected(self):
        page = self.page()
        page._busy = True
        self.with_token(page, pro_token(self.env))
        page._on_activate()
        self.assertEqual(page._last_outcome.code, "busy")
        self.assertEqual(page.snapshot.plan, Tier.FREE)
        page._busy = False

    def test_paste_uses_clipboard_provider_only(self):
        page = self.page(clipboard=lambda: "  JARVIS1.a.b  ")
        page._on_paste()
        if REAL_QT:
            self.assertEqual(page._token.toPlainText(), "JARVIS1.a.b")

    def test_unavailable_clipboard_does_not_crash(self):
        def boom():
            raise RuntimeError("no clipboard")
        self.page(clipboard=boom)._on_paste()

    @real_qt_only
    def test_typed_token_is_read_and_cleared_after_success(self):
        page = self.page()
        page._token.setPlainText(pro_token(self.env))
        page._on_activate()
        self.assertEqual(page.snapshot.plan, Tier.PRO)
        self.assertEqual(page._token.toPlainText(), "")
        self.assertFalse(page._result.isHidden())

    @real_qt_only
    def test_plan_changed_signal_fires_on_activation_and_deactivation(self):
        page = self.page()
        seen = []
        page.plan_changed.connect(seen.append)
        page._token.setPlainText(pro_token(self.env))
        page._on_activate()
        page._on_deactivate()
        self.assertEqual(seen, [Tier.PRO, Tier.FREE])


class DeactivationFlowTests(SubscriptionUiBase):
    def test_deactivate_needs_confirmation(self):
        self.svc = make_service(self.env)
        self.svc.activate(pro_token(self.env))
        page = self.page(service=self.svc, confirm=Confirm(False))
        page._on_deactivate()
        self.assertEqual(len(self.confirm.calls), 1)
        self.assertIn("does not cancel", self.confirm.calls[0][1])
        self.assertEqual(page.snapshot.plan, Tier.PRO)
        self.confirm.answer = True
        page._on_deactivate()
        self.assertEqual((page.snapshot.plan, page._last_outcome.kind), (Tier.FREE, "deactivated"))
        self.assertFalse(page.snapshot.can_deactivate)

    def test_russian_confirmation_says_payment_is_not_cancelled(self):
        self.svc = make_service(self.env)
        self.svc.activate(pro_token(self.env))
        page = self.page(service=self.svc, lang="ru", confirm=Confirm(False))
        page._on_deactivate()
        self.assertIn("не отменяет", self.confirm.calls[0][1])


class BillingAndErrorStateTests(SubscriptionUiBase):
    def test_billing_unavailable_has_no_checkout_button(self):
        page = self.page()
        self.assertEqual(page.snapshot.billing.code, "unavailable")
        self.assertEqual(page.checkout_buttons, [])

    def test_real_provider_without_handler_still_has_no_button(self):
        class Real(NullBillingProvider):
            name, is_mock = "future-pay", False
        page = self.page(service=make_service(self.env, billing=Real()))
        self.assertEqual(page.snapshot.billing.code, "ready")
        self.assertEqual(page.checkout_buttons, [])

    def test_real_provider_with_handler_exposes_checkout_for_higher_plans_only(self):
        class Real(NullBillingProvider):
            name, is_mock = "future-pay", False
        started = []
        page = self.page(service=make_service(self.env, billing=Real()), on_checkout=started.append)
        self.assertEqual([t for t, _ in page.checkout_buttons], [Tier.PRO])
        page._checkout(Tier.PRO)
        self.assertEqual(started, [Tier.PRO])

    def test_manager_errors_leave_a_working_free_page(self):
        mgr = FailingManager()
        svc = SubscriptionService(mgr, EntitlementService(default_catalog(), mgr), KeyRing())
        page = self.page(service=svc)
        s = page.snapshot
        self.assertEqual((s.plan, s.badge), (Tier.FREE, Badge.ERROR))
        self.assertIn("disk unavailable", s.error)
        self.assertEqual(set(page.card_widgets), {Tier.FREE, Tier.PRO})   # остальное по-прежнему на месте
        self.with_token(page, "JARVIS1.a.b")
        page._on_activate()
        self.assertEqual(page._last_outcome.code, "internal")
        page._on_deactivate()
        self.assertEqual(page._last_outcome.code, "internal")

    @real_qt_only
    def test_error_banner_visible_only_on_error(self):
        mgr = FailingManager()
        svc = SubscriptionService(mgr, EntitlementService(default_catalog(), mgr), KeyRing())
        page = self.page(service=svc)
        self.assertFalse(page._error_panel.isHidden())
        self.assertEqual(page._cur_plan.text(), "FREE")

    @real_qt_only
    def test_diagnostics_expand_on_demand_and_never_show_token(self):
        self.svc = make_service(self.env)
        tok = pro_token(self.env)
        self.svc.activate(tok)
        page = self.page(service=self.svc)
        page._diag_toggle.setChecked(True)
        text = page._diag_text.toPlainText()
        self.assertIn("state: active", text)
        self.assertNotIn(tok.split(".")[1], text)
        self.assertFalse(page._diag_text.isHidden())

    def test_date_format_used_in_page_is_utc(self):
        self.assertEqual(fmt_date(T0), "2027-01-15")


if __name__ == "__main__":
    unittest.main()
