r"""Automatic, consent-based preparation of the local OCR (Tesseract).

What this module does at every JarvisAI start (in a background thread):

1. quickly inspects the engine, the ``eng``/``rus`` language data and the TSV
   configuration;
2. runs a *real* recognition self-test (a synthetic image rendered locally);
3. repairs only what is missing - after one explicit confirmation from the
   user - and re-runs the self-test;
4. stores a small diagnostics record (no screenshots, no recognised text).

Safety rules (they are covered by tests):

* nothing is installed without the user's confirmation and nothing is elevated
  silently - the engine installer is ``winget`` (Windows shows its own UAC
  prompt) or, when winget is unavailable, the official download page is shown;
* language models come only from HTTPS GitHub hosts, are size-checked, written
  to a temporary file and loaded by Tesseract before they are accepted;
* no network operation blocks the UI: the caller runs ``OcrBootstrap`` on a
  worker thread and gets results through callbacks;
* without internet the rest of JarvisAI keeps working and a clear message is
  produced.

Command line (no PowerShell knowledge needed)::

    python -m jarvisai.vision.ocr_setup --check
    python -m jarvisai.vision.ocr_setup --repair [--yes]
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import difflib
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable
from urllib.parse import urlsplit
import urllib.request
import zlib

from jarvisai.vision import visible_text as vt

log = logging.getLogger(__name__)

REQUIRED_LANGUAGES = vt.REQUIRED_LANGUAGES
TESSDATA_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/{lang}.traineddata"
DOWNLOAD_HOSTS = frozenset({"github.com", "raw.githubusercontent.com",
                            "objects.githubusercontent.com", "media.githubusercontent.com"})
WINGET_PACKAGE_ID = "UB-Mannheim.TesseractOCR"
OFFICIAL_PAGE = "https://github.com/UB-Mannheim/tesseract/wiki"
MIN_MODEL_BYTES = 500_000
MAX_MODEL_BYTES = 120_000_000
DECLINE_QUIET_SECONDS = 7 * 24 * 3600
NOTICE_QUIET_SECONDS = 24 * 3600
SELFTEST_TEXT = "JARVIS OCR"
SELFTEST_SECOND_LINE = "CONNECTED 2468"


# --------------------------------------------------------------------------- data types
@dataclass(frozen=True)
class ComponentStatus:
    engine: str | None
    languages: tuple[str, ...]
    missing_languages: tuple[str, ...]
    tessdata: str
    tsv_config: str  # ok | missing | invalid

    @property
    def complete(self) -> bool:
        return bool(self.engine) and not self.missing_languages


@dataclass(frozen=True)
class SetupPlan:
    install_engine: bool
    download_languages: tuple[str, ...]
    create_tsv: bool

    @property
    def needs_network(self) -> bool:
        return self.install_engine or bool(self.download_languages)

    @property
    def empty(self) -> bool:
        return not (self.install_engine or self.download_languages or self.create_tsv)

    def describe(self) -> str:
        parts: list[str] = []
        if self.install_engine:
            parts.append("установить распознавание текста Tesseract OCR (через winget; Windows может "
                         "показать собственный запрос прав администратора)")
        if self.download_languages:
            parts.append("скачать языковые модели: " + ", ".join(self.download_languages)
                         + " (с официального репозитория tesseract-ocr на GitHub)")
        if self.create_tsv:
            parts.append("создать конфигурацию TSV (configs/tsv)")
        return "; ".join(parts)


@dataclass
class SelfTestResult:
    ok: bool
    reason: str = ""
    languages: tuple[str, ...] = ()
    tsv_format: bool = False
    elapsed_ms: int = 0
    engine: str = ""

    def as_dict(self) -> dict:
        data = asdict(self)
        data["languages"] = list(self.languages)
        return data


@dataclass
class SetupResult:
    status: str  # ready | repaired | declined | offline | needs_manual_engine | failed
    message: str
    steps: list[str] = field(default_factory=list)
    selftest: SelfTestResult | None = None
    manual_url: str = ""

    @property
    def ok(self) -> bool:
        return self.status in {"ready", "repaired"}


# --------------------------------------------------------------------------- bitmap font + PNG
_GLYPHS = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "J": ("00111", "00010", "00010", "00010", "00010", "10010", "01100"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "C": ("01110", "10001", "10000", "10000", "10000", "10001", "01110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "2": ("01110", "10001", "00001", "00010", "00100", "01000", "11111"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "6": ("00110", "01000", "10000", "11110", "10001", "10001", "01110"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    " ": ("00000",) * 7,
}


def _encode_png_gray(width: int, height: int, pixels: bytes) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + pixels[y * width:(y + 1) * width] for y in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def render_selftest_png(lines: tuple[str, ...] = (SELFTEST_TEXT, SELFTEST_SECOND_LINE), scale: int = 10,
                        smoothing_passes: int = 3) -> bytes:
    """Render smoothed black block letters on white (NumPy + standard library only)."""
    import numpy as np
    margin, gap = 4, 1
    columns = max(len(text) for text in lines) * (5 + gap) + 2 * margin
    rows = len(lines) * (7 + 3) + 2 * margin
    grid = np.full((rows, columns), 255.0)
    for index, text in enumerate(lines):
        top = margin + index * 10
        for position, char in enumerate(text):
            glyph = _GLYPHS.get(char.upper(), _GLYPHS[" "])
            left = margin + position * (5 + gap)
            for y, row in enumerate(glyph):
                for x, bit in enumerate(row):
                    if bit == "1":
                        grid[top + y, left + x] = 0
    image = grid.repeat(scale, axis=0).repeat(scale, axis=1)
    for _ in range(smoothing_passes):       # a light box blur makes block glyphs look like real text
        padded = np.pad(image, 1, mode="edge")
        image = sum(padded[dy:dy + image.shape[0], dx:dx + image.shape[1]]
                    for dy in range(3) for dx in range(3)) / 9
    return _encode_png_gray(image.shape[1], image.shape[0], image.astype(np.uint8).tobytes())


# --------------------------------------------------------------------------- diagnostics storage
def ocr_data_dir() -> Path:
    from jarvisai.settings.paths import app_data_dir
    folder = app_data_dir() / "ocr"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


class DiagnosticsStore:
    """Small JSON record. Never contains screenshots or recognised user text."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or (ocr_data_dir() / "diagnostics.json")

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def save(self, data: dict) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
            os.replace(temporary, self.path)
        except OSError:
            log.warning("OCR diagnostics could not be saved", exc_info=True)

    def update(self, **fields) -> dict:
        data = self.load()
        data.update(fields)
        self.save(data)
        return data


