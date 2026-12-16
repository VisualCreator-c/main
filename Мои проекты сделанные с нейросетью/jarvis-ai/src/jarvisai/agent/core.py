"""Jarvis Core: фраза → намерения → (диалог) → план → исполнитель → короткий ответ.

Независим от дополнительной LLM и от UI: подтверждение действий и смена состояния приходят/уходят
через колбэки. Блокирующий: в приложении вызывается из рабочего потока (этап 4).
"""
from __future__ import annotations

import json
import logging
import random
import re
import sqlite3
import threading
from time import monotonic
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from jarvisai.agent.dialogue import DialogueState, Pending
from jarvisai.agent.nlu import NLU, UNKNOWN, default_nlu
from jarvisai.agent.nlu.local_commands import protected_command_text
from jarvisai.agent.nlu.normalize import detect_lang, light, parse_number
from jarvisai.agent.nlu.slots import APPS, _press_keys, resolve_app
from jarvisai.agent.planner import Clarify, Planner, Unavailable
from jarvisai.agent.responder import Responder
from jarvisai.agent.site_task import looks_like_site_search, parse_site_task
from jarvisai.agent.task_phrases import Episode, ordinal, spoken_site_name, task_intent, title_reference
from jarvisai.core.context import ApproxTokenCounter, ContextEntry, ContextManager
from jarvisai.core.executor import Confirmer, Executor
from jarvisai.core.types import AssistantState, Intent, Plan, PlanStep, Risk, ToolResult
from jarvisai.storage.history import HistoryStore, redact_args
from jarvisai.licensing.tiers import Tier
from jarvisai.tools.registry import ToolRegistry
from jarvisai.understanding.appmatch import AppUnderstanding

log = logging.getLogger(__name__)
_ACTION_INTENTS_MIN_CONF = 0.7      # ответ на вопрос «чего не хватает» считается новой командой только при такой уверенности
_COMMAND_LIMIT = {Tier.FREE: 1, Tier.PRO: 6, Tier.MAX: 16}
_WEB_RESULTS_TTL = 300
_TASK_REQUEST = re.compile(r"^(?:подготовь|настрой|организуй|разберись|prepare|set up|organize)\b", re.I)


@dataclass
class CoreReply:
    text: str
    state: AssistantState = AssistantState.IDLE
    ok: bool = True
    intents: list[Intent] = field(default_factory=list)
    results: list[ToolResult] = field(default_factory=list)
    needs_input: bool = False        # Core задал уточняющий вопрос и ждёт ответ

    @property
    def private_preview(self) -> str:
        return "\n\n".join(str(preview) for result in self.results
                            if (preview := result.data.get("private_preview")))


