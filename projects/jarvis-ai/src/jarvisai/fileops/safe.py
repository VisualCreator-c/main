r"""Safe archive search/extraction and copy/move helpers.

Design rules (each one is covered by tests):

* **Zip Slip** - every archive member is normalised as a *Windows* relative
  path and must stay inside the extraction folder; absolute paths, drive
  letters, UNC paths, ``..`` components, alternate data streams (``:``),
  reserved device names, trailing dots/spaces and symbolic links are refused.
* **Archive bombs** - limits on member count, total/per-file size, and the
  bytes actually written are counted (headers are not trusted).
* **No silent overwrite** - extraction always goes to a *new* folder; copy and
  move refuse an existing destination.
* **System folders** - writes into Windows, Program Files, ProgramData and
  similar locations are denied; drive roots and places outside the user's
  profile need an explicit UI confirmation (decided by the tool's risk).
* **No elevation** - missing write permission is reported, never bypassed.
* Nothing extracted is ever launched.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import ntpath
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tarfile
import time
from typing import Callable, Iterable
import zipfile

ARCHIVE_SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz",
                    ".7z", ".rar", ".gz", ".bz2", ".xz")
EXTRACTABLE_SUFFIXES = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")
MAX_MEMBERS = 50_000
MAX_TOTAL_BYTES = 8 * 1024 ** 3
MAX_MEMBER_BYTES = 4 * 1024 ** 3
MAX_RATIO = 1000          # uncompressed : compressed, for individual members
MAX_PATH_LENGTH = 240
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_TIE_SECONDS = 1.0


class FileOpError(Exception):
    """An operation was refused. ``code`` is a ToolResult error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# --------------------------------------------------------------------------- name helpers
def normalize_name(text: str) -> str:
    return re.sub(r"[\W_]+", "", str(text).casefold().replace("ё", "е"))


def archive_suffix(name: str) -> str | None:
    lowered = name.casefold()
    for suffix in sorted(ARCHIVE_SUFFIXES, key=len, reverse=True):
        if lowered.endswith(suffix):
            return suffix
    return None


def archive_stem(name: str) -> str:
    suffix = archive_suffix(name)
    return name[: -len(suffix)] if suffix else Path(name).stem


# --------------------------------------------------------------------------- search
@dataclass(frozen=True)
class Candidate:
    path: Path
    mtime: float


def find_newest(folder: Path, *, kind: str = "archive", name_hint: str = "",
                tie_seconds: float = _TIE_SECONDS) -> Candidate:
    """Newest direct child of *folder* by modification time.

    ``kind``: archive | file | folder. ``name_hint`` is an *approximate* name:
    every character of it (letters/digits only, any case) must occur in order
    as a contiguous run inside the normalised candidate name. Two different
    candidates with practically the same time are ambiguous and refused.
    """
    if kind not in {"archive", "file", "folder"}:
        raise FileOpError("invalid_args", "Неизвестный тип объекта поиска.")
    if not folder.is_dir():
        raise FileOpError("not_found", "Папка поиска не найдена.")
    hint = normalize_name(name_hint)
    found: list[Candidate] = []
    try:
        entries = list(os.scandir(folder))
    except OSError as exc:
        raise FileOpError("access_denied", f"Папка недоступна: {type(exc).__name__}.") from exc
    for entry in entries:
        try:
            if entry.name.startswith("."):
                continue
            if entry.is_symlink():
                continue
            is_dir = entry.is_dir(follow_symlinks=False)
            if kind == "folder" and not is_dir:
                continue
            if kind != "folder" and is_dir:
                continue
            if kind == "archive" and archive_suffix(entry.name) is None:
                continue
            if hint and hint not in normalize_name(entry.name):
                continue
            found.append(Candidate(Path(entry.path), entry.stat(follow_symlinks=False).st_mtime))
        except OSError:
            continue
    if not found:
        raise FileOpError("not_found", "Подходящий объект не найден" + (f" по названию «{name_hint}»." if hint else "."))
    found.sort(key=lambda item: item.mtime, reverse=True)
    if len(found) > 1 and abs(found[0].mtime - found[1].mtime) < tie_seconds:
        names = ", ".join(item.path.name for item in found[:3])
        raise FileOpError("ambiguous", f"Несколько объектов подходят одинаково по дате: {names}. Уточни название.")
    return found[0]


