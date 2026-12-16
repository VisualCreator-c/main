"""Workflow-specific actions use the same registry, confirmation and licensing gate."""
from pathlib import Path
import ntpath
import re
import stat


from jarvisai.core.types import Risk, ToolResult
from jarvisai.tools.registry import Param, ToolSpec



def _process_identifies_app(process_name: str, app_name: str, target) -> bool:
    """Generic, conservative match of a live executable to a requested app.

    The installed catalog may not list the process name of a newly-installed
    app. Match long word-boundary aliases from its title metadata as fallback,
    never an arbitrary substring ("warp" must not match "warped.exe").
    """
    from jarvisai.apps.text import fold

    executable = ntpath.basename(str(process_name or "")).casefold()
    if executable in {name.casefold() for name in target.process_names}:
        return True
    if not executable.endswith(".exe"):
        return False
    stem = executable[:-4]
    words = re.findall(r"[a-z0-9а-я]+", fold(stem))
    # Includes developer-registered names and locally discovered app titles.
    for label in (app_name, *target.title_names):
        parts = re.findall(r"[a-z0-9а-я]+", fold(str(label)))
        if not parts or sum(len(p) for p in parts) < 6:
            continue
        # A vendor prefix alone does not prove that an arbitrary process
        # belongs to its desktop client ("Cloudflare Tutorial.exe" is not WARP).
        # Multi-word aliases below still recognise "CloudflareWARP.exe".
        if len(parts) == 1:
            if stem == parts[0]:
                return True
        elif set(parts) <= set(words) or stem == "".join(parts):
            return True
    return False


def _named_app_window_exists(manager, name: str, target) -> bool:
    """Fall back to visible desktop app windows, not a browser-tab title."""
    from jarvisai.apps.known import BROWSER_IDS, PROCESS_HINTS
    from jarvisai.apps.text import fold
    from jarvisai.winctl.matching import title_score

    blocked = {p.casefold() for identifier in BROWSER_IDS for p in PROCESS_HINTS.get(identifier, ())}
    blocked |= {"applicationframehost.exe", "explorer.exe", "msedgewebview2.exe"}
    # A hosted app without a strong process identity cannot be proved running
    # from just a title (e.g. a browser document called Cloudflare).
    if not callable(getattr(manager, "list_windows", None)):
        return False
    try:
        for window in manager.list_windows(name):
            process = str(getattr(window, "process", "") or "").casefold()
            title = str(getattr(window, "title", "") or "")
            if process in blocked or not title or title_score(target, title) < 0.9:
                continue
            # Check full title tokens rather than an arbitrary substring.
            title_words = set(re.findall(r"[a-z0-9а-я]+", fold(title)))
            for alias in (name, *target.title_names):
                alias_words = re.findall(r"[a-z0-9а-я]+", fold(str(alias)))
                if alias_words and sum(map(len, alias_words)) >= 6 and set(alias_words) <= title_words:
                    return True
    except (OSError, ValueError, AttributeError):
        return False
    return False


def register_workflow_tools(registry, working_directory, window_manager=None) -> None:
    def open_project(path: str) -> ToolResult:
        from jarvisai.tools.builtin import _default_file_opener
        try:
            folder = Path(path).expanduser()
            if not folder.is_absolute():
                folder = Path(working_directory() or Path.home()) / folder
            folder = folder.resolve(strict=True)
            if not folder.is_dir():
                return ToolResult.failure("not_found", "Папка проекта не найдена.")
            outcome = _default_file_opener("vscode", folder)
            if outcome != "ok":
                return ToolResult.failure("not_supported", "Не удалось открыть проект в VS Code.")
            return ToolResult.success("project_opened", path=str(folder), app="vscode")
        except (OSError, ValueError) as exc:
            return ToolResult.failure("tool_error", str(exc))

    registry.register(ToolSpec("workflow.open_project", "Открыть папку проекта в VS Code",
                               (Param("path", str),), Risk.CONFIRM, open_project))


    def check_folder(path: str) -> ToolResult:
        try:
            folder = Path(path).expanduser()
            if not folder.is_absolute():
                folder = Path(working_directory() or Path.home()) / folder
            return ToolResult.success("folder_checked", exists=stat.S_ISDIR(folder.stat().st_mode))
        except (FileNotFoundError, NotADirectoryError):
            return ToolResult.success("folder_checked", exists=False)
        except (OSError, ValueError) as exc:
            return ToolResult.failure("tool_error", str(exc))

    registry.register(ToolSpec("workflow.check_folder", "Проверить существование папки",
                               (Param("path", str),), Risk.SAFE, check_folder))


    def check_app(name: str) -> ToolResult:
        import psutil
        from jarvisai.winctl.manager import default_window_manager

        manager = window_manager or default_window_manager()
        target = manager.build_target(name)
        # Re-evaluate the running process table at every branch; do not reuse a
        # cached window list, since the user can launch/close apps between steps.
        try:
            for process in psutil.process_iter(["name"], ad_value=None):
                process_name = process.info.get("name")
                if process_name and _process_identifies_app(process_name, name, target):
                    return ToolResult.success("app_checked", exists=True, source="process")
        except (psutil.Error, OSError) as exc:
            return ToolResult.failure("ui_unconfirmed", f"Не удалось проверить процессы: {exc}")
        if _named_app_window_exists(manager, name, target):
            return ToolResult.success("app_checked", exists=True, source="window")
        # Unknown app names have no reliable executable/title identity; do not
        # silently treat this as proof that the app is stopped.
        known = bool(target.process_names or target.title_names or len(str(name).strip()) >= 6)
        if not known:
            return ToolResult.failure("ui_unconfirmed", f"Не удалось определить приложение «{name}».")
        return ToolResult.success("app_checked", exists=False, source="process_scan")

    registry.register(ToolSpec("workflow.check_app", "Проверить, запущено ли приложение",
                               (Param("name", str),), Risk.SAFE, check_app))