class JarvisCore:
    def __init__(self, registry: ToolRegistry, confirmer: Confirmer, *, nlu: NLU | None = None,
                 history: HistoryStore | None = None, context_tokens: int = 28_000,
                 on_state: Callable[[AssistantState], None] | None = None,
                 rng: random.Random | None = None, default_engine: str = "google",
                 gate: Callable[[str], ToolResult | None] | None = None,
                 unknown_responder: Callable[[str, str], str | None] | None = None,
                 app_understanding: AppUnderstanding | None = None,
                 legacy_app_probe: Callable[[str], str] | None = None,
                 assistant_tier: Callable[[], Tier] | None = None) -> None:
        self.workflows = None
        self._assistant_tier = assistant_tier
        self._last_tier: Tier | None = None
        self._web_results: tuple[float, list[dict]] | None = None
        self._episode_title = ""
        self.registry = registry
        # Stage 6.6C: уверенность в названии приложения считается ДО запуска (None = прежнее поведение).
        self._apps = app_understanding
        self._legacy_app_probe = legacy_app_probe
        self._nlu = nlu or default_nlu()
        self._history = history
        self._on_state = on_state
        self._resp = Responder(rng)
        # Optional local-LLM fallback is conversational only. It is never given the
        # registry, executor, or a tool-calling interface.
        self._unknown_responder = unknown_responder
        self._default_engine = default_engine
        self._planner = Planner(registry, default_engine)
        self._exec = Executor(registry, confirmer, history.log_action if history else None, gate=gate,
                              cancelled=self._cancelled)
        self.dialogue = DialogueState()
        self.context = ContextManager(context_tokens, reserve_for_output=512,
                                      history_sink=self._save_context_entry if history else None)
        self._lock = threading.Lock()
        self._cancel_lock = threading.Lock()
        self._cancel_generation = 0
        self._command_cancel: threading.Event | None = None
        self._active_generation = 0
        self.refresh_tools()

    def _save_context_entry(self, entry: ContextEntry) -> None:
        if self._history is None:
            return
        try:
            self._history.add_entry(entry)
        except (OSError, sqlite3.Error):
            log.warning("could not save Core conversation to history", exc_info=True)

    def refresh_tools(self) -> None:
        """Вызывать после регистрации новых инструментов: их описания занимают место в контексте."""
        # The Core does not feed the entire registry JSON into an LLM. Counting
        # that full schema as active context could exceed a small FREE window
        # *before a user speaks*, making history compression impossible.
        # Count a compact tool index instead: the actual executor/registry still
        # retains complete parameter schemas and permission checks.
        tools = self.registry.describe()
        counter = ApproxTokenCounter()
        full = counter.count(json.dumps(tools, ensure_ascii=False))
        budget = max(1, self.context.usage().limit - self.context.usage().reserve)
        if full <= int(budget * 0.65):
            overhead = full
        else:
            compact = "\n".join(
                f"{item['name']}({','.join(item.get('params', []))}): "
                f"{str(item.get('description', ''))[:48]}"
                for item in tools
            )
            overhead = counter.count(compact)
            if overhead > int(budget * 0.75):
                # Small Core windows retain all tool names; complete detailed
                # schemas stay in ToolRegistry and are never discarded.
                overhead = counter.count(" ".join(item['name'] for item in tools))
        self.context.set_overhead(overhead)

    def clear_history(self) -> None:
        """Clear active conversation memory and persisted Core conversation entries.

        The action log is intentionally preserved; it is a separate audit/history view.
        """
        with self._lock:
            self.dialogue = DialogueState()
            self._web_results = None
            self._episode_title = ""
            self.context.clear()
            if self._history is not None:
                self._history.clear_entries()
            clear_fallback = getattr(self._unknown_responder, "clear_history", None)
            if callable(clear_fallback):
                clear_fallback()

    def set_context_limit(self, tokens: int) -> None:
        self.context.set_limit(tokens)

    def wake_acknowledgement(self, lang: str) -> str:
        """A short varied response used only when the wake word was spoken alone."""
        return self._resp.acknowledge(lang)

    # ------------------------------------------------------------------ вход
    def request_cancel(self) -> None:
        """Запросить остановку текущей команды/цепочки из другого потока.

        Уже начатый системный вызов может завершиться, но следующие шаги плана
        не запускаются. Метод не ждёт Core lock, поэтому подходит для panic-stop.
        """
        with self._cancel_lock:
            self._cancel_generation += 1

    def _cancelled(self) -> bool:
        with self._cancel_lock:
            cancelled = self._cancel_generation != self._active_generation
        ticket = self._command_cancel
        return (cancelled or (ticket is not None and ticket.is_set())
                or (self.workflows is not None and self.workflows.active and not self.workflows.allowed()))

    def handle(self, text: str, *, cancel_event: threading.Event | None = None) -> CoreReply:
        with self._lock:
            if cancel_event is not None and cancel_event.is_set():
                return CoreReply(self._resp.say("cancelled", detect_lang(text)))
            with self._cancel_lock:
                self._active_generation = self._cancel_generation
            self._command_cancel = cancel_event
            self._emit(AssistantState.THINKING)
            try:
                reply = self._handle(text)
            except Exception as exc:
                log.error("jarvis core failed (%s)", type(exc).__name__)
                reply = CoreReply(self._resp.say("error", detect_lang(text)), AssistantState.ERROR, False)
            finally:
                self._command_cancel = None
            if cancel_event is not None and cancel_event.is_set():
                reply = CoreReply(self._resp.say("cancelled", detect_lang(text)))
            self.context.add("assistant", reply.text)
            self._emit(AssistantState.ERROR if not reply.ok else AssistantState.IDLE)
            reply.state = AssistantState.ERROR if not reply.ok else AssistantState.IDLE
            return reply

    def run_saved_workflow(self, workflow_id: str, start_line: int = 1) -> CoreReply:
        """Run a selected saved workflow by its stable ID on Core's worker thread.

        UI execution must not rely on parsing the displayed workflow name as a
        spoken command. The same entitlements, executor and cancellation checks
        apply as for voice-triggered workflows.
        """
        with self._lock:
            with self._cancel_lock:
                self._active_generation = self._cancel_generation
            self._emit(AssistantState.THINKING)
            try:
                if self.workflows is None:
                    reply = CoreReply("Автоматизация недоступна.", ok=False)
                else:
                    result = self.workflows.run(workflow_id, start_line=start_line)
                    reply = CoreReply(result.message, ok=result.ok, results=[result])
            except Exception:
                log.exception("saved workflow failed")
                reply = CoreReply(self._resp.say("error", "ru"), ok=False)
            self.context.add("assistant", reply.text)
            state = AssistantState.IDLE if reply.ok else AssistantState.ERROR
            self._emit(state)
            reply.state = state
            return reply

    def _emit(self, st: AssistantState) -> None:
        if self._on_state:
            try:
                self._on_state(st)
            except Exception:
                log.exception("state callback failed")

    # ------------------------------------------------------------------ логика
    def _handle(self, text: str) -> CoreReply:
        lang = detect_lang(text)
        tier = self._assistant_tier() if self._assistant_tier else None
        if tier != self._last_tier:
            self.dialogue = DialogueState()
            self._web_results = None
            self._episode_title = ""
            self._last_tier = tier
        if tier is Tier.FREE:
            # A clarification is part of the same command. Completed commands do
            # not provide context for a later request on this plan.
            self.dialogue = DialogueState(pending=self.dialogue.pending)
        special = task_intent(text, lang)
        if special is not None and special.name.startswith("memory.episode_"):
            return self._episode_memory(special, lang)
        if self.workflows is not None:
            routed = self.workflows.route(text)
            if routed is not None:
                return CoreReply(routed.message, ok=routed.ok, results=[routed])
            try:
                text = self.workflows.expand(text)
            except ValueError as exc:
                return CoreReply(str(exc), ok=False)
        self.context.add("user", protected_command_text(text))
        queue = self._answer_pending(text, lang)
        if isinstance(queue, CoreReply):
            return queue
        site_task = parse_site_task(text, lang, self._default_engine) if queue is None else None
        if site_task is not None:
            intents = [site_task]
        else:
            intents = queue if queue is not None else self._nlu.parse(text)
        if tier in (Tier.PRO, Tier.MAX) and queue is None:
            if site_task is None and intents and intents[0].name == "web.search" and looks_like_site_search(text):
                return CoreReply("Не понял, на каком сайте искать. Повтори команду с его адресом." if lang == "ru"
                                 else "I couldn't tell which site to search. Please repeat the request with its address.",
                                 ok=False, needs_input=True)
            if self._web_results and (index := ordinal(light(text).strip(" .!?"))) and re.fullmatch(
                    r"[а-яёa-z]+|\d{1,2}", light(text).strip(" .!?"), re.I):
                intents = [Intent("web.open_result", {"index": index, "read": False}, 1.0, lang, text)]
            elif len(intents) == 1 and intents[0].name in (UNKNOWN, "chat.other", "app.open"):
                if (site := spoken_site_name(text)) and len(site) <= 160:
                    intents = [Intent("web.lookup_site", {"name": site}, 1.0, lang, text)]
                elif tier is Tier.MAX and _TASK_REQUEST.match(light(text)):
                    intents = [Intent("agent.run", {"goal": light(text)}, 1.0, lang, text)]
            elif tier is Tier.MAX and len(intents) > 1 and any(it.name == UNKNOWN for it in intents):
                intents = [Intent("agent.run", {"goal": light(text)}, 1.0, lang, text)]
        # Log routing metadata, not the utterance or parameter values (privacy-safe diagnostics).
        log.info("Core route: %s", ", ".join(it.name for it in intents) if intents else "unknown")
        if not intents:
            return CoreReply(self._resp.say("unclear", lang), ok=False)
        if tier is not None and len(intents) > _COMMAND_LIMIT[tier]:
            limit = _COMMAND_LIMIT[tier]
            message = (f"За один запрос могу выполнить команд: {limit}. Раздели задачу на части."
                       if lang == "ru" else f"I can run up to {limit} commands per request. Split this into smaller parts.")
            return CoreReply(message, ok=False)
        done_intents: list[Intent] = []
        results: list[ToolResult] = []
        responses: list[str] = []
        for i, it in enumerate(intents):
            if self._cancelled():
                return CoreReply(self._resp.say("cancelled", lang), intents=done_intents, results=results)
            step = self._one(it, intents[i + 1:], lang, original_text=text)
            if isinstance(step, CoreReply):                   # вопрос, отказ или ошибка: цепочка прерывается
                step.intents, step.results = done_intents + [it], results + step.results
                if responses and tier is not None:
                    label = "Результаты предыдущих шагов" if lang == "ru" else "Earlier step results"
                    step.text = f"{label}. " + " ".join(responses) + "\n" + step.text
                return step
            done_intents.append(it)
            results += step[0]
            responses.append(step[1])
        speech = "\n".join(responses) if tier is not None else (
            responses[0] if len(responses) == 1 else self._resp.say("done", lang))
        return CoreReply(speech, intents=done_intents, results=results)

    def _answer_pending(self, text: str, lang: str) -> list[Intent] | CoreReply | None:
        p = self.dialogue.pending
        if p is None:
            return None
        self.dialogue.pending = None
        probe = self._nlu.parse_clause(text, lang)
        if probe.name in ("meta.cancel", "meta.confirm_no"):
            return CoreReply(self._resp.say("cancelled", lang))
        if p.slot == "confirm":
            if probe.name == "meta.confirm_yes":
                return [p.intent] + p.rest                      # подтверждённая трактовка выполняется как есть
            if not (probe.name not in (UNKNOWN, "chat.other", "meta.greet") and probe.confidence >= _ACTION_INTENTS_MIN_CONF):
                return CoreReply(self._resp.say("cancelled", lang))   # непонятный ответ ≠ согласие
        real_command = (probe.name not in (UNKNOWN, "chat.other", "meta.greet", "meta.confirm_yes")
                        and probe.confidence >= _ACTION_INTENTS_MIN_CONF)
        if p.slot == "name_filter":
            answer = text.strip().strip('"«»').strip().lstrip("№# ").casefold()
            for label, number in zip(p.candidates, p.candidate_targets):
                if answer == label.casefold() or answer == number:
                    return [replace(p.intent, slots={**p.intent.slots, "name_filter": number})] + p.rest
        if real_command:
            return None                                        # пользователь сменил тему: обычный разбор
        if p.slot == "name_filter":
            self.dialogue.pending = p
            return CoreReply(self._resp.say("unclear", lang), needs_input=True)
        if p.candidates:
            answer = light(text).strip(" .,!?")
            number = ordinal(answer)
            folded = answer.casefold()
            matches = [i for i, name in enumerate(p.candidates) if light(name).casefold() == folded]
            if not matches and len(answer) >= 3:
                matches = [i for i, name in enumerate(p.candidates) if folded in light(name).casefold()]
            if 1 <= number <= len(p.candidates):
                index = number - 1
            elif len(matches) == 1:
                index = matches[0]
            else:
                self.dialogue.pending = p
                return CoreReply(self._resp.failure(ToolResult.failure("ambiguous", candidates=p.candidates), lang),
                                 needs_input=True)
            value = p.candidate_targets[index] if len(p.candidate_targets) == len(p.candidates) else p.candidates[index]
        else:
            value = _fill(p.slot, light(text))
        if value is None:                                      # ответ не подошёл: спросим ещё раз
            self.dialogue.pending = p
            return CoreReply(self._resp.ask(p.slot, p.intent.lang), ok=True, needs_input=True)
        slots = {**p.intent.slots, **({"site_name": value} if p.slot == "site_name" else {p.slot: value})}
        return [replace(p.intent, slots=slots)] + p.rest

    def _one(self, it: Intent, rest: list[Intent], lang: str, *,
             original_text: str = "") -> CoreReply | tuple[list[ToolResult], str]:
        name = it.name
        tier = self._last_tier
        if name.startswith("memory.episode_"):
            return self._episode_memory(it, lang)
        if name in (UNKNOWN, "chat.other"):
            answer = self._try_local_fallback(original_text or it.source_text, lang)
            if answer:
                return CoreReply(answer, ok=True)
            if getattr(self._unknown_responder, "fast", False):
                if name == "chat.other":
                    return CoreReply(self._resp.say("chat_use_ai", lang), ok=False)
                return CoreReply(self._resp.say("unclear", lang), ok=False)
            if self._unknown_responder is not None:
                key = "chat_no_model" if name == "chat.other" else "unclear_no_model"
                return CoreReply(self._resp.say(key, lang), ok=True)
            if name == UNKNOWN:
                return CoreReply(self._resp.say("unclear", lang), ok=False)
            return CoreReply(self._resp.say("chat", lang))
        if name == "meta.greet":
            return [], self._resp.say("greet", lang)
        if name == "meta.help":
            if tier is Tier.FREE:
                return [], ("Открываю приложения и сайты, ищу файлы, ставлю таймеры, проверяю заряд и читаю видимый текст. "
                            "Скажи одну команду, например «какое число написано сверху слева?»."
                            if lang == "ru" else "I open apps and website addresses, find files, and read visible text. "
                            "I can also set timers and check battery. Try “what number is at the top left?”.")
            return [], self._resp.say("help", lang)
        if name in ("meta.identity", "meta.ai", "meta.person", "meta.origin", "meta.status", "meta.memory"):
            if name == "meta.memory" and tier is not None:
                if tier is Tier.FREE:
                    return [], ("Долговременная память недоступна." if lang == "ru" else "Persistent memory is unavailable.")
                return [], ("Память хранит сохранённые факты между запусками. Скажи «покажи память»."
                            if lang == "ru" else "Saved facts persist across sessions. Say “show memory”.")
            return [], self._resp.say(name.removeprefix("meta."), lang)
        if name in ("meta.cancel",):
            return [], self._resp.say("cancelled", lang)
        if name in ("meta.confirm_yes", "meta.confirm_no"):
            return [], self._resp.say("nothing_confirm", lang)   # подтверждение запрашивает исполнитель, а не диалог
        if name == "meta.repeat":
            plan = self.dialogue.last_plan
            if plan is None:
                return [], self._resp.say("nothing_repeat", lang)
            return self._run(plan, it, lang)
        it = self.dialogue.resolve(it)
        if (tier in (Tier.PRO, Tier.MAX) and it.name in {"web.open_site", "browser.unknown_site"}
                and not it.slots.get("url") and it.slots.get("site_name")):
            it = replace(it, name="web.lookup_site", slots={
                "name": it.slots["site_name"], "browser": it.slots.get("browser", "")})
        if tier in (Tier.PRO, Tier.MAX) and it.name == "web.search" and not it.slots.get("engine") and it.slots.get("query"):
            it = replace(it, name="web.search_results", slots={"query": it.slots["query"]})
        if it.name == "browser.site_task":
            if tier not in (Tier.PRO, Tier.MAX):
                return self._requires(Tier.PRO, lang)
            return self._run(Plan((PlanStep(it.name, it.slots),)), it, lang)
        if it.name == "web.open_result":
            if tier not in (Tier.PRO, Tier.MAX):
                return self._requires(Tier.PRO, lang)
            return self._open_result(it, lang)
        if it.name == "media.episode":
            if tier not in (Tier.PRO, Tier.MAX):
                return self._requires(Tier.PRO, lang)
            title = str(it.slots["title"])
            if title_reference(title):
                title = self._episode_title
            if not title:
                self.dialogue.pending = Pending(it, "title", rest)
                return replace(self._ask_episode_title(lang), ok=True, needs_input=True)
            it = replace(it, slots={**it.slots, "title": title})
        # Search-dependent commands only become executable after resolution
        # against the preceding successful search in DialogueState.
        if it.name == "browser.first_result":
            if (tier in (Tier.PRO, Tier.MAX) and self._web_results is not None
                    and monotonic() < self._web_results[0]
                    and re.fullmatch(r"(?:открой|выбери|open|select)\s+(?:первый\s+результат|(?:the\s+)?first\s+result)",
                                     light(it.source_text).strip(" .!?"), re.I)):
                result = replace(it, name="web.open_result", slots={"index": 1, "read": False})
                return self._open_result(result, lang)
            return CoreReply("Сначала найди видео на YouTube в выбранном браузере."
                             if lang == "ru" else "Search for a YouTube video in the selected browser first.", ok=False)
        if it.name == "browser.unknown_browser":
            return CoreReply("Не удалось определить указанный браузер. Назови установленный браузер, например Chrome, Firefox или Яндекс."
                             if lang == "ru" else "I could not identify that browser. Name an installed browser, such as Chrome or Firefox.", ok=False)
        if it.name == "browser.unknown_site":
            return CoreReply("Не удалось определить адрес сайта. Укажи адрес, например example.org."
                             if lang == "ru" else "I could not identify the website. Please provide an address such as example.org.", ok=False)
        if tier is Tier.FREE and it.name in {"window.tile_left", "window.tile_right"}:
            return self._requires(Tier.PRO, lang)
        if self.dialogue.needs_target(it):
            self.dialogue.pending = Pending(it, "app", rest)
            return CoreReply(self._resp.ask("app", lang), needs_input=True)
        gated = self._understand_app(it, rest, lang)
        if isinstance(gated, CoreReply):
            return gated
        it = gated
        planned = self._planner.plan(it)
        if isinstance(planned, Clarify):
            self.dialogue.pending = Pending(it, planned.slot, rest)
            return CoreReply(self._resp.ask(planned.slot, lang, it.name), needs_input=True)
        if isinstance(planned, Plan) and it.repairs and self._sensitive(planned):
            # Исправленная ASR фраза + опасное действие: никогда не выполняем «по догадке».
            self.dialogue.pending = Pending(it, "confirm", rest)
            return CoreReply(self._resp.say("confirm_run", lang, x=it.source_text), needs_input=True)
        if isinstance(planned, Unavailable):
            if getattr(self._unknown_responder, "fast", False):
                return CoreReply(self._resp.say("unavailable", lang), ok=False)
            # A known intent can still target a feature/tool that this build does not
            # implement. Let the text-only fallback explain that gap, without granting
            # it tool access or bypassing entitlement checks in Executor.
            answer = self._try_local_fallback(original_text or it.source_text, lang)
            if answer:
                return CoreReply(answer, ok=True)
            return CoreReply(self._resp.say("unavailable", lang), ok=False)
        result = self._run(planned, it, lang)
        if isinstance(result, CoreReply) and result.needs_input and self.dialogue.pending is not None:
            self.dialogue.pending.rest = list(rest)
        return result

    def _sensitive(self, plan: Plan) -> bool:
        for step in plan.steps:
            spec = self.registry.get(step.tool)
            if spec is not None and spec.risk in (Risk.CONFIRM, Risk.STRICT):
                return True
        return False

    def _understand_app(self, it: Intent, rest: list[Intent], lang: str) -> Intent | CoreReply:
        """Уверенность в названии приложения: high → выполнить, medium → спросить, близкие → выбор, low → не гадать.

        Подтверждение каталогом установленных программ обязательно для «high». Для закрытия/окон
        (где имя может быть заголовком окна) только нормализуем имя при высокой уверенности и ничего не блокируем.
        """
        if self._apps is None or it.name not in _APP_GATED:
            return it
        raw = it.slots.get("app")
        if not isinstance(raw, str) or not raw.strip() or raw in APPS or ":" in raw or raw in ("browser",):
            return it
        m = self._apps.interpret(raw)
        slots = dict(it.slots)
        if m.status == "found":
            slots["app"] = m.launch_name
            return replace(it, slots=slots)
        if it.name != "app.open":
            return it
        if m.status == "confirm" and m.candidate is not None:
            slots["app"] = m.launch_name
            self.dialogue.pending = Pending(replace(it, slots=slots), "confirm", rest)
            return CoreReply(self._resp.say("confirm_open", lang, x=m.name), needs_input=True)
        if m.status == "ambiguous" and m.candidates:
            names = tuple(c.name for c in m.candidates)
            targets = tuple(c.launch_name for c in m.candidates)
            self.dialogue.pending = Pending(it, "app", rest, names, targets)
            listing = "; ".join(f"{i}. {n}" for i, n in enumerate(names, 1))
            return CoreReply(self._resp.say("app_ambiguous", lang, x=listing), needs_input=True)
        # low: если прежний каталог тоже ничего не знает — объясняем и не запускаем ничего
        if m.catalog_available and (self._legacy_app_probe is None or self._legacy_app_probe(raw) == "not_found"):
            return CoreReply(self._resp.say("app_unknown", lang, x=raw), ok=False)
        return it

    def _try_local_fallback(self, text: str, lang: str) -> str | None:
        if self._unknown_responder is None:
            return None
        try:
            answer = self._unknown_responder(text, lang)
        except Exception:  # noqa: BLE001 — an optional local model must not break Core
            log.warning("conversational fallback failed", exc_info=True)
            return None
        if isinstance(answer, str) and answer.strip():
            return answer.strip()[:1600]
        return None

    def _requires(self, tier: Tier, lang: str) -> CoreReply:
        failure = ToolResult.failure("plan_required", required_plan=tier.value)
        return CoreReply(self._resp.failure(failure, lang), ok=False, results=[failure])

    def _open_result(self, it: Intent, lang: str) -> CoreReply | tuple[list[ToolResult], str]:
        if self._web_results is None or monotonic() >= self._web_results[0]:
            observed = self._exec.run_step(PlanStep("web.active_results"))
            if not observed.ok or not observed.data.get("entries"):
                return CoreReply("Не вижу подтверждённого списка сайтов. Попроси найти сайты, затем назови номер."
                                 if lang == "ru" else "I couldn't verify a results list. Find sites, then say a number.",
                                 ok=False, results=[observed])
            entries = observed.data["entries"]
        else:
            entries = self._web_results[1]
        index = int(it.slots["index"])
        if not 1 <= index <= len(entries):
            return CoreReply(f"В списке результатов: {len(entries)}." if lang == "ru"
                             else f"There are {len(entries)} results.", ok=False)
        row = entries[index - 1]
        if it.slots["read"]:
            return [], f"{index}. {row['title']} ({row['host']})"
        args = {"url": row["url"], "title": row["title"], "browser": row.get("browser", "")}
        return self._run(Plan((PlanStep("web.follow_result", args),)),
                         replace(it, name="web.follow_result"), lang)

    @staticmethod
    def _ask_episode_title(lang: str) -> CoreReply:
        return CoreReply("Назови фильм или сериал." if lang == "ru" else "Tell me the film or series title.", ok=False)

    def _episode_memory(self, it: Intent, lang: str) -> CoreReply:
        if self._last_tier is Tier.FREE:
            return self._requires(Tier.PRO, lang)
        if self.workflows is None or not self.workflows.allowed() or not self.workflows.store.memory_enabled():
            return CoreReply("Долговременная память недоступна или отключена."
                             if lang == "ru" else "Persistent memory is unavailable or switched off.", ok=False)
        title = str(it.slots["title"])
        if title_reference(title):
            title = self._episode_title
        if not title:
            self.dialogue.pending = Pending(it, "title")
            return replace(self._ask_episode_title(lang), ok=True, needs_input=True)
        if len(title) > 68:
            return self._ask_episode_title(lang)
        self._episode_title = title
        if it.name == "memory.episode_save":
            episode = Episode(title, int(it.slots["number"]), int(it.slots["season"]))
            if self.workflows.remember_episode(episode, "saved"):
                return CoreReply(self._resp.episode(episode, "saved_now", lang))
        elif saved := self.workflows.recall_episode(title):
            return CoreReply(self._resp.episode(*saved, lang))
        return CoreReply(f"Нет записи о серии «{title}»." if lang == "ru"
                         else f"No episode is recorded for “{title}”.", ok=False)

    def _run(self, plan: Plan, it: Intent, lang: str) -> CoreReply | tuple[list[ToolResult], str]:
        self._emit(AssistantState.ACTING)
        results: list[ToolResult] = []
        if it.name in {"web.search_results", "web.lookup_site", "web.open_site", "web.search", "browser.search", "browser.page_search",
                       "browser.open_url", "browser.youtube_search_in", "browser.site_task", "media.episode"}:
            self._web_results = None
        for step in plan.steps:
            if self._cancelled():
                return CoreReply(self._resp.say("cancelled", lang), ok=True, results=results)
            try:
                args = _resolve_refs(step.args, results)
            except ValueError as exc:
                res = ToolResult.failure("tool_error", str(exc))
            else:
                description = step.description
                if step.tool == "ui.ordinal_invoke":
                    name = " ".join(str(args["name"]).split())
                    window = " ".join(str(results[0].data.get("window", "")).split())
                    description = (f"Активировать элемент №{args['index']} «{name}» в окне «{window}»?"
                                   if lang == "ru" else f"Activate control {args['index']} “{name}” in “{window}”?")
                res = self._exec.run_step(replace(step, args=args, description=description))
            results.append(res)
            if step.tool in {"web.search_results", "web.lookup_site"} and res.data.get("entries"):
                self._web_results = (monotonic() + _WEB_RESULTS_TTL, list(res.data["entries"]))
            if step.tool == "media.episode" and not self._cancelled() and res.error_code not in {
                "cancelled", "denied", "plan_required", "invalid_args", "unknown_tool",
            }:
                episode = Episode(str(args["title"]), int(args["number"]), int(args["season"]))
                self._episode_title = episode.title
                if self.workflows is not None and self._assistant_tier and self._assistant_tier() is Tier.MAX:
                    proof = res.ok and res.data.get("verified") is True
                    try:
                        self.workflows.remember_episode(episode, "played" if proof else "requested")
                    except (ValueError, OSError, sqlite3.Error) as exc:
                        log.warning("Episode memory write failed (%s)", type(exc).__name__)
            log.info("tool-result: %s status=%s code=%s", step.tool,
                     res.status.value, res.error_code or res.message or "")
            self.context.add("action", f"{step.tool} {json.dumps(_brief(step.tool, step.args), ensure_ascii=False)} "
                                       f"-> {'ok' if res.ok else res.error_code}")
            if not res.ok:
                if res.error_code == "timer_ambiguous" and it.name in {"system.cancel_timer", "system.timer_status"}:
                    timers = res.data["timers"]
                    self.dialogue.pending = Pending(it, "name_filter", [],
                                                    tuple(name or str(number) for number, name in timers),
                                                    tuple(str(number) for number, name in timers))
                    return CoreReply(self._resp.failure(res, lang), needs_input=True, results=results)
                if res.error_code == "ambiguous" and step.tool in _DISAMBIGUATE_TOOLS:
                    # Неоднозначная цель: задаём короткий вопрос; ответ пользователя заполнит слот «app».
                    self.dialogue.pending = Pending(it, "app", [], tuple(str(x) for x in res.data.get("candidates", ()))[:5],
                                                    tuple(str(x) for x in res.data.get("candidate_targets", ()))[:5])
                    return CoreReply(self._resp.failure(res, lang), ok=True, needs_input=True, results=results)
                return CoreReply(self._resp.failure(res, lang), ok=res.error_code == "cancelled", results=results)
        if it.name in {"system.get_clipboard", "system.set_clipboard", "files.read_file", "files.write_file"}:
            self.dialogue.last_plan = None
        elif self._last_tier is not Tier.FREE:
            self.dialogue.remember(it, plan)
        return results, self._resp.success(it, results, lang)


