"""Read-only OCR fallback for custom-drawn Windows application windows.

Capture is strictly local and limited to a *foreground* target window. Screen
pixels are never logged, saved or transmitted. Unknown/ambiguous recognition
is reported as UNKNOWN, never as a guessed absence or successful connection.

Stage 6.6D stability changes:
* language list parsing is tolerant of CRLF/LF/CR, BOM, padding and bad bytes;
* the tessdata directory (TESSDATA_PREFIX) is resolved and passed explicitly;
* the TSV output mode no longer depends solely on ``configs/tsv`` existing;
* absence of a label can be established as FALSE only through *reliable*
  evidence (see ``observe_visible_text``); otherwise the answer is UNKNOWN.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
import difflib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from jarvisai.vision.tristate import Tri

REQUIRED_LANGUAGES = ("eng", "rus")
TSV_CONFIG_LINE = "tessedit_create_tsv 1"
# Absence is inferred only after two separately captured, legible screenshots.
# Multiple transformations of a single screenshot are NOT independent reads.
ABSENCE_MIN_STRONG_WORDS = 3
ABSENCE_MIN_QUALIFIED_PASSES = 2
STRONG_CONFIDENCE = 60.0
# Covers a full 3840x2160 desktop app without unbounded 8K allocations.
MAX_OCR_WINDOW_PIXELS = 10_000_000
MIN_CONFIDENCE = 35.0


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).casefold()).strip()


# --------------------------------------------------------------------------- engine discovery
def _engine() -> str | None:
    """Find portable, system and user-installed Tesseract (PATH is optional)."""
    from jarvisai.settings.paths import app_data_dir, resource_path
    app_root = resource_path(".")
    candidates: list[Path] = []
    if os.environ.get("JARVIS_OCR_EXE"):
        candidates.append(Path(os.path.expandvars(os.environ["JARVIS_OCR_EXE"])).expanduser())
    candidates += [
        app_data_dir() / "runtime" / "tesseract" / "tesseract.exe",
        app_root / "runtime" / "tesseract" / "tesseract.exe",
        app_root / "tools" / "tesseract" / "tesseract.exe",
        Path(getattr(sys, "_MEIPASS", app_root)) / "runtime" / "tesseract" / "tesseract.exe",
        Path(sys.executable).parent / "tesseract" / "tesseract.exe",
    ]
    if sys.platform == "win32":
        # The official/UB-Mannheim Windows installers typically DO NOT add the
        # program to PATH. This was the reason a correctly installed engine was
        # wrongly reported as unavailable by the old implementation.
        for variable in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(variable)
            if base:
                candidates += [Path(base) / "Tesseract-OCR" / "tesseract.exe",
                               Path(base) / "Programs" / "Tesseract-OCR" / "tesseract.exe"]
        candidates.append(Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return shutil.which("tesseract")


# --------------------------------------------------------------------------- tessdata / languages
def managed_tessdata_dir() -> Path | None:
    """Per-user tessdata folder managed by JarvisAI (created by ocr_setup)."""
    try:
        from jarvisai.settings.paths import app_data_dir
        return app_data_dir() / "ocr" / "tessdata"
    except Exception:  # noqa: BLE001 - OCR discovery must never break the application
        return None


def _tessdata_with_languages(folder: Path) -> tuple[Path, tuple[str, ...]] | None:
    """Accept either the tessdata folder itself or its parent (older layouts)."""
    for base in (folder, folder / "tessdata"):
        try:
            names = {item.name[:-len(".traineddata")].casefold()
                     for item in base.iterdir() if item.name.casefold().endswith(".traineddata")}
        except OSError:
            continue
        found = tuple(lang for lang in REQUIRED_LANGUAGES if lang in names)
        if names:
            return base, found
    return None


def tessdata_candidates(executable: str | None) -> list[Path]:
    """Ordered places where language data may live (first match wins ties)."""
    result: list[Path] = []
    if os.environ.get("TESSDATA_PREFIX"):
        result.append(Path(os.path.expandvars(os.environ["TESSDATA_PREFIX"])).expanduser())
    managed = managed_tessdata_dir()
    if managed is not None:
        result.append(managed)
    if executable:
        result.append(Path(executable).resolve().parent / "tessdata")
        default = engine_default_tessdata(executable)
        if default is not None:
            result.append(default)
    unique: list[Path] = []
    for item in result:
        if item not in unique:
            unique.append(item)
    return unique


_DEFAULT_DIR_CACHE: dict[str, Path | None] = {}


def engine_default_tessdata(executable: str | None) -> Path | None:
    """The tessdata folder Tesseract itself reports in its ``--list-langs`` header."""
    if not executable:
        return None
    if executable in _DEFAULT_DIR_CACHE:
        return _DEFAULT_DIR_CACHE[executable]
    found: Path | None = None
    try:
        result = subprocess.run([executable, "--list-langs"], capture_output=True, timeout=5.0,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
        text = ((result.stdout or b"") + b"\n" + (result.stderr or b"")).decode("utf-8", "replace")
        match = re.search(r'languages in "([^"\r\n]+)"', text)
        if match:
            found = Path(match[1].strip().rstrip("/\\") or match[1])
    except (OSError, subprocess.TimeoutExpired, AttributeError, TypeError):
        found = None
    _DEFAULT_DIR_CACHE[executable] = found
    return found


def resolve_tessdata(executable: str | None) -> Path | None:
    """Choose the folder that provides the most required languages.

    Falls back to the folder the engine itself reports when no explicit
    candidate holds any language data.
    """
    # An explicit TESSDATA_PREFIX is an instruction, not a hint. Respect it
    # even if another system installation contains more languages; otherwise
    # OCR silently uses the wrong model set and a repair appears ineffective.
    explicit = os.environ.get("TESSDATA_PREFIX", "").strip()
    if explicit:
        configured = Path(os.path.expandvars(explicit)).expanduser()
        selected = _tessdata_with_languages(configured)
        if selected is not None:
            return selected[0]
        # An explicitly selected but empty/missing folder must be reported as
        # needing repair, not silently shadowed by a system installation.
        return configured / "tessdata" if (configured / "tessdata").is_dir() else configured
    best: tuple[int, Path] | None = None
    for candidate in tessdata_candidates(executable):
        info = _tessdata_with_languages(candidate)
        if info is None:
            continue
        folder, langs = info
        if best is None or len(langs) > best[0]:
            best = (len(langs), folder)
    if best is not None:
        return best[1]
    default = engine_default_tessdata(executable)
    if default is not None and default.is_dir():
        return default
    return None


def tsv_config_status(tessdata: Path | None) -> str:
    """'ok' | 'missing' | 'invalid' for ``<tessdata>/configs/tsv``."""
    if tessdata is None:
        return "missing"
    path = Path(tessdata) / "configs" / "tsv"
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "invalid"
    pattern = re.compile(r"^\s*tessedit_create_tsv\s*(?:=|\s)\s*1\s*$", re.M)
    return "ok" if pattern.search(text.replace("\ufeff", "")) else "invalid"


def _tess_env(executable: str | None) -> dict[str, str] | None:
    folder = resolve_tessdata(executable)
    if folder is None:
        return None
    env = dict(os.environ)
    env["TESSDATA_PREFIX"] = str(folder)
    return env


def parse_installed_languages(output: bytes | str, wanted: tuple[str, ...] = REQUIRED_LANGUAGES) -> tuple[str, ...]:
    """Extract the wanted language codes from ``tesseract --list-langs`` output.

    Handles Windows (CRLF), Unix (LF) and old-Mac (CR) line endings, a UTF-8
    BOM, surrounding whitespace, mixed case and undecodable bytes.
    """
    if isinstance(output, (bytes, bytearray)):
        text = bytes(output).decode("utf-8", "replace")
    else:
        text = str(output)
    text = text.replace("\ufeff", "").replace("\x00", "")
    present = {line.strip().casefold() for line in text.splitlines()}
    return tuple(lang for lang in wanted if lang in present)


def _installed_languages(executable: str) -> tuple[str, ...]:
    """Probe the actual traineddata available; no assumption about rus+eng."""
    try:
        result = subprocess.run(
            [executable, "--list-langs"], capture_output=True, timeout=5.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False,
            env=_tess_env(executable),
        )
        if result.returncode:
            return ()
        return parse_installed_languages((result.stdout or b"") + b"\n" + (result.stderr or b""))
    except (OSError, subprocess.TimeoutExpired):
        return ()


def ocr_status() -> dict[str, object]:
    """Lightweight self-diagnostics; never captures an image or logs its text."""
    executable = _engine()
    if not executable:
        return {"available": False, "reason": "not_installed", "languages": ()}
    languages = _installed_languages(executable)
    tessdata = resolve_tessdata(executable)
    return {"available": bool(languages), "reason": "ok" if languages else "language_data_missing",
            "engine": executable, "languages": languages,
            "tessdata": str(tessdata) if tessdata else "", "tsv_config": tsv_config_status(tessdata)}


# --------------------------------------------------------------------------- recognition
class OcrLines(list):
    """List of recognised lines that also remembers how healthy the read was."""

    strong_words: int = 0
    total_words: int = 0


def _tsv_arguments(executable: str) -> list[str]:
    """Use the packaged ``tsv`` config when valid, else request TSV explicitly.

    A missing ``configs/tsv`` made Tesseract succeed but return zero words;
    ``-c tessedit_create_tsv=1`` produces the same output without that file.
    """
    if tsv_config_status(resolve_tessdata(executable)) == "ok":
        return ["tsv"]
    return ["-c", "tessedit_create_tsv=1"]


def parse_tsv(raw: bytes | str, *, min_confidence: float = MIN_CONFIDENCE) -> OcrLines:
    """Parse Tesseract TSV output into lines (quotes are plain characters)."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    text = text.replace("\ufeff", "")
    groups: dict[tuple[str, ...], list[str]] = {}
    strong = total = 0
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in reader:
        word = (row.get("text") or "").strip()
        try:
            confidence = float(row.get("conf", "-1"))
        except (ValueError, TypeError):
            continue
        if word and confidence >= min_confidence:
            key = tuple(row.get(field, "") or "" for field in ("block_num", "par_num", "line_num"))
            groups.setdefault(key, []).append(word)
            total += 1
            if confidence >= STRONG_CONFIDENCE:
                strong += 1
    lines = OcrLines(" ".join(words) for words in groups.values())
    lines.strong_words, lines.total_words = strong, total
    return lines


