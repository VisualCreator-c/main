"""Pinned companion weights for built-in models with image input."""
from dataclasses import dataclass
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener


@dataclass(frozen=True)
class Projector:
    url: str
    sha256: str
    minimum_bytes: int


PROJECTORS = {
    "jarvis-nano": Projector(
        "https://huggingface.co/unsloth/Qwen3.5-0.8B-GGUF/resolve/"
        "e524882462b3f2a9fe83be967c654c4322abb2f6/mmproj-F16.gguf",
        "56e4c6cfe73b0c82e3e82bc518d7591997e61d81f723fc41a586f4fa69ea2453",
        204_000_000,
    ),
    "jarvis-pro": Projector(
        "https://huggingface.co/unsloth/gemma-3-4b-it-GGUF/resolve/"
        "db0db94573d846679b9d24ba8a9c6b79af094a43/mmproj-BF16.gguf",
        "afb3947b2f87ddd0cd8c9371d5337a30bac1b56d279d2778837797c738b6e7cc",
        850_000_000,
    ),
}

MAX_ENCODED_IMAGE_BYTES = 2 * 1024 * 1024
IMAGE_CONTEXT_RESERVE = 1536
MAX_IMAGES_PER_MESSAGE = 10
BATCH_IMAGE_EDGE = 320
BATCH_IMAGE_CONTEXT_RESERVE = 336


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def direct_local_opener():
    # A system proxy or an HTTP redirect must never receive an attached image.
    return build_opener(ProxyHandler({}), _NoRedirect()).open
