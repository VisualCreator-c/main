"""Stage 6.6C: понимание речи без Windows — фонетика, ремонт ASR, каталог приложений, NLU, калибровка уверенности."""
from __future__ import annotations

import unittest

from jarvisai.agent.nlu import default_nlu
from jarvisai.apps.discovery import AppEntry
from jarvisai.understanding.appmatch import HIGH_MIN, AppUnderstanding
from jarvisai.understanding.filecmd import has_explicit_extension, parse_open_with, with_default_extension
from jarvisai.understanding.phonetics import skeleton, token_similarity
from jarvisai.understanding.repair import repair_command


def _entry(app_id: str, name: str, kind: str = "exe", **kw) -> AppEntry:
    path = "" if kind == "packaged" else f"C:\\Apps\\{app_id}\\{kw.pop('exe', app_id)}.exe"
    return AppEntry(app_id, name, "test", kind, path=path, **kw)


CATALOG = [
    _entry("mcl", "Minecraft Launcher", "packaged", aumid="Microsoft.4297127D64EC6_8wekyb3d8bbwe!Minecraft"),
    _entry("mc", "Minecraft for Windows", "packaged", aumid="Microsoft.MinecraftUWP_8wekyb3d8bbwe!App"),
    _entry("vsc", "Visual Studio Code", exe="Code"), _entry("vs", "Visual Studio 2022", exe="devenv"),
    _entry("chrome", "Google Chrome"), _entry("disc", "Discord"), _entry("np", "Notepad"), _entry("npp", "Notepad++"),
    _entry("tg", "Telegram"), _entry("steam", "Steam"), _entry("word", "Microsoft Word", exe="WINWORD"),
    _entry("obs", "OBS Studio"), _entry("py", "Python 3.12"), _entry("spot", "Spotify"),
    _entry("edge", "Microsoft Edge", exe="msedge"), _entry("ff", "Firefox"),
    _entry("calc", "Calculator", "packaged", aumid="Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"),
]
APPS = AppUnderstanding(lambda: CATALOG)


class PhoneticsTests(unittest.TestCase):
    def test_ru_en_pairs_sound_alike(self):
        for ru, en in [("лаунчер", "launcher"), ("майнкрафт", "minecraft"), ("вижуал", "visual"),
                       ("студио", "studio"), ("дискорд", "discord"), ("хром", "chrome"), ("вс", "vs")]:
            self.assertGreaterEqual(token_similarity(ru, en), 0.85, (ru, en))

    def test_unrelated_words_are_far(self):
        for a, b in [("черт", "launcher"), ("черт", "chrome"), ("блокнот", "steam"), ("файл", "discord")]:
            self.assertLess(token_similarity(a, b), 0.5, (a, b))

    def test_skeleton_is_script_independent(self):
        self.assertEqual(skeleton("telegram"), skeleton("телеграм"))


class RepairTests(unittest.TestCase):
    def test_file_noun_and_verb_repairs(self):
        cases = {"создай фал": "создай файл", "создай фаил заметки": "создай файл заметки",
                 "открои хром": "открой хром", "за пусти дискорд": "запусти дискорд",
                 "от крой блокнот": "открой блокнот", "запусте дискорд": "запусти дискорд"}
        for src, want in cases.items():
            self.assertEqual(repair_command(src).text, want, src)

    def test_exact_commands_and_user_arguments_are_untouched(self):
        for text in ["закрой гугл хром", "открой вс код", "запусти VS Code", "создай файл фал.txt",
                     "создай папку фал", "создай файл a.txt с текстом фал фал", "создай фару",
                     "верни закрытую вкладку", "брось дискорд на передний план", "откройб раузер"]:
            r = repair_command(text)
            self.assertEqual(r.text, text, text)
            self.assertFalse(r.changed, text)

    def test_open_close_never_swap(self):
        self.assertEqual(repair_command("закрой хром").text, "закрой хром")
        self.assertEqual(repair_command("открой хром").text, "открой хром")

    def test_file_content_is_protected(self):
        r = repair_command("создай фал с текстом создай фал")
        self.assertEqual(r.text, "создай файл с текстом создай фал")


