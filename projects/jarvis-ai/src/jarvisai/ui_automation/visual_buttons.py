"""Application-independent handling of graphic buttons without an accessible name.

Some interfaces (for example a round "power" icon) expose no label to UI
Automation. Instead of hard-coded coordinates, JarvisAI uses a *user-confirmed
binding*: the user hovers the button once and JarvisAI stores

* the semantic action name ("Отключить"),
* the application (process name) and window class it belongs to,
* the button rectangle **relative to the window** (works after resizing,
  scaling or moving to another monitor as long as the layout is proportional),
* a perceptual hash (dHash) of the button picture.

Before every click the picture is located again and compared with the stored
hash; a missing or ambiguous match means *no click*. After the click the
window must visibly change (or an expected text must appear) - otherwise the
result is "unconfirmed", never silent success. Nothing here is specific to one
application, and no screenshot ever leaves the computer.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import time

import numpy as np

log = logging.getLogger(__name__)

HASH_SIZE = 16
PATCH_SIZE = 12
MIN_CORRELATION = 0.80          # normalised cross-correlation of the 16x16 picture patches
AMBIGUITY_MARGIN = 0.05         # a second distinct place this close to the best score is ambiguous
MIN_CONTRAST_RATIO = 0.4        # flat areas never match: candidate contrast vs the bound picture
SEARCH_MARGIN = 0.08            # fraction of the window searched around the stored position
CHANGE_THRESHOLD = 2.0          # mean absolute grey difference (0..255) that counts as "window changed"
MAX_BINDINGS = 200


def normalize_label(label: str) -> str:
    return re.sub(r"\s+", " ", str(label).casefold().replace("ё", "е")).strip(' "«».')


def to_gray(rgb: bytes, size: tuple[int, int]) -> np.ndarray:
    width, height = size
    array = np.frombuffer(rgb, dtype=np.uint8).reshape(height, width, 3).astype(np.float32)
    return array[:, :, 0] * 0.299 + array[:, :, 1] * 0.587 + array[:, :, 2] * 0.114


def _resample(gray: np.ndarray, rows: int, cols: int) -> np.ndarray:
    """Area-average resampling to rows x cols (small inputs are enlarged first)."""
    height, width = gray.shape
    if height < rows or width < cols:
        gray = gray.repeat(-(-rows // height), axis=0).repeat(-(-cols // width), axis=1)
        height, width = gray.shape
    row_edges = np.linspace(0, height, rows + 1).astype(int)
    col_edges = np.linspace(0, width, cols + 1).astype(int)
    summed = np.add.reduceat(np.add.reduceat(gray, row_edges[:-1], axis=0), col_edges[:-1], axis=1)
    counts = np.outer(np.diff(row_edges), np.diff(col_edges)).astype(np.float32)
    return (summed / counts).astype(np.float32)


def _blur(array: np.ndarray) -> np.ndarray:
    padded = np.pad(array, 1, mode="edge")
    return sum(padded[dy:dy + array.shape[0], dx:dx + array.shape[1]] for dy in range(3) for dx in range(3)) / 9


def patch_of_crop(crop: np.ndarray) -> np.ndarray:
    """12x12 smoothed picture patch: tolerant to ~2 px misalignment and anti-aliasing."""
    return _blur(_resample(crop, PATCH_SIZE, PATCH_SIZE))


def dhash(gray: np.ndarray) -> int:
    """256-bit difference hash; robust to scaling, brightness and small anti-aliasing changes."""
    small = _resample(gray, HASH_SIZE, HASH_SIZE + 1)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return value


def hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


@dataclass(frozen=True)
class ButtonBinding:
    label: str
    app_key: str                 # lower-case process name, e.g. "happ.exe"
    window_class: str
    rect: tuple[float, float, float, float]   # left, top, right, bottom in 0..1 of the window
    signature: str               # hex dHash (informational / quick check)
    patch: str = ""              # hex of the 16x16 grey patch used for correlation matching
    expect_text: str = ""        # optional text that must be visible after the click
    created: float = 0.0

    @property
    def hash_value(self) -> int:
        return int(self.signature, 16)


class BindingStore:
    """JSON file with user-approved bindings; corrupt files are kept as .bak and never crash."""

    def __init__(self, path: Path | None = None) -> None:
        if path is None:
            from jarvisai.settings.paths import app_data_dir
            path = app_data_dir() / "ui_bindings.json"
        self.path = Path(path)

    def _load(self) -> list[ButtonBinding]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            items = []
            for row in raw.get("bindings", []):
                rect = tuple(float(x) for x in row["rect"])
                if len(rect) != 4 or not all(0.0 <= x <= 1.0 for x in rect):
                    continue
                patch = str(row.get("patch", ""))
                if len(patch) != PATCH_SIZE * PATCH_SIZE * 2 or not re.fullmatch(r"[0-9a-f]+", patch):
                    continue                  # legacy/invalid entries are ignored, never guessed
                items.append(ButtonBinding(normalize_label(row["label"]), str(row["app_key"]).casefold(),
                                           str(row.get("window_class", "")), rect, str(row["signature"]), patch,
                                           str(row.get("expect_text", "")), float(row.get("created", 0))))
            return items
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            try:
                os.replace(self.path, self.path.with_suffix(".bak"))
            except OSError:
                pass
            return []

    def _save(self, items: list[ButtonBinding]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump({"version": 1, "bindings": [asdict(item) for item in items]}, stream,
                      ensure_ascii=False, indent=2)
        os.replace(temporary, self.path)

    def all(self) -> list[ButtonBinding]:
        return self._load()

    def add(self, binding: ButtonBinding) -> None:
        """Replaces a binding with the same label/application/window class."""
        items = [b for b in self._load() if (b.label, b.app_key, b.window_class)
                 != (binding.label, binding.app_key, binding.window_class)]
        if len(items) >= MAX_BINDINGS:
            raise ValueError("Достигнут лимит привязок кнопок.")
        items.append(binding)
        self._save(items)

    def remove(self, label: str, app_key: str) -> int:
        items = self._load()
        kept = [b for b in items if not (b.label == normalize_label(label) and b.app_key == app_key.casefold())]
        if len(kept) != len(items):
            self._save(kept)
        return len(items) - len(kept)

    def find(self, label: str, app_key: str, window_class: str = "") -> list[ButtonBinding]:
        wanted = normalize_label(label)
        return [b for b in self._load() if b.label == wanted and b.app_key == app_key.casefold()
                and (not b.window_class or not window_class or b.window_class == window_class)]


def make_binding(label: str, app_key: str, window_class: str, gray: np.ndarray,
                 rect_px: tuple[int, int, int, int], expect_text: str = "") -> ButtonBinding:
    """Create a binding from a window grey image and the button rectangle in pixels."""
    height, width = gray.shape
    left, top, right, bottom = rect_px
    left, top = max(0, left), max(0, top)
    right, bottom = min(width, right), min(height, bottom)
    if right - left < 8 or bottom - top < 8:
        raise ValueError("Область кнопки слишком мала.")
    if (right - left) * (bottom - top) > 0.4 * width * height:
        raise ValueError("Область слишком велика для кнопки: наведи курсор точно на кнопку.")
    crop = gray[top:bottom, left:right]
    signature = format(dhash(crop), "064x")
    patch = np.clip(patch_of_crop(crop), 0, 255).astype(np.uint8).tobytes().hex()
    return ButtonBinding(normalize_label(label), app_key.casefold(), window_class,
                         (left / width, top / height, right / width, bottom / height), signature, patch,
                         expect_text.strip(), time.time())


@dataclass(frozen=True)
class Match:
    status: str                  # found | not_found | ambiguous
    center: tuple[int, int] = (0, 0)   # pixels inside the window image
    distance: int = 0


def _patch_of(binding: ButtonBinding) -> np.ndarray:
    return np.frombuffer(bytes.fromhex(binding.patch), dtype=np.uint8).reshape(PATCH_SIZE, PATCH_SIZE).astype(np.float32)


def _correlation(candidate: np.ndarray, reference: np.ndarray, reference_std: float) -> float:
    centred = candidate - candidate.mean()
    std = float(centred.std())
    if std < max(2.0, MIN_CONTRAST_RATIO * reference_std):
        return -1.0                                   # flat or featureless: cannot be the button
    ref = reference - reference.mean()
    return float((centred * ref).mean() / (std * float(ref.std()) + 1e-6))


def _look_alike_elsewhere(gray: np.ndarray, box_w: int, box_h: int, reference: np.ndarray,
                         reference_std: float, best: float, best_left: int, best_top: int) -> bool:
    """Vectorised scan of the whole window at button scale (button box ~ one 12x12 patch)."""
    from numpy.lib.stride_tricks import sliding_window_view
    height, width = gray.shape
    # A 4K capture with a small button previously allocated hundreds of MB
    # when materialising every sliding 12x12 patch. Cap the global search
    # resolution; the precise local search above is not downsampled.
    rows = min(240, max(PATCH_SIZE + 1, round(height * PATCH_SIZE / box_h)))
    cols = min(240, max(PATCH_SIZE + 1, round(width * PATCH_SIZE / box_w)))
    small = _blur(_resample(gray, rows, cols))
    windows = sliding_window_view(small, (PATCH_SIZE, PATCH_SIZE)).reshape(-1, PATCH_SIZE * PATCH_SIZE)
    centred = windows - windows.mean(axis=1, keepdims=True)
    std = centred.std(axis=1)
    ref = (reference - reference.mean()).reshape(-1)
    score = (centred @ ref) / (PATCH_SIZE * PATCH_SIZE * (std * float(reference.std()) + 1e-6))
    score = np.where(std >= max(2.0, MIN_CONTRAST_RATIO * reference_std), score, -1.0)
    columns = small.shape[1] - PATCH_SIZE + 1
    # Sampling at button scale is coarser than the main search, so use a slightly lower bar.
    threshold = max(MIN_CORRELATION - 0.05, best - AMBIGUITY_MARGIN - 0.05)
    for index in np.flatnonzero(score >= threshold):
        top = int(index // columns * height / rows)
        left = int(index % columns * width / cols)
        if abs(left - best_left) >= box_w * 0.75 or abs(top - best_top) >= box_h * 0.75:
            return True
    return False


def locate(gray: np.ndarray, binding: ButtonBinding) -> Match:
    """Find the bound button picture near its stored relative position."""
    height, width = gray.shape
    rl, rt, rr, rb = binding.rect
    box_w, box_h = max(8, int((rr - rl) * width)), max(8, int((rb - rt) * height))
    reference = _patch_of(binding)
    reference_std = float(reference.std())
    scores: list[tuple[float, int, int]] = []
    stride = max(1, int(min(box_w, box_h) * 0.08))
    span_x, span_y = int(SEARCH_MARGIN * width), int(SEARCH_MARGIN * height)
    base_left, base_top = int(rl * width), int(rt * height)
    for top in range(base_top - span_y, base_top + span_y + 1, stride):
        for left in range(base_left - span_x, base_left + span_x + 1, stride):
            if left < 0 or top < 0 or left + box_w > width or top + box_h > height:
                continue
            candidate = patch_of_crop(gray[top:top + box_h, left:left + box_w])
            scores.append((_correlation(candidate, reference, reference_std), left, top))
    if not scores:
        return Match("not_found")
    scores.sort(reverse=True)
    best, best_left, best_top = scores[0]
    if best < MIN_CORRELATION:
        return Match("not_found", distance=int(max(best, 0) * 100))
    # A look-alike anywhere else in the window (not just near the stored position) makes the
    # choice ambiguous: JarvisAI would rather refuse than press the wrong one of two icons.
    if width * height <= 10_000_000 and _look_alike_elsewhere(gray, box_w, box_h, reference, reference_std,
                                                             best, best_left, best_top):
        return Match("ambiguous", distance=int(best * 100))
    return Match("found", (best_left + box_w // 2, best_top + box_h // 2), int(best * 100))



def button_region_changed(before: np.ndarray, after: np.ndarray,
                          center: tuple[int, int], box_size: tuple[int, int],
                          *, noise: float = 0.0) -> bool:
    """Detect a *local* post-click visual response instead of averaging a whole window.

    A tiny power glyph can change while >99% of the window stays identical.
    Only an area around the already verified target is considered; changes
    elsewhere (videos, timers, animations, background) are not evidence.
    The caller may supply pre-click fluctuation to reject animated buttons.
    This proves a visual UI response, not that an external operation succeeded.
    """
    if before.shape != after.shape or before.ndim != 2:
        return False
    height, width = before.shape
    cx, cy = center
    bw, bh = box_size
    if not (0 <= cx < width and 0 <= cy < height):
        return False
    # The icon itself, rather than its surrounding status text or full window.
    half_x = min(max(10, bw // 2), max(10, width // 6))
    half_y = min(max(10, bh // 2), max(10, height // 6))
    x0, x1 = max(0, cx - half_x), min(width, cx + half_x)
    y0, y1 = max(0, cy - half_y), min(height, cy + half_y)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return False
    a = _blur(before[y0:y1, x0:x1].astype(np.float32))
    b = _blur(after[y0:y1, x0:x1].astype(np.float32))
    delta = np.abs(a - b)
    # A few changing pixels may be a cursor edge; demand a meaningful area.
    return (float(delta.mean()) >= max(2.0, noise + 1.5)
            and float(np.mean(delta >= 8.0)) >= 0.045)



def structural_window_change(before: np.ndarray, after: np.ndarray) -> bool:
    """Large, stable layout transition as an alternative to a changing icon.

    Unlike ``window_changed`` (legacy coarse mean), this demands a substantial
    fraction of the window to change, ruling out small clocks and indicators.
    The caller must rule out pre-existing large animation before clicking.
    """
    if before.shape != after.shape or before.ndim != 2:
        return False
    a, b = _resample(before, 48, 48), _resample(after, 48, 48)
    delta = np.abs(a - b)
    return float(delta.mean()) >= 7.0 and float(np.mean(delta >= 15.0)) >= 0.13


def window_changed(before: np.ndarray, after: np.ndarray) -> bool:
    """Coarse visual change test on a 48x48 thumbnail (ignores sub-pixel noise)."""
    a, b = _resample(before, 48, 48), _resample(after, 48, 48)
    return float(np.abs(a - b).mean()) >= CHANGE_THRESHOLD
