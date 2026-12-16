"""Maintainer tool: compute the SHA-256 of an official llama.cpp Windows CPU runtime asset.

    python scripts/pin_runtime_digest.py b12116 [--expect <sha256 from the upstream attestation>]

The archive is fetched from the official HTTPS release URL only. The printed digest is a
MAINTAINER-COMPUTED digest. It becomes an "upstream-published" pin only when it equals the digest
listed in the upstream GitHub build-provenance attestation for that release (pass it with --expect,
or verify the file with `gh attestation verify --owner ggml-org <file>`). Nothing is written
to the project: copy the printed line into RUNTIME_BUILDS by hand and record the source.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from urllib.request import Request, urlopen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("tag", help="llama.cpp release tag, e.g. b12116")
    parser.add_argument("--expect", help="digest published upstream (attestation) to compare against")
    args = parser.parse_args()
    if not re.fullmatch(r"b\d{3,6}", args.tag):
        print("tag must look like b12116", file=sys.stderr)
        return 2
    url = (f"https://github.com/ggml-org/llama.cpp/releases/download/{args.tag}/"
           f"llama-{args.tag}-bin-win-cpu-x64.zip")
    digest, total = hashlib.sha256(), 0
    with urlopen(Request(url, headers={"User-Agent": "JarvisAI-maintainer"}), timeout=60) as response:
        for block in iter(lambda: response.read(1024 * 1024), b""):
            digest.update(block)
            total += len(block)
    value = digest.hexdigest()
    print(f"url:    {url}\nbytes:  {total}\nsha256: {value}")
    if args.expect:
        if value != args.expect.lower():
            print("MISMATCH with the expected upstream digest - do NOT pin this build", file=sys.stderr)
            return 1
        print("matches the expected upstream digest")
    else:
        print("note: maintainer-computed only; compare with the upstream attestation before calling it upstream-published")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
