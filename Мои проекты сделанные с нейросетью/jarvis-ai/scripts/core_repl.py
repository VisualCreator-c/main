"""Консоль для проверки Jarvis Core без голоса и без UI.

    python scripts/core_repl.py            # безопасно: все инструменты «сухие» (печатают, что бы сделали)
    python scripts/core_repl.py --real     # встроенные инструменты настоящие: откроют браузер, создадут папку…
Подтверждение опасных действий запрашивается в консоли (STRICT — только «ui»-ответом «y»).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jarvisai.agent.core import JarvisCore  # noqa: E402
from jarvisai.agent.nlu import default_nlu  # noqa: E402
from jarvisai.agent.planner import CONTRACT, WINDOWS_TOOLS  # noqa: E402
from jarvisai.core.types import ToolResult  # noqa: E402
from jarvisai.security.policy import Channel  # noqa: E402
from jarvisai.storage.history import HistoryStore  # noqa: E402
from jarvisai.tools.builtin import register_builtin  # noqa: E402
from jarvisai.tools.registry import ToolRegistry, ToolSpec  # noqa: E402

def dry_tool(name: str) -> ToolSpec:
    params, risk = CONTRACT[name]

    def handler(**kw):
        print(f"   [сухой запуск] {name} {kw}")
        return ToolResult.success("dry", title="Демо-окно")
    return ToolSpec(name, "dry-run", params, risk, handler)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--real", action="store_true")
    args = ap.parse_args()
    reg = ToolRegistry()
    entitlements = None
    if args.real:
        from jarvisai.app import _build_licensing
        entitlements, _ = _build_licensing()
        register_builtin(reg)
    for n in WINDOWS_TOOLS:
        if reg.get(n) is None and not args.real:
            reg.register(dry_tool(n))
    print("Jarvis Core. Пустая строка — выход. Показ намерений включён.")
    core = JarvisCore(reg, _ask, history=HistoryStore(), default_engine="google",
                      gate=entitlements.gate if entitlements else None,
                      assistant_tier=entitlements.plan if entitlements else None)
    nlu = default_nlu()
    while True:
        try:
            text = input("» ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            break
        for it in nlu.parse(text):
            print(f"   намерение: {it.name}  слоты={dict(it.slots)}  уверенность={it.confidence:.2f}")
        reply = core.handle(text)
        u = core.context.usage()
        print(f"Jarvis: {reply.text}   [контекст {u.used}/{u.limit}]")


def _ask(req) -> Channel | None:
    ans = input(f"   ПОДТВЕРДИТЕ [{req.risk.name}] {req.tool} {dict(req.args)} (y/n): ").strip().lower()
    return Channel.UI if ans in ("y", "yes", "д", "да") else None


if __name__ == "__main__":
    main()
