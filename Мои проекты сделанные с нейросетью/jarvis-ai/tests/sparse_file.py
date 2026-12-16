"""Safe creation of large *sparse* files for tests (no project dependencies, safe to reuse in scripts).

Why not ``open(); truncate(size)``: on Windows ``truncate`` goes through the C runtime (``_chsize_s``), which
extends a file by WRITING zero bytes. Even if ``FSCTL_SET_SPARSE`` succeeded, the result was ~2 GiB of real
disk allocation and minutes of runtime. This module extends the file with ``SetEndOfFile`` only, and only after
the sparse attribute has been *verified*.

Windows sequence (``create_sparse_file``):
  1. create an empty file (CreateFileW, our own handle, no CRT);
  2. volume must report FILE_SUPPORTS_SPARSE_FILES;
  3. FSCTL_SET_SPARSE, result checked, GetLastError preserved on failure;
  4. FILE_ATTRIBUTE_SPARSE_FILE must really be set (GetFileAttributesW);
  5. only then: write header, SetEndOfFile to the logical size;
  6. flush + close; verify logical size and physical allocation (GetCompressedFileSizeW).
Any failure raises ``SparseFileError`` and removes the file. There is NO fallback to a normal big file.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

FSCTL_SET_SPARSE = 0x900C4
FILE_ATTRIBUTE_SPARSE_FILE = 0x200
FILE_SUPPORTS_SPARSE_FILES = 0x40
MAX_ALLOCATED = 1024 * 1024          # a "sparse" fixture must occupy less than 1 MiB physically


class SparseFileError(RuntimeError):
    """The sparse file could not be created safely; nothing large was allocated."""


class PosixApi:
    """POSIX filesystems: ``truncate`` creates a hole. Allocation is verified afterwards anyway."""

    def create(self, path: Path):
        return open(path, "wb")

    def volume_supports_sparse(self, path: Path) -> bool:
        return True

    def set_sparse(self, handle) -> None:
        return None

    def is_sparse(self, path: Path) -> bool:
        return True

    def write(self, handle, data: bytes) -> None:
        handle.write(data)

    def set_size(self, handle, size: int) -> None:
        handle.flush()
        handle.truncate(size)

    def close(self, handle) -> None:
        handle.close()

    def allocated(self, path: Path) -> int:
        return os.stat(path).st_blocks * 512


class WinApi:
    """Win32 calls with explicit ``argtypes``/``restype`` (64-bit handles must not be truncated to int)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ctypes, self.wt = ctypes, wintypes
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        P, W = ctypes.POINTER, wintypes
        k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, W.LPVOID, W.DWORD, W.DWORD, W.HANDLE]
        k.CreateFileW.restype = W.HANDLE
        k.CloseHandle.argtypes = [W.HANDLE]
        k.CloseHandle.restype = W.BOOL
        k.DeviceIoControl.argtypes = [W.HANDLE, W.DWORD, W.LPVOID, W.DWORD, W.LPVOID, W.DWORD, P(W.DWORD), W.LPVOID]
        k.DeviceIoControl.restype = W.BOOL
        k.GetFileAttributesW.argtypes = [W.LPCWSTR]
        k.GetFileAttributesW.restype = W.DWORD
        k.GetCompressedFileSizeW.argtypes = [W.LPCWSTR, P(W.DWORD)]
        k.GetCompressedFileSizeW.restype = W.DWORD
        k.GetVolumePathNameW.argtypes = [W.LPCWSTR, W.LPWSTR, W.DWORD]
        k.GetVolumePathNameW.restype = W.BOOL
        k.GetVolumeInformationW.argtypes = [W.LPCWSTR, W.LPWSTR, W.DWORD, P(W.DWORD), P(W.DWORD), P(W.DWORD),
                                            W.LPWSTR, W.DWORD]
        k.GetVolumeInformationW.restype = W.BOOL
        k.WriteFile.argtypes = [W.HANDLE, W.LPCVOID, W.DWORD, P(W.DWORD), W.LPVOID]
        k.WriteFile.restype = W.BOOL
        k.SetFilePointerEx.argtypes = [W.HANDLE, ctypes.c_longlong, P(ctypes.c_longlong), W.DWORD]
        k.SetFilePointerEx.restype = W.BOOL
        k.SetEndOfFile.argtypes = [W.HANDLE]
        k.SetEndOfFile.restype = W.BOOL
        k.FlushFileBuffers.argtypes = [W.HANDLE]
        k.FlushFileBuffers.restype = W.BOOL
        self.INVALID = W.HANDLE(-1).value

    def _fail(self, what: str):
        code = self.ctypes.get_last_error()
        raise SparseFileError(f"{what} failed: WinError {code}: {self.ctypes.FormatError(code).strip()}")

    def create(self, path: Path):
        GENERIC_RW, SHARE_RW, CREATE_NEW, NORMAL = 0xC0000000, 0x3, 1, 0x80   # CREATE_NEW: never touch existing data
        h = self.k.CreateFileW(str(path), GENERIC_RW, SHARE_RW, None, CREATE_NEW, NORMAL, None)
        if h is None or h == self.INVALID:
            self._fail("CreateFileW")
        return h

    def volume_supports_sparse(self, path: Path) -> bool:
        ct, wt = self.ctypes, self.wt
        root = ct.create_unicode_buffer(1024)
        if not self.k.GetVolumePathNameW(str(path), root, 1024):
            self._fail("GetVolumePathNameW")
        flags = wt.DWORD(0)
        if not self.k.GetVolumeInformationW(root.value, None, 0, None, None, ct.byref(flags), None, 0):
            self._fail("GetVolumeInformationW")
        return bool(flags.value & FILE_SUPPORTS_SPARSE_FILES)

    def set_sparse(self, handle) -> None:
        returned = self.wt.DWORD(0)
        if not self.k.DeviceIoControl(handle, FSCTL_SET_SPARSE, None, 0, None, 0, self.ctypes.byref(returned), None):
            self._fail("DeviceIoControl(FSCTL_SET_SPARSE)")

    def is_sparse(self, path: Path) -> bool:
        attrs = self.k.GetFileAttributesW(str(path))
        if attrs == 0xFFFFFFFF:
            self._fail("GetFileAttributesW")
        return bool(attrs & FILE_ATTRIBUTE_SPARSE_FILE)

    def write(self, handle, data: bytes) -> None:
        written = self.wt.DWORD(0)
        if not self.k.WriteFile(handle, data, len(data), self.ctypes.byref(written), None) or written.value != len(data):
            self._fail("WriteFile")

    def set_size(self, handle, size: int) -> None:
        pos = self.ctypes.c_longlong(0)
        if not self.k.SetFilePointerEx(handle, size, self.ctypes.byref(pos), 0):     # FILE_BEGIN
            self._fail("SetFilePointerEx")
        if not self.k.SetEndOfFile(handle):
            self._fail("SetEndOfFile")
        if not self.k.FlushFileBuffers(handle):
            self._fail("FlushFileBuffers")

    def close(self, handle) -> None:
        if not self.k.CloseHandle(handle):
            self._fail("CloseHandle")

    def allocated(self, path: Path) -> int:
        high = self.wt.DWORD(0)
        low = self.k.GetCompressedFileSizeW(str(path), self.ctypes.byref(high))
        if low == 0xFFFFFFFF and self.ctypes.get_last_error() != 0:
            self._fail("GetCompressedFileSizeW")
        return (high.value << 32) | low


