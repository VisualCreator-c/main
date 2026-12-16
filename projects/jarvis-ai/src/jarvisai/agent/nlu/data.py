"""Генератор обучающих примеров: шаблоны × словари × «шум» речи (ru/en). Детерминирован по seed.

Проверочный набор (data/nlu/eval.jsonl) написан ВРУЧНУЮ отдельно и в обучении не участвует:
метрики на синтетике были бы завышены.
"""
from __future__ import annotations

import random

APPS_RU = ["браузер", "хром", "проводник", "калькулятор", "блокнот", "дискорд", "телеграм", "спотифай", "стим", "ворд",
           "эксель", "диспетчер задач", "пейнт", "терминал", "firefox", "obs", "vs code", "фотошоп", "ватсап", "скайп",
           "зум", "яндекс музыку", "майнкрафт", "майнкрафт лаунчер", "minecraft launcher", "блендер"]
APPS_EN = ["browser", "chrome", "explorer", "calculator", "notepad", "discord", "telegram", "spotify", "steam", "word",
           "excel", "task manager", "paint", "terminal", "firefox", "obs", "vs code", "photoshop", "whatsapp", "skype",
           "zoom", "minecraft", "minecraft launcher", "blender", "slack"]
SITES = ["youtube", "ютуб", "google", "гугл", "github", "вк", "вконтакте", "яндекс", "wikipedia", "twitch", "mail.ru",
         "ozon.ru", "example.com", "habr.com"]
QUERIES_RU = ["погоду в Москве", "рецепт борща", "курс доллара", "новости", "как приготовить пасту", "python уроки",
              "лучшие фильмы 2024", "расписание поездов", "что такое нейросеть", "как перезагрузить роутер",
              "отзывы на айфон", "ближайшая аптека", "перевод слова apple", "погода на завтра"]
QUERIES_RU += ["процессоры intel", "компьютерные игры", "высота эвереста", "столица франции", "курсы английского"]
QUERIES_EN = ["weather in London", "pasta recipe", "dollar exchange rate", "latest news", "python tutorial",
              "best movies 2024", "train schedule", "what is a neural network", "how to reset a router",
              "iphone reviews", "nearest pharmacy", "translate apple to french"]
FOLDERS = ["проект", "Отчеты", "фото", "новая папка", "работа", "школа", "backup", "Project", "New Folder", "photos",
           "work", "docs", "музыка 2024", "игры"]
LOCS_RU = ["на рабочем столе", "в документах", "в загрузках", "на диске D", "в изображениях"]
LOCS_EN = ["on the desktop", "in documents", "in downloads", "on drive D", "in pictures"]
FILES = ["проект", "отчет", "договор", "резюме", "курсовая", "report", "invoice", "resume", "notes", "budget"]
TEXTS = ["привет, как дела", "добрый день коллеги", "встреча завтра в десять", "hello world", "thank you very much",
         "see you tomorrow", "мой адрес электронной почты", "купить молоко и хлеб"]
SETTINGS = ["звука", "сети", "bluetooth", "экрана", "обновлений", "приложений", "батареи", "принтеров", "sound",
            "network", "display", "updates", "apps", "battery", "privacy", "language"]
KEYS = ["контрол си", "ctrl c", "ctrl v", "альт таб", "alt tab", "энтер", "enter", "эскейп", "escape", "таб", "tab",
        "виндовс д", "win d", "контрол зет", "ctrl z", "f5", "пробел", "space", "копировать", "вставить", "undo", "save"]
NUMS = ["10", "20", "25", "30", "40", "50", "60", "70", "75", "80", "100", "пятьдесят", "тридцать", "сорок пять",
        "ten", "fifty", "seventy", "twenty five", "sixty"]
CHAT_TOPICS = ["динозавры", "любовь", "философия", "экономика", "искусство", "спорт", "медицина", "история Рима",
               "dinosaurs", "love", "philosophy", "the economy", "art", "sports", "medicine", "ancient Rome"]
CHAT_WHY_RU = ["небо голубое", "птицы летают", "люди спят", "море соленое", "звезды мерцают"]
CHAT_WHY_EN = ["birds fly", "people sleep", "the sea is salty", "stars twinkle", "dogs bark"]
CHAT_WRITE_RU = ["рассказ", "стих", "песню"]
CHAT_WRITE_EN = ["a story", "a poem", "a song"]
INFO = ["процессоре", "памяти", "видеокарте", "диске", "компьютере", "системе", "cpu", "ram", "gpu", "disk", "system", "pc"]

