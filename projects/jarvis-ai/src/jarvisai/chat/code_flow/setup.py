"""Wiring helper: builds the Stage 6.4B engine for the application. Qt-free, no code is executed here."""
from __future__ import annotations

from pathlib import Path

from jarvisai.execution import ExecutionConfig, ExecutionEngine


def protected_paths(data_dir: Path) -> tuple[Path, ...]:
    """Application data the workspace must never overlap (chat history, licenses, settings, models)."""
    return (data_dir / "history.db", data_dir / "history.db-wal", data_dir / "history.db-shm",
            data_dir / "history.db-journal", data_dir / "license", data_dir / "models", data_dir / "settings.json")


def build_execution_engine(entitlements, data_dir: str | Path) -> ExecutionEngine:
    """``entitlements`` MUST be the shared EntitlementService (the engine refuses to exist without one)."""
    base = Path(data_dir)
    return ExecutionEngine(entitlements, ExecutionConfig(workspace_base=base / "code_workspace",
                                                         forbidden_roots=protected_paths(base)))
