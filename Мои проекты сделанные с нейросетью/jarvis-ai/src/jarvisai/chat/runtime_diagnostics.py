"""Evidence-based diagnosis of why ``llama-server.exe`` could not start on Windows.

``0xC000007B`` and its relatives are generic loader errors. They are *not* a reliable sign of a
missing Visual C++ Redistributable, so the diagnosis inspects the installed files first (PE header of
the executable and every DLL beside it, imported DLL names) and only names a cause it can support.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from jarvisai.chat.pe_validation import PEValidationError, read_import_names, validate_pe_file

VC_REDIST_URL = "https://aka.ms/vs/17/release/vc_redist.x64.exe"

STATUS_ILLEGAL_INSTRUCTION = 0xC000001D
STATUS_DLL_NOT_FOUND = 0xC0000135
STATUS_INVALID_IMAGE_FORMAT = 0xC000007B
STATUS_ENTRYPOINT_NOT_FOUND = 0xC0000139
STATUS_DLL_INIT_FAILED = 0xC0000142

# Exit codes that mean "the Windows loader could not start the process" (not an application error).
LOADER_EXIT_CODES = frozenset({STATUS_DLL_NOT_FOUND, STATUS_INVALID_IMAGE_FORMAT,
                               STATUS_ENTRYPOINT_NOT_FOUND, STATUS_DLL_INIT_FAILED})
DIAGNOSED_EXIT_CODES = LOADER_EXIT_CODES | {STATUS_ILLEGAL_INSTRUCTION}

VC_RUNTIME_DLLS = frozenset({
    "vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll",
    "vcomp140.dll", "concrt140.dll",
})
_SYSTEM_DLL_PREFIXES = ("api-ms-win-", "ext-ms-win-")
_SYSTEM_DLLS = frozenset({
    "kernel32.dll", "kernelbase.dll", "ntdll.dll", "user32.dll", "gdi32.dll", "advapi32.dll", "shell32.dll",
    "ole32.dll", "oleaut32.dll", "ws2_32.dll", "mswsock.dll", "bcrypt.dll", "crypt32.dll", "secur32.dll",
    "iphlpapi.dll", "winhttp.dll", "wininet.dll", "shlwapi.dll", "version.dll", "dbghelp.dll", "psapi.dll",
    "setupapi.dll", "userenv.dll", "rpcrt4.dll", "sechost.dll", "cfgmgr32.dll", "imm32.dll", "comdlg32.dll",
    "comctl32.dll", "wldap32.dll", "normaliz.dll", "dnsapi.dll", "powrprof.dll", "ucrtbase.dll", "msvcrt.dll",
    "ncrypt.dll", "shcore.dll", "combase.dll", "win32u.dll", "dxgi.dll", "d3d11.dll", "d3d12.dll",
})
_MAX_FILES_INSPECTED = 64


@dataclass
class RuntimeInspection:
    """What is verifiably wrong (or not) with the installed runtime files."""
    invalid_files: list[tuple[str, str]] = field(default_factory=list)   # (file name, reason)
    missing_companions: list[str] = field(default_factory=list)          # imported but absent locally
    vc_runtime_imports: list[str] = field(default_factory=list)          # VC++ DLLs imported, not bundled
    import_table_unreadable: list[str] = field(default_factory=list)


def inspect_runtime_files(exe: Path) -> RuntimeInspection:
    """Header-check the executable and every DLL in its folder and compare imports with what is present."""
    exe = Path(exe)
    folder = exe.parent
    result = RuntimeInspection()
    try:
        present = {p.name.casefold() for p in folder.iterdir() if p.is_file()}
        dlls = sorted(p for p in folder.glob("*.dll") if p.is_file())
    except OSError:
        return result
    candidates: list[tuple[Path, bool]] = [(exe, False)] + [(dll, True) for dll in dlls]
    for path, is_dll in candidates[:_MAX_FILES_INSPECTED]:
        try:
            validate_pe_file(path, expect_dll=is_dll)
        except PEValidationError as exc:
            result.invalid_files.append((path.name, str(exc)))
            continue
        names = read_import_names(path)
        if names is None:
            result.import_table_unreadable.append(path.name)
            continue
        for name in names:
            low = name.casefold()
            if low in present or low in _SYSTEM_DLLS or low.startswith(_SYSTEM_DLL_PREFIXES):
                continue
            if low in VC_RUNTIME_DLLS:
                if low not in result.vc_runtime_imports:
                    result.vc_runtime_imports.append(low)
            elif low not in result.missing_companions:
                result.missing_companions.append(name)
    return result


def missing_vc_runtime(needed: list[str], system_dir: Path | None) -> list[str] | None:
    """VC++ runtime DLLs from ``needed`` absent from ``system_dir``; ``None`` when that cannot be checked."""
    if system_dir is None or not Path(system_dir).is_dir():
        return None
    return [name for name in needed if not (Path(system_dir) / name).exists()]


def _files(items: list[str]) -> str:
    return ", ".join(items[:6]) + (f" (+{len(items) - 6})" if len(items) > 6 else "")


def diagnose_start_failure(code: int, exe: Path, *, system_dir: Path | None = None,
                           log_path: Path | None = None) -> str:
    """A Russian, user-facing explanation that states only what the evidence supports."""
    unsigned = code & 0xFFFFFFFF
    inspection = inspect_runtime_files(exe)
    head = f"Встроенный движок не запускается (код 0x{unsigned:08X})."
    tail = f" Подробности: {log_path}" if log_path else ""

    if unsigned == STATUS_ILLEGAL_INSTRUCTION:
        return (f"{head} Процессор не поддерживает инструкции, которые использует эта сборка движка "
                f"(недопустимая инструкция).{tail}")

    if inspection.invalid_files:
        name, reason = inspection.invalid_files[0]
        more = f" (всего проблемных файлов: {len(inspection.invalid_files)})" if len(inspection.invalid_files) > 1 else ""
        return (f"{head} Файл {name} не является корректным образом Windows x64: {reason}{more}. "
                f"Скачанные файлы повреждены или собраны не для этой системы — удали папку движка и повтори "
                f"установку.{tail}")

    if unsigned == STATUS_DLL_NOT_FOUND:
        if inspection.missing_companions:
            return (f"{head} Windows не нашла библиотеку: {_files(inspection.missing_companions)}. Её нет рядом с "
                    f"llama-server.exe — установка неполная (антивирус мог удалить файл). Это не связано с Visual C++.{tail}")
        missing_vc = missing_vc_runtime(inspection.vc_runtime_imports, system_dir)
        if missing_vc:
            return (f"{head} В системе нет библиотек Visual C++: {_files(missing_vc)}. "
                    f"Установи «Microsoft Visual C++ Redistributable x64»: {VC_REDIST_URL} — и повтори.")
        if missing_vc is None:
            return (f"{head} Windows не нашла одну из нужных DLL. Проверить это точнее не удалось; наиболее "
                    f"вероятная причина — отсутствие «Microsoft Visual C++ Redistributable x64» ({VC_REDIST_URL}), "
                    f"но это не подтверждено.{tail}")
        return (f"{head} Windows не нашла DLL, но все библиотеки Visual C++ на месте и файлы движка целы. "
                f"Какая именно библиотека отсутствует, определить не удалось.{tail}")

    if unsigned == STATUS_INVALID_IMAGE_FORMAT:
        parts = [f"{head} Windows сообщила «неверный формат образа» (bad image). Заголовки llama-server.exe и "
                 f"соседних DLL корректны и относятся к x64, поэтому причину по файлам определить нельзя."]
        missing_vc = missing_vc_runtime(inspection.vc_runtime_imports, system_dir)
        if missing_vc:
            parts.append(f"В системе нет библиотек Visual C++: {_files(missing_vc)} — установи "
                         f"«Microsoft Visual C++ Redistributable x64»: {VC_REDIST_URL}.")
        else:
            parts.append("Возможные причины: DLL с тем же именем другой разрядности в PATH/системной папке, "
                         "повреждённая системная библиотека или несовместимая версия Visual C++ Runtime; "
                         "этот код сам по себе не означает отсутствие Visual C++.")
        return " ".join(parts) + tail

    if unsigned == STATUS_ENTRYPOINT_NOT_FOUND:
        return (f"{head} Найденная DLL не содержит нужной функции: версия библиотеки не подходит к движку "
                f"(например, устаревший Visual C++ Runtime или одноимённая DLL из другого каталога в PATH). "
                f"Обнови «Microsoft Visual C++ Redistributable x64»: {VC_REDIST_URL}.{tail}")

    if unsigned == STATUS_DLL_INIT_FAILED:
        return (f"{head} Не удалось инициализировать одну из DLL: возможны блокировка антивирусом, нехватка "
                f"системных ресурсов или повреждённая библиотека. Повтори попытку; если ошибка повторяется — "
                f"добавь папку движка в исключения антивируса.{tail}")

    return f"{head}{tail}"
