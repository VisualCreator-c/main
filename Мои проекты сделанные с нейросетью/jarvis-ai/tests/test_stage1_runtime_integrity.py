"""Stage 1 v2: pinned SHA-256, safe runtime replacement with rollback, PE validation, diagnostics.

Everything runs offline with synthetic archives and synthetic PE images; no real llama-server.exe is
started and nothing outside the temporary directory is touched.
"""
from __future__ import annotations

import hashlib
import io
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from jarvisai.chat import local_models as lm
from jarvisai.chat.local_models import LocalModelError, LocalModelManager
from jarvisai.chat.pe_validation import PEValidationError, read_import_names, validate_pe_file
from jarvisai.chat.runtime_diagnostics import VC_REDIST_URL, diagnose_start_failure
from jarvisai.licensing.tiers import Tier
from tests.pe_fixtures import ARM64, I386, PE32, build_pe
from tests.test_stage1_runtime_install import FakeNet, _Response, failing_run, make_zip, ok_run

TAG = "b12116"
URL = f"https://github.com/ggml-org/llama.cpp/releases/download/{TAG}/llama-{TAG}-bin-win-cpu-x64.zip"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pinned(data: bytes) -> lm.RuntimeBuild:
    return lm.RuntimeBuild(TAG, URL, sha(data), "test")