# --------------------------------------------------------------------------- member names
def safe_member_parts(name: str) -> tuple[str, ...]:
    """Validate one archive member name; return its relative path components."""
    if not isinstance(name, str) or not name or "\x00" in name or any(ord(c) < 32 for c in name):
        raise FileOpError("unsafe_archive", "Недопустимое имя файла в архиве.")
    unified = name.replace("\\", "/")
    if unified.startswith("/") or re.match(r"^[A-Za-z]:", unified) or unified.startswith("//"):
        raise FileOpError("unsafe_archive", "Архив содержит абсолютный путь.")
    parts = [p for p in PurePosixPath(unified).parts if p not in ("", ".")]
    if not parts:
        raise FileOpError("unsafe_archive", "Пустое имя в архиве.")
    for part in parts:
        if part == "..":
            raise FileOpError("unsafe_archive", "Архив пытается выйти за пределы папки (Zip Slip).")
        if ":" in part:
            raise FileOpError("unsafe_archive", "Архив содержит потоки данных или буквы дисков в имени.")
        if part.endswith((" ", ".")):
            raise FileOpError("unsafe_archive", "Имя в архиве оканчивается точкой или пробелом.")
        if part.split(".")[0].casefold() in _RESERVED:
            raise FileOpError("unsafe_archive", "Архив содержит зарезервированное имя устройства Windows.")
        if re.search(r'[<>"|?*]', part):
            raise FileOpError("unsafe_archive", "Недопустимые символы в имени из архива.")
    return tuple(parts)


def _inside(root: Path, candidate: Path) -> bool:
    try:
        candidate.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


# --------------------------------------------------------------------------- unique folder
def unique_folder(parent: Path, name: str) -> Path:
    """A *non-existing* sibling path; never reuses or merges an existing folder."""
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "archive"
    candidate = parent / base
    counter = 2
    while candidate.exists():
        candidate = parent / f"{base} ({counter})"
        counter += 1
        if counter > 999:
            raise FileOpError("conflict", "Не удалось подобрать свободное имя папки.")
    return candidate


# --------------------------------------------------------------------------- extraction
@dataclass
class ExtractResult:
    container: Path
    content_dir: Path
    files: int
    bytes_written: int
    top_level: tuple[str, ...] = field(default_factory=tuple)


def _plan_members(members: Iterable[tuple[str, bool, int, int, bool, bool]]) -> list[tuple[tuple[str, ...], bool, int]]:
    """Validate the whole archive *before* writing anything."""
    planned: list[tuple[tuple[str, ...], bool, int]] = []
    seen: set[tuple[str, ...]] = set()
    total = 0
    for count, (name, is_dir, size, packed, link, encrypted) in enumerate(members, 1):
        if count > MAX_MEMBERS:
            raise FileOpError("unsafe_archive", "В архиве слишком много файлов.")
        if encrypted:
            raise FileOpError("not_supported", "Архив защищён паролем; такие архивы не распаковываются.")
        if link:
            raise FileOpError("unsafe_archive", "Архив содержит символические ссылки.")
        parts = safe_member_parts(name)
        key = tuple(p.casefold() for p in parts)
        if key in seen and not is_dir:
            raise FileOpError("unsafe_archive", "В архиве повторяются имена (без учёта регистра).")
        seen.add(key)
        if not is_dir:
            if size > MAX_MEMBER_BYTES:
                raise FileOpError("unsafe_archive", "Файл в архиве слишком большой.")
            if packed > 0 and size > 10 * 1024 * 1024 and size / packed > MAX_RATIO:
                raise FileOpError("unsafe_archive", "Подозрительная степень сжатия (архивная бомба).")
            total += size
            if total > MAX_TOTAL_BYTES:
                raise FileOpError("unsafe_archive", "Распакованный размер превышает допустимый.")
        planned.append((parts, is_dir, size))
    if not planned:
        raise FileOpError("invalid_args", "Архив пуст.")
    return planned


