"""Compile natural commands to existing typed tools and execute through Core's Executor."""
from __future__ import annotations

import re
import logging
import time
import sqlite3
import threading
from dataclasses import replace
from pathlib import Path
from typing import Callable

from jarvisai.agent.core import _resolve_refs
from jarvisai.agent.nlu.normalize import light
from jarvisai.agent.nlu.slots import resolve_app
from jarvisai.agent.task_phrases import Episode
from jarvisai.core.types import AssistantState, Plan, PlanStep, Risk, ToolResult
from jarvisai.licensing.tiers import Tier
from jarvisai.workflows.conditions import Instruction, compile_program
from jarvisai.workflows.contextual import MacroContext
from jarvisai.workflows.diagnostics import failure_detail, failed_source_line, step_failure
from jarvisai.workflows.preference_phrases import PREFIX, preference_phrase
from jarvisai.workflows.store import WorkflowStore
from jarvisai.workflows.limits import max_workflow_chars, max_workflow_lines, validate_workflow_lines

log = logging.getLogger(__name__)
MAX_STEPS = 100
MAX_EXECUTED_STEPS = 100  # prevents unbounded backward jumps
LAST_FOLDER = "последняя рабочая папка"
LAST_FOLDER_OPEN = re.compile(r"(?:открой последнюю рабочую папку|open last working folder)", re.I)
REFERENCE = re.compile(r"\{\{([^{}]+)\}\}")
# Timed delays are internal workflow instructions, never routed to the app NLU.
# Both decimal punctuation styles are supported (5.3 / 5,3 seconds).
_DELAY = re.compile(
    r"^(?:подожди|подождать|жди|пауза|wait|sleep)\s*"
    r"(\d+(?:[.,]\d+)?)\s*"
    r"(?:сек(?:унда|унды|унду|унд)?|с|sec(?:ond)?s?|s)?\.?$", re.I,
)
_DELAY_PREFIX = re.compile(r"^(?:подожди|подождать|жди|пауза|wait|sleep)\b", re.I)
# Explicit no-op actions work in macros and every scenario branch.  They must
# match the entire instruction: do not treat a larger command as a no-op.
_NOOP = re.compile(
    r"(?:пропусти|пропустить|пропуск|ничего не делай|ничего не делать|"
    r"skip(?:\s+(?:step|this step))?|no[ -]?op)", re.I,
)
MAX_DELAY_SECONDS = 120.0
UI_READY_SECONDS = 7.0
# A condition about the screen is re-read a bounded number of times when its state is UNKNOWN.
# UNKNOWN is never FALSE: after the last attempt the scenario stops without taking the else-branch.
CONDITION_ATTEMPTS = 3
# Read-only OCR calls already take time and may capture two separate frames.
# Keep all three attempts, but avoid another long fixed pause between them.
CONDITION_RETRY_SECONDS = 0.35
RUN = re.compile(
    r"^(?:запусти|запустить|выполни|включи|активируй|продолжи|возобнови|run|start|execute|resume)\s+"
    r"(?:(?:мой|мою|my)\s+)?"
    r"(?:(?:макрос|сценарий|macro|workflow)\s+)?"
    r"(?:(?:мой|мою|my)\s+)?(.+?)\s*[.!?]?$", re.I,
)
_EXPLICIT_RUN = re.compile(
    r"^(?:запусти|запустить|выполни|включи|активируй|продолжи|возобнови|run|start|execute|resume)\s+"
    r"(?:(?:мой|мою|my)\s+)?(?:макрос|сценарий|macro|workflow)\b", re.I,
)
_RUN_FROM = re.compile(r"^(.+?)\s+(?:с|со|from)\s+(?:строки|шага|line|step)\s+(\d+)$", re.I)
MEMORY = re.compile(r"^(?:запомни|remember)\s+(.+?)\s*(?:=|—|:|\sэто\s)\s*(.+)$", re.I | re.S)
EDIT = re.compile(r"^(создай|измени|create|edit)\s+(?:макрос|сценарий|macro|workflow)\s+(.+?)\s*(?::|из команд|with steps)\s*(.+)$", re.I | re.S)
DELETE = re.compile(r"^(?:удали|delete)\s+(?:макрос|сценарий|macro|workflow)\s+(.+)$", re.I)
BIND_BUTTON = re.compile(
    r"^(?:привяжи|привязать|bind)\s+(?:графическую\s+)?(?:кнопку|button)\s+(.+?)\s+(?:в\s+окне|in\s+window)\s+(.+?)"
    r"(?:\s+(?:ожидая|ожидать|expect(?:ing)?)\s+(.+))?$", re.I)
FORGET = re.compile(r"^(?:забудь|forget)\s+(.+)$", re.I)
# Automation is restricted to existing computer-action tools. It cannot nest workflows or use LLM fallback.
PREFIXES = ("app.", "window.", "files.", "web.", "volume.", "media.", "browser.",
            "system.", "keyboard.", "mouse.", "ui.", "jarvis.ui.", "power.", "process.", "workflow.")


# These operations act on the current desktop target unless explicitly scoped.
# A recovered launch must not silently send them to the previous application.
_FOCUS_DEPENDENT = {"app.close", "window.close", "window.switch", "window.minimize",
                    "window.maximize", "window.restore", "browser.address", "browser.search",
                    "browser.close_window"}


def _uses_implicit_focus(step: PlanStep) -> bool:
    if step.tool.startswith(("keyboard.", "mouse.")):
        return not step.args.get("target")
    return step.tool in _FOCUS_DEPENDENT and not step.args.get("name")