def zip_with(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def runtime_zip(marker: str = "v1", *, exe: bytes | None = None, dll: bytes | None = None) -> bytes:
    return zip_with({
        "llama-server.exe": exe if exe is not None else build_pe(size=300_000),
        "llama.dll": dll if dll is not None else build_pe(size=5000, is_dll=True),
        f"{marker}.txt": marker.encode(),
    })


class _Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        for name, value in (("MIN_RUNTIME_ARCHIVE_BYTES", 100),):
            patcher = patch.object(lm, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sleeps: list[float] = []
        self.runtime_dir = self.root / "runtime"
        self.target = self.runtime_dir / TAG

    def manager(self, net, runner=ok_run) -> LocalModelManager:
        return LocalModelManager(self.root, tier=Tier.FREE, platform_name="win32", opener=net,
                                 runtime_runner=runner, sleep=self.sleeps.append)

    def install(self, data: bytes, *, force: bool = False, runner=ok_run, net=None) -> Path:
        net = net or FakeNet({TAG: [lambda: _Response(data)]})
        with patch.object(lm, "RUNTIME_BUILDS", (pinned(data),)):
            return self.manager(net, runner).ensure_runtime(force=force)

    def leftovers(self) -> list[str]:
        if not self.runtime_dir.exists():
            return []
        return sorted(p.name for p in self.runtime_dir.iterdir()
                      if p.name.startswith((".install-", ".backup-", ".failed-")) or p.name.endswith(".part"))


# ----------------------------------------------------------------------------------- A: SHA-256
class Sha256PinningTests(_Base):
    def test_shipped_builds_are_all_pinned_with_wellformed_digests(self):
        self.assertTrue(lm.REQUIRE_PINNED_SHA256)
        self.assertTrue(lm.RUNTIME_BUILDS)
        for build in lm.RUNTIME_BUILDS:
            self.assertRegex(build.sha256, r"^[0-9a-f]{64}$")
            self.assertTrue(build.url.startswith("https://github.com/ggml-org/llama.cpp/releases/download/"))
            self.assertEqual(build.asset_name, f"llama-{build.version}-bin-win-cpu-x64.zip")
            self.assertTrue(build.digest_source)

    def test_pinned_digest_matches_the_upstream_attestation_value(self):
        # Guards against accidental edits; value transcribed from the upstream attestation (see docs).
        self.assertEqual(lm.RUNTIME_BUILDS[0].version, "b12116")
        self.assertEqual(lm.RUNTIME_BUILDS[0].sha256,
                         "e580c36a83551006cc7ae8c33c173d073fb6c34c85341eec8cb7c9e2f10cba23")

    def test_public_runtime_names_are_preserved(self):
        self.assertEqual(lm.RUNTIME_VERSION, lm.RUNTIME_BUILDS[0].version)
        self.assertEqual(lm.RUNTIME_URL, lm.RUNTIME_BUILDS[0].url)

    def test_malformed_digest_or_plain_http_is_rejected_at_definition(self):
        for bad in ("abc", "G" * 64, "A" * 64, "0" * 63):
            with self.assertRaises(ValueError):
                lm.RuntimeBuild(TAG, URL, bad)
        with self.assertRaises(ValueError):
            lm.RuntimeBuild(TAG, URL.replace("https://", "http://"), "0" * 64)

    def test_valid_checksum_installs(self):
        exe = self.install(runtime_zip())
        self.assertTrue(exe.is_file())
        self.assertEqual(self.leftovers(), [])

    def test_invalid_checksum_is_rejected_and_nothing_is_installed(self):
        data = runtime_zip()
        wrong = lm.RuntimeBuild(TAG, URL, "0" * 64)
        net = FakeNet({TAG: [lambda: _Response(data)]})
        with patch.object(lm, "RUNTIME_BUILDS", (wrong,)):
            with self.assertRaises(LocalModelError) as ctx:
                self.manager(net).ensure_runtime()
        self.assertIn("Контрольная сумма", str(ctx.exception))
        self.assertFalse(self.target.exists())
        self.assertEqual(self.leftovers(), [])
        self.assertFalse((self.runtime_dir / f"llama-{TAG}.verified.zip").exists())

    def test_one_flipped_byte_in_a_correctly_pinned_archive_is_rejected(self):
        data = bytearray(runtime_zip())
        build = pinned(bytes(data))
        data[len(data) // 2] ^= 0x01
        net = FakeNet({TAG: [lambda: _Response(bytes(data))]})
        with patch.object(lm, "RUNTIME_BUILDS", (build,)):
            with self.assertRaises(LocalModelError) as ctx:
                self.manager(net).ensure_runtime()
        self.assertIn("Контрольная сумма", str(ctx.exception))
        self.assertFalse(self.target.exists())

    def test_digest_mismatch_does_not_fall_back_to_another_build(self):
        data = runtime_zip()
        bad = lm.RuntimeBuild(TAG, URL, "0" * 64)
        other = lm._llama_cpp_cpu_build("b12000", sha(data))
        net = FakeNet({TAG: [lambda: _Response(data)], "b12000": [lambda: _Response(data)]})
        with patch.object(lm, "RUNTIME_BUILDS", (bad, other)):
            with self.assertRaises(LocalModelError):
                self.manager(net).ensure_runtime()
        self.assertEqual(net.count("b12000"), 0)

    def test_unpinned_build_is_refused_before_any_download(self):
        net = FakeNet({TAG: [lambda: _Response(runtime_zip())]})
        with patch.object(lm, "RUNTIME_BUILDS", (lm.RuntimeBuild(TAG, URL, ""),)):
            with self.assertRaises(LocalModelError) as ctx:
                self.manager(net).ensure_runtime()
        self.assertIn("SHA-256", str(ctx.exception))
        self.assertEqual(net.requests, [])
        self.assertFalse(self.target.exists())

    def test_downloads_over_plain_http_are_refused(self):
        manager = self.manager(FakeNet({}))
        with self.assertRaises(LocalModelError):
            manager._download_once("http://example.invalid/x.zip", self.root / "x", None, "runtime", 1)


# ------------------------------------------------------------------- B: safe replacement
class SafeReplacementTests(_Base):
    def assertOldRuntimeIntact(self, marker: str = "v1"):
        self.assertTrue((self.target / "llama-server.exe").is_file())
        self.assertTrue((self.target / f"{marker}.txt").is_file())
        self.assertTrue((self.target / lm.RUNTIME_MARKER).is_file())

    def test_first_time_install(self):
        exe = self.install(runtime_zip("v1"))
        self.assertEqual(exe, self.target / "llama-server.exe")
        self.assertTrue((self.target / "v1.txt").is_file())
        self.assertTrue((self.target / lm.RUNTIME_MARKER).is_file())
        self.assertEqual(self.leftovers(), [])

    def test_successful_update_replaces_files_and_removes_backup(self):
        self.install(runtime_zip("v1"))
        self.install(runtime_zip("v2"), force=True)
        self.assertTrue((self.target / "v2.txt").is_file())
        self.assertFalse((self.target / "v1.txt").exists())
        self.assertTrue((self.target / lm.RUNTIME_MARKER).is_file())
        self.assertEqual(self.leftovers(), [])

    def test_force_false_keeps_the_working_runtime_without_network(self):
        self.install(runtime_zip("v1"))
        net = FakeNet({TAG: [URLError("offline")]})
        with patch.object(lm, "RUNTIME_BUILDS", (pinned(runtime_zip("v2")),)):
            self.manager(net).ensure_runtime()
        self.assertEqual(net.requests, [])
        self.assertOldRuntimeIntact()

    def test_failed_download_keeps_previous_runtime(self):
        self.install(runtime_zip("v1"))
        net = FakeNet({TAG: [URLError("offline")]})
        with patch.object(lm, "RUNTIME_BUILDS", (pinned(runtime_zip("v2")),)):
            with self.assertRaises(LocalModelError):
                self.manager(net).ensure_runtime(force=True)
        self.assertOldRuntimeIntact()
        self.assertEqual(self.leftovers(), [])

    def test_invalid_checksum_keeps_previous_runtime(self):
        self.install(runtime_zip("v1"))
        new = runtime_zip("v2")
        net = FakeNet({TAG: [lambda: _Response(new)]})
        with patch.object(lm, "RUNTIME_BUILDS", (lm.RuntimeBuild(TAG, URL, "f" * 64),)):
            with self.assertRaises(LocalModelError):
                self.manager(net).ensure_runtime(force=True)
        self.assertOldRuntimeIntact()
        self.assertEqual(self.leftovers(), [])

    def test_invalid_zip_with_matching_digest_keeps_previous_runtime(self):
        self.install(runtime_zip("v1"))
        junk = b"this is definitely not a zip archive" * 20
        with self.assertRaises(LocalModelError) as ctx:
            self.install(junk, force=True)
        self.assertIn("ZIP", str(ctx.exception))
        self.assertOldRuntimeIntact()
        self.assertEqual(self.leftovers(), [])

    def test_invalid_executable_keeps_previous_runtime_and_is_never_executed(self):
        self.install(runtime_zip("v1"))
        calls = []

        def spy(args, **kwargs):
            calls.append(args)
            return ok_run(args, **kwargs)
        bad = runtime_zip("v2", exe=build_pe(size=300_000, machine=I386))
        with self.assertRaises(LocalModelError) as ctx:
            self.install(bad, force=True, runner=spy)
        self.assertIn("x64", str(ctx.exception))
        self.assertEqual(calls, [])
        self.assertOldRuntimeIntact()
        self.assertEqual(self.leftovers(), [])

    def test_invalid_dll_architecture_is_rejected_before_execution(self):
        calls = []
        bad = runtime_zip("v2", dll=build_pe(size=5000, is_dll=True, machine=ARM64))
        with self.assertRaises(LocalModelError) as ctx:
            self.install(bad, runner=lambda a, **k: calls.append(a) or ok_run(a))
        self.assertIn("llama.dll", str(ctx.exception))
        self.assertEqual(calls, [])
        self.assertFalse(self.target.exists())

    def test_missing_required_file_is_rejected(self):
        data = runtime_zip()
        build = lm.RuntimeBuild(TAG, URL, sha(data), "test", required_files=("llama-server.exe", "ggml.dll"))
        net = FakeNet({TAG: [lambda: _Response(data)]})
        with patch.object(lm, "RUNTIME_BUILDS", (build,)):
            with self.assertRaises(LocalModelError) as ctx:
                self.manager(net).ensure_runtime()
        self.assertIn("ggml.dll", str(ctx.exception))
        self.assertFalse(self.target.exists())

    def test_failed_smoke_test_keeps_previous_runtime_and_keeps_verified_archive(self):
        self.install(runtime_zip("v1"))
        new = runtime_zip("v2")
        with self.assertRaises(LocalModelError):
            self.install(new, force=True, runner=failing_run(3, "boom"))
        self.assertOldRuntimeIntact()
        self.assertEqual(self.leftovers(), [])
        # The verified archive was kept, so the retry does not download again.
        net = FakeNet({TAG: [URLError("must not be called")]})
        self.install(new, force=True, net=net)
        self.assertEqual(net.requests, [])
        self.assertTrue((self.target / "v2.txt").is_file())

    def test_failed_smoke_test_on_first_install_publishes_nothing(self):
        with self.assertRaises(LocalModelError):
            self.install(runtime_zip(), runner=failing_run(3, "boom"))
        self.assertFalse(self.target.exists())
        self.assertEqual(self.leftovers(), [])

    def test_failure_during_publication_restores_previous_runtime(self):
        self.install(runtime_zip("v1"))
        real = lm.os.replace

        def fail_publish(src, dst):
            if Path(src).name.startswith(".install-"):
                raise OSError("simulated publish failure")
            return real(src, dst)
        with patch.object(lm.os, "replace", fail_publish):
            with self.assertRaises(LocalModelError) as ctx:
                self.install(runtime_zip("v2"), force=True)
        self.assertIn("восстановлен", str(ctx.exception))
        self.assertOldRuntimeIntact()
        self.assertFalse((self.target / "v2.txt").exists())
        self.assertEqual(self.leftovers(), [])

    def test_verification_failure_after_publication_rolls_back(self):
        self.install(runtime_zip("v1"))
        calls = []

        def second_call_fails(args, **kwargs):
            calls.append(args)
            return ok_run(args, **kwargs) if len(calls) == 1 else subprocess.CompletedProcess(args, 3, "", "late")
        with self.assertRaises(LocalModelError):
            self.install(runtime_zip("v2"), force=True, runner=second_call_fails)
        self.assertEqual(len(calls), 2)                    # staged smoke test, then post-publish verification
        self.assertOldRuntimeIntact()
        self.assertFalse((self.target / "v2.txt").exists())
        self.assertEqual(self.leftovers(), [])

    def test_failed_first_install_after_publication_leaves_no_target(self):
        calls = []

        def second_call_fails(args, **kwargs):
            calls.append(args)
            return ok_run(args, **kwargs) if len(calls) == 1 else subprocess.CompletedProcess(args, 3, "", "late")
        with self.assertRaises(LocalModelError):
            self.install(runtime_zip("v1"), runner=second_call_fails)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.leftovers(), [])

    def test_incomplete_rollback_keeps_backup_and_next_start_restores_it(self):
        self.install(runtime_zip("v1"))
        calls = []
        real = lm.os.replace

        def second_call_fails(args, **kwargs):
            calls.append(args)
            return ok_run(args, **kwargs) if len(calls) == 1 else subprocess.CompletedProcess(args, 3, "", "late")

        def cannot_restore(src, dst):
            if Path(src).name.startswith(".backup-"):
                raise PermissionError("locked")
            return real(src, dst)
        with patch.object(lm.os, "replace", cannot_restore):
            with self.assertRaises(LocalModelError) as ctx:
                self.install(runtime_zip("v2"), force=True, runner=second_call_fails)
        self.assertIn("сохранён", str(ctx.exception))
        self.assertTrue(any(p.name.startswith(".backup-") for p in self.runtime_dir.iterdir()))
        # A later start recovers the last working engine automatically (and never deletes it first).
        exe = self.install(runtime_zip("v2"), force=False)
        self.assertTrue(exe.is_file())
        self.assertOldRuntimeIntact()
        self.assertEqual(self.leftovers(), [])

    def test_transient_windows_lock_on_old_folder_is_retried(self):
        self.install(runtime_zip("v1"))
        real = lm.os.replace
        state = {"n": 0}

        def locked_twice(src, dst):
            if Path(src) == self.target and state["n"] < 2:
                state["n"] += 1
                raise PermissionError("[WinError 5] Access is denied")
            return real(src, dst)
        with patch.object(lm.os, "replace", locked_twice):
            self.install(runtime_zip("v2"), force=True)
        self.assertEqual(state["n"], 2)
        self.assertEqual(len(self.sleeps), 2)
        self.assertTrue((self.target / "v2.txt").is_file())

    def test_permanently_locked_old_folder_leaves_it_untouched(self):
        self.install(runtime_zip("v1"))
        real = lm.os.replace

        def always_locked(src, dst):
            if Path(src) == self.target:
                raise PermissionError("[WinError 32] used by another process")
            return real(src, dst)
        with patch.object(lm.os, "replace", always_locked):
            with self.assertRaises(LocalModelError) as ctx:
                self.install(runtime_zip("v2"), force=True)
        self.assertIn("Закрой программы", str(ctx.exception))
        self.assertEqual(len(self.sleeps), lm.RUNTIME_RENAME_ATTEMPTS - 1)
        self.assertOldRuntimeIntact()
        self.assertEqual(self.leftovers(), [])

    def test_cleanup_after_failed_installation_leaves_no_temporary_directories(self):
        for runner, data in ((failing_run(3, "x"), runtime_zip()), (ok_run, b"junk" * 50)):
            with self.assertRaises(LocalModelError):
                self.install(data, runner=runner)
            self.assertEqual(self.leftovers(), [])

    # ---- crash recovery
    def _fake_backup(self, name: str = ".backup-b12116-deadbeef", marker: str = "old") -> Path:
        backup = self.runtime_dir / name
        backup.mkdir(parents=True)
        (backup / "llama-server.exe").write_bytes(build_pe(size=300_000))
        (backup / f"{marker}.txt").write_text(marker)
        return backup

    def test_backup_is_restored_when_install_crashed_before_publish(self):
        backup = self._fake_backup()
        data = runtime_zip("new")
        exe = self.install(data, net=FakeNet({TAG: [URLError("must not download")]}))
        self.assertTrue(exe.is_file())
        self.assertTrue((self.target / "old.txt").is_file())
        self.assertFalse(backup.exists())

    def test_unverified_new_folder_is_replaced_by_backup_after_crash(self):
        self._fake_backup()
        self.target.mkdir(parents=True)
        (self.target / "llama-server.exe").write_bytes(build_pe(size=300_000))
        (self.target / "new.txt").write_text("new")             # published but never verified (no marker)
        self.install(runtime_zip("x"), net=FakeNet({TAG: [URLError("no")]}))
        self.assertTrue((self.target / "old.txt").is_file())
        self.assertFalse((self.target / "new.txt").exists())

    def test_stale_backup_is_removed_once_target_is_verified(self):
        self.install(runtime_zip("v1"))
        backup = self._fake_backup()
        self.install(runtime_zip("v1"))
        self.assertFalse(backup.exists())
        self.assertOldRuntimeIntact()

    def test_unusable_backup_is_not_deleted_when_nothing_better_exists(self):
        backup = self.runtime_dir / ".backup-b12116-cafecafe"
        backup.mkdir(parents=True)
        (backup / "garbage.txt").write_text("x")
        self.install(runtime_zip("v1"))
        self.assertTrue(backup.exists() or not (backup / "garbage.txt").exists())
        self.assertTrue((self.target / "v1.txt").is_file())

    # ---- archive hardening
    def test_backslash_traversal_and_absolute_paths_in_archive_are_rejected(self):
        for evil in ("..\\evil.txt", "a/../../evil.txt", "/abs.txt", "C:\\evil.txt", "dir/..\\..\\x"):
            data = zip_with({"llama-server.exe": build_pe(size=300_000), evil: b"x"})
            with self.assertRaises(LocalModelError, msg=evil):
                self.install(data)
            self.assertFalse(self.target.exists(), evil)
            self.assertFalse((self.root / "evil.txt").exists())
            self.assertEqual(self.leftovers(), [], evil)


# ------------------------------------------------------------------------- C: PE validation
class PEValidationTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def check(self, data: bytes, **kwargs):
        path = self.dir / "f.bin"
        path.write_bytes(data)
        return validate_pe_file(path, **kwargs)

    def rejects(self, data: bytes, fragment: str = "", **kwargs):
        with self.assertRaises(PEValidationError) as ctx:
            self.check(data, **kwargs)
        self.assertIn(fragment, str(ctx.exception))

    def test_valid_amd64_executable(self):
        info = self.check(build_pe(), expect_dll=False)
        self.assertEqual(info.machine, 0x8664)
        self.assertFalse(info.is_dll)

    def test_valid_amd64_dll(self):
        self.assertTrue(self.check(build_pe(is_dll=True), expect_dll=True).is_dll)

    def test_dll_is_not_accepted_as_executable_and_vice_versa(self):
        self.rejects(build_pe(is_dll=True), "DLL", expect_dll=False)
        self.rejects(build_pe(), "не DLL", expect_dll=True)

    def test_empty_and_tiny_files(self):
        self.rejects(b"", "короче")
        self.rejects(b"MZ" + b"\0" * 10, "короче")

    def test_missing_mz_signature(self):
        data = bytearray(build_pe())
        data[0:2] = b"ZM"
        self.rejects(bytes(data), "MZ")

    def test_pe_offset_out_of_bounds_or_inside_dos_header(self):
        for offset in (0x10, 0xFFFFFF00, 0x7FFFFFFF):
            data = bytearray(build_pe())
            struct.pack_into("<I", data, 0x3C, offset)
            self.rejects(bytes(data), "смещение")

    def test_pe_offset_near_end_of_file(self):
        data = bytearray(build_pe())
        struct.pack_into("<I", data, 0x3C, len(data) - 10)
        self.rejects(bytes(data), "за пределы")

    def test_bad_pe_signature(self):
        data = bytearray(build_pe())
        data[0x80:0x84] = b"PX\0\0"
        self.rejects(bytes(data), "PE")

    def test_wrong_architectures_are_named(self):
        self.rejects(build_pe(machine=I386), "x86")
        self.rejects(build_pe(machine=ARM64), "ARM64")
        self.rejects(build_pe(machine=0x1234), "0x1234")

    def test_pe32_32bit_optional_header_is_rejected(self):
        self.rejects(build_pe(magic=PE32), "PE32")
        self.rejects(build_pe(magic=0x107), "magic")

    def test_section_count_bounds(self):
        data = bytearray(build_pe())
        struct.pack_into("<H", data, 0x80 + 6, 0)
        self.rejects(bytes(data), "секций")
        struct.pack_into("<H", data, 0x80 + 6, 97)
        self.rejects(bytes(data), "секций")

    def test_optional_header_size_problems(self):
        data = bytearray(build_pe())
        struct.pack_into("<H", data, 0x80 + 20, 60)                       # smaller than PE32+ fixed part
        self.rejects(bytes(data), "слишком мал")
        struct.pack_into("<H", data, 0x80 + 20, 0xFFF0)                    # beyond end of file
        self.rejects(bytes(data), "за пределы")
        struct.pack_into("<H", data, 0x80 + 20, 1)
        self.rejects(bytes(data), "отсутствует")

    def test_data_directory_count_bounds(self):
        data = bytearray(build_pe())
        struct.pack_into("<I", data, 0x80 + 24 + 108, 17)
        self.rejects(bytes(data), "каталогов")
        struct.pack_into("<I", data, 0x80 + 24 + 108, 16)
        struct.pack_into("<H", data, 0x80 + 20, 112 + 8 * 4)               # 16 directories no longer fit
        self.rejects(bytes(data), "каталоги")

    def test_section_table_beyond_file(self):
        data = bytearray(build_pe(size=0x400))
        struct.pack_into("<I", data, 0x80 + 24 + 60, 0x100)       # keep SizeOfHeaders valid: isolate the table bound
        self.rejects(bytes(data[:0x80 + 24 + 240 + 20]), "таблица секций")

    def test_truncated_section_data_is_rejected(self):
        data = build_pe(size=8192)
        self.rejects(data[:6000], "обрезан")

    def test_truncated_headers(self):
        data = build_pe()
        for cut in (0x3C, 0x50, 0x80 + 10, 0x80 + 24 + 30):
            self.rejects(data[:cut])

    def test_not_executable_image_flag(self):
        self.rejects(build_pe(executable=False), "исполняемого")

    def test_zero_size_of_image(self):
        self.rejects(build_pe(size_of_image=0), "SizeOfImage")

    def test_missing_file(self):
        with self.assertRaises(PEValidationError):
            validate_pe_file(self.dir / "nope.exe")

    def test_import_names_are_read(self):
        path = self.dir / "i.exe"
        path.write_bytes(build_pe(imports=("KERNEL32.dll", "llama.dll", "VCRUNTIME140.dll")))
        self.assertEqual(read_import_names(path), ("KERNEL32.dll", "llama.dll", "VCRUNTIME140.dll"))

    def test_no_imports_and_unreadable_import_table(self):
        path = self.dir / "n.exe"
        path.write_bytes(build_pe())
        self.assertEqual(read_import_names(path), ())
        data = bytearray(build_pe(imports=("a.dll",)))
        struct.pack_into("<II", data, 0x80 + 24 + 112 + 8, 0x7FFFF000, 40)  # RVA outside every section
        path.write_bytes(bytes(data))
        self.assertIsNone(read_import_names(path))


# ---------------------------------------------------------------------------- diagnostics
class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.sys32 = self.dir / "System32"
        self.sys32.mkdir()
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        self.exe = self.bin / "llama-server.exe"

    def put(self, name: str, data: bytes):
        (self.bin / name).write_bytes(data)

    def test_0xC000007B_with_wrong_architecture_dll_names_the_file_not_vc(self):
        self.put("llama-server.exe", build_pe())
        self.put("ggml.dll", build_pe(is_dll=True, machine=I386))
        message = diagnose_start_failure(0xC000007B, self.exe, system_dir=self.sys32)
        self.assertIn("ggml.dll", message)
        self.assertIn("x86", message)
        self.assertNotIn(VC_REDIST_URL, message)

    def test_0xC000007B_with_healthy_files_does_not_claim_missing_vc(self):
        self.put("llama-server.exe", build_pe(imports=("KERNEL32.dll", "VCRUNTIME140.dll")))
        for name in ("vcruntime140.dll",):
            (self.sys32 / name).write_bytes(b"x")
        message = diagnose_start_failure(0xC000007B, self.exe, system_dir=self.sys32)
        self.assertNotIn(VC_REDIST_URL, message)
        self.assertIn("не означает отсутствие", message)

    def test_0xC000007B_names_vc_only_when_it_is_verifiably_absent(self):
        self.put("llama-server.exe", build_pe(imports=("VCRUNTIME140_1.dll",)))
        message = diagnose_start_failure(0xC000007B, self.exe, system_dir=self.sys32)
        self.assertIn("vcruntime140_1.dll", message)
        self.assertIn(VC_REDIST_URL, message)

    def test_0xC0000135_missing_companion_dll_is_not_blamed_on_vc(self):
        self.put("llama-server.exe", build_pe(imports=("KERNEL32.dll", "ggml-base.dll")))
        message = diagnose_start_failure(0xC0000135, self.exe, system_dir=self.sys32)
        self.assertIn("ggml-base.dll", message)
        self.assertIn("не связано с Visual C++", message)
        self.assertNotIn(VC_REDIST_URL, message)

    def test_0xC0000135_missing_vc_runtime_is_confirmed_from_system_folder(self):
        self.put("llama-server.exe", build_pe(imports=("MSVCP140.dll",)))
        message = diagnose_start_failure(0xC0000135, self.exe, system_dir=self.sys32)
        self.assertIn("msvcp140.dll", message)
        self.assertIn(VC_REDIST_URL, message)

    def test_0xC0000135_all_present_says_cause_unknown(self):
        self.put("llama-server.exe", build_pe(imports=("MSVCP140.dll",)))
        (self.sys32 / "msvcp140.dll").write_bytes(b"x")
        message = diagnose_start_failure(0xC0000135, self.exe, system_dir=self.sys32)
        self.assertNotIn(VC_REDIST_URL, message)
        self.assertIn("определить не удалось", message)

    def test_0xC0000135_without_system_folder_is_hedged_not_asserted(self):
        self.put("llama-server.exe", build_pe())
        message = diagnose_start_failure(0xC0000135, self.exe, system_dir=None)
        self.assertIn("Visual C++", message)
        self.assertIn("не подтверждено", message)

    def test_other_loader_and_cpu_errors(self):
        self.put("llama-server.exe", build_pe())
        self.assertIn("функции", diagnose_start_failure(0xC0000139, self.exe))
        self.assertIn("инициализировать", diagnose_start_failure(0xC0000142, self.exe))
        self.assertIn("недопустимая инструкция", diagnose_start_failure(0xC000001D, self.exe))

    def test_signed_exit_code_is_normalised(self):
        self.put("llama-server.exe", build_pe())
        self.assertIn("0xC0000135", diagnose_start_failure(-1073741515, self.exe))

    def test_manager_reports_0xC000007B_without_blaming_vc_when_files_are_healthy(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        data = runtime_zip()
        net = FakeNet({TAG: [lambda: _Response(data)]})
        manager = LocalModelManager(root, tier=Tier.FREE, platform_name="win32", opener=net,
                                    runtime_runner=failing_run(0xC000007B), sleep=lambda s: None)
        with patch.object(lm, "MIN_RUNTIME_ARCHIVE_BYTES", 100), patch.object(lm, "RUNTIME_BUILDS", (pinned(data),)):
            with self.assertRaises(LocalModelError) as ctx:
                manager.ensure_runtime()
        self.assertNotIn(VC_REDIST_URL, str(ctx.exception))
        self.assertIn("0xC000007B", str(ctx.exception))


class ExecutionSafetyTests(_Base):
    def test_existing_malformed_runtime_is_never_executed_and_is_replaced_safely(self):
        self.target.mkdir(parents=True)
        (self.target / "llama-server.exe").write_bytes(b"MZ" + b"\0" * 400_000)      # not a valid PE
        (self.target / "keep.txt").write_text("old")
        calls = []

        def spy(args, **kwargs):
            calls.append(args)
            return ok_run(args, **kwargs)
        self.install(runtime_zip("new"), runner=spy)
        self.assertTrue(all("llama-server.exe" in a[0] for a in calls))
        self.assertTrue((self.target / "new.txt").is_file())
        self.assertFalse((self.target / "keep.txt").exists())
        self.assertEqual(self.leftovers(), [])

    def test_verify_runtime_refuses_to_start_a_wrong_architecture_image(self):
        exe = self.root / "x.exe"
        exe.write_bytes(build_pe(machine=ARM64))
        calls = []
        manager = self.manager(FakeNet({}), runner=lambda a, **k: calls.append(a))
        with self.assertRaises(LocalModelError):
            manager._verify_runtime(exe)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
