"""Тонкая обёртка над Win32 (ctypes). Вне Windows ``Win32WindowApi`` не создаётся.

Используются только штатные оконные API: EnumWindows, ShowWindow, SetForegroundWindow, PostMessage(WM_CLOSE).
Процессы не завершаются (никаких taskkill/TerminateProcess).
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Protocol

SW_MAXIMIZE, SW_MINIMIZE, SW_RESTORE = 3, 6, 9


class WindowApiError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code                       # access_denied | gone | api_error


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    pid: int
    process: str = ""                          # имя exe в нижнем регистре
    exe_path: str = ""
    minimized: bool = False
    maximized: bool = False
    foreground: bool = False
    z_order: int = 0                           # 0 — самое верхнее


class WindowApi(Protocol):
    def enum_windows(self) -> list[WindowInfo]: ...
    def get_info(self, hwnd: int) -> WindowInfo | None: ...
    def is_window(self, hwnd: int) -> bool: ...
    def show(self, hwnd: int, cmd: int) -> None: ...
    def focus(self, hwnd: int) -> bool: ...
    def request_close(self, hwnd: int) -> None: ...
    def tile(self, hwnd: int, right: bool) -> tuple[int, int, int, int]: ...
    def bounds(self, hwnd: int) -> tuple[int, int, int, int]: ...


class Win32WindowApi:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise OSError("Win32WindowApi requires Windows")
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.own_pid = os.getpid()
        u = self.u32
        u.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
        u.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        u.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        u.IsWindowVisible.argtypes = u.IsWindow.argtypes = u.IsIconic.argtypes = u.IsZoomed.argtypes = (wintypes.HWND,)
        u.GetWindowLongW.argtypes = (wintypes.HWND, ctypes.c_int)
        u.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
        u.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        u.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        u.SetForegroundWindow.argtypes = (wintypes.HWND,)
        u.SetForegroundWindow.restype = wintypes.BOOL
        u.BringWindowToTop.argtypes = (wintypes.HWND,)
        u.BringWindowToTop.restype = wintypes.BOOL
        u.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
        u.AttachThreadInput.restype = wintypes.BOOL
        u.SetActiveWindow.argtypes = (wintypes.HWND,)
        u.SetActiveWindow.restype = wintypes.HWND
        # HWND is pointer-sized on 64-bit Windows. ctypes otherwise assumes
        # a signed 32-bit c_int and silently truncates the foreground handle.
        # That can make an already foreground application look unfocused.
        u.GetForegroundWindow.argtypes = ()
        u.GetForegroundWindow.restype = wintypes.HWND
        u.GetWindow.restype = wintypes.HWND
        u.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        u.GetAncestor.restype = wintypes.HWND
        class MonitorInfo(ctypes.Structure):
            _fields_ = (("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD))

        self._monitor_info = MonitorInfo
        u.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        u.MonitorFromWindow.restype = wintypes.HANDLE
        u.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
        u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
        u.GetWindowRect.restype = wintypes.BOOL
        u.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
        u.ShowWindowAsync.restype = wintypes.BOOL
        # A last-resort title-bar activation uses typed Win32 APIs exclusively.
        # In particular, HWND and LPARAM must not be truncated on x64.
        u.WindowFromPoint.argtypes = (wintypes.POINT,)
        u.WindowFromPoint.restype = wintypes.HWND
        u.SendMessageTimeoutW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                                         wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                         ctypes.POINTER(ctypes.c_size_t))
        u.SendMessageTimeoutW.restype = wintypes.LPARAM
        u.GetAsyncKeyState.argtypes = (ctypes.c_int,)
        u.GetAsyncKeyState.restype = wintypes.SHORT
        u.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
        u.GetCursorPos.restype = wintypes.BOOL
        u.SetCursorPos.argtypes = (ctypes.c_int, ctypes.c_int)
        u.SetCursorPos.restype = wintypes.BOOL
        u.mouse_event.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                  wintypes.DWORD, ctypes.c_size_t)
        u.mouse_event.restype = None
        u.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT)
        self.k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        self.k32.OpenProcess.restype = wintypes.HANDLE
        self.k32.QueryFullProcessImageNameW.argtypes = (wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                        ctypes.POINTER(wintypes.DWORD))
        self.k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.k32.CloseHandle.restype = wintypes.BOOL
        self.k32.GetCurrentThreadId.argtypes = ()
        self.k32.GetCurrentThreadId.restype = wintypes.DWORD

    # --- helpers
    def _title(self, hwnd: int) -> str:
        n = self.u32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = self.ct.create_unicode_buffer(n + 1)
        self.u32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _process(self, pid: int) -> tuple[str, str]:
        handle = self.k32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return "", ""
        try:
            buf = self.ct.create_unicode_buffer(1024)
            size = self.wt.DWORD(1024)
            if self.k32.QueryFullProcessImageNameW(handle, 0, buf, self.ct.byref(size)):
                return os.path.basename(buf.value).casefold(), buf.value
        finally:
            self.k32.CloseHandle(handle)
        return "", ""

    def _cloaked(self, hwnd: int) -> bool:
        try:
            val = self.wt.DWORD(0)
            ok = self.ct.windll.dwmapi.DwmGetWindowAttribute(self.wt.HWND(hwnd), 14, self.ct.byref(val), 4)
            return ok == 0 and bool(val.value)
        except (OSError, AttributeError):
            return False

    def _is_app_window(self, hwnd: int) -> bool:
        u = self.u32
        if not u.IsWindowVisible(hwnd) or self._cloaked(hwnd):
            return False
        owner = u.GetWindow(hwnd, 4)  # GW_OWNER
        ex = u.GetWindowLongW(hwnd, -20) & 0xFFFFFFFF
        auxiliary = bool(owner) or bool(ex & 0x80 and not ex & 0x40000)
        if not auxiliary:
            return True
        # Many tray clients expose their actual *visible application window*
        # as an owned popup or WS_EX_TOOLWINDOW. Ignoring it makes app.open
        # launch successfully and then claim that no foreground window exists.
        # Include only substantial, titled and activatable surfaces; reject
        # tooltips, overlays, tiny notification bubbles, and no-activate windows.
        if ex & 0x08000000 or not self._title(hwnd):  # WS_EX_NOACTIVATE
            return False
        rect = self.wt.RECT()
        if not u.GetWindowRect(hwnd, self.ct.byref(rect)):
            return False
        return (rect.right - rect.left >= 240 and rect.bottom - rect.top >= 160)

    def _same_foreground_surface(self, hwnd: int, fg: int) -> bool:
        """Allow a foreground owned dialog/child of this exact window, not a
        merely visible window or unrelated foreground app."""
        if not fg:
            return False
        if hwnd == fg:
            return True
        u = self.u32
        # GA_ROOTOWNER matches the owning application surface even when
        # GetForegroundWindow reports a different HWND for its owned popup.
        root1 = u.GetAncestor(hwnd, 3) or hwnd
        root2 = u.GetAncestor(fg, 3) or fg
        if root1 != root2:
            return False
        p1, p2 = self.wt.DWORD(0), self.wt.DWORD(0)
        u.GetWindowThreadProcessId(hwnd, self.ct.byref(p1))
        u.GetWindowThreadProcessId(fg, self.ct.byref(p2))
        return bool(p1.value and p1.value == p2.value)

    def foreground_is_owned_surface(self, hwnd: int, fg: int) -> bool:
        """Native, unforgeable window-ownership relationship (not a title guess).

        Some multi-process desktop apps render their foreground popup using a
        different PID. A shared Win32 root owner proves it belongs to the
        selected window tree; an unrelated browser tab cannot pass this test.
        """
        u = self.u32
        if not hwnd or not fg or not u.IsWindow(hwnd) or not u.IsWindow(fg):
            return False
        if not u.IsWindowVisible(fg):
            return False
        root1, root2 = int(u.GetAncestor(hwnd, 3) or hwnd), int(u.GetAncestor(fg, 3) or fg)
        return bool(root1 and root1 == root2)

    def _info(self, hwnd: int, z: int, fg: int) -> WindowInfo | None:
        pid = self.wt.DWORD(0)
        self.u32.GetWindowThreadProcessId(hwnd, self.ct.byref(pid))
        proc, path = self._process(pid.value)
        return WindowInfo(hwnd, self._title(hwnd), pid.value, proc, path, bool(self.u32.IsIconic(hwnd)),
                          bool(self.u32.IsZoomed(hwnd)), self._same_foreground_surface(hwnd, fg), z)

    # --- API
    def enum_windows(self) -> list[WindowInfo]:
        out: list[WindowInfo] = []
        fg = self.u32.GetForegroundWindow() or 0
        proto = self.ct.WINFUNCTYPE(self.wt.BOOL, self.wt.HWND, self.wt.LPARAM)

        def cb(hwnd, _lp):
            try:
                if self._is_app_window(hwnd) and self._title(hwnd):
                    info = self._info(hwnd, len(out), fg)
                    if info and info.pid != self.own_pid:              # не трогаем окна самого Jarvis
                        out.append(info)
            except Exception:  # noqa: BLE001 — окно могло исчезнуть во время обхода
                pass
            return True

        if not self.u32.EnumWindows(proto(cb), 0):
            raise WindowApiError("api_error", f"EnumWindows failed ({self.ct.get_last_error()})")
        return out

    def get_info(self, hwnd: int) -> WindowInfo | None:
        if not self.u32.IsWindow(hwnd):
            return None
        return self._info(hwnd, 0, self.u32.GetForegroundWindow() or 0)

    def get_foreground_info(self) -> WindowInfo | None:
        """Read the *actual* foreground HWND, including owned app popups.

        EnumWindows can omit a legitimate popup even when Windows activates it.
        A normal window matching is still required by WindowManager before this
        observation can prove that a particular application is foreground.
        """
        hwnd = int(self.u32.GetForegroundWindow() or 0)
        if not hwnd or not self.u32.IsWindow(hwnd) or not self.u32.IsWindowVisible(hwnd):
            return None
        try:
            info = self._info(hwnd, 0, hwnd)
            return info if self.u32.GetForegroundWindow() == hwnd else None
        except (OSError, ValueError):
            return None

    def is_window(self, hwnd: int) -> bool:
        return bool(self.u32.IsWindow(hwnd))

    def show(self, hwnd: int, cmd: int) -> None:
        if not self.u32.IsWindow(hwnd):
            raise WindowApiError("gone")
        self.u32.ShowWindow(hwnd, cmd)

    def _attach_for_activation(self, hwnd: int) -> None:
        """One bounded Win32 activation attempt, without changing global focus policy.

        A workflow's worker thread isn't necessarily the thread that received
        the user's last click. Attach only during the native calls, detach in
        ``finally``, and let the manager verify the *actual* foreground HWND.
        """
        u = self.u32
        caller = int(self.k32.GetCurrentThreadId() or 0)
        foreground = int(u.GetForegroundWindow() or 0)
        threads = []
        if foreground:
            threads.append(int(u.GetWindowThreadProcessId(foreground, None) or 0))
        threads.append(int(u.GetWindowThreadProcessId(hwnd, None) or 0))
        attached = []
        try:
            for tid in dict.fromkeys(threads):
                if caller and tid and caller != tid and u.AttachThreadInput(caller, tid, True):
                    attached.append(tid)
            u.SetForegroundWindow(hwnd)
            # SetActiveWindow only operates on the caller's input queue (or
            # one temporarily attached to it); never call it otherwise.
            if attached and threads[-1] in attached:
                u.SetActiveWindow(hwnd)
        finally:
            for tid in reversed(attached):
                u.AttachThreadInput(caller, tid, False)

    def focus(self, hwnd: int) -> bool:
        u = self.u32
        if not u.IsWindow(hwnd):
            raise WindowApiError("gone")
        if u.IsIconic(hwnd):
            u.ShowWindow(hwnd, SW_RESTORE)
        if self._same_foreground_surface(hwnd, u.GetForegroundWindow() or 0):
            return True
        # A window moved to the top of the Z order is NOT necessarily focused.
        # Do the least invasive activation first; never report success based on
        # BringWindowToTop alone.
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
        if self._same_foreground_surface(hwnd, u.GetForegroundWindow() or 0):
            return True
        self._attach_for_activation(hwnd)
        return self._same_foreground_surface(hwnd, u.GetForegroundWindow() or 0)

    def activate_caption(self, hwnd: int) -> bool:
        """Last-resort *safe* user-style focus of a genuine native title bar.

        No arbitrary window coordinates are clicked: hit-testing must identify
        HTCAPTION and WindowFromPoint must identify the same window surface.
        This is only called after ordinary focus failed for an explicitly
        requested application, never for background operations or unknown UI.
        The manager still verifies the foreground after this action.
        """
        u, ct, wt = self.u32, self.ct, self.wt
        try:
            if not u.IsWindow(hwnd) or not u.IsWindowVisible(hwnd) or u.IsIconic(hwnd):
                return False
            style = int(u.GetWindowLongW(hwnd, -16)) & 0xFFFFFFFF
            exstyle = int(u.GetWindowLongW(hwnd, -20)) & 0xFFFFFFFF
            if not style & 0x00C00000 or exstyle & 0x08000000:  # WS_CAPTION / WS_EX_NOACTIVATE
                return False
            rect = wt.RECT()
            if not u.GetWindowRect(hwnd, ct.byref(rect)):
                return False
            width, height = rect.right - rect.left, rect.bottom - rect.top
            if width < 240 or height < 160:
                return False
            x, y = rect.left + width // 2, rect.top + 18
            if not (-32768 <= x <= 32767 and -32768 <= y <= 32767):
                return False

            # This is not a way to bypass secure desktops or user input.
            for key in (0x01, 0x02, 0x10, 0x11, 0x12):  # mouse buttons, Shift, Ctrl, Alt
                if int(u.GetAsyncKeyState(key)) & 0x8000:
                    return False
            point = wt.POINT(x, y)
            top = int(u.WindowFromPoint(point) or 0)
            if not top or (top != hwnd and int(u.GetAncestor(top, 3) or top) !=
                           int(u.GetAncestor(hwnd, 3) or hwnd)):
                return False  # another window is physically covering the caption
            result = ct.c_size_t(0)
            lp = (x & 0xFFFF) | ((y & 0xFFFF) << 16)
            if not u.SendMessageTimeoutW(hwnd, 0x0084, 0, lp, 0x0002, 200,
                                         ct.byref(result)) or int(result.value) != 2:  # HTCAPTION
                return False
            original = wt.POINT()
            if not u.GetCursorPos(ct.byref(original)) or not u.SetCursorPos(x, y):
                return False
            try:
                u.mouse_event(0x0002, 0, 0, 0, 0)  # left down
                u.mouse_event(0x0004, 0, 0, 0, 0)  # left up
            finally:
                position = wt.POINT()
                if u.GetCursorPos(ct.byref(position)) and (position.x, position.y) == (x, y):
                    u.SetCursorPos(original.x, original.y)
            return True  # click attempted, NOT a foreground success assertion
        except (OSError, ValueError, TypeError, AttributeError):
            return False

    def bounds(self, hwnd: int) -> tuple[int, int, int, int]:
        rect = self.wt.RECT()
        if not self.u32.GetWindowRect(hwnd, self.ct.byref(rect)):
            raise WindowApiError("api_error", "could not read window bounds")
        return rect.left, rect.top, rect.right, rect.bottom

    def tile(self, hwnd: int, right: bool) -> tuple[int, int, int, int]:
        monitor = self.u32.MonitorFromWindow(hwnd, 2)  # nearest monitor
        info = self._monitor_info()
        info.cbSize = self.ct.sizeof(info)
        if not monitor or not self.u32.GetMonitorInfoW(monitor, self.ct.byref(info)):
            raise WindowApiError("api_error", "could not read monitor working area")
        work = info.rcWork
        middle = work.left + (work.right - work.left) // 2
        left, edge = (middle, work.right) if right else (work.left, middle)
        self.u32.ShowWindow(hwnd, SW_RESTORE)
        flags = 0x0010 | 0x0004  # SWP_NOACTIVATE | SWP_NOZORDER
        if not self.u32.SetWindowPos(hwnd, None, left, work.top, edge - left, work.bottom - work.top, flags):
            raise WindowApiError("api_error", "could not position window")
        return left, work.top, edge, work.bottom

    def request_close(self, hwnd: int) -> None:
        if not self.u32.IsWindow(hwnd):
            raise WindowApiError("gone")
        if not self.u32.PostMessageW(hwnd, 0x0010, 0, 0):             # WM_CLOSE
            err = self.ct.get_last_error()
            raise WindowApiError("access_denied" if err == 5 else "api_error", f"PostMessage failed ({err})")
