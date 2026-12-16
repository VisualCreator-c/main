"""Тесты Jarvis Core (этап 3): NLU, слоты, диалог, планировщик, инструменты, журнал, ядро."""
from __future__ import annotations

import json
import random
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from jarvisai.agent.core import JarvisCore
from jarvisai.agent.nlu import MIN_CONF, NLU, UNKNOWN, default_nlu
from jarvisai.agent.nlu import data as nlu_data
from jarvisai.agent.nlu.normalize import (detect_lang, light, normalize, normalize_spoken_utterance,
                                                   numbers_to_digits, parse_number)
from jarvisai.agent.nlu.slots import extract, resolve_app, site_url
from jarvisai.agent.planner import Clarify, Planner, Unavailable
from jarvisai.core.types import AssistantState, Intent, Risk, ToolResult
from jarvisai.security.policy import Channel, PathPolicy
from jarvisai.storage.history import HistoryStore, redact_args
from jarvisai.tools.builtin import _launch_windows_app, known_dir, register_builtin, safe_folder_name
from jarvisai.tools.registry import Param, ToolRegistry, ToolSpec

NLU_ = default_nlu()


class FakeWindowApi:
    def __init__(self):
        self.calls = []

    def GetForegroundWindow(self):
        return 123

    def ShowWindow(self, hwnd, command):
        self.calls.append(("show", hwnd, command))
        return 1

    def PostMessageW(self, hwnd, message, wparam, lparam):
        self.calls.append(("post", hwnd, message, wparam, lparam))
        return 1

    def keybd_event(self, key, scan, flags, extra):
        self.calls.append(("key", key, flags))


def make_core(confirm=lambda r: Channel.UI, history=None, extra=None, app_launcher=None, app_closer=None,
              window_api=None, text_sender=None, keyboard_sender=None, browser_check=None, opener=None,
              power_scheduler=None, **kw):
    """Ядро с настоящими встроенными инструментами во временной «домашней» папке."""
    tmp = Path(tempfile.mkdtemp())
    (tmp / "Desktop").mkdir()
    opened: list[str] = []
    reg = ToolRegistry()
    register_builtin(reg, opener=opener or (lambda u: opened.append(u) or True), home=tmp, search_roots=[tmp],
                     policy=PathPolicy(protected=[tmp / "Windows"], user_roots=[tmp]),
                     app_launcher=app_launcher, app_closer=app_closer, window_api=window_api, text_sender=text_sender,
                     keyboard_sender=keyboard_sender, browser_check=browser_check,
                     power_scheduler=power_scheduler,
                     gpu_probe=lambda: {},            # не зависим от реальной видеокарты хоста
                     screenshot_reveal=lambda _path: False)   # Explorer в тестах не открывается
    for spec in extra or []:
        reg.register(spec)
    core = JarvisCore(reg, confirm, history=history, rng=random.Random(1), **kw)
    return core, reg, tmp, opened


class NormalizeTests(unittest.TestCase):
    def test_wake_word_and_fillers_removed(self):
        self.assertEqual(light("Эй, Джарвис, пожалуйста открой браузер"), "открой браузер")
        self.assertEqual(light("Jarvis, please open Discord"), "open Discord")
        self.assertEqual(light("hello jarvis"), "hello jarvis")

    def test_yo_is_kept_in_light_but_folded_for_classifier(self):
        self.assertIn("ё", light("папка Отчёты"))
        self.assertNotIn("ё", normalize("папка Отчёты"))

    def test_numbers(self):
        self.assertEqual(parse_number("громкость на пятьдесят пять"), 55)
        self.assertEqual(parse_number("set volume to seventy"), 70)
        self.assertEqual(parse_number("на сто"), 100)
        self.assertEqual(parse_number("на 35 процентов"), 35)
        self.assertIsNone(parse_number("сделай погромче"))
        self.assertEqual(numbers_to_digits(["двадцать", "пять", "и", "три"]), ["25", "и", "3"])

    def test_spoken_stutters_and_repetitions_are_cleaned(self):
        self.assertEqual(normalize_spoken_utterance("отк-открой бра-браузер"), "открой браузер")
        self.assertEqual(normalize_spoken_utterance("отк открой бра браузер"), "открой браузер")
        self.assertEqual(normalize_spoken_utterance("open open the browser"), "open the browser")

    def test_spoken_self_correction_and_hesitations(self):
        self.assertEqual(normalize_spoken_utterance("как какой ой какая погода"), "какая погода")
        self.assertEqual(normalize_spoken_utterance("открой э-э браузер"), "открой браузер")

    def test_spoken_cleanup_preserves_negation(self):
        self.assertEqual(normalize_spoken_utterance("не не открывай браузер"), "не не открывай браузер")
        self.assertIn("не", normalize_spoken_utterance("не открывай браузер").split())

    def test_language(self):
        self.assertEqual(detect_lang("открой браузер"), "ru")
        self.assertEqual(detect_lang("open the browser"), "en")


