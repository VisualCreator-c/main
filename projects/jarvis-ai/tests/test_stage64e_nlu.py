"""Stage 6.4E: естественные команды запуска и управления окнами; регрессия существующего NLU."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from jarvisai.agent.nlu import default_nlu
from jarvisai.agent.nlu.slots import resolve_app

NLU = default_nlu()
BASELINE = Path(__file__).parent / "data" / "stage64e_nlu_baseline.json"


def first(text):
    intent = NLU.parse(text)[0]
    return intent.name, dict(intent.slots)


class LaunchPhrases(unittest.TestCase):
    def check(self, cases):
        for phrase, expected in cases:
            with self.subTest(phrase=phrase):
                self.assertEqual(first(phrase), expected)

    def test_russian_launch(self):
        self.check([("Открой браузер.", ("app.open", {"app": "browser"})),
                    ("Запусти Discord.", ("app.open", {"app": "discord"})),
                    ("Можешь открыть Telegram?", ("app.open", {"app": "telegram"})),
                    ("Мне нужен Steam.", ("app.open", {"app": "steam"})),
                    ("открой дискорд пожалуйста", ("app.open", {"app": "discord"})),
                    ("Запусти мне телеграм", ("app.open", {"app": "telegram"})),
                    ("могла бы ты запустить стим?", ("app.open", {"app": "steam"})),
                    ("Запусти Майнкрафт Лаунчер", ("app.open", {"app": "minecraft_launcher"}))])

    def test_english_launch(self):
        self.check([("Open the browser.", ("app.open", {"app": "browser"})),
                    ("Launch Discord.", ("app.open", {"app": "discord"})),
                    ("Can you start Steam?", ("app.open", {"app": "steam"})),
                    ("Please open Telegram", ("app.open", {"app": "telegram"})),
                    ("I need Steam", ("app.open", {"app": "steam"})),
                    ("LAUNCH   DISCORD !!!", ("app.open", {"app": "discord"}))])

    def test_unknown_app_name_is_passed_through_for_the_catalogue(self):
        name, slots = first("Запусти Obsidian")
        self.assertEqual(name, "app.open")
        self.assertEqual(slots["app"].lower(), "obsidian")

    def test_need_phrase_requires_a_known_app(self):
        for phrase in ("Мне нужен совет", "I need help", "мне нужно время"):
            with self.subTest(phrase=phrase):
                self.assertNotEqual(first(phrase)[0], "app.open")


class WindowPhrases(unittest.TestCase):
    def check(self, cases):
        for phrase, expected in cases:
            with self.subTest(phrase=phrase):
                self.assertEqual(first(phrase), expected)

    def test_russian_window_commands(self):
        self.check([("Переключись на Discord.", ("window.switch", {"app": "discord"})),
                    ("Покажи окно браузера.", ("window.switch", {"app": "browser"})),
                    ("Сверни Discord.", ("window.minimize", {"app": "discord"})),
                    ("Разверни окно Discord.", ("window.maximize", {"app": "discord"})),
                    ("Восстанови Discord.", ("window.restore", {"app": "discord"})),
                    ("Закрой окно Minecraft Launcher.", ("window.close", {"app": "minecraft_launcher"})),
                    ("Сверни Steam.", ("window.minimize", {"app": "steam"})),
                    ("Восстанови окно браузера.", ("window.restore", {"app": "browser"}))])

    def test_english_window_commands(self):
        self.check([("Switch to Discord.", ("window.switch", {"app": "discord"})),
                    ("Show the Discord window.", ("window.switch", {"app": "discord"})),
                    ("Focus Discord.", ("window.switch", {"app": "discord"})),
                    ("Minimize Discord.", ("window.minimize", {"app": "discord"})),
                    ("Maximize the browser.", ("window.maximize", {"app": "browser"})),
                    ("Restore Discord.", ("window.restore", {"app": "discord"})),
                    ("Restore the browser window.", ("window.restore", {"app": "browser"})),
                    ("Close the Minecraft Launcher window.", ("window.close", {"app": "minecraft_launcher"}))])

    def test_close_without_window_word_keeps_existing_app_close(self):
        self.assertEqual(first("Close Minecraft Launcher."), ("app.close", {"app": "minecraft_launcher"}))
        self.assertEqual(first("Закрой дискорд"), ("app.close", {"app": "discord"}))

    def test_synonyms_word_order_and_case_forms(self):
        self.check([("Брось дискорд на передний план", ("window.switch", {"app": "discord"})),
                    ("Спрячь Discord в панель задач", ("window.minimize", {"app": "discord"})),
                    ("Свернуть окно дискорда", ("window.minimize", {"app": "discord"})),
                    ("Открой окно дискорда", ("window.switch", {"app": "discord"})),
                    ("go to Discord window", ("window.switch", {"app": "discord"})),
                    ("СВЕРНИ   DISCORD...", ("window.minimize", {"app": "discord"})),
                    ("Покажи дискорд", ("window.switch", {"app": "discord"})),
                    ("сверни, пожалуйста, телеграм", ("window.minimize", {"app": "telegram"}))])

    def test_unknown_target_still_routes_minimize_to_catalogue_lookup(self):
        name, slots = first("Сверни Obsidian")
        self.assertEqual(name, "window.minimize")
        self.assertEqual(slots["app"].lower(), "obsidian")

    def test_untargeted_commands_keep_active_window_behaviour(self):
        for phrase, intent in (("Сверни окно", "window.minimize"), ("Разверни", "window.maximize"),
                               ("закрой окно", "window.close"), ("minimize all windows", "window.minimize_all"),
                               ("сверни все окна", "window.minimize_all")):
            with self.subTest(phrase=phrase):
                name, slots = first(phrase)
                self.assertEqual(name, intent)
                self.assertNotIn("app", slots)

    def test_non_window_objects_are_not_hijacked(self):
        for phrase in ("восстанови вкладку", "покажи файлы", "close all tabs", "focus on the search box"):
            with self.subTest(phrase=phrase):
                name, slots = first(phrase)
                self.assertNotEqual(slots.get("app"), "вкладку")
                self.assertFalse(name == "window.switch" and slots.get("app"))

    def test_relative_windows_stay_untargeted(self):
        for phrase in ("переключись на другое окно", "перейди на следующее окно"):
            self.assertEqual(first(phrase), ("window.switch", {}))

    def test_windows_in_product_name_is_not_a_window_noun(self):
        self.assertEqual(first("открой Windows Terminal"), ("app.open", {"app": "terminal"}))

    def test_list_windows(self):
        self.assertEqual(first("какие окна открыты")[0], "window.list")
        self.assertEqual(first("list the open windows")[0], "window.list")

    def test_browser_close_shortcut_preserved(self):
        self.assertEqual(first("close the browser window")[0], "browser.close_window")

    def test_empty_and_malformed_transcripts(self):
        for phrase in ("", "   ", "!!!", "\x00", "сверни " * 50, "ё" * 500):
            with self.subTest(phrase=phrase[:10]):
                NLU.parse(phrase)                                   # не падает


class AppNameResolution(unittest.TestCase):
    def test_case_forms_and_prepositions(self):
        for raw, canon in (("в дискорде", "discord"), ("дискорда", "discord"), ("телеграмом", "telegram"),
                           ("браузера", "browser"), ("окно браузера", "browser"), ("the browser", "browser"),
                           ("Minecraft Launcher", "minecraft_launcher"), ("стим", "steam"), ("в стиме", "steam")):
            with self.subTest(raw=raw):
                self.assertEqual(resolve_app(raw), canon)

    def test_unknown_stays_unknown(self):
        self.assertEqual(resolve_app("в Obsidian"), "Obsidian")
        self.assertNotIn(resolve_app("qwertyuiop"), ("discord", "steam", "browser"))


class ExistingBehaviourSnapshot(unittest.TestCase):
    """Фразы из существующих тестов + ручной набор: ответ NLU не должен отличаться от исходного проекта."""
    ALLOWED = {"сверни браузер", "разверни браузер", "включи музыку"}                 # теперь с целью (browser) — намеренное улучшение

    def test_explicit_inspection_and_input_do_not_fall_through_to_another_operation(self):
        for phrase, expected in (
            ("Осмотри активное окно", "ui.inspect"),
            ("Нажми Ctrl+S", "keyboard.press"),
            ("Нажми сочетание клавиш Ctrl+S", "keyboard.press"),
            ("Кликни правой кнопкой", "mouse.click"),
            ("Нажми кнопку Сохранить", "ui.click"),
            ("Покажи список открытых окон", "window.list"),
            ("Открой папку Загрузки", "files.open_folder"),
            ("Открой файл заметка.txt в VS Code", "files.open_with"),
            ("Поставь музыку на паузу", "media.control"),
            ("Поставь музыку на паузу в Chrome", "browser.video_control"),
            ("Что написано в левом верхнем углу", "ui.read_region"),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual([intent.name for intent in NLU.parse(phrase)], [expected])

    def test_no_unintended_changes(self):
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        self.assertGreater(len(baseline), 500)
        changed = []
        for phrase, old in baseline.items():
            try:
                new = [[i.name, dict(i.slots)] for i in NLU.parse(phrase)]
            except Exception as exc:  # noqa: BLE001
                new = [f"ERR {type(exc).__name__}"]
            if new != old and phrase not in self.ALLOWED:
                changed.append((phrase, old, new))
        self.assertEqual(changed, [])


if __name__ == "__main__":
    unittest.main()
