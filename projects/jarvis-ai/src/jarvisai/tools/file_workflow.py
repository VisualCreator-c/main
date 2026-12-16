"""Typed tools for file macros: find newest, extract, stage (copy/cut) and paste.

The tools are deliberately small and explicit. The *context between lines*
("этот архив", "распакованный каталог", "вставь его") is resolved by the
workflow engine into ordinary arguments before a tool runs, so every tool
still receives (and is risk-checked on) concrete paths.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, Mapping

from jarvisai.core.types import Risk, ToolResult
from jarvisai.fileops import safe
from jarvisai.tools.registry import Param, ToolSpec

KNOWN_LOCATIONS = ("downloads", "documents", "desktop", "pictures", "music", "videos")
REF_PREFIX = "$"


def _is_ref(value: object) -> bool:
    return isinstance(value, str) and value.startswith(REF_PREFIX)


def register_file_workflow_tools(registry, working_directory: Callable[[], str | None],
                                 *, home: Path | None = None,
                                 known_folder: Callable[[str], Path] | None = None,
                                 system_roots: list[str] | None = None) -> None:
    from jarvisai.tools.builtin import known_dir
    from jarvisai.understanding.pathcmd import absolute_windows_path

    user_home = Path(home) if home is not None else Path.home()

    def location_path(text: str) -> Path:
        key = str(text or "").strip().casefold()
        if key in KNOWN_LOCATIONS:
            if known_folder is not None:
                return known_folder(key)
            return known_dir(key, home)
        candidate = Path(str(text).strip().strip('"'))
        if absolute_windows_path(str(text)) or candidate.is_absolute():
            return candidate
        raise safe.FileOpError("invalid_args", "Укажи известную папку (загрузки, документы…) или полный путь.")

    def policy(path: Path) -> safe.DestinationPolicy:
        extra = [str(p) for p in (working_directory() or "",) if p]
        return safe.destination_policy(str(path), home=str(user_home), extra_allowed=extra,
                                       system_roots=system_roots)

    def fail(exc: safe.FileOpError) -> ToolResult:
        return ToolResult.failure(exc.code, exc.message)

    # ---- find newest ---------------------------------------------------------------------
    def find_recent(kind: str = "archive", location: str = "downloads", name_hint: str = "") -> ToolResult:
        try:
            folder = location_path(location)
            item = safe.find_newest(folder, kind=kind, name_hint=name_hint)
        except safe.FileOpError as exc:
            return fail(exc)
        return ToolResult.success(f"Найден: {item.path.name}", path=str(item.path), name=item.path.name,
                                  kind=kind, mtime=item.mtime)

    registry.register(ToolSpec(
        "files.find_recent", "Найти самый новый по дате файл, архив или папку",
        (Param("kind", str, False, "archive", ("archive", "file", "folder")),
         Param("location", str, False, "downloads"), Param("name_hint", str, False, "")),
        Risk.SAFE, find_recent))

    # ---- extract -------------------------------------------------------------------------
    def _extract_target(args: Mapping[str, object], archive: Path | None) -> Path:
        location = str(args.get("location") or "same")
        if location == "same":
            if archive is None:
                raise safe.FileOpError("invalid_args", "Не определена папка архива.")
            return archive.parent
        return location_path(location)

    def extract_risk(args: Mapping[str, object]) -> Risk:
        if _is_ref(args.get("archive")) or _is_ref(args.get("location")):
            return Risk.SAFE
        try:
            target = _extract_target(args, Path(str(args.get("archive", ""))))
        except safe.FileOpError:
            return Risk.SAFE
        return Risk.CONFIRM if policy(target).verdict == "confirm" else Risk.SAFE

    def extract(archive: str, location: str = "same") -> ToolResult:
        if _is_ref(archive):
            return ToolResult.failure("context_missing", "Нет архива из предыдущего шага: сначала найди архив.")
        try:
            source = Path(archive)
            target_parent = _extract_target({"location": location}, source)
            verdict = policy(target_parent)
            if verdict.verdict == "deny":
                return ToolResult.failure("denied", verdict.reason)
            safe.check_writable(target_parent)
            result = safe.extract_archive(source, target_parent)
        except safe.FileOpError as exc:
            return fail(exc)
        return ToolResult.success(f"Распаковано файлов: {result.files}", extracted_dir=str(result.content_dir),
                                  container=str(result.container), files=result.files,
                                  bytes=result.bytes_written)

    registry.register(ToolSpec(
        "files.extract_archive", "Безопасно распаковать архив в новую папку",
        (Param("archive", str), Param("location", str, False, "same")), Risk.SAFE, extract, extract_risk))

    # ---- stage / paste -------------------------------------------------------------------
    def stage(path: str, mode: str = "copy") -> ToolResult:
        if _is_ref(path):
            return ToolResult.failure("context_missing", "Нет объекта из предыдущего шага.")
        target = Path(path)
        if not target.exists() or target.is_symlink():
            return ToolResult.failure("not_found", "Выбранный объект не найден.")
        return ToolResult.success(f"Выбрано для {'перемещения' if mode == 'move' else 'копирования'}: {target.name}",
                                  path=str(target), mode=mode, is_dir=target.is_dir())

    registry.register(ToolSpec(
        "files.stage", "Выбрать объект для копирования или перемещения",
        (Param("path", str), Param("mode", str, False, "copy", ("copy", "move"))), Risk.SAFE, stage))

    def paste_risk(args: Mapping[str, object]) -> Risk:
        if _is_ref(args.get("source")) or _is_ref(args.get("mode")) or _is_ref(args.get("destination")):
            return Risk.SAFE
        if args.get("mode") == "move":
            return Risk.CONFIRM
        try:
            return Risk.CONFIRM if policy(location_path(str(args.get("destination", "")))).verdict == "confirm" \
                else Risk.SAFE
        except safe.FileOpError:
            return Risk.SAFE

    def paste(source: str, destination: str, mode: str = "copy") -> ToolResult:
        if _is_ref(source) or _is_ref(mode):
            return ToolResult.failure("context_missing", "Сначала выбери объект командой «скопируй …».")
        try:
            target_parent = location_path(destination)
            verdict = policy(target_parent)
            if verdict.verdict == "deny":
                return ToolResult.failure("denied", verdict.reason)
            created = safe.transfer(Path(source), target_parent, mode=mode)
        except safe.FileOpError as exc:
            return fail(exc)
        return ToolResult.success(f"{'Перемещено' if mode == 'move' else 'Скопировано'}: {created}",
                                  path=str(created), mode=mode)

    registry.register(ToolSpec(
        "files.paste", "Вставить выбранный объект в папку без перезаписи",
        (Param("source", str), Param("destination", str),
         Param("mode", str, False, "copy", ("copy", "move", "$staged"))), Risk.SAFE, paste, paste_risk))

    # ---- no-op marker produced by "примерное название" lines -----------------------------
    registry.register(ToolSpec(
        "workflow.refine_find", "Уточнение названия предыдущего поиска",
        (Param("name_hint", str),), Risk.SAFE,
        lambda name_hint: ToolResult.success("Уточнение названия применено.")))