def _read_text(png: bytes, *, timeout_s: float = 7.0,
               languages: tuple[str, ...] | None = None, psm: int = 11,
               min_confidence: float = MIN_CONFIDENCE) -> OcrLines | None:
    executable = _engine()
    if not executable:
        return None
    if languages is None:
        languages = _installed_languages(executable)
    if not languages:
        return None
    try:
        # PSM 11 handles short, scattered labels in custom-drawn windows.
        process = subprocess.run(
            [executable, "stdin", "stdout", "-l", "+".join(languages),
             "--psm", str(psm), *_tsv_arguments(executable)], input=png, capture_output=True,
            timeout=timeout_s, check=False, env=_tess_env(executable),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if process.returncode or len(process.stdout) > 2_000_000:
            return None
        return parse_tsv(process.stdout, min_confidence=min_confidence)
    except (OSError, subprocess.TimeoutExpired, ValueError, csv.Error):
        return None


# --------------------------------------------------------------------------- status words
# Generic *opposite* status words, not app-specific recognition rules. Their
# presence can disprove the sought state; absence of the target by itself can't.
_OPPOSITES = {
    "connected": ("disconnected", "not connected", "notconnected"),
    "disconnected": ("connected",),
    "online": ("offline",),
    "offline": ("online",),
    "enabled": ("disabled",),
    "disabled": ("enabled",),
    "on": ("off",),
    "off": ("on",),
    "подключено": ("отключено", "не подключено", "неподключено"),
    "подключен": ("отключен", "не подключен", "неподключен"),
    "отключено": ("подключено",),
    "отключен": ("подключен",),
    "включено": ("выключено",),
    "выключено": ("включено",),
}
_NEGATION = re.compile(r"(?:^|\s)(?:not|не|нет|без)\s*$")


def _word_pattern(phrase: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", re.I)


def _status_evidence(lines: list[str], target: str) -> tuple[bool, bool]:
    """Return (positive_seen, opposite_seen) for the target phrase."""
    wanted = _norm(target)
    if not wanted:
        return False, False
    pattern = _word_pattern(wanted)
    negatives = [_word_pattern(item) for item in _OPPOSITES.get(wanted, ())]
    positive = opposite = False
    for line in lines:
        text = _norm(line)
        for match in pattern.finditer(text):
            # 'NOT CONNECTED' is not a positive 'CONNECTED' marker.
            if _NEGATION.search(text[:match.start()]):
                opposite = True
            else:
                positive = True
        if any(rx.search(text) for rx in negatives):
            opposite = True
    return positive, opposite


def _contains_status(lines: list[str], target: str) -> bool | None:
    """Positive match or explicit counter-evidence; never guess from OCR misses.

    Conflicting evidence (the label and its opposite both visible) is UNKNOWN.
    """
    positive, opposite = _status_evidence(lines, target)
    if positive and opposite:
        return None
    if positive:
        return True
    return False if opposite else None


def _near_miss(lines: list[str], target: str) -> bool:
    """True when OCR produced something close to the target but not the target.

    Such a partial read (e.g. 'CONNECTEO') must never become a confirmed absence.
    """
    wanted = _norm(target)
    if len(wanted) < 3:
        return False
    size = max(1, len(wanted.split()))
    for line in lines:
        tokens = _norm(line).split()
        for start in range(0, max(1, len(tokens) - size + 1)):
            chunk = " ".join(tokens[start:start + size])
            if chunk and chunk != wanted and difflib.SequenceMatcher(None, chunk, wanted).ratio() >= 0.8:
                if not any(_word_pattern(opp).search(chunk) for opp in _OPPOSITES.get(wanted, ())):
                    return True
    return False


# --------------------------------------------------------------------------- image preprocessing
def _upscale_rgb(pixels: bytes, size: tuple[int, int], *, factor: int = 2) -> bytes | None:
    """Upscale tiny UI labels using existing NumPy dependency; no Pillow needed."""
    width, height = size
    if width * height * factor * factor > 6_000_000:
        return None
    try:
        import numpy as np
        from mss.tools import to_png
        rgb = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3)
        scaled = rgb.repeat(factor, axis=0).repeat(factor, axis=1)
        return to_png(scaled.tobytes(), (width * factor, height * factor))
    except (ImportError, ValueError, MemoryError):
        return None


def _invert_rgb(pixels: bytes, size: tuple[int, int]) -> bytes | None:
    """Invert colours: light text on a dark theme is read more reliably as dark on light."""
    width, height = size
    if width * height * 2 > 6_000_000:
        return None
    try:
        import numpy as np
        from mss.tools import to_png
        rgb = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3)
        # Upscale as well: tiny inverted labels are otherwise below Tesseract's sweet spot.
        inverted = (255 - rgb).repeat(2, axis=0).repeat(2, axis=1)
        return to_png(inverted.tobytes(), (width * 2, height * 2))
    except (ImportError, ValueError, MemoryError):
        return None