def default_api():
    return WinApi() if sys.platform == "win32" else PosixApi()


def allocated_bytes(path: Path, api=None) -> int:
    """Physically allocated bytes (not the logical size)."""
    return (api or default_api()).allocated(Path(path))


def _remove(path: Path) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        pass


def create_sparse_file(path: Path, size: int, header: bytes = b"", api=None) -> Path:
    """Create ``path`` with logical size ``size`` and (verified) almost no physical allocation."""
    path = Path(path)
    api = api or default_api()
    if size < len(header):
        raise ValueError("size is smaller than the header")
    handle = None
    try:
        handle = api.create(path)                                    # 1. empty file
        if not api.volume_supports_sparse(path):                     # 2. volume capability
            raise SparseFileError(f"{path}: volume does not support sparse files; large fixture not created")
        api.set_sparse(handle)                                       # 3. FSCTL_SET_SPARSE (raises on failure)
        if not api.is_sparse(path):                                  # 4. attribute really set
            raise SparseFileError(f"{path}: sparse attribute is not set after FSCTL_SET_SPARSE; refusing to extend")
        if header:                                                   # 5. only now touch data / size
            api.write(handle, header)
        api.set_size(handle, size)
        api.close(handle)                                            # 6. close, then verify from outside
        handle = None
        logical = os.stat(path).st_size
        if logical != size:
            raise SparseFileError(f"{path}: logical size {logical} != requested {size}")
        used = api.allocated(path)
        if used >= MAX_ALLOCATED:
            raise SparseFileError(f"{path}: file occupies {used} bytes on disk (limit {MAX_ALLOCATED}); not sparse")
        return path
    except BaseException as exc:
        if handle is not None:
            try:
                api.close(handle)
            except BaseException:
                pass
        _remove(path)
        if isinstance(exc, SparseFileError) or not isinstance(exc, Exception):
            raise
        raise SparseFileError(f"{path}: sparse file creation failed: {exc}") from exc
