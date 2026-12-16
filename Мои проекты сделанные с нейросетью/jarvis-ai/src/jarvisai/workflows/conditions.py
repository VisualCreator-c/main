"""Compile scenario branches to a bounded sequence with explicit dependencies."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Callable

from jarvisai.agent.nlu.slots import resolve_app
from jarvisai.core.types import PlanStep
from jarvisai.workflows.limits import MAX_MAX_CHARS, counted_chars

_IF = re.compile(r"(?:если|if)\s+(.+?)\s*:?$", re.I)
_ELSE = re.compile(r"(?:иначе|else)\s*:?", re.I)
_END = re.compile(r"(?:конец|end)", re.I)
_APP = re.compile(r"(?:(?:приложение|окно|app|window)\s+)?(.+?)\s+(открыт[ао]?|запущен[ао]?|is open|is running)", re.I)
_FOLDER = re.compile(r"(?:папка|folder)\s+(.+?)\s+(?:существует|exists)", re.I)
_ELEMENT = re.compile(r"(?:кнопка|элемент|индикатор|текст|надпись|button|element|indicator|text|label)\s+(.+?)\s+(?:есть|видна|виден|доступен|показан|exists|visible)", re.I)
_ELEMENT_ABSENT = re.compile(
    r"(?:кнопка|кнопки|элемент|элемента|индикатор|индикатора|текст|надпись|button|element|indicator|text|label)\s+"
    r"(.+?)\s+(?:нет|отсутствует|не видна|не виден|not present|is absent)", re.I,
)
_ELEMENT_WINDOW = re.compile(r"(.+?)\s+(?:в окне|in window)\s+(.+)", re.I)
_FAIL = re.compile(r"(?:сообщи об ошибке|fail)\s*:\s*(.+)", re.I)
_GOTO = re.compile(r"(?:перейди|перейти|продолжи|продолжить|прыгай|go\s+to|goto|jump\s+to)\s+(?:к\s+)?(?:строке|строку|шагу|шага|line|step|#)\s*(\d+)", re.I)
_CLICK_INFINITIVE = re.compile(r"^(?:нажать|кликнуть|щ[её]лкнуть)\s+", re.I)


@dataclass(frozen=True)
class Instruction:
    step: PlanStep
    requires: tuple[tuple[int, bool], ...] = ()
    invert: bool = False  # explicitly tested absence; never infer a separate app state
    source_line: int = 0  # 1-based physical line in the original editor


def compile_program(lines: list[str], kind: str, compile_command: Callable[[list[str]], list[PlanStep]],
                    expand: Callable[[str], str], *, max_chars: int = MAX_MAX_CHARS,
                    branch_boundary: Callable[[], None] | None = None) -> list[Instruction]:
    if kind not in {"macro", "scenario"}:
        raise ValueError("Неизвестный тип автоматизации.")
    program: list[Instruction] = []
    branches: list[tuple[int, bool]] = []
    for number, raw in enumerate(lines, 1):
        if not isinstance(raw, str) or not raw.strip() or counted_chars(raw) > max_chars:
            raise ValueError(f"Строка {number}: укажи команду длиной до {max_chars} символов без учёта пробелов.")
        line = raw.strip()
        predicate = _IF.fullmatch(line)
        otherwise = _ELSE.fullmatch(line)
        end = _END.fullmatch(line)
        failure = _FAIL.fullmatch(line)
        goto = _GOTO.fullmatch(line)
        if kind == "macro" and (predicate or otherwise or end or failure):
            raise ValueError(f"Строка {number}: условия и ветки доступны в сценариях.")
        if predicate:
            if branch_boundary is not None:
                branch_boundary()
            if len(branches) == 5:
                raise ValueError(f"Строка {number}: допустимо до пяти вложенных условий.")
            condition = expand(predicate[1]).strip()
            folder, app = _FOLDER.fullmatch(condition), _APP.fullmatch(condition)
            ui_element = _ELEMENT.fullmatch(condition)
            ui_absent = _ELEMENT_ABSENT.fullmatch(condition)
            if ui_element or ui_absent:
                target = (ui_element or ui_absent)[1].strip('«»"')
                named_window = _ELEMENT_WINDOW.fullmatch(target)
                window = named_window[2].strip('«»"') if named_window else ""
                element = named_window[1].strip('«»"') if named_window else target
                if not element or len(element) > 100 or len(window) > 100:
                    raise ValueError(f"Строка {number}: укажи название элемента окна.")
                # A button predicate checks button controls, not a similarly
                # named non-interactive text label or tooltip.
                first = condition.split(maxsplit=1)[0].casefold()
                control_type = ("button" if first in {"кнопка", "кнопки", "button"}
                                else "text" if first in {"текст", "надпись", "text", "label", "индикатор", "indicator"}
                                else "")
                step = PlanStep("ui.element_state", {
                    "element": element, "window": window, "control_type": control_type,
                }, line)
            elif folder:
                step = PlanStep("workflow.check_folder", {"path": folder[1].strip('«»"')}, line)
            elif app:
                process = app[2].casefold().startswith("запущен") or app[2].casefold() == "is running"
                tool = "workflow.check_app" if process else "window.list"
                step = PlanStep(tool, {"name": resolve_app(app[1].strip('«»"'))}, line)
            else:
                raise ValueError(f"Строка {number}: ожидается «приложение запущено», «кнопка Подключить есть» или «папка … существует».")
            program.append(Instruction(step, tuple(branches), invert=bool(ui_absent), source_line=number))
            branches.append((len(program) - 1, True))
        elif otherwise:
            if branch_boundary is not None:
                branch_boundary()
            if not branches or not branches[-1][1]:
                raise ValueError(f"Строка {number}: «иначе» без соответствующего «если».")
            branches[-1] = (branches[-1][0], False)
        elif end:
            if branch_boundary is not None:
                branch_boundary()
            if not branches:
                raise ValueError(f"Строка {number}: «конец» без соответствующего «если».")
            branches.pop()
        elif failure:
            program.append(Instruction(PlanStep("workflow.report_failure", {"message": failure[1]}, line),
                                       tuple(branches), source_line=number))
        elif goto:
            destination = int(goto[1])
            if not 1 <= destination <= len(lines):
                raise ValueError(f"Строка {number}: целевая строка {destination} за пределами сценария.")
            program.append(Instruction(PlanStep("workflow.jump", {"line": destination}, line),
                                       tuple(branches), source_line=number))
        else:
            # Common colloquial/infinitive form for clicking a visible control,
            # not a per-app rule. Preserve the original source command in history.
            normalized = _CLICK_INFINITIVE.sub("нажми ", line)
            try:
                program.extend(Instruction(step, tuple(branches), source_line=number)
                               for step in compile_command([normalized]))
            except ValueError as exc:
                # Each command is compiled independently; its internal "Шаг 1"
                # is not the source line number of the enclosing scenario.
                detail = re.sub(r"^Шаг\s+1:\s*", "", str(exc), flags=re.I)
                raise ValueError(f"Строка {number}: {detail}") from exc
    if branches:
        raise ValueError(f"Строка {program[branches[-1][0]].source_line}: для блока «если» нужна строка «конец».")
    # Targets are stable source line numbers, not indices in the compiled plan.
    # A control-only line (else/end) cannot be entered directly: it has no action
    # and its branch context would be ambiguous.
    executable_lines = {item.source_line for item in program}
    for item in program:
        if item.step.tool == "workflow.jump" and item.step.args["line"] not in executable_lines:
            raise ValueError(f"Строка {item.source_line}: на строке {item.step.args['line']} нет исполняемого шага.")
    return program
