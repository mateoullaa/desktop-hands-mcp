"""Thin ctypes bindings to Win32. The only module that calls the real OS.

Everything above this layer takes an `api` object, so unit tests pass a fake and never touch the
real desktop.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import time
from dataclasses import dataclass

# (DPI_AWARENESS_CONTEXT)-4
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SM_CXSCREEN = 0
SM_CYSCREEN = 1
SW_RESTORE = 9
TOKEN_QUERY = 0x0008
TOKEN_INTEGRITY_LEVEL = 25  # TOKEN_INFORMATION_CLASS.TokenIntegrityLevel
GA_ROOT = 2
GA_ROOTOWNER = 3
CF_UNICODETEXT = 13


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wt.DWORD)]


class _TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [("Label", _SID_AND_ATTRIBUTES)]


class DpiAwarenessError(RuntimeError):
    pass


def set_dpi_awareness(user32) -> None:
    """Declare per-monitor-v2 DPI awareness. Raises if the process does not end up in that mode.

    Must run before any screen or coordinate call. Fails closed: with the wrong mode, every
    coordinate the server maps would be off.
    """
    pmv2 = ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)
    if user32.SetProcessDpiAwarenessContext(pmv2):
        return
    # Already set (e.g. by a manifest) returns FALSE: accept it only if it is the mode we want.
    current = user32.GetThreadDpiAwarenessContext()
    if user32.AreDpiAwarenessContextsEqual(current, pmv2):
        return
    raise DpiAwarenessError("could not set per-monitor-v2 DPI awareness")


def load_user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    user32.SetProcessDpiAwarenessContext.restype = wt.BOOL
    user32.GetThreadDpiAwarenessContext.argtypes = []
    user32.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p
    user32.AreDpiAwarenessContextsEqual.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.AreDpiAwarenessContextsEqual.restype = wt.BOOL
    user32.EnumWindows.argtypes = [_ENUM_PROC, wt.LPARAM]
    user32.EnumWindows.restype = wt.BOOL
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.IsIconic.argtypes = [wt.HWND]
    user32.IsIconic.restype = wt.BOOL
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.GetWindowRect.restype = wt.BOOL
    user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wt.HWND
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.IsWindow.argtypes = [wt.HWND]
    user32.IsWindow.restype = wt.BOOL
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.BringWindowToTop.argtypes = [wt.HWND]
    user32.BringWindowToTop.restype = wt.BOOL
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
    user32.AttachThreadInput.restype = wt.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
    user32.GetCursorPos.restype = wt.BOOL
    user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    user32.RegisterHotKey.restype = wt.BOOL
    user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wt.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    user32.GetMessageW.restype = ctypes.c_int  # BOOL in the header, but it returns -1 on error
    user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostThreadMessageW.restype = wt.BOOL
    user32.WindowFromPoint.argtypes = [wt.POINT]
    user32.WindowFromPoint.restype = wt.HWND
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
    user32.GetClipboardSequenceNumber.argtypes = []
    user32.GetClipboardSequenceNumber.restype = wt.DWORD
    user32.GetClipboardOwner.argtypes = []
    user32.GetClipboardOwner.restype = wt.HWND
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wt.BOOL
    user32.GetClipboardData.argtypes = [wt.UINT]
    user32.GetClipboardData.restype = wt.HANDLE
    from desktop_hands.sendinput import INPUT

    user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wt.UINT
    return user32


_ENUM_PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

APP_PATHS_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"


def _registered_app_path(exe: str) -> str | None:
    """The App Paths registration for `exe` (HKLM, then HKCU). Read-only."""
    import winreg

    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, rf"{APP_PATHS_KEY}\{exe}") as key:
                value, _ = winreg.QueryValueEx(key, "")
        except OSError:
            continue
        if isinstance(value, str) and value.strip():
            return os.path.expandvars(value.strip().strip('"'))
    return None


def resolve_app(exe: str, environ=os.environ,
                registered=_registered_app_path) -> str | None:
    """Absolute path of an allowlisted app, or None. Notepad from %SystemRoot%\\System32, Edge
    from its App Paths registration. The path must be absolute and exist."""
    if exe == "notepad.exe":
        root = environ.get("SystemRoot") or environ.get("windir")
        path = os.path.join(root, "System32", "notepad.exe") if root else None
    elif exe == "msedge.exe":
        path = registered(exe)
    else:
        return None
    # The basename must match too: an HKCU App Paths entry is user-writable and could point at
    # any existing file.
    if (path and os.path.isabs(path) and os.path.isfile(path)
            and os.path.basename(path).lower() == exe):
        return path
    return None


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int


class Win32:
    """Real read-only window queries. Same method names as the fakes in tests/."""

    def __init__(self) -> None:
        self.user32 = load_user32()
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
        self.kernel32.OpenProcess.restype = wt.HANDLE
        self.kernel32.QueryFullProcessImageNameW.argtypes = [
            wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
        self.kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
        self.kernel32.CloseHandle.argtypes = [wt.HANDLE]
        self.kernel32.CloseHandle.restype = wt.BOOL
        self.kernel32.GetCurrentThreadId.argtypes = []
        self.kernel32.GetCurrentThreadId.restype = wt.DWORD
        self.kernel32.GetCurrentProcess.argtypes = []
        self.kernel32.GetCurrentProcess.restype = wt.HANDLE
        self.kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
        self.kernel32.GlobalLock.restype = ctypes.c_void_p
        self.kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
        self.kernel32.GlobalUnlock.restype = wt.BOOL
        self.kernel32.GlobalSize.argtypes = [wt.HGLOBAL]
        self.kernel32.GlobalSize.restype = ctypes.c_size_t
        self.advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self.advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
        self.advapi32.OpenProcessToken.restype = wt.BOOL
        self.advapi32.GetTokenInformation.argtypes = [
            wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
        self.advapi32.GetTokenInformation.restype = wt.BOOL
        self.advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
        self.advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
        self.advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wt.DWORD]
        self.advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wt.DWORD)
        self.dwmapi = ctypes.WinDLL("dwmapi")
        self.dwmapi.DwmGetWindowAttribute.argtypes = [
            wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
        self.dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    def top_level_windows(self) -> list[int]:
        found: list[int] = []

        def cb(hwnd, _lparam):
            found.append(hwnd)
            return True

        self.user32.EnumWindows(_ENUM_PROC(cb), 0)
        return found

    def is_visible(self, hwnd: int) -> bool:
        return bool(self.user32.IsWindowVisible(hwnd))

    def is_cloaked(self, hwnd: int) -> bool:
        value = ctypes.c_int(0)
        hr = self.dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value))
        return hr == 0 and value.value != 0

    def is_tool_window(self, hwnd: int) -> bool:
        return bool(self.user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW)

    def is_minimized(self, hwnd: int) -> bool:
        return bool(self.user32.IsIconic(hwnd))

    def title(self, hwnd: int) -> str:
        n = self.user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        self.user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def class_name(self, hwnd: int) -> str:
        buf = ctypes.create_unicode_buffer(256)
        self.user32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def pid(self, hwnd: int) -> int:
        pid = wt.DWORD(0)
        self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value

    def process_name(self, pid: int) -> str | None:
        handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(len(buf))
            if not self.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return None
            return os.path.basename(buf.value)
        finally:
            self.kernel32.CloseHandle(handle)

    def rect(self, hwnd: int) -> Rect:
        r = wt.RECT()
        self.user32.GetWindowRect(hwnd, ctypes.byref(r))
        return Rect(r.left, r.top, r.right, r.bottom)

    def foreground(self) -> int | None:
        return self.user32.GetForegroundWindow()

    def cursor_pos(self) -> tuple[int, int] | None:
        """Cursor in physical pixels (the process is per-monitor-v2 aware). None if unreadable,
        e.g. while the secure desktop (UAC, lock screen) is up."""
        pt = wt.POINT()
        if not self.user32.GetCursorPos(ctypes.byref(pt)):
            return None
        return pt.x, pt.y

    def primary_monitor(self) -> Rect:
        """The primary monitor in physical pixels (its origin is always 0,0 on Windows)."""
        w = self.user32.GetSystemMetrics(SM_CXSCREEN)
        h = self.user32.GetSystemMetrics(SM_CYSCREEN)
        if w <= 0 or h <= 0:
            raise RuntimeError("could not read the primary monitor size")
        return Rect(0, 0, w, h)

    def is_window(self, hwnd: int) -> bool:
        return bool(self.user32.IsWindow(hwnd))

    def restore(self, hwnd: int) -> None:
        self.user32.ShowWindow(hwnd, SW_RESTORE)

    def set_foreground(self, hwnd: int) -> None:
        """SetForegroundWindow past the foreground lock by attaching to the foreground thread's
        input queue. Sends no input events. The caller verifies with foreground()."""
        fg = self.user32.GetForegroundWindow()
        fg_thread = self.user32.GetWindowThreadProcessId(fg, None) if fg else 0
        me = self.kernel32.GetCurrentThreadId()
        attached = bool(fg_thread and fg_thread != me
                        and self.user32.AttachThreadInput(me, fg_thread, True))
        try:
            self.user32.BringWindowToTop(hwnd)
            self.user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                self.user32.AttachThreadInput(me, fg_thread, False)

    def _token_integrity(self, process_handle) -> int | None:
        token = wt.HANDLE()
        if not self.advapi32.OpenProcessToken(process_handle, TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            size = wt.DWORD(0)
            self.advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, None, 0,
                                              ctypes.byref(size))
            if size.value == 0:
                return None
            buf = ctypes.create_string_buffer(size.value)
            if not self.advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, buf, size,
                                                     ctypes.byref(size)):
                return None
            sid = ctypes.cast(buf, ctypes.POINTER(_TOKEN_MANDATORY_LABEL)).contents.Label.Sid
            count = self.advapi32.GetSidSubAuthorityCount(sid).contents.value
            if count == 0:
                return None
            return self.advapi32.GetSidSubAuthority(sid, count - 1).contents.value
        finally:
            self.kernel32.CloseHandle(token)

    def integrity_level(self, pid: int) -> int | None:
        """Mandatory integrity RID of `pid` (0x2000 Medium, 0x3000 High...), None if unreadable."""
        handle = self.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            return self._token_integrity(handle)
        finally:
            self.kernel32.CloseHandle(handle)

    def own_integrity_level(self) -> int | None:
        return self._token_integrity(self.kernel32.GetCurrentProcess())

    def explorer_locations(self) -> dict[int, list[str]] | None:
        """Explorer HWND → LocationURL of each of its tabs, via Shell.Application. None on any
        failure (callers then treat every Explorer window as confidential)."""
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()  # per thread; safe to repeat
            shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
            wins = shell.Windows()
            out: dict[int, list[str]] = {}
            for i in range(wins.Count):
                w = wins.Item(i)
                if w is None:
                    continue
                out.setdefault(int(w.HWND), []).append(str(w.LocationURL or ""))
            return out
        except Exception:  # COM errors come in many types; any of them means "can't tell"
            return None

    def window_at(self, x: int, y: int) -> int | None:
        """Top-level (root) window under physical pixel (x, y), or None."""
        hwnd = self.user32.WindowFromPoint(wt.POINT(x, y))
        if not hwnd:
            return None
        return self.user32.GetAncestor(hwnd, GA_ROOT) or None

    def clipboard_sequence(self) -> int:
        return int(self.user32.GetClipboardSequenceNumber())

    def clipboard_owner(self) -> int | None:
        """The window that owns the clipboard (set by the app that copied), or None."""
        return self.user32.GetClipboardOwner() or None

    def root_owner(self, hwnd: int) -> int | None:
        """GA_ROOTOWNER: the top of the owner chain (a menu's or dropdown's app window)."""
        return self.user32.GetAncestor(hwnd, GA_ROOTOWNER) or None

    def clipboard_text(self, max_chars: int) -> str | None:
        """CF_UNICODETEXT, at most `max_chars` characters (never the whole of a huge clipboard),
        or None if the clipboard has no text or can't be opened."""
        for _ in range(5):  # another app may hold the clipboard open for a moment
            if self.user32.OpenClipboard(None):
                break
            time.sleep(0.05)
        else:
            return None
        try:
            handle = self.user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = self.kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                # Bound the read by the block size and by max_chars.
                units = min(self.kernel32.GlobalSize(handle) // 2, max_chars)
                return ctypes.wstring_at(ptr, units).split(chr(0), 1)[0]
            finally:
                self.kernel32.GlobalUnlock(handle)
        finally:
            self.user32.CloseClipboard()

    def launch(self, exe: str) -> None:
        """Start an allowlisted app by its absolute path, with no arguments. Never by bare name:
        ShellExecute would look in the working directory first. Raises FileNotFoundError when
        the path can't be resolved. Only actions.APPS values reach here."""
        path = resolve_app(exe)
        if path is None:
            raise FileNotFoundError(exe)
        os.startfile(path)

    def hotkey_api(self) -> "HotkeyApi":
        return HotkeyApi(self.user32, self.kernel32)

    def capture(self, region: Rect) -> bytes:
        """Raw RGB bytes of `region`, held in memory only (callers never write them to disk)."""
        import mss

        box = {"left": region.left, "top": region.top,
               "width": region.right - region.left, "height": region.bottom - region.top}
        with mss.mss() as sct:
            return sct.grab(box).rgb


WM_QUIT = 0x0012


class HotkeyApi:
    """RegisterHotKey + a message loop, for killswitch.Hotkey. Every method except post_quit must
    run on the one thread that owns the loop: a thread hotkey (hWnd NULL) posts WM_HOTKEY to the
    queue of the thread that registered it."""

    def __init__(self, user32, kernel32) -> None:
        self.user32 = user32
        self.kernel32 = kernel32

    def thread_id(self) -> int:
        return self.kernel32.GetCurrentThreadId()

    def register(self, hotkey_id: int, mods: int, vk: int) -> bool:
        return bool(self.user32.RegisterHotKey(None, hotkey_id, mods, vk))

    def unregister(self, hotkey_id: int) -> None:
        self.user32.UnregisterHotKey(None, hotkey_id)

    def get_message(self) -> tuple[int, int, int]:
        """Blocks. Returns (GetMessageW's result, message, wParam): 0 = WM_QUIT, -1 = error."""
        msg = wt.MSG()
        ret = self.user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
        return ret, msg.message, msg.wParam

    def post_quit(self, thread_id: int) -> None:
        self.user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