class ClassifierTests(unittest.TestCase):
    def test_model_covers_all_intents_and_is_small(self):
        from jarvisai.agent.nlu.classifier import MODEL_PATH
        self.assertEqual(set(NLU_._clf.labels), set(nlu_data.T))
        self.assertLess(MODEL_PATH.stat().st_size, 2_000_000)

    def test_quality_on_handwritten_set(self):
        """Ручной набор в обучении не участвует; планка — не выше фактического результата, с запасом."""
        from nlu_eval import evaluate
        res = evaluate(nlu=NLU_)
        self.assertGreaterEqual(res["intent_acc"], 0.95, res["errors"])
        self.assertGreaterEqual(res["slot_acc"], 0.95, res["slot_errors"])

    def test_gibberish_is_unknown_not_a_command(self):
        for t in ("абракадабра", "asdf qwer zxcv", "hmm uh well", "ь ы ъ"):
            self.assertEqual(NLU_.parse_clause(t).name in (UNKNOWN, "chat.other"), True, t)

    def test_robust_to_speech_recognition_noise(self):
        for noisy, want in (("открой бразер", "app.open"), ("сверни все акна", "window.minimize_all"),
                            ("сделай скриншот пожалуста", "system.screenshot"), ("увеличь громкасть", "volume.up")):
            self.assertEqual(NLU_.parse_clause(noisy).name, want, noisy)

    def test_generator_is_deterministic_and_balanced(self):
        a, b = nlu_data.generate(3, seed=1), nlu_data.generate(3, seed=1)
        self.assertEqual(a, b)
        counts = {i: sum(1 for _, l in a if l == i) for i in nlu_data.T}
        self.assertGreater(min(counts.values()), 10)


class SlotTests(unittest.TestCase):
    def test_app_aliases(self):
        self.assertEqual(resolve_app("браузер"), "browser")
        self.assertEqual(resolve_app("Диспетчер задач"), "taskmgr")
        self.assertEqual(resolve_app("с тим"), "steam")
        self.assertEqual(resolve_app("стим"), "steam")
        self.assertEqual(resolve_app("Blender"), "blender")          # известный ярлык установленного приложения

    def test_create_folder_slots(self):
        self.assertEqual(extract("files.create_folder", light("создай папку «Отчёты» на рабочем столе")),
                         {"location": "desktop", "name": "Отчёты"})
        self.assertEqual(extract("files.create_folder", light("create a folder called Taxes on the desktop")),
                         {"location": "desktop", "name": "Taxes"})
        self.assertEqual(extract("files.create_folder", light("создай папку на рабочем столе")), {"location": "desktop"})

    def test_search_engine_and_tail(self):
        self.assertEqual(extract("web.search", light("найди погоду в Москве в яндексе")),
                         {"engine": "yandex", "query": "погоду в Москве"})

    def test_keys(self):
        self.assertEqual(extract("keyboard.press", "нажми контрол си"), {"keys": ["ctrl", "c"]})
        self.assertEqual(extract("keyboard.press", "press alt tab"), {"keys": ["alt", "tab"]})
        self.assertEqual(extract("keyboard.press", "нажми копировать"), {"keys": ["ctrl", "c"]})
        self.assertEqual(extract("keyboard.press", "press the banana"), {})

    def test_volume(self):
        self.assertEqual(extract("volume.set", "громкость на максимум"), {"level": 100})
        self.assertEqual(extract("volume.set", "set volume to 250"), {"level": 100})        # не выше 100
        self.assertEqual(extract("volume.up", "прибавь звук на двадцать"), {"amount": 20})

    def test_typed_text_keeps_case_and_punctuation(self):
        self.assertEqual(extract("keyboard.type", light("напечатай следующий текст: Привет, Мир!")),
                         {"text": "Привет, Мир!"})

    def test_site_urls(self):
        self.assertEqual(site_url("зайди на сайт habr.com"), "https://habr.com")
        self.assertEqual(site_url("открой ютуб"), None)
        self.assertEqual(extract("web.open_site", "открой ютуб")["url"], "https://www.youtube.com")