# --------------------------------------------------------------------------- download helper
class DownloadError(RuntimeError):
    pass


class _HostCheckedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        _validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _validate_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").casefold() not in DOWNLOAD_HOSTS:
        raise DownloadError("Адрес загрузки не входит в список доверенных HTTPS-источников.")


def https_download(url: str, destination: Path, *, timeout: float = 30.0,
                   max_bytes: int = MAX_MODEL_BYTES, min_bytes: int = MIN_MODEL_BYTES,
                   cancel: threading.Event | None = None) -> None:
    """Download to ``destination`` atomically; reject untrusted hosts and odd sizes."""
    _validate_url(url)
    opener = urllib.request.build_opener(_HostCheckedRedirect())
    request = urllib.request.Request(url, headers={"User-Agent": "JarvisAI-OCR-Setup"})
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".part")
    total = 0
    try:
        with opener.open(request, timeout=timeout) as response, open(temporary, "wb") as out:
            while True:
                if cancel is not None and cancel.is_set():
                    raise DownloadError("Загрузка отменена.")
                block = response.read(1 << 16)
                if not block:
                    break
                total += len(block)
                if total > max_bytes:
                    raise DownloadError("Файл больше допустимого размера.")
                out.write(block)
        if total < min_bytes:
            raise DownloadError("Файл слишком мал для языковой модели.")
        os.replace(temporary, destination)
    except (OSError, ValueError) as exc:
        raise DownloadError(f"Не удалось скачать файл: {type(exc).__name__}") from exc
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