def _finish_extract(container: Path, planned: list[tuple[tuple[str, ...], bool, int]], files: int,
                    written: int) -> ExtractResult:
    tops = sorted({parts[0] for parts, _is_dir, _size in planned})
    only_dirs = all(len(parts) > 1 or is_dir for parts, is_dir, _ in planned if parts[0] == tops[0]) if tops else False
    single_dir = len(tops) == 1 and only_dirs and (container / tops[0]).is_dir()
    return ExtractResult(container, container / tops[0] if single_dir else container, files, written, tuple(tops))


def extract_archive(archive: Path, destination_parent: Path, *,
                    cancel: Callable[[], bool] | None = None) -> ExtractResult:
    """Extract *archive* into a brand-new folder inside *destination_parent*."""
    archive = Path(archive)
    if not archive.is_file():
        raise FileOpError("not_found", "Архив не найден.")
    suffix = archive_suffix(archive.name)
    if suffix not in EXTRACTABLE_SUFFIXES:
        raise FileOpError("not_supported", f"Формат архива {suffix or archive.suffix} не поддерживается "
                                           "(поддерживаются ZIP и TAR).")
    if not destination_parent.is_dir():
        raise FileOpError("not_found", "Папка назначения не найдена.")
    container = unique_folder(destination_parent, archive_stem(archive.name))
    try:
        if suffix == ".zip":
            result = _extract_zip(archive, container, cancel)
        else:
            result = _extract_tar(archive, container, cancel)
    except FileOpError:
        _remove_partial(container)
        raise
    except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError, zlib_error()) as exc:
        _remove_partial(container)
        if isinstance(exc, PermissionError):
            raise FileOpError("access_denied", "Нет прав записи в папку назначения.") from exc
        raise FileOpError("tool_error", f"Архив повреждён или недоступен: {type(exc).__name__}.") from exc
    return result


def zlib_error():
    import zlib
    return zlib.error


def _remove_partial(container: Path) -> None:
    """Remove only the folder this operation created itself."""
    try:
        if container.exists() and container.is_dir() and not container.is_symlink():
            shutil.rmtree(container, ignore_errors=True)
    except OSError:
        pass


def _write_stream(source, target: Path, budget: list[int], limit: int) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "xb") as out:        # "x": never overwrite
        while True:
            block = source.read(1 << 16)
            if not block:
                break
            budget[0] += len(block)
            if budget[0] > limit:
                raise FileOpError("unsafe_archive", "Распакованный размер превышает допустимый.")
            out.write(block)


def _extract_zip(archive: Path, container: Path, cancel) -> ExtractResult:
    with zipfile.ZipFile(archive) as bundle:
        infos = bundle.infolist()
        rows = []
        for info in infos:
            mode = info.external_attr >> 16
            rows.append((info.filename, info.is_dir(), info.file_size, info.compress_size,
                         stat.S_ISLNK(mode), bool(info.flag_bits & 0x1)))
        planned = _plan_members(rows)
        container.mkdir(parents=True)
        written = [0]
        files = 0
        for info, (parts, is_dir, _size) in zip(infos, planned):
            if cancel is not None and cancel():
                raise FileOpError("cancelled", "Распаковка отменена.")
            target = container.joinpath(*parts)
            if not _inside(container, target.parent if not is_dir else target) or len(str(target)) > MAX_PATH_LENGTH + len(str(container)):
                raise FileOpError("unsafe_archive", "Путь из архива выходит за пределы папки или слишком длинный.")
            if is_dir:
                target.mkdir(parents=True, exist_ok=True)
                continue
            with bundle.open(info) as source:
                _write_stream(source, target, written, MAX_TOTAL_BYTES)
            files += 1
        return _finish_extract(container, planned, files, written[0])