class ClauseTests(unittest.TestCase):
    def names(self, t):
        return [i.name for i in NLU_.parse(t)]

    def test_voice_disfluencies_recover_intended_weather_question(self):
        intents = NLU_.parse("а привет, Джарвис, как какой ой какая погода?")
        self.assertEqual([it.name for it in intents], ["web.weather"])

    def test_voice_stutter_recovers_app_open(self):
        intents = NLU_.parse("отк-открой бра-браузер")
        self.assertEqual(len(intents), 1)
        self.assertEqual((intents[0].name, intents[0].slots.get("app")), ("app.open", "browser"))

    def test_parse_clause_also_normalizes_stuttered_command(self):
        intent = NLU_.parse_clause("отк-открой бра-браузер")
        self.assertEqual((intent.name, intent.slots.get("app")), ("app.open", "browser"))

    def test_spoken_pause_comma_does_not_lose_command_target(self):
        intents = NLU_.parse("ну пожалуйста можешь там открыть, браузер?")
        self.assertEqual(len(intents), 1)
        self.assertEqual((intents[0].name, intents[0].slots.get("app")), ("app.open", "browser"))

    def test_negated_commands_are_not_routed_as_positive_actions(self):
        for phrase in ("не открывай браузер", "не надо открывать браузер", "don't open the browser", "do not launch chrome"):
            with self.subTest(phrase=phrase):
                self.assertEqual(NLU_.parse(phrase)[0].name, UNKNOWN)

    def test_unrelated_trailing_background_speech_is_trimmed(self):
        for phrase in ("открой браузер да что мам", "открой браузер, да что мама говорит",
                       "open browser, my mom is talking"):
            with self.subTest(phrase=phrase):
                intents = NLU_.parse(phrase)
                self.assertEqual(len(intents), 1, intents)
                self.assertEqual(intents[0].name, "app.open")
                self.assertEqual(intents[0].slots.get("app"), "browser")

    def test_background_tail_markers_do_not_match_folder_words(self):
        for phrase in ("создай папку на рабочем столе", "создай папку с названием Отчёты на рабочем столе",
                       "create a folder on my desktop"):
            with self.subTest(phrase=phrase):
                intent = NLU_.parse(phrase)[0]
                self.assertEqual(intent.name, "files.create_folder")
                self.assertEqual(intent.slots.get("location"), "desktop")

    def test_background_tail_recovery_does_not_truncate_free_text_queries(self):
        phrase = "найди информацию о моей маме"
        self.assertEqual(NLU_._trim_trailing_background(phrase, "ru"), phrase)
        phrase_en = "find information about my mom"
        self.assertEqual(NLU_._trim_trailing_background(phrase_en, "en"), phrase_en)

    def test_two_real_commands_are_not_trimmed_as_background(self):
        self.assertEqual(self.names("открой браузер, а потом закрой браузер"),
                         ["app.open", "app.close"])

    def test_compound_commands_are_split(self):
        self.assertEqual(self.names("открой ютуб и найди видео по Python"), ["web.open_site", "web.youtube"])
        self.assertEqual(self.names("сделай скриншот, а потом закрой браузер"), ["system.screenshot", "app.close"])
        self.assertEqual(self.names("open notepad and then type hello"), ["app.open", "keyboard.type"])
        self.assertEqual(self.names("сверни все окна затем открой проводник"), ["window.minimize_all", "app.open"])

    def test_single_command_with_and_is_not_split(self):
        self.assertEqual(self.names("найди рецепт борща и пампушек"), ["web.search"])
        self.assertEqual(self.names("создай папку Мама и папа"), ["files.create_folder"])
        self.assertEqual(self.names("find salt and pepper recipes"), ["web.search"])

    def test_search_field_and_address_bar_commands_are_distinct(self):
        search = NLU_.parse_clause("напиши котики и мемы в поисковике")
        self.assertEqual((search.name, search.slots.get("query")),
                         ("browser.search", "котики и мемы"))
        address = NLU_.parse_clause("напиши в адресной строке example.com")
        self.assertEqual(address.name, "browser.address")
        self.assertEqual(address.slots, {"text": "example.com", "submit": False})

    def test_file_search_is_routed_even_with_english_filename(self):
        for phrase, expected in (
            ("найди файл budget.xlsx", "budget.xlsx"),
            ("найди файл с названием invoice.pdf", "invoice.pdf"),
            ("find file quarterly_report.docx", "quarterly_report.docx"),
            ("найди файл с английским названием budget.xlsx", "budget.xlsx"),
        ):
            intent = NLU_.parse_clause(phrase)
            self.assertEqual(intent.name, "files.find", phrase)
            self.assertEqual(intent.slots["query"], expected)

    def test_steam_spoken_as_two_russian_words_routes_to_app_open(self):
        intent = NLU_.parse_clause("открой с тим")
        self.assertEqual((intent.name, intent.slots.get("app")), ("app.open", "steam"))

    def test_maximize_window_routes_to_implemented_tool(self):
        intent = NLU_.parse_clause("разверни окно")
        self.assertEqual(intent.name, "window.maximize")
        fake = FakeWindowApi()
        core, registry, *_ = make_core(window_api=fake)
        reply = core.handle("разверни окно")
        self.assertTrue(reply.ok, reply.text)
        self.assertIsNotNone(registry.get("window.maximize"))
        self.assertEqual(fake.calls, [("show", 123, 3)])

    def test_basic_questions_have_direct_answers_instead_of_chat_fallback(self):
        expected = {
            "кто ты?": "meta.identity", "как тебя зовут?": "meta.identity",
            "ты ии?": "meta.ai", "ты искусственный интеллект?": "meta.ai",
            "are you an AI?": "meta.ai", "who are you?": "meta.identity",
            "what are you?": "meta.ai", "what do you do?": "meta.help",
            "are you human?": "meta.person", "ты человек?": "meta.person",
            "ты живой?": "meta.person", "who created you?": "meta.origin", "как дела?": "meta.status",
        }
        for phrase, name in expected.items():
            self.assertEqual(NLU_.parse_clause(phrase).name, name, phrase)