# шаблон: {a}=приложение, {s}=сайт, {q}=запрос, {f}=папка, {l}=место, {fl}=файл, {t}=текст, {st}=настройки,
#         {k}=клавиши, {n}=число, {i}=информация о системе
T: dict[str, tuple[list[str], list[str]]] = {
    "app.open": (["открой {a}", "запусти {a}", "включи {a}", "запусти приложение {a}", "открой программу {a}",
                  "открой мне {a}", "а теперь запусти {a}", "{a} открой", "стартани {a}", "хочу открыть {a}", "пожалуйста открой {a}", "открой {a} пожалуйста"],
                 ["open {a}", "launch {a}", "start {a}", "run {a}", "open the {a} app", "fire up {a}",
                  "can you open {a}", "bring up {a}", "i want to open {a}", "start the {a}",
                  "open the {a}", "open my {a}", "launch the {a}", "please open the {a}", "open up the {a}"]),
    "app.close": (["закрой {a}", "закрой приложение {a}", "закрой программу {a}", "выключи {a}", "закрой {a} пожалуйста",
                   "закрой его", "закрой это приложение", "закрой эту программу", "убери {a}"],
                  ["close {a}", "quit {a}", "close the {a} app", "exit {a}", "close it", "close this app", "shut {a}",
                   "please close {a}"]),
    "app.info": (["найди информацию об этой программе", "что это за программа", "расскажи об этом приложении",
                  "найди информацию об этом приложении", "узнай что это за приложение", "что за программа открыта"],
                 ["find information about this program", "what is this program", "look up this app",
                  "tell me about this application", "find info about this app", "what app is this"]),
    "window.minimize_all": (["сверни все окна", "сверни все", "покажи рабочий стол", "убери все окна", "свернуть все окна",
                             "скрой все окна", "сворачивай все окна"],
                            ["minimize all windows", "show desktop", "minimize everything", "hide all windows",
                             "show the desktop", "minimize all"]),
    "window.minimize": (["сверни окно", "сверни текущее окно", "сверни это окно", "свернуть окно", "сверни его",
                         "убери это окно вниз", "сверни программу"],
                        ["minimize the window", "minimize this window", "minimize the current window", "minimize it",
                         "minimize window", "minimize this app"]),
    "window.maximize": (["разверни окно", "разверни текущее окно", "разверни на весь экран", "разверни это окно",
                         "окно на весь экран", "максимизируй окно", "раскрой окно", "разверни его"],
                        ["maximize the window", "maximize this window", "make it fullscreen", "maximize the current window",
                         "full screen this window", "maximize it", "expand the window"]),
    "window.restore": (["восстанови окно", "верни окно как было", "верни прежний размер окна", "восстанови размер окна",
                        "разверни обратно окно"],
                       ["restore the window", "restore this window", "restore window size", "bring the window back",
                        "un-maximize the window"]),
    "window.close": (["закрой окно", "закрой текущее окно", "закрой это окно", "закрой активное окно"],
                     ["close the window", "close this window", "close the current window", "close the active window",
                      "close window"]),
    "window.switch": (["переключись на другое окно", "переключи окно", "следующее окно", "переключись на {a}", "перейди в {a}",
                       "покажи другое окно", "смени окно", "переключись на предыдущее окно"],
                      ["switch window", "switch to another window", "next window", "switch to {a}", "go to {a}",
                       "alt tab to {a}", "change window", "switch to the previous window"]),
    "browser.search": (["напиши {q} в поисковике", "напиши в поисковике {q}", "введи {q} в поисковик",
                         "напечатай {q} в поисковой строке", "впиши {q} в поле поиска браузера"], []),
    "web.search": (["найди в интернете {q}", "найди {q}", "поищи {q}", "загугли {q}", "найди {q} в интернете",
                    "найди информацию о {q}", "поищи информацию про {q}", "найди информацию про {q}", "погугли {q}", "поищи в гугле {q}", "найди в яндексе {q}", "ищи {q}"],
                   ["search for {q}", "google {q}", "find {q} on the internet", "look up {q}", "search the web for {q}",
                    "find information about {q}", "search online for {q}", "find {q}"]),
    "web.youtube": (["найди на ютубе {q}", "найди видео по {q}", "открой ютуб и найди {q}", "найди видео про {q}",
                     "покажи видео {q} на youtube", "поищи видео {q}", "найди ролик {q}"],
                    ["search youtube for {q}", "find videos about {q}", "find {q} on youtube", "show me videos about {q}",
                     "search for {q} video", "youtube search {q}"]),
    "web.open_site": (["открой сайт {s}", "зайди на {s}", "перейди на {s}", "открой {s} в браузере", "открой {s} сайт",
                       "открой ютуб", "открой гитхаб", "зайди на сайт {s}"],
                      ["open the {s} website", "go to {s}", "open {s} in the browser", "visit {s}", "open site {s}",
                       "navigate to {s}", "open youtube", "open github"]),
    "files.create_folder": (["создай папку {f}", "создай папку {l}", "создай папку {f} {l}", "создай новую папку {l}",
                             "сделай папку {f}", "создай папку с названием {f} {l}", "создай папку"],
                            ["create a folder {f}", "create a folder {l}", "make a new folder {f} {l}", "create folder named {f}",
                             "create a new folder", "make a folder called {f} {l}"]),
    "files.find": (["найди файл {fl}", "найди файл с названием {fl}", "поищи файл {fl}", "где файл {fl}",
                    "найди документ {fl}", "найди на компьютере файл {fl}"],
                   ["find file {fl}", "find the file named {fl}", "search for file {fl}", "locate the file {fl}",
                    "find a document called {fl}", "look for file {fl} on my computer"]),
    "files.open_folder": (["открой папку {l}", "открой загрузки", "открой документы", "открой папку {f}", "открой диск D",
                           "покажи папку загрузки", "открой рабочий стол в проводнике", "покажи что лежит на диске C",
                           "покажи содержимое {l}"],
                          ["open the downloads folder", "open documents", "open folder {f}", "open drive D",
                           "show my downloads folder", "open the folder {f}", "show what is on drive E", "show the contents of {l}"]),
    "system.open_settings": (["открой настройки windows", "открой настройки {st}", "открой параметры системы",
                              "открой настройки", "зайди в настройки {st}", "открой параметры {st}"],
                             ["open windows settings", "open {st} settings", "open system settings", "open settings",
                              "go to {st} settings", "open the settings app"]),
    "system.info": (["покажи информацию о {i}", "сколько оперативной памяти", "какая у меня видеокарта", "какой у меня процессор",
                     "сколько свободно на диске", "характеристики компьютера", "характеристики моего пк",
                     "характеристики пк", "сколько памяти используется", "загрузка процессора",
                     "сколько ядер у процессора", "сколько потоков у процессора", "какая у меня операционная система"],
                    ["show system information", "how much ram do i have", "what graphics card do i have",
                     "what is my cpu", "how much disk space is free", "pc specs", "show {i} usage", "cpu usage",
                     "how many cpu cores", "what operating system am i running"]),
    "system.performance": (["открой производительность", "открой вкладку производительность", "покажи производительность компьютера",
                            "покажи загрузку компьютера", "открой монитор производительности", "открой диспетчер задач",
                            "посмотри производительность пк", "как работает компьютер сейчас"],
                           ["open performance", "show pc performance", "open task manager", "open performance monitor",
                            "show system load", "check computer performance"]),
    "system.screenshot": (["сделай скриншот", "сделай снимок экрана", "скриншот", "сделай скриншот окна", "сфотографируй экран",
                           "заскринь экран", "сделай скрин"],
                          ["take a screenshot", "screenshot", "capture the screen", "take a screenshot of the window",
                           "grab a screenshot", "snap the screen"]),
    "volume.up": (["увеличь громкость", "сделай погромче", "громче", "прибавь звук", "увеличь громкость на {n}", "ещё громче",
                   "добавь громкости", "повысь громкость"],
                  ["turn the volume up", "volume up", "louder", "increase the volume", "increase volume by {n}",
                   "make it louder", "raise the volume", "a bit louder"]),
    "volume.down": (["уменьши громкость", "сделай потише", "тише", "убавь звук", "уменьши громкость на {n}", "ещё тише",
                     "понизь громкость", "сделай тише"],
                    ["turn the volume down", "volume down", "quieter", "decrease the volume", "lower the volume by {n}",
                     "make it quieter", "reduce the volume", "a bit quieter"]),
    "volume.set": (["поставь громкость на {n}", "громкость {n} процентов", "установи громкость на {n}",
                    "сделай громкость {n}", "громкость на максимум", "громкость на минимум", "громкость на половину"],
                   ["set the volume to {n}", "volume {n} percent", "set volume to {n}", "make the volume {n}",
                    "volume to max", "volume to minimum", "set volume to half"]),
    "volume.mute": (["выключи звук", "отключи звук", "без звука", "заглуши звук", "выключи звук на компьютере", "mute"],
                    ["mute", "mute the sound", "turn the sound off", "mute the volume", "silence the sound", "sound off"]),
    "volume.unmute": (["включи звук", "верни звук", "включи звук обратно", "размуть звук"],
                      ["unmute", "unmute the sound", "turn the sound on", "restore the sound", "sound on"]),
    "keyboard.type": (["напечатай {t}", "напечатай следующий текст {t}", "набери {t}", "введи текст {t}", "впиши {t}",
                       "напечатай следующий текст", "набери текст"],
                      ["type {t}", "type the following text {t}", "write {t}", "enter the text {t}", "type this {t}",
                       "type the following text", "input text"]),
    "keyboard.press": (["нажми {k}", "нажми клавишу {k}", "нажми кнопку {k}", "нажать {k}"],
                       ["press {k}", "hit {k}", "press the {k} key", "push {k}"]),
    "mouse.click": (["кликни", "кликни мышкой", "нажми левой кнопкой мыши", "правый клик", "двойной клик", "кликни правой кнопкой",
                     "сделай клик"],
                    ["click", "click the mouse", "right click", "double click", "left click", "click with the right button",
                     "do a double click"]),
    "mouse.scroll": (["прокрути вниз", "прокрути вверх", "прокрути страницу вниз", "листай вниз", "пролистай вверх",
                      "прокрути вниз на {n}"],
                     ["scroll down", "scroll up", "scroll the page down", "scroll down by {n}", "scroll a bit up",
                      "page down"]),
    "power.shutdown": (["выключи компьютер", "выключи пк", "заверши работу", "выключи ноутбук", "выруби компьютер"],
                       ["shut down the computer", "turn off the pc", "shut down", "power off the computer",
                        "shutdown my laptop"]),
    "power.restart": (["перезагрузи компьютер", "перезагрузи пк", "перезагрузка", "перезапусти компьютер"],
                      ["restart the computer", "reboot", "restart the pc", "reboot my computer", "restart my laptop"]),
    "power.sleep": (["отправь компьютер в сон", "спящий режим", "усыпи компьютер", "переведи в режим сна"],
                    ["put the computer to sleep", "sleep mode", "go to sleep", "suspend the computer"]),
    "power.lock": (["заблокируй компьютер", "заблокируй экран", "заблокируй пк", "блокировка экрана"],
                   ["lock the computer", "lock the screen", "lock my pc", "lock screen"]),
    "task.end": (["заверши текущую задачу", "завершить текущую задачу", "заверши процесс", "убей текущую программу",
                  "заверши эту задачу", "принудительно закрой программу"],
                 ["end the current task", "end this task", "kill the current program", "terminate the current process",
                  "force close this program", "end current task"]),
    "meta.confirm_yes": (["да", "да подтверждаю", "подтверждаю", "конечно", "давай", "ага", "угу", "да выполняй", "выполняй",
                          "разрешаю", "да пожалуйста"],
                         ["yes", "yes confirm", "confirm", "sure", "go ahead", "do it", "yep", "yes please", "proceed",
                          "i confirm"]),
    "meta.confirm_no": (["нет", "не надо", "не нужно", "нет не делай", "отказываюсь", "не выполняй", "ни в коем случае"],
                        ["no", "no don't", "don't do it", "do not", "never mind that", "nope", "negative", "i refuse"]),
    "meta.cancel": (["отмена", "отмени", "стоп", "остановись", "хватит", "отмени команду", "забудь", "прекрати"],
                    ["cancel", "stop", "abort", "forget it", "stop that", "cancel the command", "enough", "never mind"]),
    "meta.repeat": (["повтори", "повтори команду", "сделай ещё раз", "повтори последнее действие", "ещё раз", "и снова"],
                    ["repeat", "repeat that", "do it again", "repeat the last command", "once more", "again"]),
    "meta.help": (["что ты умеешь", "помощь", "какие у тебя команды", "что ты можешь", "список команд", "справка"],
                  ["what can you do", "help", "what are your commands", "list commands", "show help", "what commands do you know"]),
    "meta.greet": (["привет", "здравствуй", "добрый день", "доброе утро", "ты здесь", "эй", "ты тут", "слушаешь"],
                   ["hello", "hi", "good morning", "are you there", "hey", "good evening", "you there", "hi there"]),
    "chat.other": (["расскажи анекдот", "как дела", "что ты думаешь о смысле жизни", "напиши стихотворение про осень",
                    "почему небо голубое", "объясни теорию относительности", "кто такой наполеон", "давай поболтаем",
                    "расскажи сказку", "ты любишь музыку", "посоветуй фильм на вечер", "что такое любовь",
                    "напиши эссе о космосе", "как тебя зовут", "сколько будет два плюс два", "в чём разница между рекурсией и циклом",
                    "расскажи про {ct}", "давай обсудим {ct}", "объясни что такое {ct}", "почему {cwy}",
                    "что ты думаешь про {ct}", "напиши {cw} про {ct}"],
                   ["tell me a joke", "how are you", "what do you think about the meaning of life", "write a poem about autumn",
                    "why is the sky blue", "explain the theory of relativity", "who was napoleon", "let's chat",
                    "tell me a story", "do you like music", "recommend a movie for tonight", "what is love",
                    "write an essay about space", "what is your name", "what is two plus two",
                    "tell me about {ct}", "let's talk about {ct}", "explain what {ct} is", "why do {cwy}",
                    "what do you think about {ct}", "write {cw} about {ct}",
                    "what is the difference between recursion and loops"]),
}