def _opened_without_focus(step: PlanStep, result: ToolResult) -> str:
    if step.tool == "app.open" and not step.args.get("elevated") and result.error_code == "focus_unconfirmed":
        surface = result.data.get("open_window")
        if isinstance(surface, dict) and surface.get("hwnd") and surface.get("pid"):
            return str(step.args["name"])
    return ""


def voice_key(text: str) -> str:
    return " ".join(str(text).casefold().replace("ё", "е").split()).strip(' .!?«»"')


class WorkflowService:
    def __init__(self, store: WorkflowStore, plan: Callable[[], Tier], core) -> None:
        self.store, self._plan, self.core = store, plan, core
        self._run_lock = threading.Lock()
        self._cancel = threading.Event()
        self._state_lock = threading.Lock()
        self._active = False
        self._queued = False

    def allowed(self) -> bool:
        try:
            return Tier(self._plan()).includes(Tier.PRO)
        except Exception:
            log.exception("workflow entitlement check failed")
            return False

    def clear_run_history(self) -> None:
        self.require_pro()
        self.store.clear_history()

    def _named_workflows(self, name: str) -> list[dict]:
        """Resolve voice names from current saved titles, not stale search keys.

        Older user databases can retain an out-of-date voice_key even while the
        automation list displays the correct title. No fuzzy execution is done.
        """
        key = voice_key(name)
        return [row for row in self.store.workflows() if voice_key(row["name"]) == key]

    def is_run_request(self, text: str) -> bool:
        match = RUN.fullmatch(light(text))
        if not match:
            return False
        explicit = bool(_EXPLICIT_RUN.match(light(text)))
        specified = _RUN_FROM.fullmatch(match[1])
        name = specified[1] if specified else match[1]
        return explicit or (self.allowed() and bool(self._named_workflows(name)))

    def reserve(self) -> bool:
        with self._state_lock:
            if self._queued or self._active:
                return False
            self._queued = True
        self._cancel.clear()
        return True

    def release(self) -> None:
        with self._state_lock:
            self._queued = False

    def max_lines(self, kind: str = "macro") -> int:
        """Public, license- and workflow-kind-dependent limit for the editor."""
        try:
            return max_workflow_lines(self._plan(), kind)
        except (TypeError, ValueError):
            return 0

    def max_chars(self) -> int:
        """Public, license-dependent per-line limit (excluding spaces)."""
        try:
            return max_workflow_chars(self._plan())
        except (TypeError, ValueError):
            return 0

    def require_pro(self) -> None:
        if not self.allowed():
            raise PermissionError("Макросы и долговременная память доступны на PRO/MAX.")

    @property
    def active(self) -> bool:
        with self._state_lock:
            return self._active

    def cancel(self) -> None:
        self._cancel.set()
        self.core.request_cancel()

    def preferences(self) -> list[dict]:
        self.require_pro()
        return self.store.preferences()

    def remember(self, key: str, kind: str, value: str) -> None:
        self.require_pro()
        key, value = voice_key(key), value.strip()
        if not key or len(key) > 80 or not value or len(value) > 2000:
            raise ValueError("Имя памяти — до 80 символов, значение — до 2000.")
        if kind not in {"app", "folder", "text"}:
            raise ValueError("Выбери тип памяти.")
        if kind == "folder":
            value = str(Path(value).expanduser().resolve(strict=True))
            if not Path(value).is_dir():
                raise ValueError("Папка не найдена.")
        if kind == "app":
            value = resolve_app(value)
        existing = self.store.preferences()
        if len(existing) >= 200 and not any(row["key"] == key for row in existing):
            raise ValueError("Достигнут лимит 200 записей памяти.")
        self.store.remember(key, kind, value)

    def remember_episode(self, episode: Episode, source: str) -> bool:
        if not self.allowed() or not self.store.memory_enabled():
            return False
        title = voice_key(episode.title)
        position = (f"Сезон {episode.season}, " if episode.season else "") + f"серия {episode.number}"
        key = f"сериал: {title}"
        requested = f"запрос серии: {title}"
        if source == "requested":
            return self.store.remember_episode(requested, position + " · запрос на открытие")
        label = " · воспроизведение подтверждено" if source == "played" else " · сохранено по просьбе"
        return self.store.remember_episode(key, position + label, request_key=requested)

    def recall_episode(self, title: str) -> tuple[Episode, str] | None:
        if not self.allowed() or not self.store.memory_enabled():
            return None
        clean = voice_key(title)
        by_key = {row["key"]: row for row in self.store.preferences() if row["kind"] == "episode"}
        row = by_key.get(f"сериал: {clean}") or by_key.get(f"запрос серии: {clean}")
        if row is None:
            return None
        match = re.fullmatch(r"(?:Сезон (\d+), )?серия (\d+) · (.+)", row["value"])
        if match is None:
            return None
        source = "requested" if row["key"].startswith("запрос серии: ") else (
            "played" if match[3] == "воспроизведение подтверждено" else "saved")
        return Episode(title, int(match[2]), int(match[1] or 0)), source

    def expand(self, text: str) -> str:
        # A downgrade immediately prevents retrieval, even with old data on disk.
        if not self.allowed() or not self.store.memory_enabled():
            if REFERENCE.search(text):
                raise ValueError("Память недоступна или отключена.")
            return text
        entries = {row["key"]: row for row in self.store.preferences() if row["kind"] != "episode"}

        def replace(match):
            entry = entries.get(voice_key(match[1]))
            if entry is None:
                raise ValueError(f"Нет записи памяти «{match[1]}».")
            return entry["value"]

        text = REFERENCE.sub(replace, text)
        # "запусти {{ярлык}}" works when the stored value already contains
        # "запусти файл C:\\...". Do not construct nested commands.
        from jarvisai.understanding.pathcmd import parse_path_command
        nested = re.fullmatch(r"(?:открой|запусти|open|launch|start|run)\s+(.+)", light(text), re.I)
        if nested and parse_path_command(nested[1]) is not None:
            return nested[1]
        # Only explicit command targets use preferences. File bodies/free-form queries are preserved.
        app = re.fullmatch(r"(открой|запусти|закрой|сверни|разверни|open|launch|close|minimize|maximize)\s+(.+)", light(text), re.I)
        if app:
            entry = entries.get(voice_key(app[2]))
            if entry and entry["kind"] == "app":
                from jarvisai.understanding.pathcmd import parse_path_command
                if parse_path_command(entry["value"]) is not None:
                    return entry["value"]
                return f"{app[1]} {entry['value']}"
            if entry and entry["kind"] == "folder" and app[1].casefold() in {"открой", "open"}:
                return f'открой папку "{entry["value"]}"'
        return text

    def compile(self, commands: list[str]) -> list[PlanStep]:
        validate_workflow_lines(commands, self._plan())
        steps = []
        for number, command in enumerate(commands, 1):
            expanded = self.expand(command).strip()
            delay = _DELAY.fullmatch(expanded)
            if delay:
                seconds = float(delay[1].replace(",", "."))
                if not 0.1 <= seconds <= MAX_DELAY_SECONDS:
                    raise ValueError(f"Шаг {number}: ожидание должно быть от 0.1 до {MAX_DELAY_SECONDS:g} секунд.")
                steps.append(PlanStep("workflow.delay", {"seconds": seconds}, command))
                continue
            if _NOOP.fullmatch(expanded):
                steps.append(PlanStep("workflow.noop", {}, command))
                continue
            # A misspelled/invalid delay must not fall through to app.open.
            wait = re.fullmatch(r"(?:жди окно|дождись окна|wait for window)\s+(.+)", expanded, re.I)
            if wait:
                if self.core.registry.get("window.list") is None:
                    raise ValueError("Ожидание окна недоступно.")
                steps.append(PlanStep("workflow.wait_window", {"name": resolve_app(wait[1]), "timeout": 12}, command))
                continue
            if _DELAY_PREFIX.match(expanded):
                raise ValueError(f"Шаг {number}: укажи ожидание в секундах, например «подожди 5.3 сек.». Максимум {MAX_DELAY_SECONDS:g} сек.")
            project = re.fullmatch(r'(?:открой проект|open project)\s+(.+?)(?:\s+(?:в|in)\s+(?:vscode|vs code))?', expanded, re.I)
            if LAST_FOLDER_OPEN.fullmatch(expanded.strip()):
                if self.core.registry.get("files.open_folder") is None:
                    raise ValueError("Открытие папок недоступно.")
                steps.append(PlanStep("workflow.open_last_folder", {}, command))
                continue
            elif project:
                planned_steps = [PlanStep("workflow.open_project", {"path": project[1].strip('"«»')}, command)]
            else:
                intents = self.core._nlu.parse(expanded)
                if not intents:
                    raise ValueError(f"Шаг {number}: команда не распознана.")
                planned_steps = []
                for intent in intents:
                    if not intent.name.startswith(PREFIXES):
                        raise ValueError(f"Шаг {number}: уточни действие «{command}».")
                    plan = self.core._planner.plan(intent)
                    if not isinstance(plan, Plan):
                        raise ValueError(f"Шаг {number}: не хватает параметров или действие недоступно.")
                    offset = len(planned_steps)
                    for position, step in enumerate(plan.steps):
                        args = dict(step.args)
                        for key, value in step.args.items():
                            if not isinstance(value, dict) or "$ref" not in value:
                                continue
                            reference = re.fullmatch(r"(\d+)\.([a-zA-Z_]\w*)", str(value["$ref"]))
                            if not reference or int(reference[1]) >= position:
                                raise ValueError(f"Шаг {number}: ссылка должна указывать на предыдущий результат.")
                            args[key] = {**value, "$ref": f"{offset + int(reference[1])}.{reference[2]}"}
                        planned_steps.append(replace(step, args=args))
            for step in planned_steps:
                if not step.tool.startswith(PREFIXES):
                    raise ValueError(f"Шаг {number}: неподдерживаемый инструмент.")
                # References resolve to text. The executor validates the actual
                # value (including any parameter choices) once it is available.
                schema_args = {key: value["$ref"] if isinstance(value, dict) and "$ref" in value else value
                               for key, value in step.args.items()}
                _, errors = self.core.registry.validate(step.tool, schema_args)
                if errors:
                    raise ValueError(f"Шаг {number}: {'; '.join(errors)}")
                steps.append(PlanStep(step.tool, dict(step.args), command))
            if len(steps) > MAX_STEPS:
                raise ValueError(f"Максимум {MAX_STEPS} действий.")
        return steps

    def program(self, commands, kind):
        tier = self._plan()
        validate_workflow_lines(commands, tier, kind)
        # Macro and scenario commands share sequential context. Scenario branch
        # markers reset it, so one conditional branch cannot lend a search,
        # application or target to another (or to instructions after "конец").
        context = MacroContext()

        def compile_line(lines: list[str]) -> list[PlanStep]:
            expanded = self.expand(lines[0])
            steps = context.contextual_steps(expanded)
            if steps is not None:
                for step in steps:
                    if not step.tool.startswith(PREFIXES):
                        raise ValueError("Неподдерживаемый инструмент сценария.")
                    _, errors = self.core.registry.validate(step.tool, step.args)
                    if errors:
                        raise ValueError("; ".join(errors))
                return steps
            steps = self.compile(lines)
            context.observe(steps)
            return steps

        program = compile_program(commands, kind, compile_line, self.expand,
                                  max_chars=max_workflow_chars(tier), branch_boundary=context.reset)
        program = self._merge_refinements(program)
        if not program or len(program) > MAX_STEPS:
            raise ValueError(f"Допустимо от 1 до {MAX_STEPS} действий.")
        for instruction in program:
            step = instruction.step
            if step.tool in {"window.list", "workflow.check_folder", "workflow.check_app", "ui.element_state"}:
                _, errors = self.core.registry.validate(step.tool, step.args)
                if errors:
                    raise ValueError(f"Строка {instruction.source_line}: {'; '.join(errors)}")
        return program

    def save(self, workflow_id: str, name: str, commands: list[str], enabled: bool = True,
             kind: str = "macro") -> str:
        self.require_pro()
        name = name.strip()
        if not name or len(name) > 80 or any(ord(char) < 32 for char in name):
            raise ValueError("Название должно содержать от 1 до 80 символов.")
        self.program(commands, kind)
        rows = self.store.workflows()
        if len(rows) >= 100 and not workflow_id:
            raise ValueError("Достигнут лимит 100 сценариев.")
        if self.active:
            raise ValueError("Дождись завершения или останови сценарий перед редактированием.")
        try:
            return self.store.save(workflow_id, name, commands, enabled, voice_key(name), kind)
        except sqlite3.IntegrityError:
            raise ValueError("Сценарий с таким названием уже существует.") from None

    def delete(self, workflow_id: str) -> None:
        self.require_pro()
        if self.active:
            raise ValueError("Сначала останови сценарий.")
        self.store.delete(workflow_id)

    def run(self, workflow_id: str, start_line: int = 1) -> ToolResult:
        if not self.allowed():
            return ToolResult.failure("plan_required", "Макросы доступны на PRO/MAX.")
        # bool is a subclass of int in Python, but never a valid source line.
        # In particular, Qt's clicked(False) must not be mistaken for a line.
        if type(start_line) is not int or start_line < 1:
            return ToolResult.failure("invalid_args", "Укажи номер строки начиная с 1.")
        if not self._run_lock.acquire(blocking=False):
            return ToolResult.failure("busy", "Сценарий уже выполняется.")
        run_id = None
        current_index = None
        try:
            if self._cancel.is_set() and self._queued:
                return ToolResult.failure("cancelled", "Сценарий отменён до запуска.")
            if not self._queued:
                self._cancel.clear()
            with self._state_lock:
                self._active = True
            workflow = next((row for row in self.store.workflows() if row["id"] == workflow_id), None)
            if workflow is None or not workflow["enabled"]:
                return ToolResult.failure("not_found", "Сценарий отсутствует или отключён.")
            try:
                program = self.program(workflow["commands"], workflow["kind"])
            except ValueError as exc:
                # A saved workflow can become invalid when tools/configuration
                # change. Record a generic per-line failure rather than leaving
                # an old progress bar or losing the reason before execution.
                source_lines = [str(line) for line in workflow["commands"]] if isinstance(workflow["commands"], list) else []
                run_id = self.store.begin(workflow, source_lines)
                position = failed_source_line(exc, source_lines)
                detail = f"Не удалось подготовить команду: {exc}"
                summary = step_failure(position + 1, len(source_lines), source_lines[position], detail) if source_lines else detail
                if source_lines:
                    self.store.step(run_id, position, "failed", detail)
                self.store.finish(run_id, "failed", summary)
                return ToolResult.failure(
                    "workflow_compile_error", summary, run_id=run_id,
                    step_number=position + 1, total_steps=len(source_lines),
                    status="FAILED",
                )
            # Source lines and compiled tool indices differ when there are
            # if/else/end markers or a command expands into several tool steps.
            line_to_index = {}
            for i, item in enumerate(program):
                line_to_index.setdefault(item.source_line, i)
            if start_line not in line_to_index:
                return ToolResult.failure("invalid_args", f"Строка {start_line} не содержит исполняемого шага.")
            predicates = {position for item in program for position, _ in item.requires}
            answers: dict[int, bool] = {}
            source = workflow["commands"]
            run_id = self.store.begin(workflow, [source[item.source_line - 1] for item in program],
                                      source_lines=[item.source_line for item in program])

            def fail_step(position: int, result: ToolResult) -> ToolResult:
                item = program[position]
                if result.error_code == "cancelled" and not self.allowed():
                    result = ToolResult.failure("plan_required", "Тариф изменился во время выполнения.")
                detail = failure_detail(result)
                code = result.error_code or "tool_error"
                final = {"cancelled": "cancelled", "plan_required": "denied"}.get(code, "failed")
                summary = step_failure(item.source_line, len(source), source[item.source_line - 1], detail)
                self.store.step(run_id, position, final if final != "denied" else "failed", detail)
                self.store.finish(run_id, final, summary)
                return ToolResult.failure(code, summary, run_id=run_id, step_number=item.source_line,
                                          total_steps=len(source), tool=item.step.tool, status=result.status.value)

            self.core._emit(AssistantState.ACTING)
            deadline = time.monotonic() + 600
            recent_launch = False
            unfocused_app = ""
            index = line_to_index[start_line]
            entering_from_jump = start_line != 1
            if index:
                for skipped in range(index):
                    self.store.step(run_id, skipped, "skipped", f"Начато со строки {start_line} по запросу пользователя.")
            executed = 0
            file_context: dict[str, str] = {}
            line_results: list[ToolResult] = []
            last_line = 0
            window_targets: dict[tuple[tuple[int, bool], ...], str] = {}

            def scope_ui(item: Instruction) -> PlanStep:
                step = item.step
                if not step.tool.startswith("ui.") or step.args.get("window"):
                    return step
                spec = self.core.registry.get(step.tool)
                if spec is None or not any(p.name == "window" for p in spec.params):
                    return step
                for size in range(len(item.requires), 0, -1):
                    context = item.requires[:size]
                    parent, _ = context[-1]
                    window = window_targets.get(context, program[parent].step.args.get("window", ""))
                    if window:
                        return replace(step, args={**step.args, "window": window})
                return replace(step, args={**step.args, "window": unfocused_app}) if unfocused_app else step

            def read_predicate(which: int) -> ToolResult:
                """Read-only preflight for entering a branch from an arbitrary line."""
                item = program[which]
                checked = self._run_condition(scope_ui(item), deadline)
                if not checked.ok:
                    return checked
                decided = self._condition_answer(item.step, checked, item.invert)
                if decided is None:
                    return ToolResult.failure("ui_unconfirmed", "Не удалось подтвердить состояние условия.")
                answers[which] = decided
                self.store.step(run_id, which, "success", "Условие проверено при переходе к выбранной строке.")
                return ToolResult.success("condition_checked")

            while index < len(program):
                current_index = index
                item = program[index]
                if item.source_line != last_line:
                    line_results.clear()
                    last_line = item.source_line
                if executed >= MAX_EXECUTED_STEPS:
                    return fail_step(index, ToolResult.failure(
                        "workflow_cycle_limit", f"Более {MAX_EXECUTED_STEPS} действий. Проверь переходы между строками."))
                interruption = self._interruption(deadline)
                if interruption is not None:
                    return fail_step(index, interruption)

                # Normally skip an unselected branch. For explicit jump/start,
                # first verify its ancestors through read-only predicates. This
                # prevents executing branch actions without knowing their state.
                if entering_from_jump:
                    for parent, expected in item.requires:
                        if parent not in answers:
                            checked = read_predicate(parent)
                            if not checked.ok:
                                return fail_step(parent, checked)
                        if answers[parent] != expected:
                            return fail_step(index, ToolResult.failure(
                                "branch_unavailable", "Выбранная ветка не соответствует текущим условиям."))
                    entering_from_jump = False

                if any(answers.get(parent) is not expected for parent, expected in item.requires):
                    self.store.step(run_id, index, "skipped", "Условие выбрало другую ветку.")
                    index += 1
                    continue
                step = scope_ui(item)
                if unfocused_app and _uses_implicit_focus(step):
                    return fail_step(index, ToolResult.failure(
                        "focus_unconfirmed", f"Для этого действия нужно активное окно. "
                        f"Добавь перед ним команду «переключись на {unfocused_app}»."))
                self.store.step(run_id, index, "running")
                executed += 1
                if step.tool == "workflow.jump":
                    destination = step.args["line"]
                    target_index = line_to_index[destination]
                    # Re-read conditions when moving, rather than reusing a
                    # potentially stale UI state from earlier in the scenario.
                    answers.clear()
                    window_targets.clear()
                    line_results.clear()
                    result = ToolResult.success(f"Переход к строке {destination}.")
                    next_index = target_index
                    entering_from_jump = True
                    recent_launch = False
                elif step.tool == "workflow.wait_window":
                    result = self._wait_window(step, deadline)
                    next_index = index + 1
                elif step.tool == "workflow.delay":
                    result = self._delay(step, deadline)
                    next_index = index + 1
                elif step.tool == "workflow.noop":
                    result = ToolResult.success("Шаг пропущен по команде пользователя.")
                    next_index = index + 1
                elif step.tool == "ui.element_state":
                    result = self._run_condition(step, deadline)
                    next_index = index + 1
                elif recent_launch and (step.tool.startswith("ui.") or step.tool == "browser.navigate_url"):
                    result = self._run_ui_after_launch(step, deadline)
                    next_index = index + 1
                elif step.tool == "workflow.report_failure":
                    result = ToolResult.failure("scenario_condition", step.args["message"])
                    next_index = index + 1
                elif step.tool == "workflow.open_last_folder":
                    result = self._open_last_folder(step.description)
                    next_index = index + 1
                else:
                    bound = self._bind_refs(step, file_context, line_results)
                    result = bound if isinstance(bound, ToolResult) else self.core._exec.run_step(bound)
                    if result.ok:
                        self._remember_context(step, result, file_context)
                    next_index = index + 1
                opened_app = _opened_without_focus(step, result)
                if opened_app:
                    unfocused_app = opened_app
                    title = result.data["open_window"]["title"] or opened_app
                    result = ToolResult.success(f"Окно «{title}» открыто. Клавиатурный фокус не подтверждён.",
                                                app=opened_app, foreground=False)
                elif result.ok and (step.tool == "window.switch" or result.data.get("foreground") is True):
                    unfocused_app = ""
                if result.ok and index in predicates:
                    decided = self._condition_answer(step, result, item.invert)
                    if decided is None:
                        result = ToolResult.failure("ui_unconfirmed", "Не удалось подтвердить состояние условия.")
                    else:
                        answers[index] = decided
                        result = ToolResult.success("Условие выполнено." if decided else "Условие не выполнено.")
                if result.ok and step.tool != "workflow.jump":
                    if step.tool in {"app.open", "workflow.open_project", "browser.open_url"}:
                        recent_launch = True
                    elif step.tool not in {"workflow.delay", "workflow.noop", "workflow.wait_window",
                                           "workflow.check_app", "workflow.check_folder", "ui.element_state", "window.list"}:
                        recent_launch = False
                if (result.ok and step.tool == "workflow.open_project" and result.data.get("path")
                        and self.allowed() and self.store.memory_enabled()):
                    self.store.remember(LAST_FOLDER, "folder", result.data["path"])
                if not result.ok:
                    return fail_step(index, result)
                line_results.append(result)
                if item.requires and step.tool in {"app.open", "window.switch", "browser.open_url", "browser.navigate_url"}:
                    target = step.args.get("name") or step.args.get("browser")
                    if target:
                        window_targets[item.requires] = target
                self.store.step(run_id, index, "success", result.message)
                index = next_index
            interruption = self._interruption(deadline)
            if interruption is not None:
                self.store.finish(run_id, "cancelled" if interruption.error_code == "cancelled" else
                                  "denied" if interruption.error_code == "plan_required" else "failed",
                                  interruption.message)
                return ToolResult.failure(interruption.error_code, interruption.message, run_id=run_id)
            self.store.finish(run_id, "success")
            label = "Сценарий" if workflow["kind"] == "scenario" else "Макрос"
            return ToolResult.success(f"{label} «{workflow['name']}» выполнен.", run_id=run_id)
        except Exception:
            log.exception("workflow execution failed")
            message = "Внутренняя ошибка выполнения автоматизации. Подробности записаны в журнал."
            if run_id:
                if current_index is not None:
                    try:
                        return fail_step(current_index, ToolResult.failure("workflow_error", message))
                    except Exception:
                        log.exception("could not record workflow step failure")
                try:
                    self.store.finish(run_id, "failed", message)
                except Exception:
                    log.exception("could not record workflow completion")
            return ToolResult.failure("workflow_error", message, **({"run_id": run_id} if run_id else {}))
        finally:
            with self._state_lock:
                self._active = False
            self._run_lock.release()

    @staticmethod
    def _merge_refinements(program: list[Instruction]) -> list[Instruction]:
        """Fold «примерное название …» into the preceding file search.

        The refinement line stays an executable (no-op) step so line numbers,
        progress and start-from-line keep working.
        """
        merged = list(program)
        for position, item in enumerate(merged):
            if item.step.tool != "workflow.refine_find":
                continue
            back = position - 1
            while back >= 0 and merged[back].step.tool == "workflow.refine_find":
                back -= 1
            previous = merged[back] if back >= 0 else None
            if previous is None or previous.step.tool != "files.find_recent" or previous.requires != item.requires:
                raise ValueError(f"Строка {item.source_line}: уточнение названия должно идти сразу после "
                                 "поиска файла или архива.")
            args = dict(previous.step.args)
            args["name_hint"] = item.step.args["name_hint"]
            merged[back] = Instruction(PlanStep("files.find_recent", args, previous.step.description),
                                       previous.requires, previous.invert, previous.source_line)
        return merged

    @staticmethod
    def _bind_refs(step: PlanStep, context: dict[str, str], line_results: list[ToolResult]) -> PlanStep | ToolResult:
        """Resolve only the data available from the actions actually run."""
        try:
            args = _resolve_refs(step.args, line_results)
        except ValueError:
            return ToolResult.failure("context_missing", "Предыдущее действие в этой строке не вернуло нужный результат.")
        bound: dict = {}
        for key, value in args.items():
            if value in ("$last_found", "$last_extracted", "$staged") and value == step.args.get(key):
                name = value[1:]
                if name == "staged" and key == "mode":
                    name = "staged_mode"
                if name not in context:
                    return ToolResult.failure("context_missing", "Нет результата предыдущей строки (она не выполнялась "
                                              "в этом запуске). Запусти сценарий с начала.")
                bound[key] = context[name]
            else:
                bound[key] = value
        return PlanStep(step.tool, bound, step.description)

    @staticmethod
    def _remember_context(step: PlanStep, result: ToolResult, context: dict[str, str]) -> None:
        data = result.data
        if step.tool == "files.find_recent" and data.get("path"):
            context["last_found"] = str(data["path"])
        elif step.tool == "files.extract_archive" and data.get("extracted_dir"):
            context["last_extracted"] = str(data["extracted_dir"])
        elif step.tool == "files.stage" and data.get("path"):
            context["staged"], context["staged_mode"] = str(data["path"]), str(data.get("mode", "copy"))

    def _interruption(self, deadline: float) -> ToolResult | None:
        if not self.allowed():
            return ToolResult.failure("plan_required", "Тариф изменился во время выполнения.")
        if self._cancel.is_set() or self.core._cancelled():
            return ToolResult.failure("cancelled", "Сценарий остановлен пользователем.")
        if time.monotonic() >= deadline:
            return ToolResult.failure("timeout", "Время сценария истекло.")
        return None

    def _run_condition(self, step: PlanStep, deadline: float) -> ToolResult:
        """Evaluate a predicate step with bounded, cancellable re-reads of UNKNOWN states.

        TRUE/FALSE are final. UNKNOWN (``ui_unconfirmed`` from a screen read) is
        retried at most ``CONDITION_ATTEMPTS`` times and then reported as a
        diagnosable failure - never converted into FALSE.
        """
        for attempts in range(1, CONDITION_ATTEMPTS + 1):
            interruption = self._interruption(deadline)
            if interruption is not None:
                return interruption
            result = self.core._exec.run_step(step)
            if result.ok or step.tool != "ui.element_state" or result.error_code not in {
                "ui_unconfirmed", "not_found", "ui_tree_read_failed",
            }:
                return result
            if attempts < CONDITION_ATTEMPTS:
                self._cancel.wait(min(CONDITION_RETRY_SECONDS, max(0, deadline - time.monotonic())))
        interruption = self._interruption(deadline)
        if interruption is not None:
            return interruption
        if not result.ok and result.error_code == "ui_unconfirmed" and step.tool == "ui.element_state":
            hint = ("Состояние условия не определено после %d проверок. Это не означает «нет»: ветка «иначе» "
                    "не запускалась. Выведи окно на передний план и запусти сценарий снова." % attempts)
            return ToolResult.failure("ui_unconfirmed", f"{result.message} {hint}".strip(), **dict(result.data))
        return result

    def _condition_answer(self, step: PlanStep, result: ToolResult, invert: bool) -> bool | None:
        """Boolean answer of a successful predicate, or None when it was not decided."""
        if step.tool == "window.list":
            observed = result.data.get("windows")
        else:
            if result.data.get("state") == "unknown":
                return None
            observed = result.data.get("exists")
        if observed is None:
            return None
        return (not bool(observed)) if invert else bool(observed)

    def _open_last_folder(self, description: str) -> ToolResult:
        path = "."
        if self.allowed() and self.store.memory_enabled():
            for item in self.store.preferences():
                if item["key"] == LAST_FOLDER and item["kind"] == "folder":
                    path = item["value"]
                    break
        return self.core._exec.run_step(PlanStep("files.open_folder", {"name": path}, description))

    def _delay(self, step: PlanStep, deadline: float) -> ToolResult:
        """Interruptible workflow pause; never block the PySide6 event loop."""
        seconds = float(step.args["seconds"])
        end = min(deadline, time.monotonic() + seconds)
        while True:
            if not self.allowed():
                return ToolResult.failure("plan_required", "Тариф изменился во время ожидания.")
            if self._cancel.is_set() or self.core._cancelled():
                return ToolResult.failure("cancelled", "Ожидание остановлено пользователем.")
            remaining = end - time.monotonic()
            if remaining <= 0:
                if time.monotonic() >= deadline:
                    return ToolResult.failure("timeout", "Время сценария истекло во время ожидания.")
                return ToolResult.success(f"Ожидание {seconds:g} сек. завершено.", seconds=seconds)
            self._cancel.wait(min(remaining, 0.1))

    def _run_ui_after_launch(self, step: PlanStep, deadline: float) -> ToolResult:
        """Wait for a missing window/control after launch without replaying an action."""
        spec = self.core.registry.get(step.tool)
        safe_to_retry = (spec is not None and spec.effective_risk(step.args) == Risk.SAFE)
        limit = min(deadline, time.monotonic() + UI_READY_SECONDS)
        while True:
            if not self.allowed():
                return ToolResult.failure("plan_required", "Тариф изменился.")
            if self._cancel.is_set() or self.core._cancelled():
                return ToolResult.failure("cancelled", "Сценарий остановлен.")
            result = self.core._exec.run_step(step)
            # A failed lookup means no interaction occurred. An unconfirmed
            # invocation is NEVER retried, to avoid double-clicking controls.
            if result.ok or result.error_code != "not_found" or not safe_to_retry:
                return result
            remaining = limit - time.monotonic()
            if remaining <= 0:
                return result
            self._cancel.wait(min(0.2, remaining))

    def _wait_window(self, step: PlanStep, deadline: float) -> ToolResult:
        until = min(deadline, time.monotonic() + step.args.get("timeout", 12))
        while time.monotonic() < until:
            interruption = self._interruption(deadline)
            if interruption is not None:
                return interruption
            result = self.core._exec.run_step(PlanStep("window.list", {"name": step.args.get("name")}))
            if not result.ok:
                return result
            if result.data.get("windows"):
                return ToolResult.success("window_ready")
            self._cancel.wait(min(0.15, max(0, until - time.monotonic())))
        interruption = self._interruption(deadline)
        if interruption is not None:
            return interruption
        return ToolResult.failure("not_found", "Окно приложения не появилось за время ожидания.")

    def preference_notes(self, category: str = "") -> tuple[str, ...]:
        if not self.allowed() or not self.store.memory_enabled():
            return ()
        prefix = PREFIX + category + ": " if category else PREFIX
        rows = sorted(self.store.preferences(), key=lambda item: item["updated"], reverse=True)
        if category:
            return tuple(row["value"] for row in rows if row["kind"] == "text" and row["key"].startswith(prefix))[:8]
        return tuple(f'{row["key"][len(PREFIX):].split(": ", 1)[0]} — {row["value"]}'
                     for row in rows if row["kind"] == "text" and row["key"].startswith(prefix))[:8]

    def preference_exchange(self, text: str) -> ToolResult | None:
        parsed = preference_phrase(text)
        if parsed is None:
            return None
        action, category, value, lang = parsed
        if action == "show":
            values = self.preference_notes(category)
            if values:
                reply = ("Помню, вам нравится " if lang == "ru" else "I remember you like ") + ", ".join(values) + "."
            else:
                reply = ("Таких предпочтений в памяти пока нет." if lang == "ru"
                         else "I have no matching preferences saved yet.")
            return ToolResult.success(reply)
        if self.allowed():
            entry = voice_key(value)[:50]
            status = self.store.remember_preference(f"{PREFIX}{category}: {entry}", value)
            if status == "saved":
                return ToolResult.success("Запомнил ваше предпочтение." if lang == "ru" else "I saved your preference.")
            if status == "full":
                return ToolResult.failure("memory_full", "В памяти нет места для новой записи." if lang == "ru"
                                          else "There is no room for a new memory entry.")
        return ToolResult.success("Понял ваше предпочтение. Долговременная память недоступна."
                                  if lang == "ru" else
                                  "I understand your preference. Long-term memory is unavailable.")

    def route(self, text: str) -> ToolResult | None:
        preference = self.preference_exchange(text)
        if preference is not None:
            self.core.context.add("user", text)
            return preference
        clean = light(text)
        edit = EDIT.fullmatch(clean)
        if edit:
            try:
                self.require_pro()
                name = edit[2].strip()
                old = next((row for row in self.store.workflows() if row["voice_key"] == voice_key(name)), None)
                changing = edit[1].casefold() in {"измени", "edit"}
                if changing and old is None:
                    raise ValueError("Сценарий не найден.")
                if not changing and old is not None:
                    raise ValueError("Такое название уже используется. Скажи «измени сценарий».")
                commands = [part.strip() for part in re.split(r";|\n|\s+затем\s+|\s+then\s+", edit[3]) if part.strip()]
                type_word = clean.split()[1].casefold()
                kind = old["kind"] if old else "scenario" if type_word in {"сценарий", "workflow"} else "macro"
                self.save(old["id"] if old else "", name, commands,
                          enabled=bool(old["enabled"]) if old else True, kind=kind)
                return ToolResult.success(f"Сценарий «{name}» сохранён.")
            except (PermissionError, ValueError, OSError) as exc:
                return ToolResult.failure("workflow_error", str(exc))
        delete = DELETE.fullmatch(clean)
        if delete:
            try:
                self.require_pro()
                old = next((row for row in self.store.workflows() if row["voice_key"] == voice_key(delete[1])), None)
                if old is None:
                    raise ValueError("Сценарий не найден.")
                self.delete(old["id"])
                return ToolResult.success("Сценарий удалён.")
            except (PermissionError, ValueError) as exc:
                return ToolResult.failure("workflow_error", str(exc))
        bind = BIND_BUTTON.fullmatch(clean)
        if bind:
            try:
                self.require_pro()
            except PermissionError as exc:
                return ToolResult.failure("plan_required", str(exc))
            return self.core._exec.run_step(PlanStep("ui.bind_button", {
                "label": bind[1].strip(' "«»'), "window": bind[2].strip(' "«»'),
                "expect_text": (bind[3] or "").strip(' "«»'), "delay": 5.0}, clean))
        run = RUN.fullmatch(clean)
        if run:
            specified = _RUN_FROM.fullmatch(run[1])
            name = voice_key(specified[1] if specified else run[1])
            start_line = int(specified[2]) if specified else 1
            explicit = bool(_EXPLICIT_RUN.match(clean))
            if explicit and not self.allowed():
                return ToolResult.failure("plan_required", "Автоматизация доступна на PRO и MAX.")
            rows = self._named_workflows(name) if self.allowed() else []
            if rows or explicit:
                return self.run(rows[0]["id"], start_line=start_line) if rows else ToolResult.failure(
                    "not_found", f"Автоматизация «{name}» не найдена. Проверь сохранённое название.")
        if voice_key(clean) in {"что ты помнишь", "покажи память", "what do you remember", "show memory"}:
            if not self.allowed():
                return ToolResult.failure("plan_required", "На FREE доступен только контекст текущего сеанса.")
            if not self.store.memory_enabled():
                return ToolResult.success("Долговременная память отключена.")
            rows = self.preferences()
            return ToolResult.success("\n".join(f'{row["key"]}: {row["value"]}' for row in rows) or "Память пока пуста.")
        match = MEMORY.fullmatch(clean)
        if match:
            try:
                self.require_pro()
                key, value = match[1].strip(), match[2].strip()
                kind = "folder" if re.search(r"папк|каталог|folder", key, re.I) else "app" if re.search(r"редактор|браузер|приложение|editor|browser|app", key, re.I) else "text"
                self.remember(key, kind, value)
                return ToolResult.success(f"Запомнил «{key}».")
            except (PermissionError, ValueError, OSError) as exc:
                return ToolResult.failure("memory_error", str(exc))
        match = FORGET.fullmatch(clean)
        if match:
            try:
                self.require_pro()
                self.store.forget(voice_key(match[1]))
                return ToolResult.success("Запись памяти удалена.")
            except PermissionError as exc:
                return ToolResult.failure("plan_required", str(exc))
        if re.match(r"^(?:запусти|выполни|run|execute|удали|delete)\s+(?:макрос|сценарий|macro|workflow)\s*$", clean, re.I):
            return ToolResult.failure("invalid_args", "Укажи название сценария.")
        if re.match(r"^(?:создай|измени|create|edit)\s+(?:макрос|сценарий|macro|workflow)\b", clean, re.I):
            return ToolResult.failure("invalid_args", "Укажи название и команды через точку с запятой: создай макрос Работа: открой VS Code; открой браузер")
        if re.match(r"^(?:запомни|remember)\b", clean, re.I):
            return ToolResult.failure("invalid_args", "Укажи запись: запомни любимый редактор это VS Code")
        return None