class RegistryPlannerTests(unittest.TestCase):
    def test_plans_and_unavailable_tools(self):
        reg = ToolRegistry()
        register_builtin(reg)
        pl = Planner(reg)
        plan = pl.plan(Intent("web.search", {"query": "кошки"}, 0.9, "ru"))
        self.assertEqual(plan.steps[0].tool, "web.search")
        app_plan = pl.plan(Intent("app.open", {"app": "browser"}, 0.9))
        self.assertEqual(app_plan.steps[0].tool, "app.open")
        self.assertEqual(pl.plan(Intent("files.create_folder", {}, 0.9)), Clarify("name"))
        self.assertEqual(pl.plan(Intent("volume.set", {}, 0.9)), Clarify("level"))

    def test_every_intent_maps_to_a_tool_name_contract(self):
        """Контракт для этапа 5: имена инструментов, которые Windows Control Engine обязан зарегистрировать."""
        reg = ToolRegistry()
        names = set()
        for n in nlu_data.T:
            if n.startswith("meta.") or n == "chat.other":
                continue
            slots = {"app": "x", "query": "q", "name": "n", "text": "t", "keys": ["a"], "level": 5, "site_name": "s"}
            res = Planner(reg).plan(Intent(n, slots, 0.9))
            self.assertIsInstance(res, Unavailable, n)
            names.add(res.tool)
        from jarvisai.agent.planner import WINDOWS_TOOLS
        builtin = ToolRegistry()
        register_builtin(builtin)
        # Core не должен просить инструментов, которых нет ни во встроенных, ни в списке этапа 5
        self.assertLessEqual(names, set(WINDOWS_TOOLS) | set(builtin.names()))
        # browser.close_window is a direct NLU shortcut, not a trained classifier label.
        self.assertTrue(set(WINDOWS_TOOLS) <= names | {"window.active_info", "browser.close_window"})

    def test_every_planned_step_validates_against_the_contract(self):
        """Контракт этапа 5 исполним: любой план, который строит Core, проходит проверку аргументов."""
        from jarvisai.agent.planner import CONTRACT
        reg = ToolRegistry()
        register_builtin(reg)
        for n, (params, risk) in CONTRACT.items():
            if reg.get(n) is None:  # app.open уже зарегистрирован встроенным набором
                reg.register(ToolSpec(n, "t", params, risk, lambda **kw: ToolResult.success("", title="T")))
        samples = {"app": "discord", "query": "q", "name": "n", "text": "t", "keys": ["ctrl", "c"], "level": 5,
                   "site_name": "s", "location": "desktop", "page": "sound", "what": "ram", "amount": 5,
                   "direction": "up", "button": "right", "double": True, "region": "window", "url": "https://x.org"}
        seen = set()
        for intent in nlu_data.T:
            if intent.startswith("meta.") or intent == "chat.other":
                continue
            plan = Planner(reg).plan(Intent(intent, samples, 0.9, "ru"))
            self.assertNotIsInstance(plan, (Unavailable, Clarify), intent)
            for step in plan.steps:
                seen.add(step.tool)
                args = {k: ("x" if isinstance(v, dict) else v) for k, v in step.args.items()}
                _, errors = reg.validate(step.tool, args)
                self.assertEqual(errors, [], f"{intent} → {step.tool}")
        # This command is intentionally routed by a deterministic regex shortcut.
        shortcut_plan = Planner(reg).plan(Intent("browser.close_window", {}, 0.99, "ru"))
        self.assertFalse(isinstance(shortcut_plan, (Unavailable, Clarify)))
        for step in shortcut_plan.steps:
            seen.add(step.tool)
            _, errors = reg.validate(step.tool, dict(step.args))
            self.assertEqual(errors, [], "browser.close_window → " + step.tool)
        self.assertTrue(set(CONTRACT) <= seen, set(CONTRACT) - seen)

    def test_dangerous_contract_tools_are_not_silent(self):
        from jarvisai.agent.planner import CONTRACT
        self.assertEqual(CONTRACT["power.action"][1], Risk.STRICT)
        self.assertEqual(CONTRACT["process.end_active"][1], Risk.CONFIRM)

    def test_unknown_site_falls_back_to_search(self):
        reg = ToolRegistry()
        register_builtin(reg)
        plan = Planner(reg).plan(Intent("web.open_site", {"site_name": "моя любимая кофейня"}, 0.9))
        self.assertEqual(plan.steps[0].tool, "web.search")