def _extract_tar(archive: Path, container: Path, cancel) -> ExtractResult:
    with tarfile.open(archive, "r:*") as bundle:
        members = bundle.getmembers()
        rows = []
        for member in members:
            if member.isdev() or member.isfifo() or member.islnk() or member.issym():
                raise FileOpError("unsafe_archive", "Архив содержит ссылки или специальные файлы.")
            rows.append((member.name, member.isdir(), member.size, 0, False, False))
        planned = _plan_members(rows)
        container.mkdir(parents=True)
        written = [0]
        files = 0
        for member, (parts, is_dir, _size) in zip(members, planned):
            if cancel is not None and cancel():
                raise FileOpError("cancelled", "Распаковка отменена.")
            target = container.joinpath(*parts)
            if not _inside(container, target.parent if not is_dir else target):
                raise FileOpError("unsafe_archive", "Путь из архива выходит за пределы папки.")
            if is_dir:
                target.mkdir(parents=True, exist_ok=True)
                continue
            source = bundle.extractfile(member)
            if source is None:
                continue
            with source:
                _write_stream(source, target, written, MAX_TOTAL_BYTES)
            files += 1
        return _finish_extract(container, planned, files, written[0])


# --------------------------------------------------------------------------- destination policy
def _env_paths(names: Iterable[str]) -> list[str]:
    return [os.environ[name] for name in names if os.environ.get(name)]


def protected_roots() -> list[str]:
    """System locations nothing may be written into (compared case-insensitively)."""
    roots = _env_paths(("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
                        "ProgramData"))
    drive = ntpath.splitdrive(os.environ.get("SystemRoot", "C:\\Windows"))[0] or "C:"
    roots += [drive + "\\Windows", drive + "\\Program Files", drive + "\\Program Files (x86)",
              drive + "\\ProgramData", drive + "\\System Volume Information", drive + "\\$Recycle.Bin",
              drive + "\\Recovery", drive + "\\Boot"]
    return roots


@dataclass(frozen=True)
class DestinationPolicy:
    verdict: str          # allow | confirm | deny
    reason: str = ""


def _canonical_windows(path: str) -> str:
    return ntpath.normcase(ntpath.normpath(path)).rstrip("\\")


def destination_policy(destination: str, *, home: str | None = None,
                       extra_allowed: Iterable[str] = (),
                       system_roots: Iterable[str] | None = None) -> DestinationPolicy:
    """Classify a *Windows-style* destination directory (parent of the new item)."""
    text = str(destination or "").strip().strip('"')
    if not text or any(ord(c) < 32 for c in text):
        return DestinationPolicy("deny", "Не указана папка назначения.")
    if text.startswith(("\\\\?\\", "\\\\.\\")):
        return DestinationPolicy("deny", "Пути вида \\\\?\\ и \\\\.\\ не поддерживаются.")
    normalized = ntpath.normpath(text)
    canon = _canonical_windows(normalized)
    for root in (system_roots if system_roots is not None else protected_roots()):
        protected = _canonical_windows(root)
        if canon == protected or canon.startswith(protected + "\\"):
            return DestinationPolicy("deny", "Запись в системные каталоги Windows запрещена.")
    drive, tail = ntpath.splitdrive(normalized)
    if not tail.strip("\\"):
        return DestinationPolicy("confirm", "Запись в корень диска требует подтверждения и прав записи.")
    allowed = [a for a in ([home] if home else []) + list(extra_allowed) if a]
    for base in allowed:
        base_canon = _canonical_windows(base)
        if canon == base_canon or canon.startswith(base_canon + "\\"):
            return DestinationPolicy("allow")
    return DestinationPolicy("confirm", "Папка вне профиля пользователя: нужно подтверждение.")


