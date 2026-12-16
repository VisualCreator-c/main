"""Deterministic, bilingual (EN/RU) intent classification for messages that may involve code.

The rules never execute anything and never produce an execution *authorisation*: they only
report what the user asked for. ``execution_requested`` is a statement about the request, and
the policy layer decides what (if anything) may happen later.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .languages import MENTION_PATTERNS, mentioned_language
from .models import CodeLanguage, UserIntent

_I = re.IGNORECASE | re.UNICODE
_LANG_ALT = "|".join(p for _, p in MENTION_PATTERNS)


def _rx(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{p})" for p in patterns), _I)


_EXPLAIN = _rx(
    r"\bexplain\w*\b", r"\bwhat\s+(?:does|do|is|are)\b[^.?!\n]{0,60}\b(?:do|does|mean|doing|return|print|output)\b",
    r"\bhow\s+(?:does|do)\b[^.?!\n]{0,50}\bwork\b", r"\bwalk\s+me\s+through\b", r"\bdescribe\b",
    r"\bbreak\s+(?:this|it)\s+down\b", r"\btell\s+me\s+(?:what|how)\b", r"\bwhat\s+happens\b",
    r"\bsummari[sz]e\b", r"\bwhy\s+(?:does|is|do)\b(?![^.?!\n]{0,40}\b(?:fail|error|crash)\w*)",
    r"\bwhat'?s\s+(?:this|that)\b", r"\bwhat\s+is\s+(?:this|that)\b",
    r"объясн\w*", r"поясн\w*", r"что\s+(?:делает|означает|выведет|выдаст|происходит|вернёт|вернет)",
    r"как\s+(?:это\s+)?работает", r"расскаж\w*\s+(?:что|как)", r"разбер\w*", r"\bопиши\w*", r"растолкуй\w*",
    r"почему\s+(?:выводит|печатает|так|возвращает)", r"что\s+это\s+(?:такое|за\s+код)")
_REVIEW = _rx(
    r"\breview\w*\b", r"\bcode\s+review\b", r"\bcritique\b", r"\bimprov\w+\b", r"\brefactor\w*\b",
    r"\boptimi[sz]\w*\b", r"\bbest\s+practices?\b", r"\bclean\s*up\b", r"\bany\s+(?:issues|problems|suggestions)\b",
    r"\bis\s+(?:this|it|that)(?:\s+[\w#+.\-]+){0,3}?\s+(?:good|ok|okay|fine|correct|safe|secure|right|bad|clean)\b", r"\bwhat\s+do\s+you\s+think\b",
    r"\bfeedback\b", r"\bsecurity\s+(?:issues?|review|audit)\b", r"\bevaluate\b", r"\bcheck\s+(?:the\s+)?(?:style|quality)\b",
    r"\bmake\s+(?:this|it)\s+(?:faster|cleaner|better|shorter|more\s+\w+)\b",
    r"ревью", r"оцен\w+", r"улучш\w+", r"оптимизир\w+", r"оптимизаци\w+", r"рефактор\w*", r"отрефактор\w*",
    r"проверь\s+(?:код|качество|стиль)", r"посмотри\w*", r"что\s+думаешь", r"замечани\w+", r"критик\w+",
    r"есть\s+ли\s+(?:проблем\w+|ошибк\w+)", r"хорош\w+\s+ли", r"(?:это|этот\s+код|код)\s+(?:хорош\w+|норм\w*|правильн\w+|безопасн\w+)\s*\?")
_DEBUG_STRONG = _rx(
    r"\b(?:fix|debug|repair|troubleshoot|patch)\w*\b", r"\bbug(?:s|gy)?\b",
    r"\b(?:doesn'?t|does\s+not|isn'?t|is\s+not|not|won'?t|can'?t|cannot)\s+work(?:ing)?\b", r"\bbroken\b",
    r"\btraceback\b", r"\bcrash(?:es|ed|ing)?\b", r"\bwrong\s+(?:output|result|answer)\b",
    r"\bwhy\s+(?:does|is|do)\b[^.?!\n]{0,40}\b(?:fail|error|crash)\w*", r"\bsegfault\b|\bsegmentation\s+fault\b",
    r"\bstack\s*overflow\s+error\b|\bnull\s*pointer\b",
    r"исправ\w+", r"почин\w+", r"пофикс\w+", r"\bфикс\w*", r"отлад\w+", r"\bбаг\w*", r"не\s+работает",
    r"не\s+запускается", r"сломал\w*", r"падает", r"вылетает", r"неправильн\w+\s+(?:вывод|результат|ответ)",
    r"что\s+не\s+так", r"в\s+чём\s+(?:ошибка|проблема)", r"в\s+чем\s+(?:ошибка|проблема)", r"не\s+компилируется")
_DEBUG_WEAK = _rx(r"\berrors?\b", r"\bexceptions?\b", r"\bissues?\b", r"\bproblems?\b", r"ошибк\w+", r"исключени\w+",
                  r"проблем\w+")

_GEN_VERB = _rx(
    r"\b(?:write|create|make|build|generate|implement|develop|produce|draft|code\s+up|rewrite|convert|translate|port)\b",
    r"\bgive\s+me\b", r"\bshow\s+me\s+(?:how\s+to\s+write|an?\s+(?:example|program|script|function))\b",
    r"напиши\w*", r"написать", r"созда\w+", r"сдела\w+", r"реализу\w+", r"сгенерир\w+", r"разработ\w+",
    r"запрограммируй", r"набросай", r"составь", r"перепиши\w*", r"конвертируй", r"переведи\s+(?:на|в)\b")
_COMPLETE_EXISTING = _rx(
    r"\b(?:complete|finish|rewrite|extend|modify)\b", r"\bfill\s+in\s+(?:the\s+)?(?:gaps|blanks|placeholders)\b",
    r"\b(?:допиши|допишите|дополни|дополните|закончи|закончите|доработай|доработайте|перепиши|перепишите)\b",
    r"\b(?:заполни|заполните)\s+(?:пропуски|заглушки)\b")
_GEN_NOUN = _rx(
    r"\b(?:program|script|function|class|calculator|app|application|bot|game|algorithm|snippet|code|module|"
    r"utility|parser|scraper|server|api|query|website|web\s*page|page|macro|one-?liner|loop|regex|"
    r"unit\s+tests?|tests?|cli|library|component|widget|crawler|generator|converter|timer|todo|to-do|"
    r"clock|sorter|sorting|fibonacci|factorial|hello\s+world|stopwatch|snake|tic-?tac-?toe|method|procedure|"
    r"endpoint|command|script)s?\b",
    r"программ\w*", r"скрипт\w*", r"функци\w*", r"класс\w*", r"калькулятор\w*", r"приложени\w*", r"бот\w*",
    r"\bигр\w*", r"алгоритм\w*", r"\bкод\w*", r"модул\w+", r"утилит\w*", r"парсер\w*", r"сервер\w*", r"запрос\w*",
    r"сайт\w*", r"страниц\w*", r"макрос\w*", r"цикл\w*", r"регулярк\w*", r"\bтест\w*", r"таймер\w*",
    r"генератор\w*", r"конвертер\w*", r"фибоначчи", r"факториал\w*", r"секундомер\w*", r"метод\w*", r"сортировк\w*")
_GEN_LANG_TARGET = re.compile(r"(?:\b(?:in|using|with|into|to)|\bна(?:\s+языке)?|\bпри\s+помощи)\s+(?:the\s+)?(?:" + _LANG_ALT + ")", _I)

_EXEC_IMPERATIVE = _rx(
    r"^\W*(?:please\s+|pls\s+)?(?:run|execute|launch)\b",
    r"\b(?:and|then|also|after\s+that|afterwards|&)\s+(?:please\s+)?(?:run|execute|launch|test)\b",
    r"\b(?:can|could|would|will)\s+you\s+(?:please\s+)?(?:run|execute)\b",
    r"\b(?:run|execute|launch)\s+(?:it|this|that|these|them|the|my|our|your)\b", r"\bexecute\b",
    r"\bplease\s+(?:run|execute)\b",
    r"(?:^|[.!?]\s*)\W*(?:пожалуйста\s+)?(?:запусти|выполни|исполни|прогони)\w*",
    r"\b(?:и|а\s+потом|затем|потом|после\s+этого|также)\s+(?:пожалуйста\s+)?(?:запусти|выполни|исполни|прогони|протестируй)\w*",
    r"\b(?:запусти|выполни|исполни|прогони)\w*\s+(?:его|её|ее|это|этот|эту|код|программу|скрипт|их|мой|мою)\b",
    r"\bможешь\s+(?:запустить|выполнить)\b", r"\bзапуск\w*\s+(?:кода|программы|скрипта)\b")
_EXEC_INFO = _rx(
    r"\bhow\s+(?:do|can|could|should|would|to)\b[^.?!\n]{0,20}\b(?:run|execute)\b", r"\bhow\s+to\s+(?:run|execute)\b",
    r"\bcan\s+(?:this|it)\s+be\s+(?:run|executed)\b", r"\bwhat\s+(?:will\s+)?happens?\s+if\s+(?:i|we|you)\s+(?:run|execute)\b",
    r"как\s+(?:мне\s+)?(?:запустить|выполнить|исполнить)", r"что\s+будет\s+(?:если|при)\s+(?:запуст|выполн)\w*",
    r"можно\s+ли\s+(?:запустить|выполнить)")
_EXEC_NEG = _rx(
    r"\b(?:don'?t|do\s+not|never|without|no\s+need\s+to|not\s+to|no)\s+(?:\w+\s+){0,3}(?:run|running|execut\w*|launch\w*|start\w*)\b",
    r"(?:\bне|\bбез|\bни\s+в\s+коем\s+случае\s+не|\bтолько\s+не)\s+(?:\w+\s+){0,2}(?:запуск\w*|запуст\w*|выполн\w*|исполн\w*|прогон\w*)",
    r"\bне\s+надо\s+(?:запуск|выполн)\w*", r"\bне\s+нужно\s+(?:запуск|выполн)\w*")

_CODE_NOUN = (r"(?:code|program|script|function|snippet|class|query|bug|error|file|project|app|module|method|"
              r"код\w*|программ\w*|скрипт\w*|функци\w*|фрагмент\w*|запрос\w*|класс\w*|файл\w*|ошибк\w+|метод\w*|проект\w*)")
_DEICTIC = re.compile(
    r"\b(?:this|that|these|those|my|our|your|the|following|above|below|attached|given|same)\b(?:\s+[\w#+.\-]+){0,3}?\s+" + _CODE_NOUN
    + r"|(?:эт(?:от|а|у|и|ого|ой|им|ом)|мо(?:й|я|ю|его|ей|им)|наш\w*|данн\w+|следующ\w+|приведённ\w+|приведенн\w+|"
      r"тот|ту|того|выше|ниже)(?:\s+[\w#+.\-]+){0,3}?\s+" + _CODE_NOUN
    + r"|\b" + _CODE_NOUN + r"\s+(?:below|above|here|ниже|выше|тут|здесь)\b",
    _I)
_BARE_THIS = re.compile(r"\b(?:fix|debug|explain|review|run|execute|check|improve|optimi[sz]e)\s+(?:this|it|that)\b"
                        r"|(?:исправь|почини|объясни|проверь|запусти|выполни|улучши|оптимизируй|разбери)\s+(?:это|его|её|ее|этот|эту)\b", _I)
_PRAISE_OR_SMALLTALK = re.compile(r"^\W*(?:thanks|thank\s+you|спасибо|ok|okay|ок|ладно|hi|hello|привет)\W*$", _I)


@dataclass(frozen=True)
class IntentDecision:
    intent: UserIntent
    confidence: float
    secondary: tuple[UserIntent, ...] = ()
    execution_requested: bool = False   # the user asked for it to be run (not an authorisation)
    execution_ignored: bool = False     # a run request existed but the intent forbids execution
    execution_negated: bool = False     # the user explicitly said NOT to run
    deictic_reference: bool = False     # "this code", "my program", ...
    generation_task: str | None = None
    target_language: CodeLanguage | None = None
    cues: tuple[str, ...] = ()


def _first(rx: re.Pattern[str], text: str) -> int:
    m = rx.search(text)
    return m.start() if m else -1


def classify_intent(prose: str, *, has_code: bool) -> IntentDecision:
    """Classify ``prose`` (the message with code removed). ``has_code``: genuine code accompanies it."""
    text = prose.strip()
    words = re.findall(r"[^\W_]+", text, re.UNICODE)
    deictic = bool(_DEICTIC.search(text)) or bool(_BARE_THIS.search(text))
    code_context = has_code or deictic
    negated = bool(_EXEC_NEG.search(text))
    info_run = bool(_EXEC_INFO.search(text))
    imperative = bool(_EXEC_IMPERATIVE.search(text)) and not negated
    if info_run and not re.search(r"\b(?:please|can\s+you|could\s+you|пожалуйста|можешь)\b", text, _I):
        imperative = False
    exec_cue = imperative
    explain_pos = _first(_EXPLAIN, text)
    review_pos = _first(_REVIEW, text)
    debug_strong = _DEBUG_STRONG.search(text) is not None
    debug_weak = _DEBUG_WEAK.search(text) is not None and code_context
    explain = explain_pos >= 0 or info_run
    review = review_pos >= 0
    gen_pos = _first(_GEN_VERB, text)
    gen_target = _GEN_NOUN.search(text) is not None or _GEN_LANG_TARGET.search(text) is not None
    complete_existing = bool(_COMPLETE_EXISTING.search(text)) and (code_context or gen_target)
    generate = complete_existing or (gen_pos >= 0 and gen_target)
    if generate and explain_pos >= 0 and explain_pos < gen_pos and not has_code:
        generate = False  # "Explain how to write ..." is a question, not a generation request
    lang_mention = mentioned_language(text)
    cues = tuple(name for name, on in (("explain", explain), ("review", review), ("debug", debug_strong or debug_weak),
                                       ("generate", generate), ("execute", exec_cue), ("negated_run", negated)) if on)

    def make(intent: UserIntent, conf: float, *, secondary: tuple[UserIntent, ...] = (), run: bool = False,
             ignored: bool = False, task: str | None = None) -> IntentDecision:
        sec = tuple(i for i in secondary if i is not intent)
        return IntentDecision(intent, conf if not sec else max(0.5, conf - 0.1), sec, run, ignored, negated,
                              deictic, task, lang_mention, cues)

    non_exec: list[UserIntent] = []
    if debug_strong or (debug_weak and not explain):
        non_exec.append(UserIntent.DEBUG_CODE)
    if review:
        non_exec.append(UserIntent.REVIEW_CODE)
    if explain:
        non_exec.append(UserIntent.EXPLAIN_CODE)

    if has_code:
        if non_exec:
            return make(non_exec[0], 0.92, secondary=tuple(non_exec[1:]), ignored=exec_cue)
        if complete_existing:
            return make(UserIntent.GENERATE_AND_EXECUTE if exec_cue else UserIntent.GENERATE_CODE,
                        0.92, run=exec_cue, task=text)
        if exec_cue:
            return make(UserIntent.EXECUTE_CODE, 0.92, run=True)
        if generate:
            return make(UserIntent.GENERATE_CODE, 0.8, task=text)
        if not words or _PRAISE_OR_SMALLTALK.match(text):
            return make(UserIntent.CODE_SUBMITTED, 0.85)
        return make(UserIntent.AMBIGUOUS, 0.5)

    # No code in the message.
    if generate:
        if exec_cue:
            return make(UserIntent.GENERATE_AND_EXECUTE, 0.93, run=True, task=text)
        if non_exec and explain_pos >= 0 and explain_pos < gen_pos:
            return make(UserIntent.ORDINARY_CHAT, 0.7)
        return make(UserIntent.GENERATE_CODE, 0.88, task=text)
    if deictic:
        if non_exec:
            return make(non_exec[0], 0.8, secondary=tuple(non_exec[1:]), ignored=exec_cue)
        if exec_cue:
            return make(UserIntent.EXECUTE_CODE, 0.8, run=True)
        if _BARE_THIS.search(text) or re.search(_CODE_NOUN, text, _I):
            return make(UserIntent.AMBIGUOUS, 0.5)
    return make(UserIntent.ORDINARY_CHAT, 0.85 if words else 0.6)
