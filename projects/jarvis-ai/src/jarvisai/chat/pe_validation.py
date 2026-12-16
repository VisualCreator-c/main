"""Strict, bounds-checked validation of Windows x64 PE files (``llama-server.exe`` and its DLLs).

The validator never executes the file. It reads only the headers (DOS header, PE signature, COFF
header, PE32+ optional header, section table) and checks every structure against the real file size,
so truncated and malformed images are rejected before anything is launched.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

IMAGE_FILE_MACHINE_AMD64 = 0x8664
IMAGE_FILE_MACHINE_I386 = 0x014C
IMAGE_FILE_MACHINE_ARM64 = 0xAA64
IMAGE_NT_OPTIONAL_HDR32_MAGIC = 0x10B
IMAGE_NT_OPTIONAL_HDR64_MAGIC = 0x20B
IMAGE_FILE_EXECUTABLE_IMAGE = 0x0002
IMAGE_FILE_DLL = 0x2000

_DOS_HEADER_SIZE = 0x40
_COFF_HEADER_SIZE = 20
_PE_SIGNATURE_SIZE = 4
_SECTION_HEADER_SIZE = 40
_PE32PLUS_FIXED_OPTIONAL_SIZE = 112     # up to and including NumberOfRvaAndSizes
_DATA_DIRECTORY_SIZE = 8
_MAX_DATA_DIRECTORIES = 16
_MAX_SECTIONS = 96                      # Windows loader limit
_MAX_IMPORT_DESCRIPTORS = 1024
_MAX_IMPORT_NAME = 260

_MACHINE_NAMES = {
    IMAGE_FILE_MACHINE_I386: "x86 (32-разрядный)",
    IMAGE_FILE_MACHINE_ARM64: "ARM64",
    0x01C4: "ARM (32-разрядный)",
    0x0200: "Itanium",
}


class PEValidationError(ValueError):
    """The file is not a well-formed Windows x64 PE image."""


@dataclass(frozen=True)
class PEInfo:
    machine: int
    is_dll: bool
    number_of_sections: int
    size_of_image: int
    subsystem: int


@dataclass(frozen=True)
class _Section:
    virtual_address: int
    virtual_size: int
    raw_pointer: int
    raw_size: int


def _u16(data: bytes, offset: int) -> int:
    return struct.unpack_from("<H", data, offset)[0]


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _read_at(stream, offset: int, length: int, what: str) -> bytes:
    stream.seek(offset)
    data = stream.read(length)
    if len(data) != length:
        raise PEValidationError(f"файл обрезан: не удалось прочитать {what}")
    return data


def _machine_name(machine: int) -> str:
    return _MACHINE_NAMES.get(machine, f"неизвестная архитектура 0x{machine:04X}")


def _parse_headers(stream, size: int) -> tuple[PEInfo, list[_Section], int, int]:
    """Validate and return (info, sections, optional_header_offset, optional_header_size)."""
    if size < _DOS_HEADER_SIZE:
        raise PEValidationError("файл короче заголовка DOS: он обрезан или это не исполняемый файл")
    dos = _read_at(stream, 0, _DOS_HEADER_SIZE, "заголовок DOS")
    if dos[:2] != b"MZ":
        raise PEValidationError("нет сигнатуры DOS «MZ»: это не исполняемый файл Windows")
    pe_offset = _u32(dos, 0x3C)
    if pe_offset < _DOS_HEADER_SIZE:
        raise PEValidationError(f"недопустимое смещение PE-заголовка 0x{pe_offset:X}")
    if pe_offset + _PE_SIGNATURE_SIZE + _COFF_HEADER_SIZE > size:
        raise PEValidationError(f"смещение PE-заголовка 0x{pe_offset:X} выходит за пределы файла")
    head = _read_at(stream, pe_offset, _PE_SIGNATURE_SIZE + _COFF_HEADER_SIZE, "заголовок PE/COFF")
    if head[:4] != b"PE\x00\x00":
        raise PEValidationError("нет сигнатуры PE\\0\\0 по смещению из заголовка DOS")
    machine = _u16(head, 4)
    sections_count = _u16(head, 6)
    optional_size = _u16(head, 20)
    characteristics = _u16(head, 22)
    if machine != IMAGE_FILE_MACHINE_AMD64:
        raise PEValidationError(f"неподходящая архитектура: {_machine_name(machine)}, нужна AMD64 (x64)")
    if not 1 <= sections_count <= _MAX_SECTIONS:
        raise PEValidationError(f"недопустимое число секций: {sections_count}")
    if not characteristics & IMAGE_FILE_EXECUTABLE_IMAGE:
        raise PEValidationError("в заголовке не установлен признак исполняемого образа")
    optional_offset = pe_offset + _PE_SIGNATURE_SIZE + _COFF_HEADER_SIZE
    if optional_size < 2:
        raise PEValidationError("отсутствует необязательный заголовок PE")
    if optional_offset + optional_size > size:
        raise PEValidationError("необязательный заголовок PE выходит за пределы файла")
    magic = _u16(_read_at(stream, optional_offset, 2, "magic необязательного заголовка"), 0)
    if magic == IMAGE_NT_OPTIONAL_HDR32_MAGIC:
        raise PEValidationError("формат PE32 (32-разрядный), нужен PE32+ (0x20B)")
    if magic != IMAGE_NT_OPTIONAL_HDR64_MAGIC:
        raise PEValidationError(f"неизвестный magic необязательного заголовка 0x{magic:X}, нужен 0x20B")
    if optional_size < _PE32PLUS_FIXED_OPTIONAL_SIZE:
        raise PEValidationError("необязательный заголовок PE32+ слишком мал")
    optional = _read_at(stream, optional_offset, _PE32PLUS_FIXED_OPTIONAL_SIZE, "необязательный заголовок")
    size_of_image = _u32(optional, 56)
    size_of_headers = _u32(optional, 60)
    subsystem = _u16(optional, 68)
    directories = _u32(optional, 108)
    if directories > _MAX_DATA_DIRECTORIES:
        raise PEValidationError(f"недопустимое число каталогов данных: {directories}")
    if _PE32PLUS_FIXED_OPTIONAL_SIZE + directories * _DATA_DIRECTORY_SIZE > optional_size:
        raise PEValidationError("каталоги данных не помещаются в необязательный заголовок")
    if size_of_image == 0:
        raise PEValidationError("SizeOfImage равен нулю")
    if size_of_headers == 0 or size_of_headers > size:
        raise PEValidationError("SizeOfHeaders выходит за пределы файла")
    table_offset = optional_offset + optional_size
    table_size = sections_count * _SECTION_HEADER_SIZE
    if table_offset + table_size > size:
        raise PEValidationError("таблица секций выходит за пределы файла")
    raw = _read_at(stream, table_offset, table_size, "таблица секций")
    sections: list[_Section] = []
    for index in range(sections_count):
        base = index * _SECTION_HEADER_SIZE
        virtual_size, virtual_address, raw_size, raw_pointer = struct.unpack_from("<IIII", raw, base + 8)
        if raw_size and raw_pointer + raw_size > size:
            raise PEValidationError(f"данные секции №{index + 1} выходят за пределы файла: файл обрезан")
        sections.append(_Section(virtual_address, virtual_size, raw_pointer, raw_size))
    info = PEInfo(machine, bool(characteristics & IMAGE_FILE_DLL), sections_count, size_of_image, subsystem)
    return info, sections, optional_offset, optional_size


def validate_pe_file(path: Path, *, expect_dll: bool | None = None) -> PEInfo:
    """Raise :class:`PEValidationError` unless ``path`` is a well-formed Windows x64 PE image.

    ``expect_dll=False`` additionally requires an executable (not a DLL); ``True`` requires a DLL.
    """
    path = Path(path)
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            info, _sections, _off, _size = _parse_headers(stream, size)
    except OSError as exc:
        raise PEValidationError(f"файл недоступен: {exc}") from exc
    if expect_dll is False and info.is_dll:
        raise PEValidationError("это DLL, а не исполняемый файл")
    if expect_dll is True and not info.is_dll:
        raise PEValidationError("это исполняемый файл, а не DLL")
    return info


def read_import_names(path: Path) -> tuple[str, ...] | None:
    """Names of the DLLs imported by a PE file, or ``None`` when the table cannot be read safely."""
    path = Path(path)
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            _info, sections, optional_offset, optional_size = _parse_headers(stream, size)
            directories = _u32(_read_at(stream, optional_offset, _PE32PLUS_FIXED_OPTIONAL_SIZE, "заголовок"), 108)
            if directories < 2:
                return ()
            import_dir = _read_at(stream, optional_offset + _PE32PLUS_FIXED_OPTIONAL_SIZE + _DATA_DIRECTORY_SIZE,
                                  _DATA_DIRECTORY_SIZE, "каталог импорта")
            import_rva, import_size = struct.unpack("<II", import_dir)
            if import_rva == 0 or import_size == 0:
                return ()

            def to_offset(rva: int) -> int:
                for section in sections:
                    span = max(section.virtual_size, section.raw_size)
                    if section.virtual_address <= rva < section.virtual_address + span:
                        offset = section.raw_pointer + (rva - section.virtual_address)
                        if offset < size:
                            return offset
                raise PEValidationError("RVA вне секций")

            names: list[str] = []
            offset = to_offset(import_rva)
            for _ in range(_MAX_IMPORT_DESCRIPTORS):
                descriptor = _read_at(stream, offset, 20, "дескриптор импорта")
                if descriptor == b"\x00" * 20:
                    break
                name_rva = _u32(descriptor, 12)
                stream.seek(to_offset(name_rva))
                raw_name = stream.read(_MAX_IMPORT_NAME)
                end = raw_name.find(b"\x00")
                if end <= 0:
                    raise PEValidationError("некорректное имя импортируемой DLL")
                names.append(raw_name[:end].decode("ascii", errors="replace"))
                offset += 20
            else:
                raise PEValidationError("слишком много дескрипторов импорта")
            return tuple(names)
    except (OSError, PEValidationError, struct.error):
        return None