# (сказанное, ожидаемое имя в каталоге | None). None = ни при каких условиях не запускать «high».
APP_CORPUS = [
    ("майнкрафт лаунж черт", "Minecraft Launcher"), ("майнкрафт лаунчер", "Minecraft Launcher"),
    ("майнкрафт ланчер", "Minecraft Launcher"), ("майн крафт лаун чер", "Minecraft Launcher"),
    ("minecraft launcher", "Minecraft Launcher"), ("майнкрафт", "Minecraft for Windows"),
    ("вижуал студио код", "Visual Studio Code"), ("вижуал студия код", "Visual Studio Code"),
    ("вс код", "Visual Studio Code"), ("vs code", "Visual Studio Code"), ("visual studio code", "Visual Studio Code"),
    ("вижуал студио", "Visual Studio 2022"), ("гугл хром", "Google Chrome"), ("хром", "Google Chrome"),
    ("google chrome", "Google Chrome"), ("дискорд", "Discord"), ("в дискорде", "Discord"), ("discord", "Discord"),
    ("ноутпад", "Notepad"), ("блокнот", "Notepad"), ("ноутпад плюс плюс", "Notepad++"), ("notepad++", "Notepad++"),
    ("телеграм", "Telegram"), ("стим", "Steam"), ("ворд", "Microsoft Word"), ("обс", "OBS Studio"),
    ("калькулятор", "Calculator"), ("спотифай", "Spotify"), ("файрфокс", "Firefox"),
    # не установлено или не похоже: ни в коем случае не «high»
    ("опера", None), ("ватсап", None), ("фотошоп", None), ("яндекс браузер", None), ("блендер", None),
    ("загрузчик драйверов", None), ("пейнт", None), ("зум", None), ("слак", None), ("геншин", None),
    ("черт", None), ("файл", None), ("пожалуйста", None),
]


class AppMatchCalibrationTests(unittest.TestCase):
    def test_no_wrong_high_confidence_and_good_recovery(self):
        wrong, recovered, positives = [], 0, 0
        for spoken, want in APP_CORPUS:
            m = APPS.interpret(spoken)
            if want is None:
                if m.status == "found":
                    wrong.append((spoken, m.name))
                continue
            positives += 1
            if m.status == "found":
                if m.name != want:
                    wrong.append((spoken, m.name))
                else:
                    recovered += 1
        self.assertEqual(wrong, [], "high-confidence решения обязаны быть верными")
        self.assertGreaterEqual(recovered / positives, 0.95)

    def test_minecraft_vs_launcher(self):
        self.assertEqual(APPS.interpret("майнкрафт").name, "Minecraft for Windows")
        self.assertEqual(APPS.interpret("майнкрафт лаунж").name, "Minecraft Launcher")

    def test_visual_studio_vs_code_never_swapped(self):
        self.assertEqual(APPS.interpret("вижуал студио код").name, "Visual Studio Code")
        only_code = AppUnderstanding(lambda: [e for e in CATALOG if e.app_id == "vsc"])
        m = only_code.interpret("вижуал студио")
        self.assertNotEqual(m.status, "found", "Visual Studio не должна молча превращаться в VS Code")

    def test_notepad_vs_notepad_plus_plus(self):
        self.assertEqual(APPS.interpret("notepad").name, "Notepad")
        self.assertEqual(APPS.interpret("notepad plus plus").name, "Notepad++")

    def test_without_catalog_confirmation_never_high(self):
        static_only = AppUnderstanding(None)
        for spoken in ("вижуал студио код", "дискорд", "майнкрафт лаунчер"):
            m = static_only.interpret(spoken)
            self.assertFalse(m.catalog_available)
            self.assertNotEqual(m.status, "found", spoken)
            self.assertLess(m.confidence, HIGH_MIN)

    def test_ambiguous_close_rivals(self):
        twins = [_entry("a", "Photo Editor Pro"), _entry("b", "Photo Editor Lite")]
        m = AppUnderstanding(lambda: twins).interpret("фото эдитор")
        self.assertIn(m.status, {"ambiguous", "confirm", "not_found"})
        self.assertNotEqual(m.status, "found")

    def test_never_invents_applications(self):
        m = AppUnderstanding(lambda: CATALOG).interpret("квантовый симулятор")
        self.assertEqual(m.status, "not_found")
        self.assertIsNone(m.candidate)


