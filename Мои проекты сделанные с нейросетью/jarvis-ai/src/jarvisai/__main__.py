import multiprocessing
import sys

multiprocessing.freeze_support()

if sys.argv[1:2] == ["--setup-voices"]:
    import runpy
    from jarvisai.settings.paths import resource_path
    del sys.argv[1]
    runpy.run_path(str(resource_path("scripts/setup_neural_voices.py")), run_name="__main__")
    raise SystemExit(0)

if "--worker" in sys.argv:                                  # рабочие процессы: без Qt и главного окна
    idx = sys.argv.index("--worker")
    name = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else ""
    if name == "voice":
        from jarvisai.voice.worker import main as _worker_main
        raise SystemExit(_worker_main(sys.argv))
    sys.stderr.write(f"unknown worker: {name}\n")
    raise SystemExit(2)

from jarvisai.startup import launch

raise SystemExit(launch())
