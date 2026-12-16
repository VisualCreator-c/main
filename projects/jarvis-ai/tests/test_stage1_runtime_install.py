"""Stage 1: installation of the built-in llama.cpp runtime (no network, no real llama-server.exe)."""
from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from jarvisai.chat import local_models as lm
from jarvisai.chat.local_models import LocalModelError, LocalModelManager, RUNTIME_BUILDS
from jarvisai.licensing.tiers import Tier
from tests.pe_fixtures import build_pe

# Production ships one pinned build; these tests exercise the installer mechanics, so they use the same
# tag without a digest (REQUIRE_PINNED_SHA256 is switched off in setUp) plus a second tag for fallback.
PRIMARY = lm.RuntimeBuild(RUNTIME_BUILDS[0].version, RUNTIME_BUILDS[0].url, "")
FALLBACK = lm._llama_cpp_cpu_build("b12000")
TEST_BUILDS = (PRIMARY, FALLBACK)


def make_zip(exe_size: int = 300_000, nested: str = "", extra: dict[str, bytes] | None = None,
             with_exe: bool = True) -> bytes:
    """A stand-in for a shared-library llama.cpp build: small exe plus companion DLLs."""
    buffer = io.BytesIO()
    prefix = f"{nested}/" if nested else ""
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if with_exe:
            archive.writestr(prefix + "llama-server.exe", build_pe(size=exe_size))
        archive.writestr(prefix + "llama.dll", build_pe(size=5000, is_dll=True))
        archive.writestr(prefix + "ggml-cpu-x64.dll", build_pe(size=5000, is_dll=True))
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


class _Response:
    def __init__(self, data: bytes, length: int | None = None) -> None:
        self._stream = io.BytesIO(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}
        self.status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        return self._stream.read(size)


class FakeNet:
    """Dispatches by build tag; behaviour per tag is a list consumed one entry per request."""

    def __init__(self, plan: dict[str, list]) -> None:
        self.plan = {key: list(value) for key, value in plan.items()}
        self.requests: list[str] = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.requests.append(url)
        for tag, steps in self.plan.items():
            if f"/{tag}/" in url:
                step = steps.pop(0) if len(steps) > 1 else steps[0]
                if isinstance(step, Exception):
                    raise step
                return step() if callable(step) else step
        raise AssertionError(f"unexpected url {url}")

    def count(self, tag: str) -> int:
        return sum(1 for url in self.requests if f"/{tag}/" in url)


def http_error(code: int) -> HTTPError:
    return HTTPError("https://example.invalid", code, "x", {}, io.BytesIO(b""))


def ok_run(args, **kwargs):
    return subprocess.CompletedProcess(args, 0, "version: 12170\n", "")


def failing_run(code: int, output: str = ""):
    def run(args, **kwargs):
        return subprocess.CompletedProcess(args, code, "", output)
    return run


class RuntimeInstallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        # Test archives are a few KB; the production minimum (10 MB) only guards real downloads.
        patcher = patch.object(lm, "MIN_RUNTIME_ARCHIVE_BYTES", 100)
        patcher.start()
        self.addCleanup(patcher.stop)
        for target, value in (("RUNTIME_BUILDS", TEST_BUILDS), ("REQUIRE_PINNED_SHA256", False)):
            extra = patch.object(lm, target, value)
            extra.start()
            self.addCleanup(extra.stop)
        self.sleeps: list[float] = []

    def manager(self, net: FakeNet, runner=ok_run) -> LocalModelManager:
        return LocalModelManager(self.root, tier=Tier.FREE, platform_name="win32", opener=net,
                                 runtime_runner=runner, sleep=self.sleeps.append)

    def test_vulkan_runtime_installs_alongside_cpu_and_survives_recovery(self):
        dll = build_pe(size=5000, is_dll=True)
        payload = make_zip(extra={"ggml-vulkan.dll": dll, "llama-server-impl.dll": dll})
        net = FakeNet({PRIMARY.version: [lambda: _Response(payload)]})
        manager = self.manager(net)
        vulkan = lm.RuntimeBuild(PRIMARY.version + "-vulkan", lm.VULKAN_BUILD.url,
                                 required_files=lm.VULKAN_BUILD.required_files)
        with patch.object(lm, "VULKAN_BUILD", vulkan):
            gpu = manager.ensure_runtime(gpu=True)
            cpu = manager.ensure_runtime()
            manager.recover_runtime()
            self.assertEqual(manager.ensure_runtime(gpu=True), gpu)
            self.assertEqual(manager.runtime_status()[vulkan.version]["state"], "valid")
        self.assertNotEqual(gpu.parent, cpu.parent)
        self.assertIn("-vulkan-", net.requests[0])
        self.assertIn("-cpu-", net.requests[1])
        self.assertEqual(len(net.requests), 2)

    def test_requested_compute_mode_is_confirmed_from_startup(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        allocation = "\nload_tensors:      Vulkan0 model buffer size = 572.25 MiB"
        cases = (
            ("cpu", "", 0, None),
            ("gpu", "load_tensors: offloaded 25/25 layers to GPU" + allocation, 999, (25, 25)),
            ("hybrid", "load_tensors: offloaded 12/25 layers to GPU" + allocation, 12, (12, 25)),
            ("gpu", "load_tensors: offloaded 25/25 layers to GPU", 999, None),
        )
        for mode, log_line, layers, offload in cases:
            with self.subTest(mode=mode):
                process = Mock(pid=173)
                process.poll.return_value = None

                def popen(command, **kwargs):
                    self.assertEqual(command[command.index("--n-gpu-layers") + 1], str(layers))
                    if mode != "cpu":
                        self.assertEqual(command[command.index("--log-verbosity") + 1], "4")
                        self.assertEqual(command[command.index("--fit") + 1], "off")
                    kwargs["stdout"].write(log_line)
                    kwargs["stdout"].flush()
                    return process

                runtime = self.root / "llama-server.exe"
                manager = LocalModelManager(self.root, platform_name="win32", popen_factory=popen,
                                            opener=lambda *_args, **_kwargs: _Response(b""))
                manager.set_compute_mode(mode)
                with patch.object(manager, "_model_is_valid", return_value=True), patch.object(
                        manager, "ensure_runtime", return_value=runtime) as install, patch(
                        "jarvisai.context_testing.gguf_meta.read_model_facts",
                        return_value=SimpleNamespace(n_layers=24)):
                    if mode == "gpu" and offload is None:
                        with self.assertRaisesRegex(LocalModelError, "подтвердить размещение"):
                            manager._start_server_locked("jarvis-nano", launch=lm.LaunchOptions())
                        process.terminate.assert_called_once()
                    else:
                        manager._start_server_locked("jarvis-nano")
                        self.assertEqual(manager.compute_runtime(), lm.ComputeRuntime(173, mode, offload))
                self.assertEqual(install.call_args.kwargs.get("gpu", False), mode != "cpu")
                manager.shutdown()
                self.assertIsNone(manager.compute_runtime())

    def test_chat_falls_back_and_keeps_the_requested_mode(self):
        from unittest.mock import Mock

        with tempfile.TemporaryDirectory() as tmp:
            manager = LocalModelManager(Path(tmp), platform_name="win32")
            manager.set_compute_mode("gpu")
            worker = Mock()

            attempts = []

            def launch(model, progress, options, *, mode="cpu"):
                attempts.append(mode)
                if mode == "gpu":
                    raise LocalModelError("no GPU allocation")
                manager._ready_compute = (worker, lm.ComputeRuntime(13, mode, (12, 25)))
                worker.poll.return_value = None
                return "http://127.0.0.1:8080"

            with patch.object(manager, "_launch_server_locked", side_effect=launch):
                self.assertEqual(manager._start_server_locked("jarvis-nano"), "http://127.0.0.1:8080")
                self.assertEqual(manager._compute_mode, "gpu")
            self.assertEqual(attempts, ["gpu", "hybrid"])
            self.assertEqual(manager.compute_runtime(), lm.ComputeRuntime(13, "hybrid", (12, 25), "gpu"))

    def test_offload_requires_layer_count_and_device_model_buffer(self):
        all_layers = "load_tensors: offloaded 25/25 layers to GPU\n"
        partial = "load_tensors: offloaded 12/25 layers to GPU\n"
        device = "load_tensors: Vulkan1 model buffer size = 601.00 MiB"
        host = "load_tensors: Vulkan_Host model buffer size = 38.00 MiB"
        empty = "load_tensors: Vulkan0 model buffer size = 0.00 MiB"
        self.assertIsNone(lm.verified_offload("gpu", all_layers + host))
        self.assertIsNone(lm.verified_offload("gpu", all_layers + device + "\n" + all_layers + host))
        self.assertIsNone(lm.verified_offload("gpu", all_layers + empty))
        self.assertIsNone(lm.verified_offload("gpu", partial + device))
        self.assertIsNone(lm.verified_offload("hybrid", all_layers + device))
        self.assertEqual(lm.verified_offload("gpu", all_layers + device), (25, 25))
        self.assertEqual(lm.verified_offload("hybrid", partial + device), (12, 25))

    def test_vulkan_allocation_error_is_classified_as_memory_failure(self):
        for log in ("vk::Device::allocateMemory: ErrorOutOfDeviceMemory", "VK_ERROR_OUT_OF_HOST_MEMORY"):
            failure = lm.classify_startup_failure(log, 1, requested_context=32_000)
            self.assertIs(failure.kind, lm.StartupFailureKind.OUT_OF_MEMORY)

    # ------------------------------------------------------------ happy paths
    def test_small_shared_build_exe_is_accepted(self):
        """Regression: the old 1 MB size gate rejected a valid llama-server.exe of a few hundred KB."""
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip(exe_size=300_000))]})
        exe = self.manager(net).ensure_runtime()
        self.assertEqual(exe.name, "llama-server.exe")
        self.assertTrue(exe.is_file())
        self.assertTrue((exe.parent / "llama.dll").is_file())

    def test_valid_9728_byte_server_exe_is_checked_by_pe_and_smoke_not_rejected_by_size_heuristic(self):
        """Regression for the user's exact 9,728-byte installer error."""
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip(exe_size=9_728))]})
        exe = self.manager(net).ensure_runtime()
        self.assertEqual(exe.stat().st_size, 9_728)
        self.assertTrue((exe.parent / lm.RUNTIME_MARKER).is_file())

    def test_small_invalid_candidate_does_not_hide_a_later_valid_candidate(self):
        """A tiny top-level helper must not block a valid server in a nested runtime directory."""
        data = make_zip(
            exe_size=1_000,
            extra={
                "bin/llama-server.exe": build_pe(size=300_000),
                "bin/llama.dll": build_pe(size=5_000, is_dll=True),
                "bin/ggml-cpu-x64.dll": build_pe(size=5_000, is_dll=True),
            },
        )
        net = FakeNet({PRIMARY.version: [lambda: _Response(data)]})
        exe = self.manager(net).ensure_runtime()
        self.assertEqual(exe.parent.name, "bin")
        self.assertEqual(exe.stat().st_size, 300_000)

    def test_invalid_large_candidate_does_not_hide_smaller_pe_valid_candidate(self):
        """PE validation is per candidate; a bad first executable does not abort the search."""
        data = make_zip(
            exe_size=300_000,
            extra={
                "bin/llama-server.exe": build_pe(size=120_000),
                "bin/llama.dll": build_pe(size=5_000, is_dll=True),
            },
        )
        # Replace the root candidate with a large but structurally invalid image.
        data_buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data), "r") as source, zipfile.ZipFile(data_buffer, "w") as target:
            for item in source.infolist():
                payload = source.read(item.filename)
                if item.filename == "llama-server.exe":
                    payload = b"NOT-A-PE" + b"x" * 300_000
                target.writestr(item.filename, payload)
        net = FakeNet({PRIMARY.version: [lambda: _Response(data_buffer.getvalue())]})
        exe = self.manager(net).ensure_runtime()
        self.assertEqual(exe.parent.name, "bin")
        self.assertEqual(exe.stat().st_size, 120_000)

    def test_smoke_failure_of_largest_candidate_falls_through_to_next_candidate(self):
        data = make_zip(
            exe_size=300_000,
            extra={
                "bin/llama-server.exe": build_pe(size=120_000),
                "bin/llama.dll": build_pe(size=5_000, is_dll=True),
            },
        )
        net = FakeNet({PRIMARY.version: [lambda: _Response(data)]})
        calls = []

        def runner(args, **kwargs):
            calls.append(str(args[0]))
            if Path(args[0]).parent.name != "bin":
                return subprocess.CompletedProcess(args, 3, "", "not the server")
            return ok_run(args, **kwargs)

        exe = self.manager(net, runner=runner).ensure_runtime()
        self.assertEqual(exe.parent.name, "bin")
        self.assertEqual(len(calls), 3)  # first candidate, alternate candidate, published-candidate verification
        self.assertTrue(Path(calls[0]).parent.name.startswith(".install-"))
        self.assertEqual(Path(calls[1]).parent.name, "bin")
        self.assertEqual(Path(calls[2]).parent.name, "bin")

    def test_all_bad_candidates_report_paths_and_sizes(self):
        data = make_zip(
            exe_size=1_000,
            extra={"bin/llama-server.exe": b"MZ" + b"x" * 100},
        )
        net = FakeNet({PRIMARY.version: [lambda: _Response(data)]})
        with self.assertRaises(LocalModelError) as ctx:
            self.manager(net).ensure_runtime()
        message = str(ctx.exception)
        self.assertIn("llama-server.exe", message)
        self.assertIn("байт", message)
        self.assertIn("install.log", message)
        log = self.manager(net).runtime_log_path()
        # The same manager path is deterministic under the temporary application data root.
        self.assertTrue(log.exists())
        content = log.read_text(encoding="utf-8")
        self.assertIn("runtime candidate rejected", content)
        self.assertIn("bin/llama-server.exe", content)

    def test_installed_runtime_is_reused_without_download(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        manager = self.manager(net)
        first = manager.ensure_runtime()
        second = manager.ensure_runtime()
        self.assertEqual(first, second)
        self.assertEqual(net.count(PRIMARY.version), 1)

    def test_nested_archive_layout_is_supported(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip(nested="build/bin"))]})
        exe = self.manager(net).ensure_runtime()
        self.assertIn("build", exe.parts)

    def test_existing_unverified_small_exe_is_adopted_without_redownload(self):
        """State left by the previous version: files present, no marker, exe below 1 MB."""
        folder = self.root / "runtime" / PRIMARY.version
        folder.mkdir(parents=True)
        (folder / "llama-server.exe").write_bytes(build_pe(size=400_000))
        net = FakeNet({PRIMARY.version: [http_error(404)]})
        exe = self.manager(net).ensure_runtime()
        self.assertEqual(exe, folder / "llama-server.exe")
        self.assertEqual(net.requests, [])
        self.assertTrue((folder / lm.RUNTIME_MARKER).is_file())

    def test_install_leaves_no_staging_or_partial_files(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        self.manager(net).ensure_runtime()
        leftovers = [p.name for p in (self.root / "runtime").iterdir()
                     if p.name.startswith(".install-") or p.name.endswith(".part")]
        self.assertEqual(leftovers, [])

    def test_install_log_is_written(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        manager = self.manager(net)
        manager.ensure_runtime()
        self.assertIn("installed", manager.runtime_log_path().read_text(encoding="utf-8"))

    # ------------------------------------------------------------ fallback / retry
    def test_missing_primary_build_falls_back_to_next_pinned_build(self):
        net = FakeNet({PRIMARY.version: [http_error(404)],
                       FALLBACK.version: [lambda: _Response(make_zip())]})
        exe = self.manager(net).ensure_runtime()
        self.assertIn(FALLBACK.version, exe.parts)
        self.assertEqual(net.count(PRIMARY.version), 1)       # 404 is not retried

    def test_all_builds_missing_reports_every_version(self):
        net = FakeNet({PRIMARY.version: [http_error(404)], FALLBACK.version: [http_error(404)]})
        with self.assertRaises(LocalModelError) as ctx:
            self.manager(net).ensure_runtime()
        self.assertIn(PRIMARY.version, str(ctx.exception))
        self.assertIn(FALLBACK.version, str(ctx.exception))

    def test_transient_network_errors_are_retried(self):
        net = FakeNet({PRIMARY.version: [URLError("reset"), http_error(503),
                                         lambda: _Response(make_zip())]})
        exe = self.manager(net).ensure_runtime()
        self.assertTrue(exe.is_file())
        self.assertEqual(net.count(PRIMARY.version), 3)
        self.assertEqual(len(self.sleeps), 2)

    def test_truncated_download_is_retried(self):
        data = make_zip()
        net = FakeNet({PRIMARY.version: [lambda: _Response(data[:-10], length=len(data)),
                                         lambda: _Response(data)]})
        exe = self.manager(net).ensure_runtime()
        self.assertTrue(exe.is_file())
        self.assertEqual(net.count(PRIMARY.version), 2)

    def test_retries_are_bounded_and_do_not_install_anything(self):
        net = FakeNet({PRIMARY.version: [URLError("offline")]})
        with self.assertRaises(LocalModelError):
            self.manager(net).ensure_runtime()
        self.assertEqual(net.count(PRIMARY.version), lm.DOWNLOAD_ATTEMPTS)
        self.assertFalse((self.root / "runtime" / PRIMARY.version).exists())

    def test_forbidden_is_not_retried_and_does_not_try_fallback(self):
        net = FakeNet({PRIMARY.version: [http_error(403)]})
        with self.assertRaises(LocalModelError) as ctx:
            self.manager(net).ensure_runtime()
        self.assertIn("403", str(ctx.exception))
        self.assertEqual(net.count(PRIMARY.version), 1)
        self.assertEqual(net.count(FALLBACK.version), 0)

    # ------------------------------------------------------------ bad archives
    def test_path_traversal_archive_is_rejected_and_leaves_nothing(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip(extra={"../evil.txt": b"x"}))]})
        with self.assertRaises(LocalModelError):
            self.manager(net).ensure_runtime()
        self.assertFalse((self.root / "runtime" / PRIMARY.version).exists())
        self.assertFalse((self.root / "evil.txt").exists())
        self.assertFalse((self.root / "runtime" / "evil.txt").exists())

    def test_archive_without_server_exe_is_rejected(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip(with_exe=False))]})
        with self.assertRaises(LocalModelError) as ctx:
            self.manager(net).ensure_runtime()
        self.assertIn("llama-server.exe", str(ctx.exception))
        self.assertFalse((self.root / "runtime" / PRIMARY.version).exists())

    def test_tiny_server_exe_is_rejected(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip(exe_size=1000))]})
        with self.assertRaises(LocalModelError):
            self.manager(net).ensure_runtime()
        self.assertFalse((self.root / "runtime" / PRIMARY.version).exists())

    def test_non_zip_payload_is_rejected(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(b"<html>" + b"x" * 200)]})
        with patch.object(lm, "RUNTIME_BUILDS", TEST_BUILDS):
            manager = self.manager(net)
            with patch.object(manager, "_download_once",
                              lambda url, dest, progress, stage, minimum: dest.write_bytes(b"<html>" + b"x" * 50)):
                with self.assertRaises(LocalModelError) as ctx:
                    manager.ensure_runtime()
        self.assertIn("ZIP", str(ctx.exception))

    def test_pinned_sha256_mismatch_is_rejected(self):
        build = lm.RuntimeBuild(PRIMARY.version, PRIMARY.url, "0" * 64)
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        with patch.object(lm, "RUNTIME_BUILDS", (build,)):
            with self.assertRaises(LocalModelError) as ctx:
                self.manager(net).ensure_runtime()
        self.assertIn("Контрольная сумма", str(ctx.exception))
        self.assertFalse((self.root / "runtime" / PRIMARY.version).exists())

    # ------------------------------------------------------------ smoke test / diagnostics
    def test_missing_dll_exit_code_explains_vc_redistributable_and_keeps_files(self):
        """Stage 1 v2: a failed smoke test is never published, but the verified archive is kept,
        so after the user installs the redistributable no new download is needed."""
        data = make_zip()
        import hashlib
        build = lm.RuntimeBuild(PRIMARY.version, PRIMARY.url, hashlib.sha256(data).hexdigest())
        net = FakeNet({PRIMARY.version: [lambda: _Response(data)]})
        manager = self.manager(net, runner=failing_run(0xC0000135))
        with patch.object(lm, "RUNTIME_BUILDS", (build,)):
            with self.assertRaises(LocalModelError) as ctx:
                manager.ensure_runtime()
            self.assertIn("Visual C++", str(ctx.exception))
            folder = self.root / "runtime" / PRIMARY.version
            self.assertFalse(folder.exists())                       # nothing unverified was published
            manager._runtime_runner = ok_run
            self.assertTrue(manager.ensure_runtime().is_file())
            self.assertEqual(net.count(PRIMARY.version), 1)         # archive reused, not downloaded again
            self.assertTrue((folder / lm.RUNTIME_MARKER).is_file())

    def test_signed_negative_exit_code_is_recognised(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        manager = self.manager(net, runner=failing_run(-1073741515))     # 0xC0000135 as signed int
        with self.assertRaises(LocalModelError) as ctx:
            manager.ensure_runtime()
        self.assertIn("Visual C++", str(ctx.exception))

    def test_other_exit_code_is_reported_with_output(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        manager = self.manager(net, runner=failing_run(3, "illegal instruction"))
        with self.assertRaises(LocalModelError) as ctx:
            manager.ensure_runtime()
        self.assertIn("illegal instruction", str(ctx.exception))

    def test_verify_timeout_is_reported(self):
        def hang(args, **kwargs):
            raise subprocess.TimeoutExpired(args, 30)
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        with self.assertRaises(LocalModelError) as ctx:
            self.manager(net, runner=hang).ensure_runtime()
        self.assertIn("антивирус", str(ctx.exception))

    def test_exe_removed_by_antivirus_after_extraction_is_diagnosed(self):
        real_replace = lm.os.replace

        def replace_then_quarantine(src, dst):
            real_replace(src, dst)
            for exe in Path(dst).rglob("llama-server.exe"):
                exe.unlink()
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        with patch.object(lm.os, "replace", replace_then_quarantine):
            with self.assertRaises(LocalModelError) as ctx:
                self.manager(net).ensure_runtime()
        self.assertIn("антивирус", str(ctx.exception))
        self.assertIn("install.log", str(ctx.exception))

    def test_broken_old_folder_is_replaced_by_clean_install(self):
        folder = self.root / "runtime" / PRIMARY.version
        folder.mkdir(parents=True)
        (folder / "garbage.txt").write_text("old", encoding="utf-8")
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        exe = self.manager(net).ensure_runtime()
        self.assertTrue(exe.is_file())
        self.assertFalse((folder / "garbage.txt").exists())

    # ------------------------------------------------------------ platform / concurrency
    def test_non_windows_platform_is_refused_without_network(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        manager = LocalModelManager(self.root, tier=Tier.FREE, platform_name="linux", opener=net)
        with self.assertRaises(LocalModelError):
            manager.ensure_runtime()
        self.assertEqual(net.requests, [])

    def test_concurrent_callers_download_once(self):
        gate = threading.Event()

        def slow():
            gate.wait(2)
            return _Response(make_zip())
        net = FakeNet({PRIMARY.version: [slow]})
        manager = self.manager(net)
        results: list[Path] = []
        threads = [threading.Thread(target=lambda: results.append(manager.ensure_runtime())) for _ in range(3)]
        for thread in threads:
            thread.start()
        gate.set()
        for thread in threads:
            thread.join(10)
        self.assertEqual(len(results), 3)
        self.assertEqual(net.count(PRIMARY.version), 1)

    def test_progress_reports_runtime_stage(self):
        net = FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]})
        events: list[tuple[str, int, int]] = []
        self.manager(net).ensure_runtime(lambda stage, done, total: events.append((stage, done, total)))
        self.assertTrue(events)
        self.assertEqual({stage for stage, _, _ in events}, {"runtime"})
        self.assertEqual(events[-1][1], events[-1][2])

    def test_server_log_is_not_inside_replaceable_build_folder(self):
        manager = self.manager(FakeNet({PRIMARY.version: [lambda: _Response(make_zip())]}))
        exe = manager.ensure_runtime()

        # Starting a server needs a real model; only the log location contract is checked here.
        self.assertEqual(manager.runtimes_dir / "server.log", self.root / "runtime" / "server.log")
        self.assertNotIn(exe.parent, (manager.runtimes_dir / "server.log").parents)


if __name__ == "__main__":
    unittest.main()
