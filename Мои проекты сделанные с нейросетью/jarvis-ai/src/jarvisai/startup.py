"""Application entry point and early diagnostics for the packaged Windows executable."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from traceback import format_exc


def _show_startup_error() -> None:
    from jarvisai.settings.paths import app_data_dir

    diagnostic = format_exc()
    log: Path | None = None
    try:
        target = app_data_dir() / "startup-error.log"
        target.write_text(diagnostic, encoding="utf-8")
        log = target
    except OSError:
        pass
    if sys.stderr is not None:
        try:
            sys.stderr.write(diagnostic)
        except (OSError, ValueError):
            pass
    if sys.platform == "win32":
        import ctypes

        message = "JarvisAI не удалось запустить."
        if log is not None:
            message += f"\nПодробности записаны в файл:\n{log}"
        ctypes.windll.user32.MessageBoxW(None, message, "JarvisAI", 0x10)


def launch() -> int:
    if sys.argv[1:] == ["--smoke-test"]:
        from jarvisai.app import main

        with TemporaryDirectory(prefix="jarvisai-smoke-", ignore_cleanup_errors=True) as directory:
            previous = os.environ.get("JARVISAI_HOME")
            os.environ["JARVISAI_HOME"] = directory
            try:
                if getattr(sys, "frozen", False):
                    _check_voice_worker()
                return main([sys.argv[0]], smoke_test=True)
            finally:
                if previous is None:
                    os.environ.pop("JARVISAI_HOME", None)
                else:
                    os.environ["JARVISAI_HOME"] = previous
    try:
        from jarvisai.app import main

        return main()
    except Exception:
        if not getattr(sys, "frozen", False):
            raise
        _show_startup_error()
        return 1


def _check_voice_worker() -> None:
    from jarvisai.ipc import protocol
    from jarvisai.voice.client import worker_command

    env = os.environ.copy()
    env.pop("JARVISAI_VOICE_FAKE", None)
    env.pop("JARVISAI_VOSK_MODELS", None)
    result = subprocess.run(
        worker_command(), input=b"", stdout=subprocess.PIPE, env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30, check=True,
    )
    for line in result.stdout.splitlines():
        message = protocol.decode(line)
        if message.type == protocol.WORKER_READY and {"ru", "en"}.issubset(
            message.payload.get("stt_languages", ())
        ):
            print("JARVISAI_WORKER_OK", flush=True)
            return
    raise RuntimeError("Голосовой модуль не подтвердил наличие встроенных моделей Vosk для RU и EN.")
