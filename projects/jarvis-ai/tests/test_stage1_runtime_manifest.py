"""Stage 1 final correction: versioned runtime integrity manifest, legacy migration, safe recovery.

Everything is offline and synthetic: PE images come from ``tests.pe_fixtures``, archives are built in
memory, every runtime "process" is a test double, and only temporary directories are touched. These tests
exercise the integrity logic; they do not prove that a real Windows ``llama-server.exe`` starts.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

from jarvisai.chat import local_models as lm
from jarvisai.chat.local_models import LocalModelError
from tests.pe_fixtures import build_pe
from tests.test_stage1_runtime_install import FakeNet, _Response
from tests.test_stage1_runtime_integrity import TAG, _Base, pinned, runtime_zip

DATA = runtime_zip("v1")


class Runner:
    """Counts every attempt to start the engine (the smoke test) and answers with ``code``."""

    def __init__(self, code: int = 0):
        self.calls: list[list[str]] = []
        self.code = code

    def __call__(self, args, **kwargs):
        self.calls.append(list(args))
        return subprocess.CompletedProcess(args, self.code, "version: 1\n", "")


def snapshot(folder: Path) -> dict[str, str]:
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def flip_byte(path: Path, offset: int = 100_000) -> None:
    """Change one byte without changing the file size (inside zero padding, so the PE header stays valid)."""
    data = bytearray(path.read_bytes())
    data[offset] ^= 0xFF
    path.write_bytes(bytes(data))


def offline() -> FakeNet:
    return FakeNet({TAG: [URLError("offline")] * 6})


def serving(data: bytes) -> FakeNet:
    return FakeNet({TAG: [lambda: _Response(data)]})


class _ManifestBase(_Base):
    def setUp(self):
        super().setUp()
        self.build = pinned(DATA)
        patcher = patch.object(lm, "RUNTIME_BUILDS", (self.build,))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.runner = Runner()

    def mgr(self, net=None, runner=None) -> lm.LocalModelManager:
        return self.manager(net or offline(), runner or self.runner)

    def installed(self, data: bytes = DATA) -> Path:
        exe = self.install(data)
        self.runner.calls.clear()
        return exe

    def manifest_path(self, root: Path | None = None) -> Path:
        return (root or self.target) / lm.RUNTIME_MANIFEST

    def load(self, root: Path | None = None) -> dict:
        return json.loads(self.manifest_path(root).read_text(encoding="utf-8"))

    def save(self, data: dict, root: Path | None = None, *, redigest: bool = True) -> None:
        body = {k: v for k, v in data.items() if k != "self_digest"}
        if redigest:
            data = dict(body, self_digest=lm.LocalModelManager._manifest_digest(body))
        self.manifest_path(root).write_text(json.dumps(data), encoding="utf-8")

    def state(self, root: Path | None = None) -> lm.RuntimeCheck:
        return self.mgr()._check_runtime_tree(root or self.target, self.build)

    def assertRejected(self, fragment: str = "", root: Path | None = None) -> lm.RuntimeCheck:
        check = self.state(root)
        self.assertEqual(check.state, "invalid", check.problems)
        self.assertIn(fragment, " | ".join(check.problems))
        self.assertIsNone(self.mgr()._ready_runtime())
        return check

    def make_backup(self, name: str = ".backup-b12116-aaaa0001") -> Path:
        backup = self.runtime_dir / name
        shutil.copytree(self.target, backup)
        return backup

    def make_legacy(self, *, exe: bytes | None = None, dll: bytes | None = None, marker: bool = True) -> Path:
        self.target.mkdir(parents=True)
        exe_bytes = exe if exe is not None else build_pe(size=300_000)
        (self.target / "llama-server.exe").write_bytes(exe_bytes)
        (self.target / "llama.dll").write_bytes(dll if dll is not None else build_pe(size=5000, is_dll=True))
        (self.target / "legacy.txt").write_text("legacy")
        if marker:
            (self.target / lm.LEGACY_RUNTIME_MARKER).write_text(f"{TAG}\nllama-server.exe\n{len(exe_bytes)}\n")
        return self.target / "llama-server.exe"


# ------------------------------------------------------------------------------------ manifest content
class ManifestContentTests(_ManifestBase):
    def test_install_writes_a_versioned_manifest_covering_every_payload_file(self):
        self.installed()
        data = self.load()
        self.assertEqual(data["schema"], lm.RUNTIME_MANIFEST_SCHEMA)
        self.assertEqual(data["kind"], lm.RUNTIME_MANIFEST_KIND)
        self.assertEqual(data["build"]["version"], TAG)
        self.assertEqual(data["build"]["archive_sha256"], self.build.sha256)
        self.assertTrue(data["build"]["archive_verified"])
        self.assertEqual(data["origin"], "install")
        self.assertTrue(data["smoke_tested"])
        self.assertEqual(data["server_exe"], "llama-server.exe")
        files = {entry["path"]: entry for entry in data["files"]}
        self.assertEqual(set(files), {"llama-server.exe", "llama.dll", "v1.txt"})
        for rel, entry in files.items():
            raw = (self.target / rel).read_bytes()
            self.assertEqual(entry["size"], len(raw))
            self.assertEqual(entry["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(self.state().state, "valid")

    def test_manifest_and_logs_and_temp_files_are_not_part_of_the_payload(self):
        self.installed()
        (self.target / "server.log").write_text("noise")
        (self.target / "scratch.tmp").write_text("noise")
        self.assertEqual(self.state().state, "valid")
        paths = {entry["path"] for entry in self.load()["files"]}
        self.assertFalse(any(p.startswith(".jarvis") or p.endswith((".log", ".tmp")) for p in paths))

    def test_manifest_is_generated_from_the_validated_staging_tree(self):
        seen = {}
        real = lm.LocalModelManager._write_manifest

        def spy(manager, root, build, exe, *, origin):
            seen["root"], seen["origin"] = Path(root), origin
            return real(manager, root, build, exe, origin=origin)
        with patch.object(lm.LocalModelManager, "_write_manifest", spy):
            self.install(DATA)
        self.assertTrue(seen["root"].name.startswith(".install-"))        # staging, not the published folder
        self.assertEqual(seen["origin"], "install")

    def test_nothing_is_published_when_the_manifest_cannot_be_written(self):
        with patch.object(lm.LocalModelManager, "_write_manifest", side_effect=LocalModelError("disk full")):
            with self.assertRaises(LocalModelError):
                self.install(DATA)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.leftovers(), [])


# ------------------------------------------------------------------------------------ 1-5 tampering
class TamperDetectionTests(_ManifestBase):
    def test_modified_exe_with_unchanged_size_is_rejected(self):          # required test 1
        exe = self.installed()
        before = exe.stat().st_size
        flip_byte(exe)
        self.assertEqual(exe.stat().st_size, before)
        self.assertEqual(self.mgr()._pe_problem(exe), None)               # the PE header alone would pass
        self.assertRejected("llama-server.exe: SHA-256")

    def test_missing_required_dll_is_rejected(self):                      # required test 2
        self.installed()
        (self.target / "llama.dll").unlink()
        self.assertRejected("llama.dll: файл отсутствует")

    def test_modified_dll_with_unchanged_size_is_rejected(self):          # required test 3
        self.installed()
        dll = self.target / "llama.dll"
        size = dll.stat().st_size
        flip_byte(dll, 3000)
        self.assertEqual(dll.stat().st_size, size)
        self.assertRejected("llama.dll: SHA-256")

    def test_truncated_dll_is_rejected(self):                             # required test 4
        self.installed()
        dll = self.target / "llama.dll"
        dll.write_bytes(dll.read_bytes()[:1500])
        self.assertRejected("llama.dll: размер")

    def test_invalid_pe_header_is_rejected_even_when_the_manifest_agrees(self):    # required test 5
        exe = self.installed()
        broken = bytearray(exe.read_bytes())
        broken[0:2] = b"ZM"
        exe.write_bytes(bytes(broken))
        manager = self.mgr()
        manager._write_manifest(self.target, self.build, exe, origin="install")      # hashes now match the file
        check = self.assertRejected("MZ")
        self.assertNotIn("SHA-256", " ".join(check.problems))

    def test_invalid_dll_pe_header_is_rejected_even_when_the_manifest_agrees(self):
        self.installed()
        (self.target / "llama.dll").write_bytes(build_pe(size=5000, is_dll=True, magic=0x10B))   # PE32, not PE32+
        self.mgr()._write_manifest(self.target, self.build, self.target / "llama-server.exe", origin="install")
        self.assertRejected("llama.dll")

    def test_unexpected_dll_or_file_is_rejected(self):
        self.installed()
        (self.target / "planted.dll").write_bytes(build_pe(size=4096, is_dll=True))
        self.assertRejected("planted.dll: неожиданный")
        (self.target / "planted.dll").unlink()
        self.assertEqual(self.state().state, "valid")
        (self.target / "extra.txt").write_text("x")
        self.assertRejected("extra.txt: неожиданный")

    def test_unexpected_second_server_exe_is_rejected(self):
        self.installed()
        (self.target / "sub").mkdir()
        (self.target / "sub" / "llama-server.exe").write_bytes(build_pe(size=300_000))
        self.assertRejected("неожиданный")

    def test_case_only_rename_is_not_treated_as_a_missing_file(self):
        self.installed()
        (self.target / "llama.dll").rename(self.target / "LLAMA.DLL")
        self.assertEqual(self.state().state, "valid")          # Windows file names are case-insensitive

    def test_tampering_after_reuse_is_caught_by_the_next_check_with_the_same_manager(self):
        self.installed()
        manager = self.mgr()
        self.assertTrue(manager._ready_runtime().is_file())
        flip_byte(self.target / "llama-server.exe")
        self.assertIsNone(manager._ready_runtime())

    def test_tampered_runtime_is_repaired_by_reinstalling_from_the_pinned_archive(self):
        self.installed()
        flip_byte(self.target / "llama-server.exe")
        net = serving(DATA)
        exe = self.mgr(net).ensure_runtime()
        self.assertEqual(net.count(TAG), 1)
        self.assertEqual(self.state().state, "valid")
        self.assertEqual(exe.read_bytes(), build_pe(size=300_000))
        self.assertEqual(self.leftovers(), [])


# ------------------------------------------------------------------------------------ 6-7 manifest validity
class ManifestValidationTests(_ManifestBase):
    def test_garbage_manifest_is_rejected(self):                          # required test 6
        self.installed()
        for junk in (b"\x00\xff\xfe not json", b"", b"[]", b"{}", b'{"schema": 2', b"\xef\xbb\xbf" + b"x" * 40):
            self.manifest_path().write_bytes(junk)
            self.assertEqual(self.state().state, "invalid", junk)
            self.assertIsNone(self.mgr()._ready_runtime(), junk)

    def test_edited_manifest_fails_its_own_digest(self):
        self.installed()
        data = self.load()
        data["files"][0]["size"] += 1
        self.save(data, redigest=False)
        self.assertRejected("контрольная сумма манифеста")

    def test_oversized_manifest_is_rejected_without_being_parsed(self):
        self.installed()
        self.manifest_path().write_bytes(b" " * (lm.MAX_MANIFEST_BYTES + 1))
        self.assertRejected("слишком велик")

    def test_unsupported_schema_versions_are_rejected(self):              # required test 7
        self.installed()
        for schema in (1, 3, 99, "2", None, 2.0, True):
            data = self.load()
            data["schema"] = schema
            self.save(data)
            check = self.state()
            self.assertEqual(check.state, "invalid", schema)
            self.assertIsNone(self.mgr()._ready_runtime(), schema)
        data = self.load()
        data["schema"] = 3
        self.save(data)
        self.assertIn("неподдерживаем", self.state().problems[0])

    def test_manifest_for_another_build_is_rejected(self):
        self.installed()
        data = self.load()
        data["build"]["version"] = "b00001"
        self.save(data)
        self.assertRejected("другой сборке")

    def test_structurally_bad_entries_are_rejected_even_with_a_valid_digest(self):
        self.installed()
        good = self.load()
        sha = "a" * 64
        mutations = {
            "traversal": lambda d: d["files"].append({"path": "../evil.dll", "size": 1, "sha256": sha}),
            "absolute": lambda d: d["files"].append({"path": "/evil.dll", "size": 1, "sha256": sha}),
            "drive": lambda d: d["files"].append({"path": "C:/evil.dll", "size": 1, "sha256": sha}),
            "backslash": lambda d: d["files"].append({"path": "a\\b.dll", "size": 1, "sha256": sha}),
            "duplicate": lambda d: d["files"].append(dict(d["files"][0])),
            "case duplicate": lambda d: d["files"].append(dict(d["files"][0], path=d["files"][0]["path"].upper())),
            "negative size": lambda d: d["files"][0].update(size=-1),
            "bool size": lambda d: d["files"][0].update(size=True),
            "bad sha": lambda d: d["files"][0].update(sha256="XYZ"),
            "extra key": lambda d: d["files"][0].update(mode=0o777),
            "no files": lambda d: d.update(files=[]),
            "server not listed": lambda d: d.update(server_exe="other/llama-server.exe"),
            "server wrong name": lambda d: d.update(server_exe="llama.dll"),
            "not smoke tested": lambda d: d.update(smoke_tested=False),
            "bad origin": lambda d: d.update(origin="download"),
            "listed manifest": lambda d: d["files"].append({"path": lm.RUNTIME_MANIFEST, "size": 1, "sha256": sha}),
        }
        for name, mutate in mutations.items():
            data = json.loads(json.dumps(good))
            mutate(data)
            self.save(data)
            self.assertEqual(self.state().state, "invalid", name)

    def test_required_file_missing_from_the_manifest_is_rejected(self):
        self.installed()
        build = lm.RuntimeBuild(TAG, self.build.url, self.build.sha256, "t", ("llama-server.exe", "llama.dll", "ggml.dll"))
        check = self.mgr()._check_runtime_tree(self.target, build)
        self.assertEqual(check.state, "invalid")
        self.assertIn("ggml.dll", " ".join(check.problems))

    def test_symlinked_file_is_rejected(self):
        self.installed()
        outside = self.root / "outside.dll"
        outside.write_bytes(build_pe(size=5000, is_dll=True))
        (self.target / "llama.dll").unlink()
        try:
            (self.target / "llama.dll").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        self.assertEqual(self.state().state, "invalid")


# ------------------------------------------------------------------------------------ 8-10 migration
class LegacyMigrationTests(_ManifestBase):
    def test_legacy_marker_is_migrated_without_downloading(self):         # required tests 8 and 9
        exe = self.make_legacy()
        self.assertEqual(self.state().state, "legacy")
        net = offline()
        result = self.mgr(net).ensure_runtime()
        self.assertEqual(result, exe)
        self.assertEqual(net.requests, [])                                # nothing downloaded
        self.assertEqual(len(self.runner.calls), 1)                       # one smoke test during migration
        data = self.load()
        self.assertEqual(data["origin"], "migrated-legacy")
        self.assertFalse(data["build"]["archive_verified"])               # honest: the archive was never re-verified
        self.assertEqual({e["path"] for e in data["files"]}, {"llama-server.exe", "llama.dll", "legacy.txt"})
        self.assertFalse((self.target / lm.LEGACY_RUNTIME_MARKER).exists())
        self.assertEqual(self.state().state, "valid")
        self.assertEqual(self.leftovers(), [])

    def test_migrated_runtime_is_reused_without_another_smoke_test(self):
        self.make_legacy()
        self.mgr().ensure_runtime()
        self.runner.calls.clear()
        again = self.mgr()
        for _ in range(3):
            again.ensure_runtime()
        self.assertEqual(self.runner.calls, [])

    def test_runtime_without_any_marker_is_migrated_too(self):
        self.make_legacy(marker=False)
        net = offline()
        self.assertTrue(self.mgr(net).ensure_runtime().is_file())
        self.assertEqual(net.requests, [])
        self.assertEqual(self.state().state, "valid")

    def test_legacy_marker_alone_is_never_trusted_corrupt_exe(self):      # required test 10
        self.make_legacy(exe=b"MZ" + b"\0" * 299_998)                     # right size, not a PE image
        self.assertEqual(self.state().state, "invalid")
        net = serving(DATA)
        result = self.mgr(net).ensure_runtime()
        self.assertEqual(net.count(TAG), 1)                               # safe repair, not adoption
        self.assertEqual(result.read_bytes(), build_pe(size=300_000))
        self.assertEqual(self.load()["origin"], "install")
        self.assertEqual(self.leftovers(), [])

    def test_failed_migration_with_bad_dll_does_not_write_a_manifest(self):        # required test 10
        self.make_legacy(dll=build_pe(size=5000, is_dll=True)[:400])
        with self.assertRaises(LocalModelError):
            self.mgr(offline()).ensure_runtime()                          # repair needs the network, which is down
        self.assertFalse(self.manifest_path().exists())                   # never blessed
        self.assertEqual(self.runner.calls, [])                           # never executed
        self.assertTrue((self.target / "llama.dll").exists())             # files preserved for inspection

    def test_failed_migration_is_repaired_from_the_pinned_archive(self):
        self.make_legacy(dll=b"not a pe")
        net = serving(DATA)
        self.mgr(net).ensure_runtime()
        self.assertEqual(net.count(TAG), 1)
        self.assertEqual(self.state().state, "valid")
        self.assertFalse((self.target / "legacy.txt").exists())

    def test_smoke_test_failure_during_migration_is_not_blessed_and_not_retried(self):
        self.make_legacy()
        runner = Runner(code=0xC0000135)
        manager = self.mgr(runner=runner)
        with self.assertRaises(LocalModelError) as first:
            manager.ensure_runtime()
        self.assertIn("Visual C++", str(first.exception))
        self.assertFalse(self.manifest_path().exists())
        with self.assertRaises(LocalModelError):
            manager.ensure_runtime()
        self.assertEqual(len(runner.calls), 1)                            # the broken runtime is not started again
        manager.reset_runtime_failure()                                   # an explicit retry is allowed
        with self.assertRaises(LocalModelError):
            manager.ensure_runtime()
        self.assertEqual(len(runner.calls), 2)

    def test_migration_never_executes_a_file_that_fails_pe_validation(self):
        self.make_legacy(exe=build_pe(size=300_000, machine=0x014C))
        with self.assertRaises(LocalModelError):
            self.mgr(offline()).ensure_runtime()
        self.assertEqual(self.runner.calls, [])

    def test_status_report_does_not_execute_or_migrate(self):
        self.make_legacy()
        report = self.mgr().runtime_status()
        self.assertEqual(report[TAG]["state"], "legacy")
        self.assertEqual(self.runner.calls, [])
        self.assertFalse(self.manifest_path().exists())


# ------------------------------------------------------------------------------------ 11-15 recovery
class RecoveryTests(_ManifestBase):
    def corrupt(self, root: Path) -> None:
        flip_byte(root / "llama.dll", 3000)

    def failed_dirs(self) -> list[str]:
        return sorted(p.name for p in self.runtime_dir.glob(".failed-*"))

    def test_corrupted_new_runtime_is_replaced_by_the_verified_backup(self):         # required test 11
        self.installed()
        backup = self.make_backup()
        self.corrupt(self.target)
        notes = self.mgr().recover_runtime()
        self.assertEqual(len(notes), 1)
        self.assertEqual(self.state().state, "valid")
        self.assertTrue((self.target / "v1.txt").is_file())
        self.assertFalse(backup.exists())
        self.assertEqual(self.failed_dirs(), [])
        self.assertEqual(self.runner.calls, [])                          # recovery executes nothing

    def test_valid_new_runtime_is_kept_and_the_redundant_backup_is_removed(self):    # required test 12
        self.installed()
        old_tree = self.root / "old-v1-tree"
        shutil.copytree(self.target, old_tree)
        self.install(runtime_zip("v2"), force=True)
        backup = self.runtime_dir / ".backup-b12116-aaaa0001"      # crash left the verified v1 copy behind
        shutil.copytree(old_tree, backup)
        self.assertEqual(self.state(backup).state, "valid")
        self.mgr().recover_runtime()
        self.assertTrue((self.target / "v2.txt").is_file())
        self.assertFalse((self.target / "v1.txt").exists())
        self.assertFalse(backup.exists())
        self.assertEqual(self.state().state, "valid")

    def test_both_installations_invalid_preserves_everything_and_reports(self):      # required test 13
        self.installed()
        backup = self.make_backup()
        self.corrupt(self.target)
        self.corrupt(backup)
        before = (snapshot(self.target), snapshot(backup))
        notes = self.mgr().recover_runtime()
        self.assertTrue(notes and notes[0].startswith("RECOVERY FAILED"), notes)
        self.assertEqual((snapshot(self.target), snapshot(backup)), before)
        self.assertEqual(self.failed_dirs(), [])
        self.assertIn("RECOVERY FAILED", (self.runtime_dir / "install.log").read_text(encoding="utf-8"))

    def test_failed_recovery_is_reported_when_the_repair_download_also_fails(self):
        self.installed()
        backup = self.make_backup()
        self.corrupt(self.target)
        self.corrupt(backup)
        before = (snapshot(self.target), snapshot(backup))
        with self.assertRaises(LocalModelError) as ctx:
            self.mgr(offline()).ensure_runtime()
        self.assertIn("RECOVERY FAILED", str(ctx.exception))
        self.assertEqual((snapshot(self.target), snapshot(backup)), before)

    def test_only_valid_backup_survives_a_failed_restore(self):                      # required test 14
        self.installed()
        backup = self.make_backup()
        good = snapshot(backup)
        self.corrupt(self.target)
        real = lm.os.replace

        def locked(src, dst):
            if Path(src).name.startswith(".backup-"):
                raise PermissionError("locked by antivirus")
            return real(src, dst)
        with patch.object(lm.os, "replace", locked):
            notes = self.mgr().recover_runtime()
        self.assertTrue(any("RECOVERY FAILED" in n for n in notes), notes)
        self.assertEqual(snapshot(backup), good)                          # the only good copy is untouched
        self.assertEqual(len(self.sleeps), lm.RUNTIME_RENAME_ATTEMPTS - 1)   # Windows lock was retried
        # Once the lock is gone, a later recovery completes the restore.
        self.mgr().recover_runtime()
        self.assertEqual(self.state().state, "valid")
        self.assertTrue((self.target / "v1.txt").is_file())
        self.assertEqual(self.leftovers(), [])

    def test_backup_is_never_deleted_by_rmtree_while_the_target_is_not_verified(self):
        self.installed()
        backup = self.make_backup()
        self.corrupt(self.target)
        deleted: list[str] = []
        real = shutil.rmtree

        def watch(path, *args, **kwargs):
            deleted.append(Path(path).name)
            return real(path, *args, **kwargs)
        with patch.object(lm.shutil, "rmtree", watch):
            self.mgr().recover_runtime()
        self.assertNotIn(backup.name, deleted)
        self.assertFalse(backup.exists())
        self.assertEqual(self.state().state, "valid")       # it was moved into place, not deleted and lost

    def test_backup_that_fails_its_manifest_is_never_restored_over_anything(self):
        self.installed()
        backup = self.make_backup()
        self.corrupt(backup)
        (self.target / "llama.dll").unlink()                              # target invalid as well
        notes = self.mgr().recover_runtime()
        self.assertTrue(notes[0].startswith("RECOVERY FAILED"))
        self.assertFalse((self.target / "llama.dll").exists())            # corrupt backup was not copied in
        self.assertTrue(backup.exists())

    def test_crash_between_the_two_renames_restores_the_previous_runtime(self):
        self.installed()
        backup = self.make_backup()
        shutil.rmtree(self.target)                                        # target moved away, staging not yet in
        self.mgr().recover_runtime()
        self.assertEqual(self.state().state, "valid")
        self.assertFalse(backup.exists())

    def test_repeated_recovery_is_idempotent(self):                       # required test 15
        self.installed()
        self.make_backup()
        self.corrupt(self.target)
        manager = self.mgr()
        first = manager.recover_runtime()
        after_first = snapshot(self.target)
        manifest_bytes = self.manifest_path().read_bytes()
        listing = sorted(p.name for p in self.runtime_dir.iterdir())
        self.assertEqual(len(first), 1)
        for _ in range(3):
            self.assertEqual(manager.recover_runtime(), [])
            self.assertEqual(snapshot(self.target), after_first)
            self.assertEqual(self.manifest_path().read_bytes(), manifest_bytes)
            self.assertEqual(sorted(p.name for p in self.runtime_dir.iterdir()), listing)
        self.assertEqual(self.state().state, "valid")

    def test_repeated_recovery_on_a_clean_install_changes_nothing(self):
        self.installed()
        before = snapshot(self.target)
        manager = self.mgr()
        for _ in range(3):
            self.assertEqual(manager.recover_runtime(), [])
        self.assertEqual(snapshot(self.target), before)

    def test_repeated_recovery_after_total_failure_keeps_failing_safely(self):
        self.installed()
        backup = self.make_backup()
        self.corrupt(self.target)
        self.corrupt(backup)
        before = (snapshot(self.target), snapshot(backup))
        manager = self.mgr()
        for _ in range(3):
            self.assertTrue(manager.recover_runtime()[0].startswith("RECOVERY FAILED"))
            self.assertEqual((snapshot(self.target), snapshot(backup)), before)

    def test_unknown_build_backups_are_preserved(self):
        stray = self.runtime_dir / ".backup-b99999-cafe0000"
        stray.mkdir(parents=True)
        (stray / "llama-server.exe").write_bytes(build_pe(size=300_000))
        self.mgr().recover_runtime()
        self.assertTrue((stray / "llama-server.exe").is_file())

    def test_rejected_engine_is_kept_in_failed_folder_when_nothing_valid_exists(self):
        self.installed()
        self.corrupt(self.target)
        failed = self.runtime_dir / ".failed-b12116-feedbeef"
        shutil.copytree(self.target, failed)
        self.mgr().recover_runtime()
        self.assertTrue(failed.exists())                                  # last remains are not discarded

    def test_failed_rollback_of_an_update_never_restores_an_invalid_previous_engine(self):
        self.installed()
        self.corrupt(self.target)                                         # the engine that is about to be backed up
        corrupted = snapshot(self.target)
        calls = []

        def second_call_fails(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0 if len(calls) == 1 else 3, "", "late")
        with self.assertRaises(LocalModelError) as ctx:
            self.install(DATA, force=True, runner=second_call_fails)
        self.assertIn("не прошёл проверку целостности", str(ctx.exception))
        backups = [p for p in self.runtime_dir.iterdir() if p.name.startswith(".backup-")]
        self.assertEqual(len(backups), 1)
        self.assertEqual(snapshot(backups[0]), corrupted)                 # preserved byte for byte, not restored

    def test_successful_update_removes_the_backup_only_after_the_new_runtime_verified(self):
        self.installed()
        order: list[str] = []
        real_check = lm.LocalModelManager._check_runtime_tree
        real_rmtree = shutil.rmtree

        def check(manager, root, build):
            result = real_check(manager, root, build)
            order.append(f"check:{Path(root).name}:{result.state}")
            return result

        def rmtree(path, *args, **kwargs):
            if Path(path).name.startswith(".backup-"):
                order.append("delete-backup")
            return real_rmtree(path, *args, **kwargs)
        with patch.object(lm.LocalModelManager, "_check_runtime_tree", check), \
                patch.object(lm.shutil, "rmtree", rmtree):
            self.install(runtime_zip("v2"), force=True)
        self.assertIn("delete-backup", order)
        self.assertIn(f"check:{TAG}:valid", order[:order.index("delete-backup")])


# ------------------------------------------------------------------------------------ 16 reuse / use
class ReuseAndStartupTests(_ManifestBase):
    def test_reuse_does_not_repeat_the_smoke_test(self):                  # required test 16
        self.install(DATA)
        counting = Runner()
        net = offline()
        manager = self.mgr(net, counting)
        for _ in range(5):
            self.assertTrue(manager.ensure_runtime().is_file())
        for _ in range(2):                                                # a brand-new manager (new app start)
            self.assertTrue(self.mgr(net, counting).ensure_runtime().is_file())
        self.assertEqual(counting.calls, [])
        self.assertEqual(net.requests, [])

    def test_fresh_install_and_repair_still_smoke_test(self):
        counting = Runner()
        self.install(DATA, runner=counting)
        self.assertEqual(len(counting.calls), 2)                          # staging + after publication
        counting.calls.clear()
        self.install(DATA, force=True, runner=counting)
        self.assertEqual(len(counting.calls), 2)

    def test_runtime_that_fails_to_start_in_use_is_diagnosed_and_not_retried(self):
        self.install(DATA)
        counting = Runner()
        manager = self.mgr(serving(DATA), counting)
        exe = manager.ensure_runtime()
        manager._remember_start_failure(exe, 0xC0000135)
        with self.assertRaises(LocalModelError) as ctx:
            manager.ensure_runtime()
        self.assertIn("Visual C++", str(ctx.exception))
        self.assertEqual(counting.calls, [])
        manager.reset_runtime_failure()
        self.assertEqual(manager.ensure_runtime(), exe)

    def test_ordinary_exit_codes_do_not_condemn_the_runtime(self):
        self.install(DATA)
        manager = self.mgr()
        exe = manager.ensure_runtime()
        manager._remember_start_failure(exe, 1)               # e.g. the model did not fit in memory
        self.assertEqual(manager.ensure_runtime(), exe)

    def test_forced_repair_clears_a_remembered_failure(self):
        self.install(DATA)
        manager = self.mgr(serving(DATA))
        exe = manager.ensure_runtime()
        manager._remember_start_failure(exe, 0xC000007B)
        manager.ensure_runtime(force=True)
        self.assertEqual(manager._broken_runtimes, {})

    def test_status_report_for_a_valid_runtime(self):
        self.install(DATA)
        report = self.mgr().runtime_status()
        self.assertEqual(report[TAG]["state"], "valid")
        self.assertEqual(report[TAG]["problems"], [])
        self.assertEqual(report[TAG]["origin"], "install")

    def test_local_legacy_helper_names_are_gone(self):
        for name in ("_marker_matches", "_marker_value", "_write_marker"):
            self.assertFalse(hasattr(lm.LocalModelManager, name), name)

    def test_archive_digest_and_pe_verification_are_still_enforced(self):
        wrong = lm.RuntimeBuild(TAG, self.build.url, "0" * 64, "t")
        with patch.object(lm, "RUNTIME_BUILDS", (wrong,)):
            with self.assertRaises(LocalModelError):
                self.manager(serving(DATA), self.runner).ensure_runtime()
        self.assertFalse(self.target.exists())