def check_writable(folder: Path) -> None:
    """Create and remove a probe folder; never tries to elevate."""
    probe = folder / f".jarvis_probe_{os.getpid()}_{int(time.time() * 1000) % 100000}"
    try:
        probe.mkdir()
        probe.rmdir()
    except PermissionError as exc:
        raise FileOpError("access_denied",
                          "Нет прав записи в эту папку. JarvisAI не обходит ограничения Windows: "
                          "выбери другую папку или выполни действие вручную с нужными правами.") from exc
    except FileNotFoundError as exc:
        raise FileOpError("not_found", "Папка назначения не найдена.") from exc
    except OSError as exc:
        raise FileOpError("access_denied", f"Папка назначения недоступна для записи: {type(exc).__name__}.") from exc


# --------------------------------------------------------------------------- copy / move
def _scan_tree(source: Path) -> tuple[int, int]:
    files = size = 0
    for root, dirs, names in os.walk(source, followlinks=False):
        for name in dirs + names:
            path = Path(root) / name
            if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
                raise FileOpError("unsafe_path", "В копируемом каталоге есть символические ссылки или точки соединения.")
        for name in names:
            files += 1
            size += (Path(root) / name).stat().st_size
        if files > MAX_MEMBERS * 4:
            raise FileOpError("too_large", "Слишком много файлов для копирования.")
    return files, size


def transfer(source: Path, destination_parent: Path, *, mode: str = "copy", new_name: str | None = None) -> Path:
    """Copy or move *source* into *destination_parent* without overwriting anything."""
    if mode not in {"copy", "move"}:
        raise FileOpError("invalid_args", "Неизвестный режим: нужно copy или move.")
    source = Path(source)
    if not source.exists() or source.is_symlink() or (hasattr(source, "is_junction") and source.is_junction()):
        raise FileOpError("not_found", "Исходный объект не найден или является ссылкой/точкой соединения.")
    if not destination_parent.is_dir():
        raise FileOpError("not_found", "Папка назначения не найдена.")
    name = new_name or source.name
    if not name or name in {".", ".."} or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise FileOpError("invalid_args", "Недопустимое имя назначения.")
    target = destination_parent / name
    if os.path.lexists(target):
        raise FileOpError("conflict", f"«{name}» уже существует в папке назначения; перезапись не выполняется.")
    if _inside(source, destination_parent) and source.is_dir():
        raise FileOpError("invalid_args", "Нельзя копировать каталог внутрь самого себя.")
    check_writable(destination_parent)
    try:
        if source.is_dir():
            _scan_tree(source)
            if mode == "copy":
                shutil.copytree(source, target, symlinks=False, copy_function=_copy_new)
            else:
                shutil.move(str(source), str(target))
        else:
            if mode == "copy":
                _copy_new(source, target)
            else:
                shutil.move(str(source), str(target))
    except PermissionError as exc:
        _cleanup_failed_copy(target, mode)
        raise FileOpError("access_denied", "Нет прав на выполнение операции (JarvisAI не повышает права).") from exc
    except shutil.Error as exc:
        _cleanup_failed_copy(target, mode)
        raise FileOpError("tool_error", "Копирование завершилось с ошибкой.") from exc
    except OSError as exc:
        _cleanup_failed_copy(target, mode)
        raise FileOpError("tool_error", f"Операция не выполнена: {type(exc).__name__}.") from exc
    return target


def _copy_new(src, dst):
    """Copy a file refusing to overwrite (race-safe with exclusive create)."""
    with open(src, "rb") as reader, open(dst, "xb") as writer:
        shutil.copyfileobj(reader, writer, 1 << 20)
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass
    return dst


def _cleanup_failed_copy(target: Path, mode: str) -> None:
    """After a failed *copy* remove the partial target. A failed move keeps the source."""
    if mode == "copy":
        try:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target, ignore_errors=True)
            elif target.exists():
                target.unlink()
        except OSError:
            pass
