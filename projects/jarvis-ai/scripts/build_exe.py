"""Build and test JarvisAI.exe from a separate Windows build environment."""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BUILD_VERSIONS = ((3, 12), (3, 13), (3, 14))
PYTHON_PROBE = """
import platform, sys, sysconfig

if (sys.platform == 'win32' and platform.python_implementation() == 'CPython'
        and sys.version_info[:2] in ((3, 12), (3, 13), (3, 14))
        and sysconfig.get_platform() == 'win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED')):
    print(sys.executable)
else:
    sys.exit(1)
"""
DEPENDENCY_PROBE = """
import PyInstaller, PySide6.QtWidgets, numpy, psutil, sounddevice, vosk, rapidfuzz
import win32api, comtypes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

key = Ed25519PrivateKey.generate()
key.public_key().verify(key.sign(b'jarvisai'), b'jarvisai')
"""


def run(*args: str) -> None:
    subprocess.run(args, cwd=ROOT, check=True)


def compatible_python(command: list[str]) -> str | None:
    try:
        result = subprocess.run([*command, "-X", "utf8", "-c", PYTHON_PROBE], cwd=ROOT,
                                capture_output=True, text=True, encoding="utf-8", errors="replace",
                                check=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    executable = result.stdout.strip()
    return executable if executable and Path(executable).is_file() else None


def find_base_python() -> str | None:
    launcher = shutil.which("py.exe")
    for version in BUILD_VERSIONS:
        major, minor = version
        if sys.version_info[:2] == version and not sysconfig.get_config_var("Py_GIL_DISABLED"):
            if executable := compatible_python([sys.executable]):
                return executable
        if launcher and (executable := compatible_python([launcher, f"-{major}.{minor}"])):
            return executable
        for variable, subdir in (("LOCALAPPDATA", "Programs/Python"), ("ProgramFiles", "")):
            if directory := os.environ.get(variable):
                path = Path(directory) / subdir / f"Python{major}{minor}" / "python.exe"
                if path.is_file() and (executable := compatible_python([str(path)])):
                    return executable
    return None


def build_python() -> str:
    environment = ROOT / ".venv-build"
    interpreter = environment / "Scripts" / "python.exe"
    if not interpreter.is_file():
        base = find_base_python()
        if not base:
            raise RuntimeError("Для сборки установи обычный Python 3.12 x64. "
                               "Команда: winget install --exact --id Python.Python.3.12")
        print(f"Создаю отдельное окружение сборки: {environment}", flush=True)
        run(base, "-m", "venv", str(environment))
    python = compatible_python([str(interpreter)])
    if not python:
        raise RuntimeError(f"Окружение сборки не запускается: {environment}. "
                           "Переименуй эту папку и повтори сборку.")
    try:
        subprocess.run([python, "-c", DEPENDENCY_PROBE], cwd=ROOT, capture_output=True, check=True)
    except subprocess.CalledProcessError:
        print("Устанавливаю зависимости в окружение сборки…", flush=True)
        run(python, "-m", "pip", "install", "-r", "requirements.txt", "pyinstaller>=6.12")
        run(python, "-c", DEPENDENCY_PROBE)
    return python


def find_inno_setup() -> str | None:
    if compiler := shutil.which("ISCC.exe"):
        return compiler
    for variable, subdir in (("ProgramFiles(x86)", ""), ("ProgramFiles", ""), ("LOCALAPPDATA", "Programs")):
        if directory := os.environ.get(variable):
            compiler = Path(directory) / subdir / "Inno Setup 6" / "ISCC.exe"
            if compiler.is_file():
                return str(compiler)
    return None


def verify_launch(exe: Path) -> None:
    log = ROOT / "build" / "launch-smoke.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    print("Проверяю запуск собранного EXE…", flush=True)
    with log.open("wb") as output:
        try:
            subprocess.run([str(exe), "--smoke-test"], cwd=exe.parent, stdout=output,
                           stderr=subprocess.STDOUT, timeout=120, check=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"Собранный EXE не прошёл проверку запуска. Журнал: {log}") from exc
    if b"JARVISAI_SMOKE_OK" not in log.read_bytes():
        raise RuntimeError(f"EXE не подтвердил открытие окна. Журнал: {log}")


def build_portable(python: str) -> Path:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    destination = dist / "JarvisAI.exe"
    with TemporaryDirectory(prefix="jarvisai-build-", dir=dist) as directory:
        staging = Path(directory)
        run(python, "-m", "PyInstaller", "--clean", "--noconfirm", "--distpath",
            str(staging), "installer/JarvisAI.spec")
        exe = staging / destination.name
        if not exe.is_file() or set(staging.iterdir()) != {exe}:
            raise RuntimeError("Ожидался один JarvisAI.exe в каталоге сборки.")
        verify_launch(exe)
        exe.replace(destination)
    return destination


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--installer", action="store_true", help="also build the installer with Inno Setup 6")
    cli.add_argument("--iscc", help="path to ISCC.exe")
    args = cli.parse_args()
    if sys.platform != "win32":
        cli.exit(1, "Сборку JarvisAI.exe нужно запускать в Windows.\n")
    compiler = (args.iscc or find_inno_setup()) if args.installer else None
    if args.installer and not compiler:
        cli.exit(1, "Установи Inno Setup 6 или передай путь к ISCC.exe через --iscc.\n")
    try:
        python = build_python()
        run(python, "scripts/fetch_vosk_models.py", "--dest", "build-assets/vosk")
        if compiler is None:
            exe = build_portable(python)
            print(f"Приложение: {exe}")
        else:
            run(python, "-m", "PyInstaller", "--clean", "--noconfirm", "installer/JarvisAI.spec", "--", "--onedir")
            app = ROOT / "dist" / "JarvisAI"
            run(python, "scripts/check_test_package.py", str(app))
            exe = app / "JarvisAI.exe"
            verify_launch(exe)
            print(f"Приложение: {exe}")
            sys.path.insert(0, str(ROOT / "src"))
            from jarvisai import __version__

            run(compiler, f"/DJarvisVersion={__version__}", "installer/JarvisAI.iss")
            setup = ROOT / "dist" / "installer" / f"JarvisAI-Setup-{__version__}.exe"
            with setup.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            print(f"Установщик: {setup}\nSHA-256: {digest}")
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.stderr.write(f"Сборка не завершилась. {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
