"""Глобальная горячая клавиша Windows: RegisterHotKey в выделенном потоке с собственным циклом сообщений.

* работает при свёрнутом окне и пока приложение не в фокусе (системная регистрация, без хуков клавиатуры);
* конфликт с другой программой (ERROR_HOTKEY_ALREADY_REGISTERED = 1409) возвращается как статус `conflict`,
  прежняя клавиша остаётся рабочей;
* `Win32Api` — тонкая обёртка ctypes (проверяется только на Windows); логика потока и менеджера
  тестируется на любой ОС с внедряемым `api`.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

log = logging.getLogger(__name__)
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT, WM_APP = 0x0312, 0x0012, 0x8000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
DEFAULT_HOTKEY = "Ctrl+Alt+J"
_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "strg": MOD_CONTROL, "alt": MOD_ALT,
         "shift": MOD_SHIFT, "win": MOD_WIN, "meta": MOD_WIN, "super": MOD_WIN}
_MOD_NAMES = ((MOD_CONTROL, "Ctrl"), (MOD_ALT, "Alt"), (MOD_SHIFT, "Shift"), (MOD_WIN, "Win"))
_NAMED = {"space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
          "backspace": 0x08, "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E, "home": 0x24,
          "end": 0x23, "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdown": 0x22,
          "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28}
_VK_NAMES = {v: k.capitalize() for k, v in {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "backspace": 0x08,
                                            "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
                                            "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26,
                                            "right": 0x27, "down": 0x28}.items()}
_RESERVED = {(MOD_CONTROL | MOD_ALT, 0x2E)}      # Ctrl+Alt+Del


class HotkeyError(ValueError):
    pass


@dataclass(frozen=True)
class Hotkey:
    mods: int
    vk: int


def parse_hotkey(text: str) -> Hotkey:
    """«Ctrl+Alt+J» → Hotkey. Нужна клавиша; без Ctrl/Alt/Win допускаются только F1…F24."""
    parts = [p.strip().lower() for p in re.split(r"\s*\+\s*", text.strip()) if p.strip()]
    if not parts:
        raise HotkeyError("empty")
    mods, key = 0, None
    for part in parts:
        if part in _MODS:
            mods |= _MODS[part]
        elif key is None:
            key = part
        else:
            raise HotkeyError("more than one key")
    if key is None:
        raise HotkeyError("no key")
    if len(key) == 1 and key.isascii() and key.isalnum():
        vk = ord(key.upper())
    elif re.fullmatch(r"f([1-9]|1\d|2[0-4])", key):
        vk = 0x70 + int(key[1:]) - 1
    elif key in _NAMED:
        vk = _NAMED[key]
    else:
        raise HotkeyError(f"unsupported key: {key}")
    is_fkey = 0x70 <= vk <= 0x87
    if not is_fkey and not (mods & (MOD_CONTROL | MOD_ALT | MOD_WIN)):
        raise HotkeyError("need Ctrl, Alt or Win")
    if (mods, vk) in _RESERVED:
        raise HotkeyError("reserved by Windows")
    return Hotkey(mods, vk)


def format_hotkey(hk: Hotkey) -> str:
    parts = [name for bit, name in _MOD_NAMES if hk.mods & bit]
    if 0x70 <= hk.vk <= 0x87:
        parts.append(f"F{hk.vk - 0x70 + 1}")
    elif hk.vk in _VK_NAMES:
        parts.append(_VK_NAMES[hk.vk])
    else:
        parts.append(chr(hk.vk))
    return "+".join(parts)


def hotkey_from_capture(ctrl: bool, alt: bool, shift: bool, win: bool, vk: int) -> str | None:
    """Нажатие в поле ввода (флаги модификаторов + код виртуальной клавиши Windows) → «Ctrl+Alt+J».
    None — сочетание недопустимо (нет Ctrl/Alt/Win, неподдерживаемая клавиша). Не зависит от раскладки."""
    mods = (MOD_CONTROL if ctrl else 0) | (MOD_ALT if alt else 0) | (MOD_SHIFT if shift else 0) | (MOD_WIN if win else 0)
    text = format_hotkey(Hotkey(mods, vk))
    try:
        parse_hotkey(text)
    except HotkeyError:
        return None
    return text


def normalize_hotkey(text: str) -> str:
    return format_hotkey(parse_hotkey(text))


# --------------------------------------------------------------------------- бэкенд
@dataclass(frozen=True)
class RegisterResult:
    ok: bool
    code: str = "ok"            # ok | conflict | error
    detail: str = ""


class HotkeyApi(Protocol):
    def current_thread_id(self) -> int: ...
    def init_message_queue(self) -> None: ...
    def register(self, hk_id: int, mods: int, vk: int) -> tuple[bool, int]: ...   # (успех, код ошибки)
    def unregister(self, hk_id: int) -> None: ...
    def get_message(self) -> tuple[int, int] | None: ...                         # (message, wParam); None — выход
    def post_thread_message(self, thread_id: int, message: int, wparam: int = 0) -> bool: ...


class Win32Api:
    """Реальные вызовы user32/kernel32 через ctypes. Только Windows; на других ОС не создаётся."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self._ct, self._wt = ctypes, wintypes
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)      # type: ignore[attr-defined]
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]

        class MSG(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                        ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", wintypes.POINT)]

        self._MSG = MSG
        self._user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self._user32.RegisterHotKey.restype = wintypes.BOOL
        self._user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        self._user32.GetMessageW.restype = ctypes.c_int
        self._user32.PeekMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
                                              wintypes.UINT]
        self._user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        self._user32.PostThreadMessageW.restype = wintypes.BOOL

    def current_thread_id(self) -> int:
        return int(self._kernel32.GetCurrentThreadId())

    def init_message_queue(self) -> None:
        msg = self._MSG()
        self._user32.PeekMessageW(self._ct.byref(msg), None, 0x0400, 0x0400, 0)   # PM_NOREMOVE: создаёт очередь

    def register(self, hk_id: int, mods: int, vk: int) -> tuple[bool, int]:
        ok = bool(self._user32.RegisterHotKey(None, hk_id, mods | MOD_NOREPEAT, vk))
        return ok, (0 if ok else self._ct.get_last_error())

    def unregister(self, hk_id: int) -> None:
        self._user32.UnregisterHotKey(None, hk_id)

    def get_message(self) -> tuple[int, int] | None:
        msg = self._MSG()
        r = self._user32.GetMessageW(self._ct.byref(msg), None, 0, 0)
        if r <= 0:                                  # 0 — WM_QUIT, -1 — ошибка
            return None
        return int(msg.message), int(msg.wParam)

    def post_thread_message(self, thread_id: int, message: int, wparam: int = 0) -> bool:
        return bool(self._user32.PostThreadMessageW(thread_id, message, wparam, 0))