def internet_available(timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection(("github.com", 443), timeout=timeout):
            return True
    except OSError:
        return False


# --------------------------------------------------------------------------- the setup engine
class OcrSetup:
    """All dependencies are injectable so that every branch is testable offline."""

    def __init__(self, *, store: DiagnosticsStore | None = None,
                 download: Callable[..., None] = https_download,
                 online: Callable[[], bool] = internet_available,
                 run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                 which: Callable[[str], str | None] = shutil.which,
                 clock: Callable[[], float] = time.time,
                 cancel: threading.Event | None = None) -> None:
        self.store = store or DiagnosticsStore()
        self._download, self._online, self._run, self._which = download, online, run, which
        self._clock = clock
        self.cancel = cancel or threading.Event()

    # -- inspection -------------------------------------------------------------------------
    def inspect(self) -> ComponentStatus:
        engine = vt._engine()
        languages = vt._installed_languages(engine) if engine else ()
        missing = tuple(lang for lang in REQUIRED_LANGUAGES if lang not in languages)
        tessdata = vt.resolve_tessdata(engine) if engine else None
        return ComponentStatus(engine, languages, missing, str(tessdata) if tessdata else "",
                               vt.tsv_config_status(tessdata))

    def plan(self, status: ComponentStatus) -> SetupPlan:
        if not status.engine:
            return SetupPlan(True, REQUIRED_LANGUAGES, True)
        return SetupPlan(False, status.missing_languages,
                         status.tsv_config in {"missing", "invalid"} and self._tsv_writable(status))

    def _tsv_writable(self, status: ComponentStatus) -> bool:
        folder = Path(status.tessdata) if status.tessdata else None
        if folder is None:
            return False
        try:
            probe = folder / "configs"
            probe.mkdir(parents=True, exist_ok=True)
            test = probe / ".jarvis_write_test"
            test.write_text("x", encoding="utf-8")
            test.unlink()
            return True
        except OSError:
            return False

    # -- repair steps -----------------------------------------------------------------------
    def ensure_tsv_config(self, tessdata: Path) -> bool:
        """Create/repair ``configs/tsv``. A damaged file is kept as ``tsv.bak``."""
        target = tessdata / "configs" / "tsv"
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and vt.tsv_config_status(tessdata) == "invalid":
                shutil.copy2(target, target.with_name("tsv.bak"))
            target.write_text(vt.TSV_CONFIG_LINE + "\n", encoding="utf-8")
            return vt.tsv_config_status(tessdata) == "ok"
        except OSError:
            return False

    def _consolidate_languages(self, engine: str, target: Path) -> list[str]:
        """Copy (never move/delete) languages found elsewhere into the managed folder.

        TESSDATA_PREFIX can point to only one folder, so partial sets in two
        folders are unusable until they live together.
        """
        copied: list[str] = []
        for candidate in vt.tessdata_candidates(engine):
            info = vt._tessdata_with_languages(candidate)
            if info is None or info[0].resolve() == target.resolve():
                continue
            for lang in info[1]:
                destination = target / f"{lang}.traineddata"
                if not destination.exists():
                    try:
                        target.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(info[0] / f"{lang}.traineddata", destination)
                        copied.append(lang)
                    except OSError:
                        log.warning("could not copy %s", lang, exc_info=True)
        return copied

    def download_language(self, lang: str, target: Path) -> None:
        if lang not in REQUIRED_LANGUAGES:
            raise DownloadError("Неизвестный язык.")
        self._download(TESSDATA_URL.format(lang=lang), target / f"{lang}.traineddata", cancel=self.cancel)

    def install_engine(self) -> tuple[bool, str]:
        """Install Tesseract through winget after the user's consent. Never silent elevation."""
        if sys.platform != "win32":
            return False, "manual"
        winget = self._which("winget")
        if not winget:
            return False, "manual"
        try:
            process = self._run(
                [winget, "install", "-e", "--id", WINGET_PACKAGE_ID, "--silent",
                 "--location", str(ocr_data_dir().parent / "runtime" / "tesseract"),
                 "--accept-package-agreements", "--accept-source-agreements"],
                capture_output=True, timeout=1200, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False, "failed"
        # winget returns 0 on success; "already installed" is a successful state too.
        ok_codes = {0, 0x8A150061, 0x8A150061 - 2 ** 32, 0x8A15002B, 0x8A15002B - 2 ** 32}
        if process.returncode not in ok_codes:
            return False, "failed"
        return bool(vt._engine()), "installed"

    # -- self-test --------------------------------------------------------------------------
    def selftest(self) -> SelfTestResult:
        """Recognise a locally rendered image through the production code path."""
        started = time.monotonic()
        engine = vt._engine()
        if not engine:
            return SelfTestResult(False, "engine_missing")
        languages = vt._installed_languages(engine)
        if "eng" not in languages:
            return SelfTestResult(False, "language_data_missing", languages, engine=engine)
        png = render_selftest_png()
        try:
            raw = self._run(
                [engine, "stdin", "stdout", "-l", "eng", "--psm", "6", *vt._tsv_arguments(engine)],
                input=png, capture_output=True, timeout=20, check=False, env=vt._tess_env(engine),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            return SelfTestResult(False, "timeout", languages, engine=engine)
        except OSError:
            return SelfTestResult(False, "engine_failed", languages, engine=engine)
        elapsed = int((time.monotonic() - started) * 1000)
        if raw.returncode:
            return SelfTestResult(False, "engine_failed", languages, elapsed_ms=elapsed, engine=engine)
        text = (raw.stdout or b"").decode("utf-8", "replace").lstrip("\ufeff")
        header = text.splitlines()[0].split("\t") if text.strip() else []
        tsv_ok = header[:1] == ["level"] and "conf" in header and "text" in header
        if not tsv_ok:
            return SelfTestResult(False, "tsv_output_missing", languages, False, elapsed, engine)
        words = vt.parse_tsv(text)
        recognised = " ".join(words).upper()
        if not recognised.strip():
            return SelfTestResult(False, "no_words", languages, True, elapsed, engine)
        expected = f"{SELFTEST_TEXT} {SELFTEST_SECOND_LINE}"
        similarity = difflib.SequenceMatcher(None, recognised.replace(" ", ""), expected.replace(" ", "")).ratio()
        if similarity < 0.6:
            return SelfTestResult(False, "text_mismatch", languages, True, elapsed, engine)
        if "rus" in languages and not self._language_loads(engine, "rus", png):
            return SelfTestResult(False, "rus_load_failed", languages, True, elapsed, engine)
        return SelfTestResult(True, "ok", languages, True, elapsed, engine)

    def _language_loads(self, engine: str, lang: str, png: bytes) -> bool:
        try:
            probe = self._run([engine, "stdin", "stdout", "-l", lang, "--psm", "6"], input=png,
                              capture_output=True, timeout=30, check=False, env=vt._tess_env(engine),
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return probe.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    # -- orchestration ----------------------------------------------------------------------
    def run(self, consent: Callable[[SetupPlan], bool] | None, *, force: bool = False) -> SetupResult:
        steps: list[str] = []
        status = self.inspect()
        plan = self.plan(status)
        if plan.empty or (not plan.install_engine and not plan.download_languages):
            if plan.create_tsv:
                folder = Path(status.tessdata)
                if self.ensure_tsv_config(folder):
                    steps.append("Создана конфигурация configs/tsv")
            return self._finish(steps, repaired=bool(steps))
        data = self.store.load()
        if not force and data.get("declined_until", 0) > self._clock():
            return self._record(SetupResult("declined",
                                            "Установка компонентов OCR отложена по вашему выбору. "
                                            "Остальные функции JarvisAI работают.", steps))
        if plan.needs_network and not self._online():
            return self._record(SetupResult(
                "offline", "Нет доступа к интернету: компоненты OCR не установлены. Остальные функции "
                           "JarvisAI работают; OCR будет подготовлен при следующем запуске с интернетом.", steps))
        if consent is None or not consent(plan):
            self.store.update(declined_until=self._clock() + DECLINE_QUIET_SECONDS)
            return self._record(SetupResult("declined", "Установка OCR отменена пользователем.", steps))
        self.store.update(declined_until=0)
        if plan.install_engine:
            installed, how = self.install_engine()
            if not installed:
                if how == "manual":
                    return self._record(SetupResult(
                        "needs_manual_engine",
                        "Не удалось установить Tesseract автоматически (winget недоступен). Установите его "
                        "с официальной страницы, затем перезапустите JarvisAI.", steps, manual_url=OFFICIAL_PAGE))
                return self._record(SetupResult("failed", "Установка Tesseract не завершилась. Проверьте, "
                                                "что вы подтвердили запрос Windows, и повторите.", steps))
            steps.append("Установлен Tesseract OCR")
        status = self.inspect()
        engine = status.engine
        if not engine:
            return self._record(SetupResult("failed", "Tesseract не найден после установки.", steps))
        selected_prefix = os.environ.get("TESSDATA_PREFIX", "").strip()
        if selected_prefix:
            # An explicit Tesseract data directory must be repaired in place;
            # otherwise the download goes to app data but Tesseract still reads
            # the original incomplete folder on subsequent launches.
            explicit_path = Path(os.path.expandvars(selected_prefix)).expanduser()
            target = explicit_path / "tessdata" if (explicit_path / "tessdata").is_dir() else explicit_path
        else:
            target = vt.managed_tessdata_dir()
        if target is None:
            return self._record(SetupResult("failed", "Не удалось определить папку данных OCR.", steps))
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            return self._record(SetupResult("failed", "Не удалось записать файлы в выбранную папку TESSDATA_PREFIX. "
                                            "Выбери доступную пользователю папку OCR.", steps))
        for lang in status.missing_languages or ():
            if self.cancel.is_set():
                return self._record(SetupResult("failed", "Подготовка OCR отменена.", steps))
            try:
                self.download_language(lang, target)
                steps.append(f"Скачана модель {lang}")
            except DownloadError as exc:
                return self._record(SetupResult("failed", f"Модель {lang} не скачана: {exc}", steps))
        for lang in self._consolidate_languages(engine, target):
            steps.append(f"Скопирована существующая модель {lang}")
        status = self.inspect()
        if status.missing_languages:
            # A downloaded file that Tesseract refuses to load is corrupt: remove only that file.
            for lang in status.missing_languages:
                broken = target / f"{lang}.traineddata"
                if broken.exists():
                    try:
                        broken.unlink()
                    except OSError:
                        pass
            return self._record(SetupResult("failed", "Языковые данные повреждены или не распознаны: "
                                            + ", ".join(status.missing_languages), steps))
        resolved = Path(status.tessdata) if status.tessdata else target
        if status.tsv_config != "ok" and self.ensure_tsv_config(resolved):
            steps.append("Создана конфигурация configs/tsv")
        return self._finish(steps, repaired=True)

    def _finish(self, steps: list[str], *, repaired: bool) -> SetupResult:
        test = self.selftest()
        if not test.ok:
            return self._record(SetupResult(
                "failed", f"OCR установлен, но самопроверка не пройдена: {test.reason}.", steps, test))
        return self._record(SetupResult("repaired" if repaired else "ready",
                                        "OCR готов к работе.", steps, test))

    def _record(self, result: SetupResult) -> SetupResult:
        self.store.update(
            checked_at=self._clock(), status=result.status, message=result.message, steps=result.steps,
            selftest=result.selftest.as_dict() if result.selftest else None,
            os=sys.platform,
        )
        return result


# --------------------------------------------------------------------------- non-blocking launcher
class OcrBootstrap:
    """Runs the check in a daemon thread; never touches the UI directly."""

    def __init__(self, consent: Callable[[SetupPlan], bool] | None,
                 on_result: Callable[[SetupResult], None] | None = None,
                 setup: OcrSetup | None = None) -> None:
        self._consent, self._on_result = consent, on_result
        self.setup = setup or OcrSetup()
        self._thread: threading.Thread | None = None
        self.result: SetupResult | None = None

    def start(self) -> threading.Thread:
        self._thread = threading.Thread(target=self._work, name="ocr-bootstrap", daemon=True)
        self._thread.start()
        return self._thread

    def _work(self) -> None:
        try:
            self.result = self.setup.run(self._consent)
        except Exception:  # noqa: BLE001 - OCR preparation must never crash the application
            log.exception("OCR bootstrap failed")
            self.result = SetupResult("failed", "Внутренняя ошибка подготовки OCR. Подробности в журнале.")
        if self._on_result is not None:
            try:
                self._on_result(self.result)
            except Exception:  # noqa: BLE001
                log.exception("OCR bootstrap callback failed")

    def should_notify(self, result: SetupResult) -> bool:
        """Show a notice for actionable states, at most once per day for passive ones."""
        if result.status in {"ready", "repaired"}:
            return result.status == "repaired"
        data = self.setup.store.load()
        now = time.time()
        if now - float(data.get("last_notice", 0) or 0) < NOTICE_QUIET_SECONDS and result.status in {"offline", "declined"}:
            return False
        self.setup.store.update(last_notice=now)
        return True


# --------------------------------------------------------------------------- CLI
def _console_consent(plan: SetupPlan) -> bool:
    print("JarvisAI предлагает: " + plan.describe() + ".")
    try:
        answer = input("Продолжить? [y/N]: ").strip().casefold()
    except EOFError:
        return False
    return answer in {"y", "yes", "д", "да"}


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="JarvisAI OCR: проверка и восстановление")
    parser.add_argument("--check", action="store_true", help="только проверка, без установки")
    parser.add_argument("--repair", action="store_true", help="восстановить недостающее (с подтверждением)")
    parser.add_argument("--yes", action="store_true", help="подтвердить установку без вопроса")
    args = parser.parse_args(argv)
    setup = OcrSetup()
    status = setup.inspect()
    print("Tesseract:", status.engine or "не найден")
    print("Языки:", ", ".join(status.languages) or "нет", "| отсутствуют:", ", ".join(status.missing_languages) or "нет")
    print("Папка tessdata:", status.tessdata or "?", "| configs/tsv:", status.tsv_config)
    if args.check and not args.repair:
        test = setup.selftest()
        print("Самопроверка:", "успешно" if test.ok else f"не пройдена ({test.reason})")
        return 0 if test.ok else 2
    consent = (lambda _plan: True) if args.yes else _console_consent
    result = setup.run(consent, force=True)
    print(result.message)
    for step in result.steps:
        print(" -", step)
    if result.manual_url:
        print("Скачать:", result.manual_url)
    return 0 if result.ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
