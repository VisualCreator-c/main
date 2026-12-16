#!/usr/bin/env python3
"""Show / change / verify the build channel (src/jarvisai/build_flags.py).

    python scripts/build_channel.py status
    python scripts/build_channel.py set production      # before building a public release
    python scripts/build_channel.py set development
    python scripts/build_channel.py check-release       # exit code 1 unless the tree is release-safe
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

FLAGS = Path(__file__).resolve().parents[1] / "src" / "jarvisai" / "build_flags.py"
PUBLIC_KEYS = Path(__file__).resolve().parents[1] / "src" / "jarvisai" / "licensing" / "public_keys"
PATTERN = re.compile(r'^BUILD_CHANNEL\s*=\s*"(development|production)"\s*$', re.MULTILINE)


def read_channel(path: Path = FLAGS) -> str | None:
    m = PATTERN.search(path.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def set_channel(channel: str, path: Path = FLAGS) -> None:
    if channel not in ("development", "production"):
        raise ValueError("channel must be 'development' or 'production'")
    text = path.read_text(encoding="utf-8")
    if not PATTERN.search(text):
        raise RuntimeError("BUILD_CHANNEL assignment not found in build_flags.py")
    path.write_text(PATTERN.sub(f'BUILD_CHANNEL = "{channel}"', text, count=1), encoding="utf-8")


def check_release(path: Path = FLAGS) -> list[str]:
    channel = read_channel(path)
    return [] if channel == "production" else [f"BUILD_CHANNEL is {channel!r}; a release build requires 'production'"]


def dev_key_problems(keys_dir: Path = PUBLIC_KEYS) -> list[str]:
    """Development public keys must not ship in a release (the runtime ignores them in production,
    but a release tree should not carry them at all)."""
    import json
    problems = []
    for f in sorted(keys_dir.glob("*.pub.json")):
        try:
            purpose = json.loads(f.read_text(encoding="utf-8")).get("purpose", "production")
        except (OSError, ValueError):
            purpose = "unreadable"
        if purpose != "production":
            problems.append(f"{f.name}: {purpose!r} public key present; remove it from the release tree")
    for f in sorted(keys_dir.glob("*.pem")) + sorted(keys_dir.glob("*.private*")):
        problems.append(f"{f.name}: private key material in the release tree")
    return problems


def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "status"
    if cmd == "status":
        print(read_channel())
        return 0
    if cmd == "set" and len(argv) == 3:
        set_channel(argv[2])
        print(f"BUILD_CHANNEL = {read_channel()}")
        return 0
    if cmd == "check-release":
        problems = check_release() + dev_key_problems()
        for p in problems:
            print("RELEASE CHECK FAILED:", p)
        if not problems:
            print("release check OK: BUILD_CHANNEL = production, no development keys")
        return 1 if problems else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
