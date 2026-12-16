import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jarvisai.chat.code_recognition.models import CodeLanguage as L
from jarvisai.execution import (ErrorCode, NodeBackend, PythonBackend, RuntimeRegistry, RuntimeStatus,
                                UnsupportedBackend)
from jarvisai.execution import discovery
from tests.exec_helpers import EngineCase


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        discovery.clear_probe_cache()
        self.tmp = Path(tempfile.mkdtemp(prefix="jarvis-disc-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_python_available(self):
        info = PythonBackend().discover()
        self.assertEqual(info.status, RuntimeStatus.AVAILABLE)
        self.assertTrue(info.can_execute)
        self.assertTrue(Path(info.executable).is_file())
        self.assertRegex(info.version, r"^3\.\d+\.\d+$")

    def test_python_unavailable_when_no_candidate(self):
        backend = PythonBackend()
        with mock.patch.object(PythonBackend, "_candidates", return_value=[]):
            info = backend.discover()
        self.assertEqual(info.status, RuntimeStatus.NOT_INSTALLED)
        self.assertFalse(info.can_execute)

    def test_node_available(self):
        info = NodeBackend().discover()
        if info.status is RuntimeStatus.NOT_INSTALLED:
            self.skipTest("node is not installed")
        self.assertEqual(info.status, RuntimeStatus.AVAILABLE)
        self.assertTrue(info.can_execute)
        self.assertRegex(info.version, r"^\d+\.\d+\.\d+")

    def test_node_unavailable_when_not_found(self):
        with mock.patch.object(discovery, "find_executables", return_value=[]):
            info = NodeBackend().discover()
        self.assertEqual(info.status, RuntimeStatus.NOT_INSTALLED)
        self.assertFalse(info.can_execute)
        self.assertIn("never installed", info.detail)

    def test_incorrect_executable_paths(self):
        text = self.tmp / "node"
        text.write_text("not a program", encoding="utf-8")
        cases = [str(self.tmp / "missing" / "node"), str(self.tmp), "node", "..\\node", "",
                 str(text), str(self.tmp / ".." / "node")]
        for bad in cases:
            for backend in (NodeBackend(bad), PythonBackend(bad)):
                info = backend.discover()
                self.assertEqual(info.status, RuntimeStatus.INVALID, (bad, type(backend).__name__))
                self.assertFalse(info.can_execute)

    @unittest.skipIf(os.name == "nt", "POSIX permission bits")
    def test_executable_with_wrong_output_is_not_node(self):
        fake = self.tmp / "node"
        fake.write_text("#!/bin/sh\necho hello\n", encoding="utf-8")
        fake.chmod(0o755)
        info = NodeBackend(fake).discover()
        self.assertEqual(info.status, RuntimeStatus.INVALID)
        self.assertIn("not Node.js", info.detail)

    @unittest.skipIf(os.name == "nt", "POSIX permission bits")
    def test_too_old_node_is_rejected(self):
        fake = self.tmp / "node"
        fake.write_text("#!/bin/sh\necho v10.1.0\n", encoding="utf-8")
        fake.chmod(0o755)
        info = NodeBackend(fake).discover()
        self.assertEqual(info.status, RuntimeStatus.INVALID)
        self.assertIn("too old", info.detail)

    def test_path_search_ignores_relative_and_empty_entries(self):
        exe = self.tmp / ("node.exe" if os.name == "nt" else "node")
        exe.write_text("x", encoding="utf-8")
        exe.chmod(0o755)
        sep = os.pathsep
        found = discovery.find_executables(("node",), path_env=f"{sep}.{sep}relative{sep}{self.tmp}")
        self.assertEqual(found, [exe])
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        self.assertEqual(discovery.find_executables(("node",), path_env=f".{sep}"), [])

    def test_discovery_never_installs_anything(self):
        with mock.patch("subprocess.Popen", wraps=__import__("subprocess").Popen) as popen:
            PythonBackend().discover(refresh=True)
            NodeBackend().discover(refresh=True)
        for call in popen.call_args_list:
            argv = call.args[0]
            self.assertFalse(any(w in " ".join(argv).lower() for w in ("pip", "npm", "install", "winget", "choco")))
            self.assertIs(call.kwargs.get("shell"), False)


class RegistryTests(EngineCase):
    def test_unsupported_languages_are_recognised_but_not_executable(self):
        for lang in (L.GO, L.RUST, L.POWERSHELL, L.BASH, L.TYPESCRIPT, L.CSHARP, L.C):
            info = self.engine.runtime_info(lang)
            self.assertEqual(info.status, RuntimeStatus.EXECUTION_NOT_SUPPORTED, lang)
            self.assertFalse(info.can_execute)
        for lang in (L.JSON, L.HTML, L.OTHER, L.UNKNOWN):
            self.assertEqual(self.engine.runtime_info(lang).status, RuntimeStatus.NOT_EXECUTABLE, lang)

    def test_only_python_and_javascript_have_backends(self):
        self.assertEqual(sorted(l.value for l in self.engine.registry.executable_languages()), ["javascript", "python"])

    def test_every_language_has_an_entry(self):
        self.assertEqual(set(self.engine.registry.all_info()), set(L))

    def test_registry_is_extensible(self):
        class Fake(UnsupportedBackend):
            pass
        reg = RuntimeRegistry()
        fake = Fake(L.GO)
        reg.register(fake)
        self.assertIs(reg.backend(L.GO), fake)

    def test_unsupported_language_never_executes(self):
        res = self.run_approved("package main", L.GO)
        self.assertFalse(res.started)
        self.assertEqual(res.error.code, ErrorCode.UNSUPPORTED_LANGUAGE)

    def test_missing_runtime_never_executes(self):
        engine = self.engine
        engine.registry.register(NodeBackend(None))
        with mock.patch.object(discovery, "find_executables", return_value=[]):
            engine.registry.backend(L.JAVASCRIPT).discover(refresh=True)
            res = self.run_approved("console.log(1)", L.JAVASCRIPT)
        self.assertEqual(res.error.code, ErrorCode.RUNTIME_MISSING)
        self.assertFalse(res.started)
        self.assertEqual(self.leftovers(), [])


class ValidationTests(EngineCase):
    def test_valid_python(self):
        self.assertTrue(self.engine.validate(L.PYTHON, "x = [i*i for i in range(3)]\nprint(x)").ok)

    def test_invalid_python(self):
        out = self.engine.validate(L.PYTHON, "def f(:\n  pass")
        self.assertFalse(out.ok)
        self.assertEqual(out.code, ErrorCode.INVALID_SYNTAX)
        self.assertEqual(out.line, 1)

    def test_valid_javascript(self):
        self.need(L.JAVASCRIPT)
        self.assertTrue(self.engine.validate(L.JAVASCRIPT, "const f = (a) => a * 2;\nconsole.log(f(2));").ok)

    def test_invalid_javascript(self):
        self.need(L.JAVASCRIPT)
        out = self.engine.validate(L.JAVASCRIPT, "const a = 1;\nlet = = 2;\n")
        self.assertFalse(out.ok)
        self.assertEqual(out.code, ErrorCode.INVALID_SYNTAX)
        self.assertIn("SyntaxError", out.message)
        self.assertEqual(out.line, 2)
        self.assertNotIn(str(self.tmp), out.message)

    def test_javascript_check_does_not_run_the_code(self):
        self.need(L.JAVASCRIPT)
        marker = self.tmp / "marker.txt"
        code = f"require('fs').writeFileSync({str(marker)!r}, 'ran');"
        self.assertTrue(self.engine.validate(L.JAVASCRIPT, code).ok)
        self.assertFalse(marker.exists())
        self.assertEqual(self.leftovers(), [])

    def test_empty_code(self):
        from jarvisai.execution import ApprovalError
        for code in ("", "   \n\t "):
            for lang in (L.PYTHON, L.JAVASCRIPT):
                req = self.request(code, lang)
                with self.assertRaises(ApprovalError):           # nothing to approve
                    self.engine.approvals.issue(req)
                res = self.engine.execute(req, None)
                self.assertEqual(res.error.code, ErrorCode.EMPTY_CODE)
                self.assertFalse(res.started)

    def test_oversized_code(self):
        res = self.run_approved("x = 1\n" * 6000)          # 36 000 chars
        self.assertEqual(res.error.code, ErrorCode.CODE_TOO_LARGE)
        multibyte = "# " + "я" * 29_900 + "\nprint(1)\n"      # under 30 000 chars, ~60 000 bytes: allowed
        self.assertTrue(self.run_approved(multibyte).success)
        wide = "# " + "😀" * 29_000                            # bytes > MAX_CODE_BYTES
        self.assertEqual(self.run_approved(wide).error.code, ErrorCode.CODE_TOO_LARGE)

    def test_prepare_reports_problems_without_running(self):
        prepared = self.engine.prepare(self.request("print("))
        self.assertFalse(prepared.ready)
        self.assertEqual(prepared.problems[0].code, ErrorCode.INVALID_SYNTAX)
        self.assertTrue(self.engine.prepare(self.request("print(1)")).ready)


if __name__ == "__main__":
    unittest.main()