def _regional_pngs(pixels: bytes, size: tuple[int, int]):
    """Yield two overlapping window halves for generic, in-memory OCR fallback.

    Small labels can disappear when Tesseract segments a dense full-window
    screenshot. Splitting *the same captured window* into overlapping regions
    improves text detection without using app-specific coordinates. These
    regions provide evidence of a label, but never count as independent screen
    captures when proving its *absence*.
    """
    width, height = size
    if width < 280 or height < 100 or width * height > MAX_OCR_WINDOW_PIXELS:
        return
    try:
        import numpy as np
        from mss.tools import to_png
        rgb = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3)
        overlap = max(12, width // 10)
        halves = ((max(0, width // 2 - overlap), width),
                  (0, min(width, width // 2 + overlap)))
        for x0, x1 in halves:
            part = rgb[:, x0:x1, :]
            scale = 2 if (x1 - x0) * height * 4 <= 6_000_000 else 1
            if scale == 2:
                part = part.repeat(2, axis=0).repeat(2, axis=1)
            cropped = np.ascontiguousarray(part)
            yield to_png(cropped.tobytes(), ((x1 - x0) * scale, height * scale))
    except (ImportError, ValueError, MemoryError):
        return


def _window_bounds(hwnd: int, win32gui) -> tuple[int, int, int, int]:
    """Visible window rectangle in physical pixels (DWM frame without shadow).

    The legacy rectangle includes ~7 px of invisible resize border on Windows
    10/11, which also shifts crops on monitors with non-100% scaling.
    """
    try:
        import ctypes
        from ctypes import wintypes
        rect = wintypes.RECT()
        # DWMWA_EXTENDED_FRAME_BOUNDS = 9
        if ctypes.windll.dwmapi.DwmGetWindowAttribute(
                wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)) == 0:
            if rect.right > rect.left and rect.bottom > rect.top:
                return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError, ValueError, ImportError):
        pass
    return win32gui.GetWindowRect(hwnd)


def _ensure_dpi_awareness() -> None:
    """Best effort: coordinates and screenshots must use the same physical pixels."""
    try:
        import ctypes
        # PER_MONITOR_AWARE_V2; harmless failure when Qt/the process already set it.
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError, ValueError, ImportError):
        pass


# --------------------------------------------------------------------------- observation
@dataclass(frozen=True)
class TextObservation:
    state: Tri
    source: str = "ocr"
    reason: str = ""          # machine-readable: positive / opposite_state / reliable_absence / ...
    detail: str = ""          # short human-readable diagnosis (never includes screen text)


def _unknown(reason: str, detail: str = "") -> TextObservation:
    return TextObservation(Tri.UNKNOWN, "ocr", reason, detail)


def observe_visible_text(hwnd: int, target: str) -> TextObservation:
    """Read the foreground window without turning a failed OCR read into FALSE.

    Explicit positive/opposite evidence may decide a status after evaluating all
    preprocessing variants of the *same* capture for contradictions. Inferred
    absence is weaker: it needs legible text from TWO separately acquired
    screenshots (not three transforms of one screenshot). The strict setting
    disables inferred absence entirely.
    """
    if sys.platform != "win32" or not hwnd:
        return _unknown("not_windows")
    engine = _engine()
    if not engine:
        return _unknown("ocr_not_installed")
    try:
        import time
        import win32gui
        from mss import mss
        from mss.tools import to_png
        foreground = win32gui.GetForegroundWindow()
        root_flag = 2  # GA_ROOT
        if win32gui.GetAncestor(foreground, root_flag) != win32gui.GetAncestor(hwnd, root_flag):
            return _unknown("window_not_foreground")
        if win32gui.IsIconic(hwnd):
            return _unknown("window_minimized")
        _ensure_dpi_awareness()
        left, top, right, bottom = _window_bounds(hwnd, win32gui)
        width, height = right - left, bottom - top
        if width < 40 or height < 40 or width * height > MAX_OCR_WINDOW_PIXELS:
            return _unknown("window_size_unsupported")
        langs = _installed_languages(engine)
        if not langs:
            return _unknown("language_data_missing")
        selected = ("eng",) if str(target).isascii() and "eng" in langs else langs
        all_lines: list[str] = []
        positive = opposite = False
        qualified_captures = 0
        captured_frames: list[tuple[bytes, tuple[int, int]]] = []
        strict = os.environ.get("JARVIS_OCR_ABSENCE", "").casefold() == "strict"

        # The first capture supports all three transformations; second capture
        # is only required when no explicit state was observed and non-strict
        # absence must be verified independently.
        for capture_index in range(2):
            if capture_index:
                if (strict and not _near_miss(all_lines, target)) or positive or (opposite and not _near_miss(all_lines, target)):
                    break
                time.sleep(0.15)
                # Never infer absence when the window lost focus between reads.
                current = win32gui.GetForegroundWindow()
                if (win32gui.GetAncestor(current, root_flag)
                        != win32gui.GetAncestor(hwnd, root_flag) or win32gui.IsIconic(hwnd)):
                    return _unknown("window_not_foreground")
            with mss() as screen:
                shot = screen.grab({"left": left, "top": top, "width": width, "height": height})
                pixels, size = bytes(shot.rgb), tuple(shot.size)
            captured_frames.append((pixels, size))
            original = to_png(pixels, size)
            passes = (original, _upscale_rgb(pixels, size), _invert_rgb(pixels, size))
            healthy_passes = 0
            for png in passes:
                if png is None:
                    continue
                lines = _read_text(png, languages=selected)
                if lines is None:
                    continue
                seen_positive, seen_opposite = _status_evidence(list(lines), target)
                positive |= seen_positive
                opposite |= seen_opposite
                all_lines.extend(lines)
                if getattr(lines, "strong_words", 0) >= ABSENCE_MIN_STRONG_WORDS:
                    healthy_passes += 1
            if positive and opposite:
                return _unknown("conflicting_evidence", "На экране найдены противоречивые статусы.")
            # OCR preprocessing of the SAME screenshot can produce a near-miss
            # (CONNECTEO) and an exact positive (CONNECTED). Exact evidence must
            # win over a fuzzy spelling, provided there is no opposite status.
            if positive:
                return TextObservation(Tri.TRUE, "ocr", "positive")
            # An exact opposite together with a near-match to the requested
            # label is not trustworthy enough to choose the negative branch.
            if opposite and not _near_miss(all_lines, target):
                return TextObservation(Tri.FALSE, "ocr", "opposite_state")
            if healthy_passes >= 2:
                qualified_captures += 1

            # Search subregions of the CURRENT capture before paying for
            # another full-window capture. This is crucial for tiny status labels
            # in dense UI (Happ, IDEs, browsers) and usually avoids 3 more OCR
            # subprocesses + the second screen capture.
            for region_png in _regional_pngs(pixels, size):
                region_lines = _read_text(region_png, languages=selected)
                if region_lines is None:
                    continue
                seen_positive, seen_opposite = _status_evidence(list(region_lines), target)
                positive |= seen_positive
                opposite |= seen_opposite
                all_lines.extend(region_lines)
            if positive and opposite:
                return _unknown("conflicting_evidence", "На экране найдены противоречивые статусы.")
            if positive:
                return TextObservation(Tri.TRUE, "ocr", "positive_region")
            if opposite and not _near_miss(all_lines, target):
                return TextObservation(Tri.FALSE, "ocr", "opposite_region")

        # A near-miss is a reason to reject inferred absence, *not* a reason
        # to stop before a second independent capture could recognise the
        # exact label. This also allows the retry in strict mode to help.
        if _near_miss(all_lines, target):
            return _unknown("near_miss", "Распознан похожий, но не совпавший текст.")
        if strict:
            return _unknown("absence_not_inferred", "В строгом режиме отсутствие текста не доказывается OCR.")
        if qualified_captures >= ABSENCE_MIN_QUALIFIED_PASSES:
            return TextObservation(Tri.FALSE, "ocr", "reliable_absence")
        return _unknown("low_quality", "Текст окна прочитан недостаточно уверенно.")
    except (OSError, ValueError, ImportError, RuntimeError, AttributeError):
        return _unknown("capture_failed")


def query_visible_text(hwnd: int, target: str) -> bool | None:
    """Backward compatible tri-state (True / False / None=unknown) for *target*."""
    return observe_visible_text(hwnd, target).state.to_bool()


@dataclass(frozen=True)
class WindowCapture:
    rgb: bytes
    size: tuple[int, int]
    bounds: tuple[int, int, int, int]   # left, top, right, bottom in physical screen pixels


def capture_window(hwnd: int) -> tuple[WindowCapture | None, str]:
    """Local capture of a visible foreground window. Returns (capture, reason_if_none)."""
    if sys.platform != "win32" or not hwnd:
        return None, "not_windows"
    try:
        import win32gui
        from mss import mss
        foreground = win32gui.GetForegroundWindow()
        if win32gui.GetAncestor(foreground, 2) != win32gui.GetAncestor(hwnd, 2):
            return None, "window_not_foreground"
        if win32gui.IsIconic(hwnd):
            return None, "window_minimized"
        _ensure_dpi_awareness()
        left, top, right, bottom = _window_bounds(hwnd, win32gui)
        width, height = right - left, bottom - top
        if width < 40 or height < 40 or width * height > MAX_OCR_WINDOW_PIXELS:
            return None, "window_size_unsupported"
        with mss() as screen:
            shot = screen.grab({"left": left, "top": top, "width": width, "height": height})
            return WindowCapture(bytes(shot.rgb), tuple(shot.size), (left, top, right, bottom)), ""
    except (OSError, ValueError, ImportError, RuntimeError, AttributeError):
        return None, "capture_failed"


def read_window_corner(hwnd: int, region: str) -> tuple[str, ...]:
    """Read a bounded corner of the foreground window with local OCR."""
    capture, _ = capture_window(hwnd)
    if capture is None:
        return ()
    import numpy as np
    from mss.tools import to_png

    width, height = capture.size
    pixels = np.frombuffer(capture.rgb, dtype=np.uint8).reshape(height, width, 3)
    w, h = max(1, int(width * .35)), max(1, int(height * .30))
    x = width - w if region.endswith("_right") else 0
    y = height - h if region.startswith("bottom_") else 0
    crop = pixels[y:y + h, x:x + w]
    scale = 2 if w * h < 600_000 else 1
    if scale == 2:
        crop = crop.repeat(2, axis=0).repeat(2, axis=1)
    lines = _read_text(to_png(crop.tobytes(), (w * scale, h * scale)), timeout_s=4.0,
                       min_confidence=STRONG_CONFIDENCE)
    if not lines or not lines.strong_words:
        return ()
    return tuple(line[:120] for line in lines[:12])
