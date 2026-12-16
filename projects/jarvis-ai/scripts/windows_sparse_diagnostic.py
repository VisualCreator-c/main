"""Safe Windows sparse-file diagnostic (touches only its own temporary directory).

Run:  python scripts\\windows_sparse_diagnostic.py [--size-gib 2]

Steps: create an empty temp file -> check volume support -> FSCTL_SET_SPARSE -> verify the sparse attribute ->
ONLY THEN extend to the logical size (SetEndOfFile, no zero-filling) -> report logical vs physical size.
If any step fails the file is never extended; the temp directory is always deleted in ``finally``.
Exit code: 0 = sparse works, 1 = failed safely (nothing large allocated), 2 = not Windows.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

import importlib.util  # noqa: E402

# Load the stdlib-only helper by path: no project package, hermetic test guard or user data is imported.
_spec = importlib.util.spec_from_file_location(
    "sparse_file", Path(__file__).resolve().parents[1] / "tests" / "sparse_file.py")
sf = importlib.util.module_from_spec(_spec)
sys.modules["sparse_file"] = sf
_spec.loader.exec_module(sf)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--size-gib", type=float, default=2.0)
    ns = ap.parse_args(argv)
    size = int(ns.size_gib * 1024 ** 3)
    if sys.platform != "win32":
        print("This diagnostic is for Windows/NTFS; on this platform nothing was created.")
        return 2
    api = sf.WinApi()
    tmpdir = tempfile.mkdtemp(prefix="jarvis-sparse-diag-")
    path = Path(tmpdir) / "probe.bin"
    handle = None
    try:
        print(f"temp dir            : {tmpdir}")
        handle = api.create(path)
        print("1. empty file       : created")
        supported = api.volume_supports_sparse(path)
        print(f"2. volume sparse    : {'supported' if supported else 'NOT supported'}")
        if not supported:
            return 1
        api.set_sparse(handle)
        print("3. FSCTL_SET_SPARSE : OK")
        flagged = api.is_sparse(path)
        print(f"4. sparse attribute : {'SET' if flagged else 'NOT SET'}")
        if not flagged:
            print("   -> refusing to extend the file.")
            return 1
        api.set_size(handle, size)
        api.close(handle)
        handle = None
        logical = os.stat(path).st_size
        physical = api.allocated(path)
        print(f"5. logical size     : {logical} bytes ({logical / 1024 ** 3:.2f} GiB)")
        print(f"6. physical on disk : {physical} bytes ({physical / 1024 ** 2:.3f} MiB)")
        ok = logical == size and physical < sf.MAX_ALLOCATED
        print("RESULT: " + ("PASS - sparse file works" if ok else "FAIL - file is not sparse"))
        return 0 if ok else 1
    except Exception as exc:  # noqa: BLE001 - report and exit safely
        print(f"FAILED safely: {exc}")
        return 1
    finally:
        if handle is not None:
            try:
                api.close(handle)
            except Exception:  # noqa: BLE001
                pass
        try:
            path.unlink()
        except OSError:
            pass
        try:
            os.rmdir(tmpdir)
        except OSError:
            pass
        print("temp file deleted")


if __name__ == "__main__":
    sys.exit(main())