class BuiltinToolTests(unittest.TestCase):
    def setUp(self):
        self.core, self.reg, self.tmp, self.opened = make_core()

    def run_tool(self, tool, **args):
        from jarvisai.core.executor import Executor
        from jarvisai.core.types import PlanStep
        return Executor(self.reg, lambda r: Channel.UI).run_step(PlanStep(tool, args))

    def test_app_open_browser_uses_default_browser(self):
        r = self.core.handle("open the browser")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(r.intents[0].name, "app.open")
        self.assertEqual(self.opened[-1], "about:blank")
        self.assertIn("Opening", r.text)

    def test_app_open_browser_works_for_russian_command(self):
        r = self.core.handle("открой браузер")
        self.assertTrue(r.ok, r.text)
        self.assertEqual(r.intents[0].name, "app.open")
        self.assertEqual(self.opened[-1], "about:blank")

    def test_core_executes_intended_command_despite_trailing_background_speech(self):
        r = self.core.handle("открой браузер да что мам")
        self.assertTrue(r.ok, r.text)
        self.assertEqual([it.name for it in r.intents], ["app.open"])
        self.assertEqual(self.opened[-1], "about:blank")

    def test_core_does_not_execute_negated_command(self):
        before = list(self.opened)
        r = self.core.handle("не открывай браузер")
        self.assertFalse(r.ok)
        self.assertEqual(self.opened, before)

    def test_app_open_steam_from_russian_phonetic_transcript(self):
        launched = []
        core, _, _, _ = make_core(app_launcher=lambda name: launched.append(name) or True)
        result = core.handle("открой с тим")
        self.assertTrue(result.ok, result.text)
        self.assertEqual(result.intents[0].name, "app.open")
        self.assertEqual(result.intents[0].slots["app"], "steam")
        self.assertEqual(launched, ["steam"])

    def test_steam_launcher_uses_fixed_windows_protocol_uri(self):
        startfile = MagicMock()            # внедрённая граница: реальный os.startfile не вызывается
        with patch("jarvisai.tools.builtin.sys.platform", "win32"):
            self.assertTrue(_launch_windows_app("steam", startfile=startfile))
        startfile.assert_called_once_with("steam://open/main")

    def test_app_open_unknown_name_fails_safely(self):
        result = self.run_tool("app.open", name="made-up-app")
        self.assertEqual(result.error_code, "not_found")

    def test_open_url_accepts_only_http(self):
        self.assertTrue(self.run_tool("web.open_url", url="https://example.com").ok)
        for bad in ("file:///C:/Windows/System32/cmd.exe", "javascript:alert(1)", "ms-settings:sound", "notaurl"):
            self.assertEqual(self.run_tool("web.open_url", url=bad).error_code, "invalid_args", bad)

    def test_browser_search_command_uses_search_results(self):
        """Путь «браузер не активен»: URL поиска идёт в поддельный opener; реальное foreground-окно не опрашивается."""
        sent_keys, sent_text = [], []
        core, _reg, _tmp, opened = make_core(
            browser_check=lambda: False,
            keyboard_sender=lambda keys: sent_keys.append(keys) or True,
            text_sender=lambda text: sent_text.append(text) or True)
        result = core.handle("напиши котики и мемы в поисковике")
        self.assertTrue(result.ok, result.text)
        self.assertEqual(result.intents[0].name, "browser.search")
        self.assertEqual(len(opened), 1)
        self.assertIn("q=%D0%BA%D0%BE%D1%82%D0%B8%D0%BA%D0%B8+%D0%B8+%D0%BC%D0%B5%D0%BC%D1%8B", opened[-1])
        self.assertEqual((sent_keys, sent_text), ([], []), "в неактивный браузер ничего не печатается")

    def test_browser_search_in_active_browser_types_into_omnibox(self):
        """Путь «браузер активен»: Ctrl+L, текст запроса, Enter - всё через поддельные отправители."""
        sent_keys, sent_text = [], []
        core, _reg, _tmp, opened = make_core(
            browser_check=lambda: True,
            keyboard_sender=lambda keys: sent_keys.append(keys) or True,
            text_sender=lambda text: sent_text.append(text) or True)
        result = core.handle("напиши котики и мемы в поисковике")
        self.assertTrue(result.ok, result.text)
        self.assertEqual(result.intents[0].name, "browser.search")
        self.assertEqual(sent_keys, [["ctrl", "l"], ["enter"]])
        self.assertEqual(sent_text, ["котики и мемы"])
        self.assertEqual(opened, [], "при активном браузере отдельная вкладка не открывается")

    def test_browser_search_never_queries_real_foreground_window(self):
        """Обе ветки изолированы: реальная проверка foreground-окна и реальные отправители не вызываются."""
        import jarvisai.tools.builtin as builtin
        for flag in (False, True):
            with patch.object(builtin, "_browser_is_foreground", side_effect=AssertionError("real foreground check")), \
                 patch.object(builtin, "_send_windows_keys", side_effect=AssertionError("real keys")), \
                 patch.object(builtin, "_send_windows_text", side_effect=AssertionError("real text")):
                core, _reg, _tmp, _opened = make_core(browser_check=lambda flag=flag: flag,
                                                      keyboard_sender=lambda keys: True,
                                                      text_sender=lambda text: True)
                self.assertTrue(core.handle("напиши котики и мемы в поисковике").ok)

    def test_browser_address_phrase_is_not_submitted(self):
        sent_keys, sent_text = [], []
        core, *_ = make_core(browser_check=lambda: True,
                             keyboard_sender=lambda keys: sent_keys.append(keys) or True,
                             text_sender=lambda text: sent_text.append(text) or True)
        result = core.handle("напиши в адресной строке example.com")
        self.assertTrue(result.ok, result.text)
        self.assertEqual(sent_text, ["example.com"])
        self.assertNotIn(["enter"], sent_keys)

    def test_search_encodes_query(self):
        self.run_tool("web.search", query="a b&c=d")
        self.assertIn("q=a+b%26c%3Dd", self.opened[-1])

    def test_create_folder_and_duplicate(self):
        r = self.run_tool("files.create_folder", name="Проект", location="desktop")
        self.assertTrue(r.ok)
        self.assertTrue((self.tmp / "Desktop" / "Проект").is_dir())
        self.assertEqual(self.run_tool("files.create_folder", name="Проект", location="desktop").error_code, "exists")

    def test_folder_names_are_validated(self):
        for bad in ("..\\evil", "a/b", "con", "x" * 200, "q?", "   ", "name."):
            if bad == "name.":
                self.assertEqual(safe_folder_name(bad), "name")
            else:
                self.assertIsNone(safe_folder_name(bad), bad)
        self.assertEqual(self.run_tool("files.create_folder", name="..\\evil").error_code, "invalid_args")
        self.assertFalse((self.tmp / "evil").exists())

    def test_protected_location_is_denied(self):
        (self.tmp / "Windows").mkdir()
        res = self.run_tool("files.create_folder", name="x", location=str(self.tmp / "Windows"))
        self.assertEqual(res.error_code, "denied")

    def test_find_files_skips_hidden_dirs(self):
        (self.tmp / "Desktop" / "договор.txt").write_text("x")
        (self.tmp / ".secret").mkdir()
        (self.tmp / ".secret" / "договор2.txt").write_text("x")
        res = self.run_tool("files.find", query="ДОГОВОР")
        self.assertTrue(res.ok)
        self.assertEqual(len(res.data["paths"]), 1)
        self.assertEqual(self.run_tool("files.find", query="нет-такого").error_code, "not_found")

    def test_find_files_matches_russian_pronunciation_of_english_filename(self):
        project = self.tmp / "Projects" / "Finance"
        project.mkdir(parents=True)
        (project / "budget.xlsx").write_text("x")
        (project / "invoice.pdf").write_text("x")
        (project / "quarterly_report.docx").write_text("x")
        (project / "SteamSetup.exe").write_text("x")
        budget = self.run_tool("files.find", query="бюджет")
        budget_phonetic = self.run_tool("files.find", query="баджет")
        invoice = self.run_tool("files.find", query="инвойс")
        report = self.run_tool("files.find", query="квотерли репорт")
        steam = self.run_tool("files.find", query="с тим")
        for result in (budget, budget_phonetic, invoice, report, steam):
            self.assertTrue(result.ok, result.message)
        self.assertTrue(budget.data["paths"][0].endswith("budget.xlsx"))
        self.assertTrue(budget_phonetic.data["paths"][0].endswith("budget.xlsx"))
        self.assertTrue(invoice.data["paths"][0].endswith("invoice.pdf"))
        self.assertTrue(report.data["paths"][0].endswith("quarterly_report.docx"))
        self.assertTrue(steam.data["paths"][0].endswith("SteamSetup.exe"))
        # English camel-case names are tokenized without losing their original spelling.
        camel = self.run_tool("files.find", query="steam setup")
        self.assertTrue(camel.ok, camel.message)
        self.assertTrue(camel.data["paths"][0].endswith("SteamSetup.exe"))

    def test_default_file_search_scans_the_user_profile_not_only_known_folders(self):
        home = Path(tempfile.mkdtemp())
        outside_known_dirs = home / "Projects" / "Jarvis"
        outside_known_dirs.mkdir(parents=True)
        target = outside_known_dirs / "release_notes.md"
        target.write_text("x")
        reg = ToolRegistry()
        register_builtin(reg, home=home, policy=PathPolicy(user_roots=[home]))
        result = reg.get("files.find").handler(query="release_notes.md")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(result.data["paths"][0], str(target))

    def test_system_info_real_values(self):
        r = self.run_tool("system.info", what="ram")
        self.assertTrue(r.ok)
        self.assertGreater(r.data["ram_total_gb"], 0)
        self.assertEqual(self.run_tool("system.info", what="gpu").error_code, "not_supported")   # без выдуманных чисел

    def test_known_dir_prefers_existing_localised_folder(self):
        home = Path(tempfile.mkdtemp())
        (home / "OneDrive" / "Desktop").mkdir(parents=True)
        self.assertEqual(known_dir("desktop", home), home / "OneDrive" / "Desktop")


