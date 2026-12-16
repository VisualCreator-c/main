"""Minimal synthetic Windows PE images for tests. No real Windows executable is needed."""
from __future__ import annotations

import struct

AMD64, I386, ARM64 = 0x8664, 0x014C, 0xAA64
PE32, PE32_PLUS = 0x10B, 0x20B
FILE_ALIGN = 0x200
SECTION_ALIGN = 0x1000


def build_pe(*, size: int = 4096, machine: int = AMD64, magic: int = PE32_PLUS, is_dll: bool = False,
             sections: int = 1, pe_offset: int = 0x80, optional_size: int = 240, directories: int = 16,
             executable: bool = True, imports: tuple[str, ...] = (), size_of_image: int = 0x2000) -> bytes:
    """Build a structurally valid PE (headers + one .text-like section padded to ``size`` bytes).

    ``imports`` adds an import table naming those DLLs (kept inside the first section).
    """
    headers_end = pe_offset + 4 + 20 + optional_size + 40 * sections
    raw_pointer = max(FILE_ALIGN, (headers_end + FILE_ALIGN - 1) // FILE_ALIGN * FILE_ALIGN)
    size = max(size, raw_pointer + FILE_ALIGN)
    raw_size = size - raw_pointer
    image = bytearray(size)
    image[0:2] = b"MZ"
    struct.pack_into("<I", image, 0x3C, pe_offset)
    image[pe_offset:pe_offset + 4] = b"PE\x00\x00"
    characteristics = (0x0002 if executable else 0) | (0x2000 if is_dll else 0)
    struct.pack_into("<HHIIIHH", image, pe_offset + 4, machine, sections, 0, 0, 0, optional_size, characteristics)
    opt = pe_offset + 24
    struct.pack_into("<H", image, opt, magic)
    struct.pack_into("<I", image, opt + 56, size_of_image)
    struct.pack_into("<I", image, opt + 60, raw_pointer)
    struct.pack_into("<H", image, opt + 68, 3)                     # console subsystem
    struct.pack_into("<I", image, opt + 108, directories)
    table = opt + optional_size
    for index in range(sections):
        base = table + index * 40
        image[base:base + 6] = b".text\x00"
        va = SECTION_ALIGN * (index + 1)
        rp = raw_pointer if index == 0 else 0
        rs = raw_size if index == 0 else 0
        struct.pack_into("<IIII", image, base + 8, max(rs, 1), va, rs, rp)
    if imports and sections >= 1 and directories >= 2:
        # Layout inside section 1: descriptors, then name strings. RVA = section VA + (offset - raw_pointer).
        va = SECTION_ALIGN
        desc_off = raw_pointer + 0x40
        names_off = desc_off + 20 * (len(imports) + 1)
        for index, dll in enumerate(imports):
            raw = dll.encode("ascii") + b"\x00"
            struct.pack_into("<I", image, desc_off + 20 * index + 12, va + (names_off - raw_pointer))
            image[names_off:names_off + len(raw)] = raw
            names_off += len(raw)
        struct.pack_into("<II", image, opt + 112 + 8, va + (desc_off - raw_pointer), 20 * (len(imports) + 1))
    return bytes(image)
