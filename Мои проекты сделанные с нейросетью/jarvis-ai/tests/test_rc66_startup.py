"""Regressions for the launch check and startup diagnostics."""
from __future__ import annotations

import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from jarvisai import startup
from jarvisai.ipc import protocol

BUILD_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "build_exe.py"
SPEC = importlib.util.spec_from_file_location("jarvisai_build_exe", BUILD_SCRIPT)
assert SPEC is not None and SPEC.loader is not None
build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build)


class WindowsBuildValidationTests(TestCase):
    def test_portable_build_publishes_only_after_launching_single_exe(self):
        with TemporaryDirectory() as folder, mock.patch.object(build, "ROOT", Path(folder)):
            dist = Path(folder) / "dist"
            dist.mkdir()
            destination = dist / "JarvisAI.exe"
            destination.write_bytes(b"previous")

            def package(*args):
                self.assertEqual(args[-1], "installer/JarvisAI.spec")
                staging = Path(args[args.index("--distpath") + 1])
                (staging / destination.name).write_bytes(b"new")

            def smoke(exe):
                self.assertEqual(list(exe.parent.iterdir()), [exe])
                self.assertEqual(exe.read_bytes(), b"new")
                self.assertEqual(destination.read_bytes(), b"previous")

            with mock.patch.object(build, "run", side_effect=package):
                with mock.patch.object(build, "verify_launch", side_effect=RuntimeError("startup failed")):
                    with self.assertRaisesRegex(RuntimeError, "startup failed"):
                        build.build_portable("python")
                self.assertEqual(destination.read_bytes(), b"previous")
                with mock.patch.object(build, "verify_launch", side_effect=smoke) as verify:
                    self.assertEqual(build.build_portable("python"), destination)
                    verify.assert_called_once()
            self.assertEqual(list(dist.iterdir()), [destination])
            self.assertEqual(destination.read_bytes(), b"new")

    def test_exe_must_report_an_open_window_and_exit_successfully(self):
        with TemporaryDirectory() as folder, mock.patch.object(build, "ROOT", Path(folder)):
            exe = Path(folder) / "dist" / "JarvisAI" / "JarvisAI.exe"
            exe.parent.mkdir(parents=True)
            exe.touch()

            def launch(args, **options):
                self.assertEqual(args, [str(exe), "--smoke-test"])
                self.assertEqual(options["cwd"], exe.parent)
                options["stdout"].write(b"JARVISAI_SMOKE_OK\n")

            with mock.patch.object(build.subprocess, "run", side_effect=launch):
                build.verify_launch(exe)
            with mock.patch.object(build.subprocess, "run"):
                with self.assertRaisesRegex(RuntimeError, "не подтвердил открытие окна"):
                    build.verify_launch(exe)
            with mock.patch.object(build.subprocess, "run",
                                   side_effect=subprocess.CalledProcessError(1, [str(exe)])):
                with self.assertRaisesRegex(RuntimeError, "launch-smoke.log"):
                    build.verify_launch(exe)

    def test_dependencies_install_in_separate_windows_environment(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            target = str(root / ".venv-build" / "Scripts" / "python.exe")
            base = r"C:\Python312\python.exe"
            with (mock.patch.object(build, "ROOT", root),
                  mock.patch.object(build, "find_base_python", return_value=base),
                  mock.patch.object(build, "compatible_python", return_value=target),
                  mock.patch.object(build.subprocess, "run", side_effect=subprocess.CalledProcessError(1, [target])),
                  mock.patch.object(build, "run") as run):
                self.assertEqual(build.build_python(), target)
            self.assertEqual(run.call_args_list[0].args, (base, "-m", "venv", str(root / ".venv-build")))
            self.assertEqual(run.call_args_list[1].args[:5], (target, "-m", "pip", "install", "-r"))
            self.assertEqual(run.call_args_list[2].args[:2], (target, "-c"))


class StartupTests(TestCase):
    def test_frozen_worker_smoke_requires_both_bundled_languages(self):
        def run_worker(command, **options):
            self.assertEqual(command, [sys.executable, "--worker", "voice"])
            self.assertEqual(options["input"], b"")
            self.assertNotIn("JARVISAI_VOICE_FAKE", options["env"])
            self.assertNotIn("JARVISAI_VOSK_MODELS", options["env"])
            return subprocess.CompletedProcess(command, 0, stdout=reply)

        with (mock.patch.object(sys, "frozen", True, create=True),
              mock.patch.dict("os.environ", JARVISAI_VOICE_FAKE="1", JARVISAI_VOSK_MODELS="other"),
              mock.patch.object(startup.subprocess, "run", side_effect=run_worker),
              mock.patch.object(sys, "stdout", io.StringIO()) as output):
            reply = protocol.Message(protocol.WORKER_READY, {"stt_languages": ["ru"]}).encode()
            with self.assertRaisesRegex(RuntimeError, "моделей Vosk"):
                startup._check_voice_worker()
            reply = protocol.Message(protocol.WORKER_READY, {"stt_languages": ["ru", "en"]}).encode()
            startup._check_voice_worker()
            self.assertEqual(output.getvalue(), "JARVISAI_WORKER_OK\n")

    def test_smoke_runs_in_temp_data_dir_and_restores_original_path(self):
        used = []

        def run_app(argv, *, smoke_test):
            self.assertTrue(smoke_test)
            self.assertEqual(argv, ["JarvisAI.exe"])
            directory = Path(os.environ["JARVISAI_HOME"])
            self.assertTrue(directory.is_dir())
            used.append(directory)
            return 0

        with (mock.patch.object(sys, "argv", ["JarvisAI.exe", "--smoke-test"]),
              mock.patch.dict(os.environ, {"JARVISAI_HOME": "original"}),
              mock.patch("jarvisai.app.main", side_effect=run_app)):
            self.assertEqual(startup.launch(), 0)
            self.assertEqual(os.environ["JARVISAI_HOME"], "original")
            self.assertFalse(used[0].exists())

    def test_packaged_startup_records_actual_exception(self):
        with (TemporaryDirectory() as folder, mock.patch.object(sys, "argv", ["JarvisAI.exe"]),
              mock.patch.object(sys, "frozen", True, create=True),
              mock.patch.object(sys, "platform", "linux"), mock.patch.object(sys, "stderr", io.StringIO()),
              mock.patch.dict(os.environ, {"JARVISAI_HOME": folder}),
              mock.patch("jarvisai.app.main", side_effect=ImportError("example Qt import failure"))):
            self.assertEqual(startup.launch(), 1)
            log = (Path(folder) / "startup-error.log").read_text(encoding="utf-8")
            self.assertIn("ImportError: example Qt import failure", log)
            self.assertIn("example Qt import failure", sys.stderr.getvalue())
