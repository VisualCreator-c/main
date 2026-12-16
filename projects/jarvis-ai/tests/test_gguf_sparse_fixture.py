"""Фикстура больших GGUF: логический размер есть, физического выделения нет, время создания мало.

Логика безопасной последовательности проверяется на фиктивном Win32-API (порядок вызовов, отказы, очистка).
Реальное поведение NTFS проверяется только на Windows (тест ниже и scripts/windows_sparse_diagnostic.py).
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvisai.context_testing.gguf_meta import read_model_facts
from tests import sparse_file
from tests.dev_context_helpers import GIB, allocated_bytes, qwen3_like, write_gguf
from tests.sparse_file import SparseFileError, create_sparse_file


class FakeApi:
    """Win32-подобный API поверх настоящего файла; ``set_size`` НИКОГДА не создаёт реальные гигабайты."""

    def __init__(self, *, volume_ok=True, ioctl_error=None, attr_after=True, allocated=0, set_size_error=None):
        self.volume_ok, self.ioctl_error, self.attr_after = volume_ok, ioctl_error, attr_after
        self.fake_allocated, self.set_size_error = allocated, set_size_error
        self.calls, self.sparse, self.closed = [], False, 0
        self.logical = 0

    def create(self, path):
        self.calls.append("create")
        return open(path, "wb")

    def volume_supports_sparse(self, path):
        self.calls.append("volume")
        return self.volume_ok

    def set_sparse(self, handle):
        self.calls.append("set_sparse")
        if self.ioctl_error:
            raise SparseFileError(f"DeviceIoControl(FSCTL_SET_SPARSE) failed: WinError {self.ioctl_error}")
        self.sparse = True

    def is_sparse(self, path):
        self.calls.append("is_sparse")
        return self.sparse and self.attr_after

    def write(self, handle, data):
        self.calls.append("write")
        handle.write(data)

    def set_size(self, handle, size):
        self.calls.append("set_size")
        if not (self.sparse and self.attr_after):
            raise AssertionError("файл расширен до проверки разреженности")
        if self.set_size_error:
            raise OSError(self.set_size_error)
        handle.flush()
        os.truncate(handle.name, 4096)        # физически ничего большого; логический размер подменяет stat ниже
        self.logical = size

    def close(self, handle):
        self.closed += 1
        handle.close()

    def allocated(self, path):
        return self.fake_allocated


class SparseSequenceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis-sparse-")
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "f.gguf"

    def _run(self, api, size=2 * GIB):
        real_stat = os.stat

        def fake_stat(p, *a, **k):
            st = real_stat(p, *a, **k)
            if str(p) == str(self.path) and api.logical:
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid, st.st_gid,
                                       api.logical, st.st_atime, st.st_mtime, st.st_ctime))
            return st
        with patch("tests.sparse_file.os.stat", side_effect=fake_stat):
            return create_sparse_file(self.path, size, header=b"GGUF", api=api)

    def test_correct_order_extension_only_after_verified_sparse(self):
        api = FakeApi()
        self._run(api)
        self.assertEqual(api.calls, ["create", "volume", "set_sparse", "is_sparse", "write", "set_size"])
        self.assertEqual(api.closed, 1)
        self.assertTrue(self.path.exists())

    def test_volume_without_sparse_support_never_extends(self):
        api = FakeApi(volume_ok=False)
        with self.assertRaises(SparseFileError):
            self._run(api)
        self.assertNotIn("set_size", api.calls)
        self.assertNotIn("set_sparse", api.calls)
        self.assertFalse(self.path.exists())
        self.assertEqual(api.closed, 1)

    def test_deviceiocontrol_failure_never_extends_and_keeps_error_code(self):
        api = FakeApi(ioctl_error=50)
        with self.assertRaises(SparseFileError) as cm:
            self._run(api)
        self.assertIn("WinError 50", str(cm.exception))
        self.assertNotIn("set_size", api.calls)
        self.assertFalse(self.path.exists())

    def test_missing_sparse_attribute_after_api_success_never_extends(self):
        api = FakeApi(attr_after=False)
        with self.assertRaises(SparseFileError) as cm:
            self._run(api)
        self.assertIn("attribute", str(cm.exception))
        self.assertNotIn("set_size", api.calls)
        self.assertNotIn("write", api.calls)
        self.assertFalse(self.path.exists())

    def test_allocation_over_limit_is_detected_and_file_removed(self):
        api = FakeApi(allocated=2 * GIB - 1)
        with self.assertRaises(SparseFileError) as cm:
            self._run(api)
        self.assertIn("not sparse", str(cm.exception))
        self.assertFalse(self.path.exists())

    def test_logical_size_mismatch_is_detected(self):
        api = FakeApi()
        with patch.object(api, "set_size", lambda h, s: None):     # размер так и не выставлен
            with self.assertRaises(SparseFileError):
                create_sparse_file(self.path, 2 * GIB, header=b"GGUF", api=api)
        self.assertFalse(self.path.exists())

    def test_unexpected_exception_is_wrapped_and_cleaned_up(self):
        api = FakeApi(set_size_error="disk gone")
        with self.assertRaises(SparseFileError) as cm:
            self._run(api)
        self.assertIsInstance(cm.exception.__cause__, OSError)
        self.assertFalse(self.path.exists())
        self.assertEqual(api.closed, 1)

    def test_keyboard_interrupt_still_cleans_up(self):
        api = FakeApi()
        with patch.object(api, "write", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                create_sparse_file(self.path, 2 * GIB, header=b"GGUF", api=api)
        self.assertFalse(self.path.exists())
        self.assertEqual(api.closed, 1)

    def test_header_larger_than_size_is_rejected_before_any_io(self):
        api = FakeApi()
        with self.assertRaises(ValueError):
            create_sparse_file(self.path, 2, header=b"GGUF", api=api)
        self.assertEqual(api.calls, [])


class WinApiDeclarationTests(unittest.TestCase):
    """Статическая проверка (работает и на Linux): каждая используемая функция kernel32 объявлена полностью."""

    def test_every_kernel32_function_has_argtypes_and_restype(self):
        src = Path(sparse_file.__file__).read_text(encoding="utf-8")
        used = set(re.findall(r"self\.k\.(\w+)\(", src))
        self.assertTrue(used)
        for name in used:
            self.assertIn(f"k.{name}.argtypes", src, name)
            self.assertIn(f"k.{name}.restype", src, name)

    def test_no_crt_truncate_on_windows_path(self):
        src = Path(sparse_file.__file__).read_text(encoding="utf-8")
        win = src[src.index("class WinApi"):src.index("def default_api")]
        self.assertNotIn(".truncate(", win)
        self.assertNotIn("msvcrt", win)
        self.assertIn("SetEndOfFile", win)

    def test_create_never_overwrites_existing_file(self):
        src = Path(sparse_file.__file__).read_text(encoding="utf-8")
        self.assertIn("CREATE_NEW", src)


class SparseGgufFixtureTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="jarvis-gguf-")
        self.addCleanup(self._tmp.cleanup)                 # разреженный файл удаляется вместе с каталогом
        self.tmp = Path(self._tmp.name)

    def test_two_gib_file_has_logical_size_but_no_physical_allocation(self):
        started = time.perf_counter()
        path = write_gguf(self.tmp / "big.gguf", qwen3_like(), size=2 * GIB)
        elapsed = time.perf_counter() - started
        self.assertEqual(path.stat().st_size, 2 * GIB)
        self.assertLess(allocated_bytes(path), 1024 * 1024, "файл не должен занимать место на диске")
        self.assertLess(elapsed, 5.0, f"создание заняло {elapsed:.2f} c")

    def test_large_model_metadata_is_still_read_correctly(self):
        path = write_gguf(self.tmp / "m.gguf", qwen3_like(), size=2 * GIB)
        facts = read_model_facts(path)
        self.assertEqual(facts.file_size, 2 * GIB)
        self.assertEqual(facts.n_layers, 28)

    def test_unsupported_sparse_filesystem_fails_loudly_without_allocating(self):
        api = FakeApi(volume_ok=False)
        with patch.object(sparse_file, "default_api", return_value=api):
            with self.assertRaises(SparseFileError):
                write_gguf(self.tmp / "x.gguf", qwen3_like(), size=2 * GIB)
        self.assertFalse((self.tmp / "x.gguf").exists())
        self.assertNotIn("set_size", api.calls)

    def test_small_file_needs_no_sparse_support(self):
        with patch.object(sparse_file, "create_sparse_file", side_effect=AssertionError("not needed")):
            path = write_gguf(self.tmp / "s.gguf", qwen3_like())
        self.assertGreater(path.stat().st_size, 0)
        self.assertTrue(path.read_bytes().startswith(b"GGUF"))


@unittest.skipUnless(sys.platform == "win32" and os.environ.get("JARVISAI_TEST_REAL_WINDOWS") == "1",
                     "set JARVISAI_TEST_REAL_WINDOWS=1 on real Windows (needs NTFS)")
class RealWindowsSparseTests(unittest.TestCase):
    def test_real_ntfs_sparse_file(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-real-sparse-") as d:
            path = create_sparse_file(Path(d) / "r.bin", 2 * GIB, header=b"GGUF")
            self.assertEqual(path.stat().st_size, 2 * GIB)
            self.assertLess(allocated_bytes(path), 1024 * 1024)


if __name__ == "__main__":
    unittest.main()
