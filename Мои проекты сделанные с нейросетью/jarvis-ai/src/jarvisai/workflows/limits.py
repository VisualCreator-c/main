"""Single source of truth for tier-based macro/scenario limits."""
from __future__ import annotations

from jarvisai.licensing.tiers import Tier

# Macro and scenario quotas are separate; per-line character quotas are shared.
PRO_MAX_LINES = 70
PRO_SCENARIO_MAX_LINES = 70
# MAX inherits the PRO source line allowance so upgrading a plan keeps saved workflows runnable.
MAX_MAX_LINES = PRO_MAX_LINES
MAX_SCENARIO_MAX_LINES = PRO_SCENARIO_MAX_LINES
PRO_MAX_CHARS = 200
MAX_MAX_CHARS = 250


def max_workflow_lines(tier: Tier | str, kind: str = "macro") -> int:
    """Return the license-specific source line cap for a macro or scenario."""
    tier = Tier(tier)
    if kind not in {"macro", "scenario"}:
        raise ValueError("Неизвестный тип автоматизации.")
    if tier == Tier.FREE:
        return 0
    if kind == "scenario":
        return MAX_SCENARIO_MAX_LINES if tier == Tier.MAX else PRO_SCENARIO_MAX_LINES
    return MAX_MAX_LINES if tier == Tier.MAX else PRO_MAX_LINES


def max_workflow_chars(tier: Tier | str) -> int:
    """Maximum non-whitespace characters in each source line."""
    tier = Tier(tier)
    return MAX_MAX_CHARS if tier == Tier.MAX else PRO_MAX_CHARS if tier == Tier.PRO else 0


def counted_chars(command: str) -> int:
    """Count characters other than whitespace (spaces/tabs/NBSP don't cost slots)."""
    return sum(not char.isspace() for char in command)


def editor_excess(text: str, max_lines: int, max_chars: int) -> tuple[int, int]:
    """Count physical editor rows, including blank rows and condition slots."""
    normalized = (text.replace("\r\n", "\n").replace("\r", "\n")
                  .replace("\u2029", "\n").replace("\u2028", "\n"))
    lines = normalized.split("\n")
    return (max(0, len(lines) - max(1, max_lines)),
            sum(max(0, counted_chars(line) - max_chars) for line in lines))


def quota_worsens(before: str, after: str, max_lines: int, max_chars: int) -> bool:
    """Whether an editor change increases either quota violation.

    Existing over-limit workflows can be read or corrected when a user
    downgrades their plan; they must never be erased by the editor.
    """
    before_extra = editor_excess(before, max_lines, max_chars)
    after_extra = editor_excess(after, max_lines, max_chars)
    return any(new > old for new, old in zip(after_extra, before_extra))


def validate_workflow_lines(commands: list[str], tier: Tier | str, kind: str = "macro") -> None:
    """Validate source lines for GUI, voice-created, stored and executed workflows.

    Existing stored workflows aren't silently shortened. An over-limit workflow
    remains stored, but cannot be edited/saved/executed until made compliant.
    """
    tier = Tier(tier)
    maximum = max_workflow_lines(tier, kind)
    if maximum == 0:
        raise PermissionError("Макросы и сценарии доступны на PRO/MAX.")
    if not isinstance(commands, list) or not 1 <= len(commands) <= maximum:
        label = "сценария" if kind == "scenario" else "макроса"
        raise ValueError(f"Для тарифа {tier.value.upper()} разрешено от 1 до {maximum} строк {label}.")
    char_limit = max_workflow_chars(tier)
    for number, command in enumerate(commands, 1):
        if not isinstance(command, str) or not command.strip() or len(command.splitlines()) != 1 or "\r" in command or "\n" in command:
            raise ValueError(f"Строка {number}: укажи одну непустую команду без переноса строки.")
        if counted_chars(command) > char_limit:
            raise ValueError(f"Строка {number}: не более {char_limit} символов без учёта пробелов для тарифа {tier.value.upper()}.")
