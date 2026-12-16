"""Regression tests: context between file-macro lines and safe archive/file operations."""
from __future__ import annotations

import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import tarfile
import unittest
import zipfile

from jarvisai.agent.core import JarvisCore
from jarvisai.core.types import Risk
from jarvisai.fileops import safe
from jarvisai.licensing.tiers import Tier
from jarvisai.security.policy import Channel
from jarvisai.tools.builtin import register_builtin
from jarvisai.tools.registry import ToolRegistry
from jarvisai.workflows.service import WorkflowService
from jarvisai.workflows.store import WorkflowStore

MACRO = [
    "найди самый новый по дате архив в загрузки",
    'примерное его название "JarvisAI Stage"',
    "распакуй этот архив в загрузках",
    "скопируй распакованный каталог",
    "вставь его в документы",
]


def make_zip(path: Path, members: dict[str, bytes], mtime: float | None = None) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, data in members.items():
            bundle.writestr(name, data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


class FileMacroTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.downloads = self.home / "Downloads"
        self.documents = self.home / "Documents"
        self.downloads.mkdir()
        self.documents.mkdir()
        registry = ToolRegistry()
        register_builtin(registry, home=self.home, working_directory=self.home)
        self.core = JarvisCore(registry, lambda _: Channel.UI)
        store = WorkflowStore(self.home / "automations.db")
        self.addCleanup(store.close)
        self.service = WorkflowService(store, lambda: Tier.MAX, self.core)
        self.core.workflows = self.service
        self.wanted = make_zip(self.downloads / "JarvisAI_Stage_6_6D_Fix.zip",
                               {"JarvisAI/run.txt": b"hello", "JarvisAI/src/a.py": b"print(1)"}, mtime=1_700_000_000)
        # A NEWER, unrelated archive: the approximate name must refine the same search.
        make_zip(self.downloads / "holiday_photos.zip", {"x.txt": b"x"}, mtime=1_700_005_000)

    def test_user_macro_runs_as_one_chain(self):
        ident = self.service.save("", "Создание джарвиса", MACRO, kind="macro")
        reply = self.service.run(ident)
        self.assertTrue(reply.ok, reply.message)
        self.assertEqual((self.documents / "JarvisAI" / "run.txt").read_bytes(), b"hello")
        self.assertTrue((self.downloads / "JarvisAI_Stage_6_6D_Fix" / "JarvisAI").is_dir())

    def test_refinement_is_not_an_independent_command(self):
        program = self.service.program(MACRO, "macro")
        tools = [item.step.tool for item in program]
        self.assertEqual(tools, ["files.find_recent", "workflow.refine_find", "files.extract_archive",
                                 "files.stage", "files.paste"])
        self.assertEqual(program[0].step.args["name_hint"], "JarvisAI Stage")

    def test_references_without_antecedent_are_compile_errors(self):
        for lines in (['примерное название "x"'], ["распакуй этот архив в загрузках"],
                      ["скопируй распакованный каталог"], ["вставь его в документы"]):
            with self.assertRaises(ValueError, msg=lines):
                self.service.program(lines, "macro")

    def test_start_from_middle_does_not_guess_previous_results(self):
        ident = self.service.save("", "Цепочка", MACRO, kind="macro")
        reply = self.service.run(ident, start_line=3)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.error_code, "context_missing")
        self.assertFalse((self.downloads / "JarvisAI_Stage_6_6D_Fix").exists())

    def test_existing_destination_is_never_overwritten(self):
        (self.documents / "JarvisAI").mkdir()
        (self.documents / "JarvisAI" / "mine.txt").write_text("keep", encoding="utf-8")
        ident = self.service.save("", "Цепочка", MACRO, kind="macro")
        reply = self.service.run(ident)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.error_code, "conflict")
        self.assertEqual((self.documents / "JarvisAI" / "mine.txt").read_text(encoding="utf-8"), "keep")

    def test_same_second_candidates_are_ambiguous(self):
        make_zip(self.downloads / "JarvisAI_Stage_other.zip", {"a": b"a"}, mtime=1_700_000_000)
        ident = self.service.save("", "Цепочка", MACRO, kind="macro")
        reply = self.service.run(ident)
        self.assertFalse(reply.ok)
        self.assertEqual(reply.error_code, "ambiguous")

    def test_risk_of_drive_root_and_system_folders(self):
        spec = self.core.registry.get("files.paste")
        self.assertEqual(spec.effective_risk({"source": "x", "destination": "documents", "mode": "copy"}), Risk.SAFE)
        self.assertEqual(spec.effective_risk({"source": "x", "destination": "C:\\", "mode": "copy"}), Risk.CONFIRM)
        self.assertEqual(spec.effective_risk({"source": "x", "destination": "documents", "mode": "move"}), Risk.CONFIRM)


class SafeArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"
        self.out.mkdir()

    def assert_refused(self, members, code="unsafe_archive"):
        archive = make_zip(self.root / "bad.zip", members)
        with self.assertRaises(safe.FileOpError) as caught:
            safe.extract_archive(archive, self.out)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(list(self.out.iterdir()), [], "partial output must be removed")
        self.assertFalse((self.root / "evil.txt").exists())
        archive.unlink()

    def test_zip_slip_variants_are_refused(self):
        for name in ("../evil.txt", "a/../../evil.txt", "..\\evil.txt", "/etc/evil", "C:\\evil.txt",
                     "C:/evil.txt", "\\\\server\\share\\x", "a/b:stream", "a/CON", "a/nul.txt", "a/b. ",
                     "a/x*y"):
            with self.subTest(name=name):
                self.assert_refused({"ok.txt": b"1", name: b"x"})

    def test_symlink_member_is_refused(self):
        archive = self.root / "link.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = 0o120777 << 16
            bundle.writestr(info, "/etc/passwd")
        with self.assertRaises(safe.FileOpError) as caught:
            safe.extract_archive(archive, self.out)
        self.assertEqual(caught.exception.code, "unsafe_archive")

    def test_case_insensitive_duplicates_are_refused(self):
        archive = self.root / "dup.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("A.txt", b"1")
            bundle.writestr("a.TXT", b"2")
        with self.assertRaises(safe.FileOpError):
            safe.extract_archive(archive, self.out)

    def test_compression_bomb_is_refused(self):
        archive = self.root / "bomb.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("zeros.bin", b"\0" * (40 * 1024 * 1024))
        with self.assertRaises(safe.FileOpError) as caught:
            safe.extract_archive(archive, self.out)
        self.assertEqual(caught.exception.code, "unsafe_archive")

    def test_extraction_never_reuses_existing_folder(self):
        archive = make_zip(self.root / "pack.zip", {"d/f.txt": b"new"})
        (self.out / "pack").mkdir()
        (self.out / "pack" / "old.txt").write_text("old", encoding="utf-8")
        result = safe.extract_archive(archive, self.out)
        self.assertEqual(result.container.name, "pack (2)")
        self.assertEqual((self.out / "pack" / "old.txt").read_text(encoding="utf-8"), "old")

    def test_single_top_directory_is_the_content_dir(self):
        archive = make_zip(self.root / "pack.zip", {"Proj/a.txt": b"1", "Proj/b/c.txt": b"2"})
        result = safe.extract_archive(archive, self.out)
        self.assertEqual(result.content_dir.name, "Proj")
        archive = make_zip(self.root / "flat.zip", {"a.txt": b"1", "b.txt": b"2"})
        self.assertEqual(safe.extract_archive(archive, self.out).content_dir.name, "flat")

    def test_tar_traversal_and_links_are_refused(self):
        archive = self.root / "bad.tar"
        with tarfile.open(archive, "w") as bundle:
            data = io.BytesIO(b"x")
            info = tarfile.TarInfo("../evil.txt")
            info.size = 1
            bundle.addfile(info, data)
        with self.assertRaises(safe.FileOpError):
            safe.extract_archive(archive, self.out)
        self.assertFalse((self.root / "evil.txt").exists())

    def test_unsupported_and_missing_archives(self):
        rar = self.root / "x.rar"
        rar.write_bytes(b"Rar!")
        with self.assertRaises(safe.FileOpError) as caught:
            safe.extract_archive(rar, self.out)
        self.assertEqual(caught.exception.code, "not_supported")
        with self.assertRaises(safe.FileOpError):
            safe.extract_archive(self.root / "nope.zip", self.out)

    def test_extracted_executables_are_not_run(self):
        # Extraction only writes bytes; nothing is launched (no process API is touched).
        archive = make_zip(self.root / "app.zip", {"setup.exe": b"MZ"})
        result = safe.extract_archive(archive, self.out)
        self.assertEqual((result.container / "setup.exe").read_bytes(), b"MZ")


class DestinationPolicyTests(unittest.TestCase):
    roots = ["C:\\Windows", "C:\\Program Files", "C:\\Program Files (x86)", "C:\\ProgramData"]

    def verdict(self, path, home="C:\\Users\\Me"):
        return safe.destination_policy(path, home=home, system_roots=self.roots).verdict

    def test_policy(self):
        self.assertEqual(self.verdict("C:\\"), "confirm")
        self.assertEqual(self.verdict("c:\\windows\\system32"), "deny")
        self.assertEqual(self.verdict("C:\\Program Files\\App"), "deny")
        self.assertEqual(self.verdict("C:\\PROGRAMDATA"), "deny")
        self.assertEqual(self.verdict("C:\\Users\\Me\\Documents"), "allow")
        self.assertEqual(self.verdict("C:\\Users\\Me2\\Documents"), "confirm")
        self.assertEqual(self.verdict("D:\\Projects"), "confirm")
        self.assertEqual(self.verdict("C:\\Windows\\..\\Users\\Me"), "allow")
        self.assertEqual(self.verdict("\\\\?\\C:\\x"), "deny")
        self.assertEqual(self.verdict(""), "deny")


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "src" / "sub").mkdir(parents=True)
        (self.root / "src" / "sub" / "f.txt").write_text("data", encoding="utf-8")
        (self.root / "dst").mkdir()

    def test_copy_and_move_without_overwrite(self):
        created = safe.transfer(self.root / "src", self.root / "dst", mode="copy")
        self.assertEqual((created / "sub" / "f.txt").read_text(encoding="utf-8"), "data")
        with self.assertRaises(safe.FileOpError) as caught:
            safe.transfer(self.root / "src", self.root / "dst", mode="copy")
        self.assertEqual(caught.exception.code, "conflict")
        moved = safe.transfer(created, self.root / "dst", mode="move", new_name="moved")
        self.assertTrue((moved / "sub" / "f.txt").exists())
        self.assertFalse(created.exists())

    def test_cannot_copy_directory_into_itself(self):
        with self.assertRaises(safe.FileOpError):
            safe.transfer(self.root / "src", self.root / "src" / "sub")

    @unittest.skipUnless(hasattr(os, "symlink") and os.name != "nt", "needs POSIX symlinks")
    def test_symlinks_in_tree_are_refused(self):
        os.symlink("/etc", self.root / "src" / "link")
        with self.assertRaises(safe.FileOpError) as caught:
            safe.transfer(self.root / "src", self.root / "dst")
        self.assertEqual(caught.exception.code, "unsafe_path")
        self.assertEqual(list((self.root / "dst").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
