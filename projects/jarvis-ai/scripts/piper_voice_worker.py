"""JSON-line client for Piper's local Python environment; loads one voice for the session."""
from __future__ import annotations

import json
import sys
import wave


def main() -> int:
    from piper import PiperVoice, SynthesisConfig

    voice = PiperVoice.load(sys.argv[1])
    for line in sys.stdin:
        try:
            request = json.loads(line)
            config = SynthesisConfig(length_scale=1.0 / request["rate"])
            with wave.open(request["path"], "wb") as wav:
                voice.synthesize_wav(request["text"], wav, syn_config=config)
            print(json.dumps({"ok": True}), flush=True)
        except (ValueError, TypeError, OSError, KeyError, RuntimeError) as exc:
            print(json.dumps({"ok": False, "error": type(exc).__name__}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