_ARGS = {"a": (APPS_RU, APPS_EN), "s": (SITES, SITES), "q": (QUERIES_RU, QUERIES_EN), "f": (FOLDERS, FOLDERS),
         "l": (LOCS_RU, LOCS_EN), "fl": (FILES, FILES), "t": (TEXTS, TEXTS), "st": (SETTINGS, SETTINGS),
         "k": (KEYS, KEYS), "n": (NUMS, NUMS), "i": (INFO, INFO), "ct": (CHAT_TOPICS, CHAT_TOPICS),
         "cwy": (CHAT_WHY_RU, CHAT_WHY_EN), "cw": (CHAT_WRITE_RU, CHAT_WRITE_EN)}
_PRE_RU = ["", "", "", "джарвис ", "джарвис, ", "пожалуйста ", "слушай ", "ну ", "эй джарвис "]
_PRE_EN = ["", "", "", "jarvis ", "jarvis, ", "please ", "hey jarvis ", "ok jarvis ", "so "]
_POST_RU = ["", "", "", "", " пожалуйста", " пожалуйста"]
_POST_EN = ["", "", "", "", " please", " for me"]


def _typo(w: str, rng: random.Random) -> str:
    """Имитация ошибок распознавания речи: выпадение/дублирование/перестановка буквы."""
    if len(w) < 5:
        return w
    i = rng.randrange(1, len(w) - 1)
    return rng.choice([w[:i] + w[i + 1:], w[:i] + w[i] + w[i:], w[:i] + w[i + 1] + w[i] + w[i + 2:]])


def generate(per_template: int = 14, seed: int = 7) -> list[tuple[str, str]]:
    """[(текст, намерение)]. Для каждого шаблона — per_template вариантов со случайными словарями и шумом."""
    rng = random.Random(seed)
    out: list[tuple[str, str]] = []
    for intent, (ru, en) in T.items():
        for lang, tpls in ((0, ru), (1, en)):
            pre, post = (_PRE_RU, _POST_RU) if lang == 0 else (_PRE_EN, _POST_EN)
            for tpl in tpls:
                for _ in range(per_template):
                    text = tpl
                    for key, pools in _ARGS.items():
                        if "{" + key + "}" in text:
                            text = text.replace("{" + key + "}", rng.choice(pools[lang]))
                    text = rng.choice(pre) + text.strip() + rng.choice(post)
                    if rng.random() < 0.12:
                        words = text.split()
                        j = rng.randrange(len(words))
                        words[j] = _typo(words[j], rng)
                        text = " ".join(words)
                    out.append((" ".join(text.split()), intent))
    return out
