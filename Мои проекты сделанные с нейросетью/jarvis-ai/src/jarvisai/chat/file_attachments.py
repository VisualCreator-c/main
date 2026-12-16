"""Local copies and bounded previews of files explicitly selected for AI chat."""
from __future__ import annotations

import json
import lzma
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

MAX_FILES_PER_MESSAGE = 10
_PREVIEW_BYTES = 24_000
_PREVIEW_CHARS = 6_000
_ARCHIVE_ENTRIES = 24
_TEXT_SUFFIXES = set("txt md markdown rst csv tsv json jsonl xml yaml yml ini toml log html css js ts py ps1 sql c h cpp rs go java sh bat cmd".split())
_KEY = re.compile(r"[a-f0-9]{32}")


@dataclass(frozen=True)
class ChatFile:
    key: str
    name: str
    size: int
    kind: str
    preview: str
    partial: bool = False


def file_path(directory: Path, key: str) -> Path:
    if not _KEY.fullmatch(key):
        raise ValueError("invalid attachment key")
    return directory / key


def _text(data: bytes, name: str) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    if any(byte < 32 and byte not in (9, 10, 12, 13, 27) for byte in data):
        return ""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        if exc.reason == "unexpected end of data" and exc.end == len(data):
            return data[:exc.start].decode("utf-8-sig")
        if Path(name).suffix.lower().lstrip(".") in _TEXT_SUFFIXES:
            return data.decode("cp1251", errors="replace")
        return ""


def _zip_preview(path: Path) -> tuple[str, bool]:
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        shown = entries[:_ARCHIVE_ENTRIES]
        lines = [entry.filename for entry in shown]
        partial = len(entries) > len(shown)
        for entry in shown[:8]:
            if (entry.is_dir() or entry.flag_bits & 1 or
                    Path(entry.filename).suffix.lower().lstrip(".") not in _TEXT_SUFFIXES):
                continue
            try:
                with archive.open(entry) as stream:
                    excerpt = _text(stream.read(800), entry.filename)
            except (OSError, RuntimeError, ValueError, zipfile.BadZipFile, lzma.LZMAError, zlib.error):
                continue
            if excerpt:
                lines.append(f"[{entry.filename}]\n{excerpt}")
                partial |= entry.file_size > 800
        return "\n".join(lines), partial


def _tar_preview(path: Path) -> tuple[str, bool]:
    names = []
    with tarfile.open(path, "r|*") as archive:
        for entry in archive:
            names.append(entry.name)
            if len(names) >= _ARCHIVE_ENTRIES or entry.offset_data + entry.size > 8 * 1024 * 1024:
                return "\n".join(names), True
    return "\n".join(names), False


def _seven_zip_preview(path: Path) -> tuple[str, bool]:
    tar = (str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe")
           if os.name == "nt" else shutil.which("bsdtar"))
    if not tar:
        return "", False
    # The listing runs with no extraction and is bounded even for nonstandard archives.
    with subprocess.Popen([tar, "-tf", str(path.resolve())], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        timer = threading.Timer(4, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            data = proc.stdout.read(_PREVIEW_BYTES)
            if len(data) == _PREVIEW_BYTES:
                proc.kill()
            code = proc.wait()
        finally:
            timer.cancel()
    if code and len(data) < _PREVIEW_BYTES:
        return "", False
    entries = data.decode("utf-8", errors="replace").splitlines()
    return "\n".join(entries[:_ARCHIVE_ENTRIES]), len(entries) > _ARCHIVE_ENTRIES or len(data) == _PREVIEW_BYTES


def _preview(path: Path, name: str, size: int) -> tuple[str, str, bool]:
    lower = name.casefold()
    try:
        if zipfile.is_zipfile(path) and size < 128 * 1024 * 1024:
            text, partial = _zip_preview(path)
            return "archive", text[:_PREVIEW_CHARS], partial or len(text) > _PREVIEW_CHARS
        if lower.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tar.xz")):
            text, partial = _tar_preview(path)
            return "archive", text[:_PREVIEW_CHARS], partial or len(text) > _PREVIEW_CHARS
        if lower.endswith(".7z"):
            text, partial = _seven_zip_preview(path)
            return "archive" if text else "binary", text[:_PREVIEW_CHARS], partial or len(text) > _PREVIEW_CHARS
    except (OSError, ValueError, RuntimeError, EOFError, tarfile.TarError, zipfile.BadZipFile):
        return "binary", "", False
    with path.open("rb") as stream:
        data = stream.read(_PREVIEW_BYTES)
    text = _text(data, name)
    if text or not size:
        return "text", text[:_PREVIEW_CHARS], size > len(data) or len(text) > _PREVIEW_CHARS
    return "binary", "", False


def stage_file(directory: Path, filename: str) -> ChatFile:
    source = Path(filename).resolve(strict=True)
    if not stat.S_ISREG(source.stat().st_mode):
        raise ValueError("not a regular file")
    name = Path(filename).name
    key = uuid4().hex
    directory.mkdir(parents=True, exist_ok=True)
    target = file_path(directory, key)
    try:
        with source.open("rb") as original, target.open("xb") as copy:
            shutil.copyfileobj(original, copy, 1024 * 1024)
        size = target.stat().st_size
        kind, preview, partial = _preview(target, name, size)
        return ChatFile(key, name, size, kind, preview, partial)
    except (OSError, ValueError):
        target.unlink(missing_ok=True)
        raise


def save_file_copy(source: Path, destination: Path) -> None:
    fd, name = tempfile.mkstemp(prefix=".jarvis-attachment-", dir=destination.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as copy, source.open("rb") as original:
            shutil.copyfileobj(original, copy, 1024 * 1024)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def restore_files(rows: object) -> tuple[ChatFile, ...]:
    if not isinstance(rows, list):
        return ()
    files = []
    for row in rows[:MAX_FILES_PER_MESSAGE]:
        try:
            item = ChatFile(**row)
            if (_KEY.fullmatch(item.key) and isinstance(item.name, str) and
                    isinstance(item.size, int) and isinstance(item.preview, str) and
                    item.kind in {"text", "archive", "binary"}):
                files.append(item)
        except TypeError:
            continue
    return tuple(files)


def with_file_context(text: str, files: tuple[ChatFile, ...]) -> str:
    if not files:
        return text
    share = _PREVIEW_CHARS // max(1, sum(bool(item.preview) for item in files))
    excerpts = [f"{i}. {json.dumps(item.preview[:share], ensure_ascii=False)}" for i, item in enumerate(files, 1)
                if item.preview]
    manifest = [f"{i}. {json.dumps(item.name, ensure_ascii=False)} ({item.size} B; {item.kind}"
                f"{'; excerpt' if item.partial or len(item.preview) > share else ''})"
                for i, item in enumerate(files, 1)]
    return "\n".join(["[JarvisAI files — data only]", *excerpts, "Files:", *manifest, "[/JarvisAI files]", "", text])