class HistoryTests(unittest.TestCase):
    def test_typed_text_never_reaches_the_log(self):
        self.assertEqual(redact_args("keyboard.type", {"text": "пароль123"}), {"text": "<9 симв.>"})
        h = HistoryStore()
        self.addCleanup(h.close)          # иначе sqlite-соединение утекает (ResourceWarning на Python 3.13+)
        core, *_ = make_core(history=h, text_sender=lambda _text: True)
        core.handle("напечатай секретныйпароль")
        row = h.recent_actions(1)[0]
        self.assertNotIn("секретныйпароль", json.dumps(row, ensure_ascii=False))
        self.assertNotIn("секретныйпароль", " ".join(e.text for e in core.context.build()
                                                     if e.role == "action"))

    def test_actions_and_full_history_are_persisted_and_clearable(self):
        h = HistoryStore()
        self.addCleanup(h.close)          # иначе sqlite-соединение утекает (ResourceWarning на Python 3.13+)
        core, *_ = make_core(history=h)
        core.handle("найди в интернете кошки")
        self.assertEqual(h.recent_actions()[0]["tool"], "web.search")
        self.assertGreaterEqual(h.entry_count(), 3)             # реплика, действие, ответ
        h.clear()
        self.assertEqual((h.entry_count(), len(h.recent_actions())), (0, 0))


def _risky(calls):
    return ToolSpec("power.action", "power", (Param("action", str),), Risk.STRICT,
                    lambda action: (calls.append(action), ToolResult.success())[1])