class NluSpecExamples(unittest.TestCase):
    def setUp(self):
        self.nlu = default_nlu()

    def one(self, text):
        intents = self.nlu.parse(text)
        self.assertEqual(len(intents), 1, intents)
        return intents[0]

    def test_create_file_recovery(self):
        it = self.one("создай фал заметки")
        self.assertEqual(it.name, "files.create_file")
        self.assertEqual(it.slots["file_name"], "заметки")
        self.assertTrue(it.repairs)

    def test_bare_create_file_asks_for_name_not_folder(self):
        it = self.one("создай фал")
        self.assertEqual(it.name, "files.create_file")
        self.assertNotIn("file_name", it.slots)

    def test_typed_file(self):
        it = self.one("создай Python файл")
        self.assertEqual((it.name, it.slots.get("file_type")), ("files.create_file", "py"))
        it = self.one("создай Python файл тест")
        self.assertEqual((it.slots["file_name"], it.slots["file_type"]), ("тест", "py"))

    def test_open_with_editor(self):
        it = self.one("открой заметки в вижуал студио код")
        self.assertEqual(it.name, "files.open_with")
        self.assertEqual((it.slots["file_name"], it.slots["app"]), ("заметки.txt", "vscode"))

    def test_open_file_in_notepad_plus_plus_needs_file_name(self):
        it = self.one("открой файл в Notepad++")
        self.assertEqual((it.name, it.slots["app"]), ("files.open_with", "notepadpp"))
        self.assertNotIn("file_name", it.slots)

    def test_open_with_does_not_hijack_sites_or_apps(self):
        for text in ("открой youtube в chrome", "открой калькулятор в блокноте", "открой ссылку в браузере"):
            self.assertNotEqual(self.one(text).name, "files.open_with", text)

    def test_spec_table(self):
        want = {"открой вс код": ("app.open", "vscode"), "закрой гугл хром": ("app.close", "chrome"),
                "запусти Discord": ("app.open", "discord"), "закрой Minecraft Launcher": ("app.close", "minecraft_launcher"),
                "открой Google Chrome": ("app.open", "chrome"), "открой VS Code": ("app.open", "vscode"),
                "открой майнкрафт лаунчер": ("app.open", "minecraft_launcher")}
        for text, (name, app) in want.items():
            it = self.one(text)
            self.assertEqual((it.name, it.slots.get("app")), (name, app), text)
        self.assertEqual(self.one("сверни все окна").name, "window.minimize_all")
        it = self.one("нажми сохранить")
        self.assertEqual((it.name, it.slots["element"]), ("ui.click", "сохранить"))
        self.assertEqual(self.one("открой settings").name, "jarvis.ui.navigate")

    def test_technical_identifiers_are_preserved(self):
        it = self.one("создай файл Notes_v2.1.TXT")
        self.assertEqual(it.slots["file_name"], "Notes_v2.1.TXT")
        self.assertFalse(it.repairs)

    def test_negated_and_similar_commands_not_flipped(self):
        self.assertEqual(self.one("не открывай хром").name, "unknown")
        self.assertEqual(self.one("закрой хром").name, "app.close")


class ExtensionTests(unittest.TestCase):
    def test_default_extension(self):
        self.assertEqual(with_default_extension("заметки"), "заметки.txt")
        self.assertEqual(with_default_extension("tool", "py"), "tool.py")
        self.assertEqual(with_default_extension("a.md"), "a.md")
        self.assertEqual(with_default_extension("v1.2"), "v1.2.txt")
        self.assertTrue(has_explicit_extension("main.py"))
        self.assertFalse(has_explicit_extension("main"))

    def test_open_with_parser_direct(self):
        self.assertEqual(parse_open_with("open report in notepad").file_name, "report.txt")
        self.assertIsNone(parse_open_with("open report in chrome"))


if __name__ == "__main__":
    unittest.main()