class Win32HotkeyBackend:
    """Одна горячая клавиша; регистрация и цикл сообщений — в одном потоке (требование RegisterHotKey)."""

    def __init__(self, api: HotkeyApi | None = None) -> None:
        self._api = api or Win32Api()
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._reqs: queue.Queue[tuple[Hotkey, queue.Queue[RegisterResult]]] = queue.Queue()
        self._on_pressed: Callable[[], None] = lambda: None
        self._active_id: int | None = None
        self._next_id = 1

    def start(self, on_pressed: Callable[[], None]) -> None:
        if self._thread is not None:
            return
        self._on_pressed = on_pressed
        self._thread = threading.Thread(target=self._loop, name="hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(3.0)

    def _loop(self) -> None:
        api = self._api
        api.init_message_queue()
        self._tid = api.current_thread_id()
        self._ready.set()
        while True:
            m = api.get_message()
            if m is None:
                break
            message, wparam = m
            if message == WM_HOTKEY:
                try:
                    self._on_pressed()
                except Exception:                    # noqa: BLE001 — обработчик не должен убить цикл
                    log.exception("hotkey handler failed")
            elif message == WM_APP:
                self._serve_requests()
            elif message == WM_QUIT:
                break
        if self._active_id is not None:
            api.unregister(self._active_id)
            self._active_id = None

    def _serve_requests(self) -> None:
        while True:
            try:
                hk, reply = self._reqs.get_nowait()
            except queue.Empty:
                return
            hk_id = self._next_id
            self._next_id += 1
            ok, err = self._api.register(hk_id, hk.mods, hk.vk)
            if ok:                                   # новая принята → прежнюю снимаем; иначе прежняя продолжает работать
                if self._active_id is not None:
                    self._api.unregister(self._active_id)
                self._active_id = hk_id
                reply.put(RegisterResult(True))
            elif err == ERROR_HOTKEY_ALREADY_REGISTERED:
                reply.put(RegisterResult(False, "conflict", f"error {err}"))
            else:
                reply.put(RegisterResult(False, "error", f"error {err}"))

    def register(self, hk: Hotkey) -> RegisterResult:
        if self._thread is None or not self._ready.is_set():
            return RegisterResult(False, "error", "hotkey thread is not running")
        reply: queue.Queue[RegisterResult] = queue.Queue()
        self._reqs.put((hk, reply))
        self._api.post_thread_message(self._tid, WM_APP)
        try:
            return reply.get(timeout=3.0)
        except queue.Empty:
            return RegisterResult(False, "error", "timeout")

    def stop(self) -> None:
        if self._thread is not None:
            self._api.post_thread_message(self._tid, WM_QUIT)
            self._thread.join(timeout=2.0)
            self._thread = None


class NullHotkeyBackend:
    """Не-Windows и тесты UI: регистрация «успешна», нажатия приходят только вручную (`press`)."""

    def __init__(self) -> None:
        self._cb: Callable[[], None] = lambda: None
        self.registered: Hotkey | None = None
        self.conflicts: set[Hotkey] = set()

    def start(self, on_pressed: Callable[[], None]) -> None:
        self._cb = on_pressed

    def register(self, hk: Hotkey) -> RegisterResult:
        if hk in self.conflicts:
            return RegisterResult(False, "conflict", "simulated")
        self.registered = hk
        return RegisterResult(True)

    def press(self) -> None:
        self._cb()

    def stop(self) -> None:
        self.registered = None


@dataclass(frozen=True)
class HotkeyStatus:
    ok: bool
    code: str            # ok | invalid | conflict | error
    text: str            # текущая (рабочая) комбинация в нормальной записи; пусто, если ничего не зарегистрировано
    detail: str = ""


class HotkeyManager:
    """Применяет комбинацию из настроек, откатывается при конфликте, гасит дребезг повторных нажатий."""

    def __init__(self, backend: Any, on_pressed: Callable[[], None], clock: Callable[[], float] = time.monotonic,
                 debounce: float = 0.3) -> None:
        self._backend = backend
        self._on_pressed = on_pressed
        self._clock = clock
        self._debounce = debounce
        self._last = -1e9
        self.active: str = ""
        backend.start(self._pressed)

    def _pressed(self) -> None:
        now = self._clock()
        if now - self._last < self._debounce:
            return
        self._last = now
        self._on_pressed()

    def apply(self, text: str) -> HotkeyStatus:
        try:
            hk = parse_hotkey(text)
        except HotkeyError as exc:
            return HotkeyStatus(False, "invalid", self.active, str(exc))
        norm = format_hotkey(hk)
        if norm == self.active:
            return HotkeyStatus(True, "ok", norm)
        res = self._backend.register(hk)
        if res.ok:
            self.active = norm
            return HotkeyStatus(True, "ok", norm)
        return HotkeyStatus(False, res.code, self.active, res.detail)

    def shutdown(self) -> None:
        self._backend.stop()
        self.active = ""


def default_backend() -> Any:
    import sys
    return Win32HotkeyBackend() if sys.platform == "win32" else NullHotkeyBackend()
