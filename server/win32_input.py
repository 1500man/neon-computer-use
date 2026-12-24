"""DPI-aware Windows native input, clipboard, and window management via Win32 ctypes.

Zero external dependencies beyond Python's standard library.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time
from dataclasses import dataclass
from typing import Optional

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
dwmapi = ctypes.windll.dwmapi
psapi = ctypes.windll.psapi

# Ensure 64-bit pointer/handle return & arg types are declared safely.
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
kernel32.GlobalUnlock.restype = wt.BOOL
kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
kernel32.GlobalFree.restype = wt.HGLOBAL
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL

user32.OpenClipboard.argtypes = [wt.HWND]
user32.OpenClipboard.restype = wt.BOOL
user32.CloseClipboard.argtypes = []
user32.CloseClipboard.restype = wt.BOOL
user32.EmptyClipboard.argtypes = []
user32.EmptyClipboard.restype = wt.BOOL
user32.GetClipboardData.argtypes = [wt.UINT]
user32.GetClipboardData.restype = wt.HANDLE
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
user32.IsClipboardFormatAvailable.argtypes = [wt.UINT]
user32.IsClipboardFormatAvailable.restype = wt.BOOL
user32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wt.UINT

# DPI awareness constants
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
DWMWA_EXTENDED_FRAME_BOUNDS = 9

# System metrics
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79
SM_CXSCREEN = 0
SM_CYSCREEN = 1

# Clipboard
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

# Window messages / ShowWindow / SetWindowPos
SW_SHOW = 5
SW_RESTORE = 9
GA_ROOT = 2
HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_SHOWWINDOW = 0x0040
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# SendInput structures
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x01000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wt.DWORD),
        ("wParamL", wt.WORD),
        ("wParamH", wt.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wt.DWORD),
        ("union", _INPUT_UNION),
    ]


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.SetWindowPos.argtypes = [wt.HWND, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.WindowFromPoint.argtypes = [wt.POINT]
user32.WindowFromPoint.restype = wt.HWND
user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
user32.GetAncestor.restype = wt.HWND


class FailsafeTriggeredError(RuntimeError):
    """Raised when the user moves the mouse cursor to the top-left failsafe corner."""


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(1, self.right - self.left)

    @property
    def height(self) -> int:
        return max(1, self.bottom - self.top)

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.left, self.top, self.right, self.bottom)

    def to_dict(self) -> dict[str, int]:
        return {
            "left": self.left,
            "top": self.top,
            "right": self.right,
            "bottom": self.bottom,
            "width": self.width,
            "height": self.height,
        }


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    process_name: str
    rect: Rect
    is_active: bool

    def to_dict(self) -> dict:
        return {
            "hwnd": self.hwnd,
            "title": self.title,
            "process": self.process_name,
            "rect": self.rect.to_dict(),
            "is_active": self.is_active,
        }


# Virtual key map (case-insensitive names -> Windows VK code)
VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "bs": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "menu": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "arrowleft": 0x25,
    "up": 0x26,
    "arrowup": 0x26,
    "right": 0x27,
    "arrowright": 0x27,
    "down": 0x28,
    "arrowdown": 0x28,
    "printscreen": 0x2C,
    "prtsc": 0x2C,
    "insert": 0x2D,
    "ins": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "lwin": 0x5B,
    "meta": 0x5B,
    "super": 0x5B,
    "cmd": 0x5B,
    "rwin": 0x5C,
    "apps": 0x5D,
    "contextmenu": 0x5D,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "minus": 0xBD,
    "-": 0xBD,
    "equal": 0xBB,
    "plus": 0xBB,
    "=": 0xBB,
    "comma": 0xBC,
    ",": 0xBC,
    "period": 0xBE,
    ".": 0xBE,
    "slash": 0xBF,
    "/": 0xBF,
    "semicolon": 0xBA,
    ";": 0xBA,
    "bracketleft": 0xDB,
    "[": 0xDB,
    "backslash": 0xDC,
    "\\": 0xDC,
    "bracketright": 0xDD,
    "]": 0xDD,
    "quote": 0xDE,
    "'": 0xDE,
    "grave": 0xC0,
    "`": 0xC0,
}

for _i in range(1, 25):
    VK_MAP[f"f{_i}"] = 0x6F + _i
for _c in "0123456789":
    VK_MAP[_c] = ord(_c)
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_c] = ord(_c.upper())

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D,
}


def enable_dpi_awareness() -> str:
    """Enable Per-Monitor V2 DPI awareness so capture and input share 1:1 physical pixels."""
    try:
        fn = user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wt.BOOL
        if fn(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            return "PER_MONITOR_AWARE_V2"
    except Exception:
        pass
    try:
        shcore = ctypes.windll.shcore
        if shcore.SetProcessDpiAwareness(2) == 0:
            return "PROCESS_PER_MONITOR_DPI_AWARE"
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
        return "PROCESS_SYSTEM_DPI_AWARE"
    except Exception:
        return "UNKNOWN"


def get_primary_screen_rect() -> Rect:
    w = user32.GetSystemMetrics(SM_CXSCREEN)
    h = user32.GetSystemMetrics(SM_CYSCREEN)
    return Rect(0, 0, max(1, w), max(1, h))


def get_virtual_screen_rect() -> Rect:
    x = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    y = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    if w <= 0 or h <= 0:
        return get_primary_screen_rect()
    return Rect(x, y, x + w, y + h)


def get_cursor_pos() -> tuple[int, int]:
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return (int(pt.x), int(pt.y))


def check_failsafe(enabled: bool = True, corner_px: int = 4) -> None:
    """Abort immediately if the physical mouse cursor is parked at top-left (0..4, 0..4)."""
    if not enabled:
        return
    x, y = get_cursor_pos()
    if 0 <= x <= corner_px and 0 <= y <= corner_px:
        raise FailsafeTriggeredError(
            f"Failsafe triggered: cursor is at top-left corner ({x}, {y}). "
            "Move the mouse away from (0, 0) to resume."
        )


def denormalize_point(norm_x: float, norm_y: float, scope: Rect) -> tuple[int, int]:
    """Convert Gemini 0..1000 normalized coordinates into physical screen pixel coordinates."""
    cx = max(0.0, min(1000.0, float(norm_x)))
    cy = max(0.0, min(1000.0, float(norm_y)))
    px = scope.left + int(round((cx / 1000.0) * max(1, scope.width - 1)))
    py = scope.top + int(round((cy / 1000.0) * max(1, scope.height - 1)))
    return (px, py)


def normalize_point(px: int, py: int, scope: Rect) -> tuple[int, int]:
    """Convert physical pixel coordinates into Gemini 0..1000 normalized integer coordinates."""
    nx = int(round(((px - scope.left) / max(1, scope.width)) * 1000.0))
    ny = int(round(((py - scope.top) / max(1, scope.height)) * 1000.0))
    return (max(0, min(1000, nx)), max(0, min(1000, ny)))


def _pixel_to_abs_virtual(px: int, py: int) -> tuple[int, int]:
    virt = get_virtual_screen_rect()
    abs_x = int(round(((px - virt.left) * 65535.0) / max(1, virt.width - 1)))
    abs_y = int(round(((py - virt.top) * 65535.0) / max(1, virt.height - 1)))
    return (max(0, min(65535, abs_x)), max(0, min(65535, abs_y)))


def _send_inputs(inputs: list[INPUT]) -> int:
    if not inputs:
        return 0
    arr = (INPUT * len(inputs))(*inputs)
    return int(user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)))


def _mouse_input(dx: int, dy: int, flags: int, mouse_data: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=mouse_data, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def _key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.union.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def move_mouse(px: int, py: int, failsafe: bool = True) -> None:
    check_failsafe(failsafe)
    ax, ay = _pixel_to_abs_virtual(px, py)
    _send_inputs([_mouse_input(ax, ay, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)])


def click_pixel(
    px: int,
    py: int,
    button: str = "left",
    clicks: int = 1,
    hover_only: bool = False,
    failsafe: bool = True,
) -> None:
    check_failsafe(failsafe)
    move_mouse(px, py, failsafe=failsafe)
    if hover_only:
        return

    btn = button.lower()
    if btn == "left":
        down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
    elif btn == "right":
        down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    elif btn == "middle":
        down, up = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    else:
        raise ValueError(f"Unsupported mouse button: {button}")

    ax, ay = _pixel_to_abs_virtual(px, py)
    base_flags = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    for i in range(max(1, clicks)):
        check_failsafe(failsafe)
        _send_inputs([
            _mouse_input(ax, ay, base_flags | down),
            _mouse_input(ax, ay, base_flags | up),
        ])
        if i + 1 < clicks:
            time.sleep(0.05)


def drag_pixel(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    steps: int = 12,
    duration_ms: int = 250,
    failsafe: bool = True,
) -> None:
    check_failsafe(failsafe)
    move_mouse(start_x, start_y, failsafe=failsafe)
    time.sleep(0.03)
    ax, ay = _pixel_to_abs_virtual(start_x, start_y)
    base = MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    _send_inputs([_mouse_input(ax, ay, base | MOUSEEVENTF_LEFTDOWN)])
    try:
        n = max(2, steps)
        step_sleep = max(0.005, (duration_ms / 1000.0) / n)
        for i in range(1, n + 1):
            check_failsafe(failsafe)
            t = i / n
            ix = int(round(start_x + (end_x - start_x) * t))
            iy = int(round(start_y + (end_y - start_y) * t))
            mx, my = _pixel_to_abs_virtual(ix, iy)
            _send_inputs([_mouse_input(mx, my, base | MOUSEEVENTF_MOVE)])
            time.sleep(step_sleep)
    finally:
        ex, ey = _pixel_to_abs_virtual(end_x, end_y)
        _send_inputs([_mouse_input(ex, ey, base | MOUSEEVENTF_LEFTUP)])


def scroll_pixel(
    px: Optional[int],
    py: Optional[int],
    direction: str = "down",
    amount: int = 3,
    failsafe: bool = True,
) -> None:
    check_failsafe(failsafe)
    if px is not None and py is not None:
        move_mouse(px, py, failsafe=failsafe)
        time.sleep(0.02)

    d = direction.lower()
    notches = max(1, int(amount))
    wheel_delta = 120 * notches
    if d == "up":
        flags, delta = MOUSEEVENTF_WHEEL, wheel_delta
    elif d == "down":
        flags, delta = MOUSEEVENTF_WHEEL, -wheel_delta
    elif d == "right":
        flags, delta = MOUSEEVENTF_HWHEEL, wheel_delta
    elif d == "left":
        flags, delta = MOUSEEVENTF_HWHEEL, -wheel_delta
    else:
        raise ValueError(f"Unsupported scroll direction: {direction}")

    # Convert signed delta to unsigned 32-bit DWORD
    _send_inputs([_mouse_input(0, 0, flags, mouse_data=delta & 0xFFFFFFFF)])


def parse_key_combination(combo: str) -> list[int]:
    """Parse key combination strings like 'Ctrl+Shift+S' or 'Enter' into VK codes."""
    raw_parts = [p.strip() for p in combo.replace("-", "+").split("+") if p.strip()]
    if not raw_parts:
        raise ValueError("Empty key combination")
    vks: list[int] = []
    for part in raw_parts:
        key = part.lower()
        if key in VK_MAP:
            vks.append(VK_MAP[key])
        else:
            raise ValueError(f"Unknown key name: '{part}' in '{combo}'")
    return vks


def send_key_combination(combo: str, failsafe: bool = True) -> None:
    check_failsafe(failsafe)
    vks = parse_key_combination(combo)
    inputs: list[INPUT] = []
    for vk in vks:
        flags = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
        inputs.append(_key_input(vk=vk, flags=flags))
    for vk in reversed(vks):
        flags = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0)
        inputs.append(_key_input(vk=vk, flags=flags))
    _send_inputs(inputs)


def _get_clipboard_text() -> Optional[str]:
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return None
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _set_clipboard_dword_flag(format_name: str, value: int) -> None:
    """Attach a Windows clipboard privacy flag (e.g., disable Clipboard History / Cloud Sync)."""
    fmt = user32.RegisterClipboardFormatW(format_name)
    if not fmt:
        return
    h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, 4)
    if not h_mem:
        return
    ptr = kernel32.GlobalLock(h_mem)
    if not ptr:
        kernel32.GlobalFree(h_mem)
        return
    try:
        data = int(value).to_bytes(4, "little")
        ctypes.memmove(ptr, data, 4)
    finally:
        kernel32.GlobalUnlock(h_mem)
    if not user32.SetClipboardData(fmt, h_mem):
        kernel32.GlobalFree(h_mem)


def _set_clipboard_text(text: str, exclude_from_history: bool = True) -> bool:
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        encoded = text.encode("utf-16-le") + b"\x00\x00"
        h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not h_mem:
            return False
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            kernel32.GlobalFree(h_mem)
            return False
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(h_mem)
        if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
            return False
        if exclude_from_history:
            # Prevent Windows Clipboard History (Win+V) and Cloud Sync from recording pasted text.
            _set_clipboard_dword_flag("ExcludeClipboardContentFromMonitorProcessing", 1)
            _set_clipboard_dword_flag("CanIncludeInClipboardHistory", 0)
            _set_clipboard_dword_flag("CanUploadToCloudClipboard", 0)
        return True
    finally:
        user32.CloseClipboard()


def send_unicode_text(text: str, method: str = "auto", failsafe: bool = True) -> str:
    """Type arbitrary Unicode text (including Japanese) reliably regardless of IME state."""
    check_failsafe(failsafe)
    if not text:
        return "noop"

    use_paste = method == "paste" or (
        method == "auto" and (len(text) > 36 or "\n" in text or any(ord(ch) > 0xFFFF for ch in text))
    )
    if use_paste:
        previous = _get_clipboard_text()
        if _set_clipboard_text(text):
            time.sleep(0.03)
            send_key_combination("Ctrl+V", failsafe=failsafe)
            time.sleep(0.08)
            if previous is not None:
                _set_clipboard_text(previous)
            return "clipboard_paste"

    # Direct SendInput KEYEVENTF_UNICODE (works for BMP chars including Japanese Kanji/Kana)
    inputs: list[INPUT] = []
    for ch in text:
        if ch == "\n":
            inputs.append(_key_input(vk=0x0D, flags=0))
            inputs.append(_key_input(vk=0x0D, flags=KEYEVENTF_KEYUP))
            continue
        if ch == "\t":
            inputs.append(_key_input(vk=0x09, flags=0))
            inputs.append(_key_input(vk=0x09, flags=KEYEVENTF_KEYUP))
            continue
        utf16 = ch.encode("utf-16-le")
        for idx in range(0, len(utf16), 2):
            code_unit = int.from_bytes(utf16[idx : idx + 2], "little")
            inputs.append(_key_input(vk=0, scan=code_unit, flags=KEYEVENTF_UNICODE))
            inputs.append(_key_input(vk=0, scan=code_unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
    _send_inputs(inputs)
    return "unicode_sendinput"


def get_window_rect(hwnd: int) -> Optional[Rect]:
    if not hwnd or not user32.IsWindow(hwnd):
        return None
    rect = wt.RECT()
    # Prefer DWM extended frame bounds to exclude invisible Windows 11 drop-shadow margins.
    try:
        res = dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd),
            wt.DWORD(DWMWA_EXTENDED_FRAME_BOUNDS),
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if res == 0 and rect.right > rect.left and rect.bottom > rect.top:
            return Rect(rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass
    if user32.GetWindowRect(hwnd, ctypes.byref(rect)) and rect.right > rect.left and rect.bottom > rect.top:
        return Rect(rect.left, rect.top, rect.right, rect.bottom)
    return None


def get_window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def get_window_process_name(hwnd: int) -> str:
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h_proc:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = wt.DWORD(260)
        if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    except Exception:
        return ""
    finally:
        kernel32.CloseHandle(h_proc)


def get_foreground_window_info() -> Optional[WindowInfo]:
    hwnd = int(user32.GetForegroundWindow())
    if not hwnd:
        return None
    rect = get_window_rect(hwnd)
    if rect is None:
        return None
    return WindowInfo(
        hwnd=hwnd,
        title=get_window_title(hwnd),
        process_name=get_window_process_name(hwnd),
        rect=rect,
        is_active=True,
    )


def list_visible_windows(limit: int = 30) -> list[WindowInfo]:
    fg = int(user32.GetForegroundWindow())
    results: list[WindowInfo] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        title = get_window_title(hwnd).strip()
        if not title:
            return True
        rect = get_window_rect(hwnd)
        if rect is None or rect.width < 60 or rect.height < 40:
            return True
        results.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                process_name=get_window_process_name(hwnd),
                rect=rect,
                is_active=(int(hwnd) == fg),
            )
        )
        return len(results) < limit

    user32.EnumWindows(_enum_cb, 0)
    return results


def is_window_foreground(hwnd: int) -> bool:
    return bool(hwnd) and int(user32.GetForegroundWindow()) == int(hwnd)


def get_top_window_at_point(px: int, py: int) -> int:
    """Return the root top-level HWND visible under screen pixel (px, py)."""
    child = user32.WindowFromPoint(wt.POINT(int(px), int(py)))
    if not child:
        return 0
    root = user32.GetAncestor(child, GA_ROOT)
    return int(root or child)


def is_point_owned_by_window(px: int, py: int, target_hwnd: int) -> bool:
    """Check whether screen pixel (px, py) belongs to target_hwnd (not occluded by another app)."""
    if not target_hwnd:
        return True
    top_hwnd = get_top_window_at_point(px, py)
    return top_hwnd == int(target_hwnd)


def activate_window(hwnd: int) -> bool:
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)

    fg_hwnd = user32.GetForegroundWindow()
    if int(fg_hwnd) == int(hwnd):
        return True

    # 1. Attach to the foreground thread so Windows 11 allows lifting an occluded window
    cur_tid = kernel32.GetCurrentThreadId()
    fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)
    attached_fg = False
    attached_target = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        if target_tid and target_tid != cur_tid and target_tid != fg_tid:
            attached_target = bool(user32.AttachThreadInput(cur_tid, target_tid, True))

        user32.BringWindowToTop(hwnd)
        user32.ShowWindow(hwnd, SW_SHOW)
        if user32.SetForegroundWindow(hwnd) and is_window_foreground(hwnd):
            return True

        # 2. Fallback: brief Alt tap + SwitchToThisWindow
        _send_inputs([_key_input(vk=0x12, flags=0), _key_input(vk=0x12, flags=KEYEVENTF_KEYUP)])
        try:
            user32.SwitchToThisWindow(hwnd, True)
        except Exception:
            pass
        if user32.SetForegroundWindow(hwnd) and is_window_foreground(hwnd):
            return True

        # 3. Final Z-order lift fallback: toggle TOPMOST -> NOTOPMOST to rise above occluding windows
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        return is_window_foreground(hwnd)
    finally:
        if attached_target:
            user32.AttachThreadInput(cur_tid, target_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)