class CoreTests(unittest.TestCase):
    def test_emergency_cancel_skips_remaining_steps_in_a_compound_plan(self):
        started, release = threading.Event(), threading.Event()
        calls = []

        def slow_open(url):
            calls.append(url)
            started.set()
            release.wait(2.0)
            return True

        class TwoSearches:
            def parse(self, _text):
                return [
                    Intent("web.search", {"query": "first", "engine": "google"}, 0.99, "en"),
                    Intent("web.search", {"query": "second", "engine": "google"}, 0.99, "en"),
                ]

        core, *_ = make_core(opener=slow_open, nlu=TwoSearches())
        replies = []
        thread = threading.Thread(target=lambda: replies.append(core.handle("run two actions")))
        thread.start()
        self.assertTrue(started.wait(1.0), "first action did not start")
        core.request_cancel()
        release.set()
        thread.join(2.0)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(calls), 1, "second action must be skipped after stop")
        self.assertTrue(replies[0].ok)
        self.assertIn("cancel", replies[0].text.casefold())

    def test_simple_command_short_answer_and_states(self):
        states = []
        core, _, _, opened = make_core(on_state=states.append)
        r = core.handle("найди в интернете погоду в Москве")
        self.assertTrue(r.ok)
        self.assertIn(r.text, ("Готово", "Так точно", "Задача выполнена"))
        self.assertEqual(states, [AssistantState.THINKING, AssistantState.ACTING, AssistantState.IDLE])
        self.assertIn("google.com", opened[0])

    def test_english_answers_in_english(self):
        core, *_ = make_core()
        self.assertIn(core.handle("search for cheap flights").text, ("Done", "Right away", "Task complete"))

    def test_spoken_app_name_is_localised(self):
        from jarvisai.agent.responder import display_app
        self.assertEqual((display_app("browser", "ru"), display_app("browser", "en"), display_app("Blender", "ru")),
                         ("браузер", "browser", "Blender"))

    def test_chat_is_refused_briefly(self):
        core, *_ = make_core()
        r = core.handle("расскажи анекдот")
        self.assertIn("ИИ-чат", r.text)
        self.assertEqual(r.results, [])

    def test_unknown_command_asks_to_repeat_and_is_error_state(self):
        core, *_ = make_core()
        r = core.handle("абракадабра хрень")
        self.assertFalse(r.ok)
        self.assertEqual(r.state, AssistantState.ERROR)

    def test_unknown_command_uses_optional_local_conversation_fallback(self):
        calls = []
        def fallback(text, lang):
            calls.append((text, lang))
            return "Я не могу выполнить это действие, но могу объяснить, как оно работает."
        core, *_ = make_core(unknown_responder=fallback)
        reply = core.handle("сделай что-нибудь необычное")
        self.assertTrue(reply.ok)
        self.assertEqual(reply.text, "Я не могу выполнить это действие, но могу объяснить, как оно работает.")
        self.assertEqual(calls, [("сделай что-нибудь необычное", "ru")])
        self.assertEqual(reply.results, [])

    def test_free_conversation_intent_uses_local_fallback(self):
        calls = []
        core, *_ = make_core(unknown_responder=lambda text, lang: calls.append((text, lang)) or "Ответ на вопрос")
        reply = core.handle("почему небо голубое")
        self.assertTrue(reply.ok)
        self.assertEqual(reply.text, "Ответ на вопрос")
        self.assertEqual(calls, [("почему небо голубое", "ru")])
        self.assertEqual(reply.results, [])

    def test_unknown_fallback_never_executes_tools(self):
        ran = []
        core, *_ = make_core(extra=[ToolSpec("test.never", "must not run", (), Risk.SAFE,
                                             lambda: ran.append(True) or ToolResult.success("bad"))],
                             unknown_responder=lambda _text, _lang: "Я не выполнил это действие.")
        reply = core.handle("сделай неизвестное действие")
        self.assertTrue(reply.ok)
        self.assertEqual(ran, [])
        self.assertEqual(reply.results, [])

    def test_fallback_unavailable_gives_clear_local_model_hint(self):
        core, *_ = make_core(unknown_responder=lambda _text, _lang: None)
        reply = core.handle("объясни мне квантовую запутанность")
        self.assertTrue(reply.ok)
        self.assertIn("локальную модель", reply.text)

    def test_planner_unavailable_request_uses_local_fallback(self):
        calls = []

        class StubNlu:
            def parse(self, text):
                return [Intent("window.minimize_all", {}, 0.99, "ru", text)]

        core, *_ = make_core(nlu=StubNlu(),
                             unknown_responder=lambda text, lang: calls.append((text, lang)) or "Эта операция пока не поддерживается.")
        # Simulate a build where this recognized planner tool is not registered.
        core._planner._reg = ToolRegistry()
        reply = core.handle("сделай что-нибудь с окнами")
        self.assertTrue(reply.ok)
        self.assertEqual(reply.text, "Эта операция пока не поддерживается.")
        self.assertEqual(calls, [("сделай что-нибудь с окнами", "ru")])
        self.assertEqual(reply.results, [])

    def test_entitlement_denial_never_falls_through_to_local_fallback(self):
        calls = []
        core, *_ = make_core(
            unknown_responder=lambda text, lang: calls.append((text, lang)) or "Не должен вызываться",
            gate=lambda _tool: ToolResult.failure("plan_required", "blocked"),
        )
        reply = core.handle("сверни все окна")
        self.assertFalse(reply.ok)
        self.assertEqual(calls, [])

    def test_wake_acknowledgements_are_varied_and_language_aware(self):
        core, *_ = make_core()
        russian = [core.wake_acknowledgement("ru") for _ in range(10)]
        english = [core.wake_acknowledgement("en") for _ in range(10)]
        self.assertGreater(len(set(russian)), 1)
        self.assertGreater(len(set(english)), 1)
        self.assertTrue(all(item in core._resp._WAKE_ACKS["ru"] for item in russian))
        self.assertTrue(all(item in core._resp._WAKE_ACKS["en"] for item in english))

    def test_clarification_flow_fills_slot_and_continues_the_rest(self):
        core, _, tmp, opened = make_core()
        r = core.handle("создай папку на рабочем столе и найди в интернете кошки")
        self.assertTrue(r.needs_input)
        self.assertEqual(r.text, "Как назвать папку?")
        self.assertEqual(opened, [])                            # поиск ждёт своей очереди
        r = core.handle("Отчёты")
        self.assertTrue((tmp / "Desktop" / "Отчёты").is_dir())
        self.assertEqual(len(opened), 1)                        # хвост фразы выполнен после ответа

    def test_clarification_rejects_unusable_answer_and_can_be_cancelled(self):
        core, *_ = make_core()
        self.assertTrue(core.handle("поставь громкость").needs_input)
        r = core.handle("красный")
        self.assertTrue(r.needs_input)                          # число не названо → спрашиваем снова
        self.assertEqual(core.handle("отмена").text, "Отменено")
        self.assertIsNone(core.dialogue.pending)

    def test_new_command_while_waiting_drops_the_question(self):
        core, _, _, opened = make_core()
        core.handle("создай папку")
        core.handle("найди в интернете погоду")
        self.assertIsNone(core.dialogue.pending)
        self.assertEqual(len(opened), 1)

    def test_context_youtube_follow_up(self):
        core, _, _, opened = make_core()
        core.handle("открой ютуб")
        core.handle("найди видео по Python")
        self.assertIn("youtube.com/results?search_query=Python", opened[-1])

    def test_followup_search_after_youtube_does_not_stick_forever(self):
        core, _, _, opened = make_core()
        core.handle("открой ютуб")
        core.handle("найди рецепт борща")                      # без слова «видео»: контекст ютуба ещё жив…
        core.handle("найди в интернете погоду")                # …но после следующей команды сброшен
        self.assertIn("google.com", opened[-1])

    def test_pronoun_resolves_to_last_app(self):
        calls = []
        closer = lambda name=None: (calls.append(name), ToolResult.success())[1]
        core, *_ = make_core(app_closer=closer, app_launcher=lambda name: True)
        core.handle("открой дискорд")
        core.handle("закрой его")
        core.handle("закрой эту программу")
        self.assertEqual(calls, ["discord", None])

    def test_repeat_runs_last_plan_again(self):
        core, _, _, opened = make_core()
        self.assertEqual(core.handle("повтори").text, "Повторять нечего")
        core.handle("найди в интернете кошки")
        core.handle("повтори")
        self.assertEqual(len(opened), 2)

    def test_strict_action_needs_ui_confirmation_voice_is_not_enough(self):
        calls = []
        scheduler = lambda action: (calls.append(action), ToolResult.success("test", action=action))[1]
        core, *_ = make_core(confirm=lambda r: Channel.VOICE, power_scheduler=scheduler)
        r = core.handle("выключи компьютер")
        self.assertEqual((calls, r.text), ([], "Отменено"))
        core, *_ = make_core(confirm=lambda r: Channel.UI, power_scheduler=scheduler)
        core.handle("выключи компьютер")
        self.assertEqual(calls, ["shutdown"])

    def test_confirmation_request_describes_the_action(self):
        seen = []
        core, *_ = make_core(confirm=lambda r: seen.append(r) or None,
                             power_scheduler=lambda action: ToolResult.success("test", action=action))
        core.handle("перезагрузи компьютер")
        self.assertEqual((seen[0].tool, seen[0].args), ("power.action", {"action": "restart"}))

    def test_failed_step_stops_the_chain_and_reports(self):
        core, _, _, opened = make_core()
        r = core.handle("найди файл нетакого и найди в интернете кошки")
        self.assertFalse(r.ok)
        self.assertEqual(opened, [])
        self.assertIn("Не нашёл", r.text)

    def test_cross_step_reference_app_info(self):
        calls = []
        info = ToolSpec("window.active_info", "i", (), Risk.SAFE, lambda: ToolResult.success("", title="Blender"))
        core, _, _, opened = make_core(extra=[info])
        core.handle("найди информацию об этой программе")
        self.assertIn("Blender", opened[0].replace("%20", " ").replace("+", " "))

    def test_missing_reference_fails_cleanly(self):
        info = ToolSpec("window.active_info", "i", (), Risk.SAFE, lambda: ToolResult.success("", other=1))
        core, _, _, opened = make_core(extra=[info])
        self.assertFalse(core.handle("что это за программа").ok)
        self.assertEqual(opened, [])

    def test_crashing_tool_does_not_crash_core(self):
        def boom(text):
            raise RuntimeError("x")
        core, *_ = make_core(text_sender=boom)
        r = core.handle("напечатай привет")
        self.assertFalse(r.ok)
        self.assertEqual(core.handle("найди в интернете кошки").ok, True)

    def test_unexpected_exception_is_contained(self):
        core, *_ = make_core()
        core._nlu = type("Broken", (), {"parse": lambda self, t: 1 / 0})()
        r = core.handle("любая фраза")
        self.assertEqual((r.ok, r.state), (False, AssistantState.ERROR))

    def test_stray_yes_has_nothing_to_confirm(self):
        core, *_ = make_core()
        self.assertEqual(core.handle("да").text, "Сейчас нечего подтверждать")

    def test_core_works_without_any_llm_or_history(self):
        core, *_ = make_core()
        self.assertTrue(core.handle("привет").ok)

    def test_core_answers_basic_identity_questions_locally(self):
        core, *_ = make_core()
        identity = core.handle("Джарвис, кто ты?")
        ai = core.handle("Ты искусственный интеллект?")
        self.assertIn("JarvisAI", identity.text)
        self.assertIn("Да", ai.text)
        person = core.handle("Ты человек?")
        self.assertIn("Нет", person.text)
        self.assertNotIn("Chat with AI", identity.text)

    def test_context_accounting_and_independent_limit(self):
        core, *_ = make_core(context_tokens=28_000)
        u0 = core.context.usage()
        self.assertEqual(u0.limit, 28_000)
        self.assertGreater(u0.overhead, 0)                      # описания инструментов учтены
        core.handle("найди в интернете кошки")
        self.assertGreater(core.context.usage().used, u0.used)
        core.set_context_limit(48_000)
        self.assertEqual(core.context.usage().limit, 48_000)

    def test_clear_history_removes_conversation_but_keeps_action_audit(self):
        history = HistoryStore()
        self.addCleanup(history.close)
        core, *_ = make_core(history=history)
        core.handle("найди в интернете кошки")
        self.assertGreater(history.conversation_count(), 0)
        self.assertGreater(len(history.recent_actions()), 0)
        core.clear_history()
        self.assertEqual(history.conversation_count(), 0)
        self.assertEqual(history.entry_count(), 0)
        self.assertGreater(len(history.recent_actions()), 0)
        self.assertEqual(core.context.build(), [])

    def test_context_compresses_but_full_history_is_kept(self):
        h = HistoryStore()
        self.addCleanup(h.close)          # иначе sqlite-соединение утекает (ResourceWarning на Python 3.13+)
        core, *_ = make_core(history=h, context_tokens=2_000)
        for i in range(60):
            core.handle(f"найди в интернете кошки номер {i}")
        self.assertFalse(core.context.usage().over_limit)
        self.assertGreaterEqual(h.entry_count(), 180)            # ничего не потеряно, хотя контекст сжат

    def test_refresh_tools_after_stage5_registration(self):
        core, reg, *_ = make_core()
        before = core.context.usage().overhead
        reg.register(ToolSpec("window.active_info", "Информация об активном окне", (), Risk.SAFE,
                              lambda: ToolResult.success(title="Test window")))
        core.refresh_tools()
        self.assertGreater(core.context.usage().overhead, before)
        self.assertTrue(core.handle("напечатай hello").ok is False)  # Linux test host has no Windows input API



class CompoundPhraseRegressionTests(unittest.TestCase):
    def test_a_zatem_splits_cleanly(self):
        got = default_nlu().parse("Открой Discord, а затем перейди в браузер")
        self.assertEqual([i.name for i in got], ["app.open", "window.switch"])
        self.assertEqual(got[0].slots["app"], "discord")
        self.assertEqual(got[1].slots.get("app"), "browser")


if __name__ == "__main__":
    unittest.main()