_APP_GATED = frozenset({"app.open", "app.close", "window.minimize", "window.maximize", "window.restore",
                        "window.close", "window.switch", "window.tile_left", "window.tile_right"})
_DISAMBIGUATE_TOOLS = frozenset({"app.open", "app.close", "window.switch", "window.minimize", "window.maximize",
                                  "window.restore", "window.close", "window.tile_left", "window.tile_right"})


# ---------------------------------------------------------------------- вспомогательное
def _fill(slot: str, text: str) -> Any:
    """Значение слота из свободного ответа пользователя; None — ответ непригоден."""
    t = text.strip(" .,!?«»\"'")
    if not t:
        return None
    if slot == "level":
        n = parse_number(t)
        return None if n is None else min(100, n)
    if slot == "keys":
        got = _press_keys("нажми " + t).get("keys")
        return got or None
    if slot == "app":
        return resolve_app(t)
    return t


def _resolve_refs(args: Any, results: list[ToolResult]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in dict(args).items():
        if isinstance(v, dict) and "$ref" in v:
            idx, key = str(v["$ref"]).split(".", 1)
            data = results[int(idx)].data if int(idx) < len(results) else {}
            if key not in data:
                raise ValueError(f"no value {v['$ref']}")
            out[k] = f"{v.get('prefix', '')}{data[key]}{v.get('suffix', '')}"
        else:
            out[k] = v
    return out


def _brief(tool: str, args: Any) -> dict[str, Any]:
    """Короткое описание аргументов для контекста; печатаемый текст в контекст не пишем."""
    redacted = redact_args(tool, dict(args))
    if tool == "browser.site_task":
        for key in ("site", "query"):
            if key in redacted:
                redacted[key] = f"<{len(str(redacted[key]))} симв.>"
    return redacted
