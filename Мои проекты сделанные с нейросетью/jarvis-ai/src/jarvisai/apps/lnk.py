"""Минимальный парсер .lnk (MS-SHLLINK) на чистом Python: без COM, без запуска ярлыка.

Возвращает локальную цель, аргументы и рабочую папку. Повреждённый файл → ``None`` (не исключение).
Ярлыки без локального пути (пакетные/«advertised») дают ``LinkInfo(target=None)``.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

_MAX = 1 << 20


@dataclass(frozen=True)
class LinkInfo:
    target: str | None
    arguments: str = ""
    working_dir: str = ""


def parse_lnk_bytes(data: bytes) -> LinkInfo | None:
    try:
        return _parse(data)
    except (struct.error, IndexError, ValueError, UnicodeDecodeError):
        return None


def parse_lnk(path: str | Path) -> LinkInfo | None:
    try:
        p = Path(path)
        if p.stat().st_size > _MAX:
            return None
        return parse_lnk_bytes(p.read_bytes())
    except OSError:
        return None


def _parse(data: bytes) -> LinkInfo | None:
    if len(data) < 0x4C or struct.unpack_from("<I", data, 0)[0] != 0x4C:
        return None
    if data[4:20] != bytes.fromhex("0114020000000000c000000000000046"):
        return None
    flags = struct.unpack_from("<I", data, 0x14)[0]
    pos = 0x4C
    if flags & 0x1:                                   # HasLinkTargetIDList
        pos += 2 + struct.unpack_from("<H", data, pos)[0]
    target: str | None = None
    if flags & 0x2:                                   # HasLinkInfo
        base = pos
        size, hdr, li_flags, _vol, local_off = struct.unpack_from("<IIIII", data, base)
        if size < 0x1C or base + size > len(data):
            return None
        if li_flags & 0x1 and local_off:
            uni_off = struct.unpack_from("<I", data, base + 0x1C)[0] if hdr >= 0x24 else 0
            if uni_off:
                start = base + uni_off
                end = start
                while end + 1 < len(data) and data[end:end + 2] != b"\x00\x00":
                    end += 2
                target = data[base + uni_off:end].decode("utf-16-le", "ignore")
            else:
                end = data.index(b"\x00", base + local_off)
                target = data[base + local_off:end].decode("mbcs" if _is_win() else "cp1251", "ignore")
        pos = base + size
    unicode = bool(flags & 0x80)

    def read_string() -> str:
        nonlocal pos
        count = struct.unpack_from("<H", data, pos)[0]
        pos += 2
        if unicode:
            raw = data[pos:pos + count * 2]
            pos += count * 2
            return raw.decode("utf-16-le", "ignore")
        raw = data[pos:pos + count]
        pos += count
        return raw.decode("cp1251", "ignore")

    strings = {}
    for bit, key in ((0x4, "name"), (0x8, "relative"), (0x10, "workdir"), (0x20, "args"), (0x40, "icon")):
        if flags & bit:
            strings[key] = read_string()
    return LinkInfo(target or None, strings.get("args", ""), strings.get("workdir", ""))


def _is_win() -> bool:
    import sys
    return sys.platform == "win32"


def build_lnk_bytes(target: str, arguments: str = "", working_dir: str = "") -> bytes:
    """Собрать простой валидный .lnk (для тестов и самопроверки парсера)."""
    flags = 0x2 | 0x80 | (0x10 if working_dir else 0) | (0x20 if arguments else 0)
    header = struct.pack("<I", 0x4C) + bytes.fromhex("0114020000000000c000000000000046")
    header += struct.pack("<I", flags) + b"\x00" * (0x4C - 24)
    local = target.encode("cp1251", "replace") + b"\x00"
    suffix = b"\x00"
    uni = target.encode("utf-16-le") + b"\x00\x00"
    vol = struct.pack("<IIII", 17, 3, 0, 0x10) + b"\x00"
    hdr = 0x24
    vol_off = hdr
    local_off = vol_off + len(vol)
    common_off = local_off + len(local)
    uni_off = common_off + len(suffix)
    size = uni_off + len(uni)
    info = struct.pack("<IIIIIIIII", size, hdr, 0x1, vol_off, local_off, 0, common_off, uni_off, 0)[:hdr]
    info += vol + local + suffix + uni

    def s(text: str) -> bytes:
        return struct.pack("<H", len(text)) + text.encode("utf-16-le")

    tail = (s(working_dir) if working_dir else b"") + (s(arguments) if arguments else b"")
    return header + info + tail + b"\x00\x00\x00\x00"
