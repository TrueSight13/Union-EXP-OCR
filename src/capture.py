"""Screen enumeration, Windows DPI awareness, and live preview capture thread."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
import sys
import threading
import time

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

import cv2
import mss
import numpy as np

DEFAULT_TARGET_FPS: float = 60.0


def cap_stream_dimensions(
    src_w: int,
    src_h: int,
    max_height: int | None = None,
) -> tuple[int, int]:
    """Scale dimensions down proportionally only when source height exceeds max_height."""
    w = int(src_w)
    h = int(src_h)
    if w <= 0 or h <= 0:
        return max(0, w), max(0, h)
    if max_height is None:
        return w, h
    target_h = int(max_height)
    if target_h <= 0 or h <= target_h:
        return w, h
    scale = float(target_h) / float(h)
    out_h = max(2, target_h)
    out_w = max(2, int(round(w * scale)))
    return out_w, out_h


def _downscale_bgra_if_needed(
    bgra_bytes: bytes,
    w: int,
    h: int,
    max_height: int | None = None,
) -> tuple[bytes, int, int]:
    """Downscale raw BGRA frame bytes smoothly with INTER_LINEAR when exceeding max_height."""
    target_w, target_h = cap_stream_dimensions(w, h, max_height=max_height)
    if w <= 0 or h <= 0 or (target_w == w and target_h == h):
        return bgra_bytes, w, h
    arr = np.frombuffer(bgra_bytes, dtype=np.uint8).reshape((h, w, 4))
    resized = cv2.resize(arr, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
    return resized.tobytes(), target_w, target_h


def get_live_source_native_dims(source: "MonitorInfo | WindowInfo") -> tuple[int, int]:
    """Return unscaled native pixel dimensions for a monitor or window."""
    if isinstance(source, WindowInfo) and sys.platform == "win32":
        rect = wintypes.RECT()
        if _USER32.GetWindowRect(int(source.hwnd), ctypes.byref(rect)):
            w = int(rect.right - rect.left)
            h = int(rect.bottom - rect.top)
            if w > 0 and h > 0:
                return w, h
    return max(1, int(source.width)), max(1, int(source.height))


def get_live_source_stream_dims(
    source: "MonitorInfo | WindowInfo",
    max_height: int | None = None,
) -> tuple[int, int]:
    """Return live stream dimensions (optionally capped at max_height) for a monitor or window."""
    w, h = get_live_source_native_dims(source)
    return cap_stream_dimensions(w, h, max_height=max_height)
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtGui import QImage

if sys.platform == "win32":
    _USER32 = ctypes.WinDLL("user32", use_last_error=True)
    _GDI32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _DWMAPI = ctypes.WinDLL("dwmapi", use_last_error=True)
    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _ENUM_WINDOWS_PROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )

    _USER32.EnumWindows.argtypes = [_ENUM_WINDOWS_PROC, wintypes.LPARAM]
    _USER32.EnumWindows.restype = wintypes.BOOL
    _USER32.IsWindow.argtypes = [wintypes.HWND]
    _USER32.IsWindow.restype = wintypes.BOOL
    _USER32.IsWindowVisible.argtypes = [wintypes.HWND]
    _USER32.IsWindowVisible.restype = wintypes.BOOL
    _USER32.IsIconic.argtypes = [wintypes.HWND]
    _USER32.IsIconic.restype = wintypes.BOOL
    _USER32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    _USER32.GetWindowLongW.restype = wintypes.LONG
    _USER32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _USER32.GetWindowTextLengthW.restype = ctypes.c_int
    _USER32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _USER32.GetWindowTextW.restype = ctypes.c_int
    _USER32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _USER32.GetWindowRect.restype = wintypes.BOOL
    _USER32.GetDC.argtypes = [wintypes.HWND]
    _USER32.GetDC.restype = wintypes.HDC
    _USER32.GetWindowDC.argtypes = [wintypes.HWND]
    _USER32.GetWindowDC.restype = wintypes.HDC
    _USER32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    _USER32.ReleaseDC.restype = ctypes.c_int
    _USER32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
    _USER32.PrintWindow.restype = wintypes.BOOL

    _GDI32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _GDI32.CreateCompatibleDC.restype = wintypes.HDC
    _GDI32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    _GDI32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    _GDI32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _GDI32.SelectObject.restype = wintypes.HGDIOBJ
    _GDI32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _GDI32.DeleteObject.restype = wintypes.BOOL
    _GDI32.DeleteDC.argtypes = [wintypes.HDC]
    _GDI32.DeleteDC.restype = wintypes.BOOL
    _GDI32.GetDIBits.argtypes = [
        wintypes.HDC,
        wintypes.HBITMAP,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.UINT,
    ]
    _GDI32.GetDIBits.restype = ctypes.c_int

    _DWMAPI.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    _DWMAPI.DwmGetWindowAttribute.restype = ctypes.HRESULT

    _USER32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _USER32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _KERNEL32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _KERNEL32.OpenProcess.restype = wintypes.HANDLE
    _KERNEL32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _KERNEL32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _KERNEL32.CloseHandle.restype = wintypes.BOOL


def _get_window_process_name(hwnd: int) -> str:
    """Return lowercase executable basename (e.g. 'chrome.exe') for a Win32 window handle."""
    if sys.platform != "win32":
        return ""


def _is_window_process_elevated_blocked(hwnd: int) -> bool:
    """Return True when the target window's process blocks inspection (UIPI / Admin)."""
    if sys.platform != "win32":
        return False
    pid = wintypes.DWORD(0)
    _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return False
    ctypes.set_last_error(0)
    # PROCESS_QUERY_INFORMATION = 0x0400
    hproc = _KERNEL32.OpenProcess(0x0400, False, pid.value)
    err = ctypes.get_last_error()
    if hproc:
        _KERNEL32.CloseHandle(hproc)
        return False
    return err == 5  # ERROR_ACCESS_DENIED
    pid = wintypes.DWORD(0)
    _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""


def _is_window_process_elevated_blocked(hwnd: int) -> bool:
    """Return True when the target window's process blocks inspection (UIPI / Admin)."""
    if sys.platform != "win32":
        return False
    pid = wintypes.DWORD(0)
    _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return False
    ctypes.set_last_error(0)
    # PROCESS_QUERY_INFORMATION = 0x0400
    hproc = _KERNEL32.OpenProcess(0x0400, False, pid.value)
    err = ctypes.get_last_error()
    if hproc:
        _KERNEL32.CloseHandle(hproc)
        return False
    return err == 5  # ERROR_ACCESS_DENIED
    # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    hproc = _KERNEL32.OpenProcess(0x1000, False, pid.value)
    if not hproc:
        return ""


def _is_window_process_elevated_blocked(hwnd: int) -> bool:
    """Return True when the target window's process blocks inspection (UIPI / Admin)."""
    if sys.platform != "win32":
        return False
    pid = wintypes.DWORD(0)
    _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return False
    ctypes.set_last_error(0)
    # PROCESS_QUERY_INFORMATION = 0x0400
    hproc = _KERNEL32.OpenProcess(0x0400, False, pid.value)
    err = ctypes.get_last_error()
    if hproc:
        _KERNEL32.CloseHandle(hproc)
        return False
    return err == 5  # ERROR_ACCESS_DENIED
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if _KERNEL32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).strip().lower()
    except Exception:
        pass
    finally:
        _KERNEL32.CloseHandle(hproc)
    return ""


def _is_window_process_elevated_blocked(hwnd: int) -> bool:
    """Return True when the target window's process blocks inspection (UIPI / Admin)."""
    if sys.platform != "win32":
        return False
    pid = wintypes.DWORD(0)
    _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return False
    ctypes.set_last_error(0)
    # PROCESS_QUERY_INFORMATION = 0x0400
    hproc = _KERNEL32.OpenProcess(0x0400, False, pid.value)
    err = ctypes.get_last_error()
    if hproc:
        _KERNEL32.CloseHandle(hproc)
        return False
    return err == 5  # ERROR_ACCESS_DENIED


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


def enable_windows_dpi_awareness() -> None:
    """Enable Per-Monitor V2 DPI awareness on Windows before GUI/capture init.

    Ensures mss and Win32 APIs always report true physical pixel coordinates
    regardless of per-monitor Windows DPI scaling (100%..200%+).
    """
    if sys.platform != "win32":
        return

    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        user32 = ctypes.windll.user32
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass

    try:
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        shcore = ctypes.windll.shcore
        shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass

    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


@dataclass(frozen=True)
class MonitorInfo:
    """Metadata and coordinate conversion helpers for a physical display."""

    index: int
    left: int
    top: int
    width: int
    height: int
    is_primary: bool
    label: str

    def to_mss_dict(self) -> dict[str, int]:
        """Return full-monitor capture rect in mss virtual-desktop coordinates."""
        return {
            "left": self.left,
            "top": self.top,
            "width": self.width,
            "height": self.height,
        }

    def roi_to_mss_dict(self, rx: int, ry: int, rw: int, rh: int) -> dict[str, int]:
        """Convert monitor-relative ROI pixels into clamped absolute mss rect.

        Properly preserves negative left/top offsets on secondary monitors.
        """
        clamped_x = max(0, min(self.width - 1, int(rx)))
        clamped_y = max(0, min(self.height - 1, int(ry)))
        clamped_w = max(1, min(self.width - clamped_x, int(rw)))
        clamped_h = max(1, min(self.height - clamped_y, int(rh)))
        return {
            "left": self.left + clamped_x,
            "top": self.top + clamped_y,
            "width": clamped_w,
            "height": clamped_h,
        }


def _get_win32_primary_rects() -> list[tuple[int, int, int, int]]:
    """Query Win32 MonitorInfo to find physical rects marked MONITORINFOF_PRIMARY."""
    if sys.platform != "win32":
        return []

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    primary_rects: list[tuple[int, int, int, int]] = []
    MonitorEnumProc = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )

    def _callback(hmon, _hdc, _lprc, _lparam) -> bool:
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if ctypes.windll.user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            # MONITORINFOF_PRIMARY == 1
            if info.dwFlags & 1:
                rc = info.rcMonitor
                primary_rects.append(
                    (rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top)
                )
        return True

    try:
        cb = MonitorEnumProc(_callback)
        ctypes.windll.user32.EnumDisplayMonitors(None, None, cb, 0)
    except (AttributeError, OSError):
        return []
    return primary_rects


def list_monitors() -> list[MonitorInfo]:
    """Enumerate all connected monitors with resolution and primary label."""
    primary_rects = _get_win32_primary_rects()
    monitors: list[MonitorInfo] = []

    with mss.MSS() as sct:
        # sct.monitors[0] is the combined virtual desktop; 1..N are individual displays.
        for idx, mon in enumerate(sct.monitors[1:], start=1):
            left = int(mon["left"])
            top = int(mon["top"])
            width = int(mon["width"])
            height = int(mon["height"])

            if primary_rects:
                is_primary = (left, top, width, height) in primary_rects or (
                    left == 0 and top == 0
                )
            else:
                is_primary = left == 0 and top == 0

            suffix = " (Chính)" if is_primary else ""
            label = f"Monitor {idx} - {width}x{height}{suffix}"
            monitors.append(
                MonitorInfo(
                    index=idx,
                    left=left,
                    top=top,
                    width=width,
                    height=height,
                    is_primary=is_primary,
                    label=label,
                )
            )

    return monitors


@dataclass(frozen=True)
class WindowInfo:
    """Metadata for a visible desktop application window."""

    hwnd: int
    title: str
    width: int
    height: int
    label: str
    process_name: str = ""


def list_windows(exclude_hwnd: int | None = None) -> list[WindowInfo]:
    """Enumerate visible, non-minimized top-level windows with titles."""
    if sys.platform != "win32":
        return []

    windows: list[WindowInfo] = []

    def _cb(hwnd: int, _lparam: int) -> bool:
        try:
            if exclude_hwnd is not None and int(hwnd) == int(exclude_hwnd):
                return True
            if not _USER32.IsWindowVisible(hwnd) or _USER32.IsIconic(hwnd):
                return True
            # Skip tool windows (WS_EX_TOOLWINDOW = 0x00000080).
            if _USER32.GetWindowLongW(hwnd, -20) & 0x00000080:
                return True
            # Skip UWP / hidden virtual-desktop cloaked windows (DWMWA_CLOAKED = 14).
            cloaked = wintypes.DWORD(0)
            hr = _DWMAPI.DwmGetWindowAttribute(
                hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
            )
            if hr == 0 and cloaked.value:
                return True

            length = _USER32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            _USER32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True

            rect = wintypes.RECT()
            if not _USER32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            w = int(rect.right - rect.left)
            h = int(rect.bottom - rect.top)
            if w < 120 or h < 80:
                return True

            short_title = title if len(title) <= 48 else title[:45] + "..."
            label = f"{short_title} ({w}x{h})"
            windows.append(
                WindowInfo(
                    hwnd=int(hwnd),
                    title=title,
                    width=w,
                    height=h,
                    label=label,
                    process_name=_get_window_process_name(int(hwnd)),
                )
            )
        except Exception:
            pass
        return True

    cb = _ENUM_WINDOWS_PROC(_cb)
    _USER32.EnumWindows(cb, 0)
    return windows


def grab_window_bgra_ex(
    hwnd: int,
    max_height: int | None = None,
) -> tuple[tuple[bytes, int, int] | None, str]:
    """Capture a window's isolated surface (no desktop overlap) + diagnostic error code."""
    if sys.platform != "win32":
        return None, "window_unavailable"
    if not _USER32.IsWindow(hwnd) or _USER32.IsIconic(hwnd):
        return None, "window_unavailable"

    rect = wintypes.RECT()
    if not _USER32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None, "window_unavailable"

    w = int(rect.right - rect.left)
    h = int(rect.bottom - rect.top)
    if w <= 0 or h <= 0:
        return None, "window_unavailable"

    # Use screen DC purely for compatible bitmap color format (no screen BitBlt).
    hdc_screen = _USER32.GetDC(None)
    if not hdc_screen:
        hdc_screen = _USER32.GetWindowDC(hwnd)
        hdc_owner = hwnd
    else:
        hdc_owner = None
    if not hdc_screen:
        return None, "window_capture_blocked"

    hdc_mem = None
    hbmp = None
    old_obj = None
    last_err = 0
    try:
        hdc_mem = _GDI32.CreateCompatibleDC(hdc_screen)
        if not hdc_mem:
            return None, "window_capture_blocked"
        hbmp = _GDI32.CreateCompatibleBitmap(hdc_screen, w, h)
        if not hbmp:
            return None, "window_capture_blocked"
        old_obj = _GDI32.SelectObject(hdc_mem, hbmp)

        # PW_RENDERFULLCONTENT = 2 captures DirectComposition / hardware-accelerated windows.
        ctypes.set_last_error(0)
        ok = bool(_USER32.PrintWindow(hwnd, hdc_mem, 2))
        last_err = ctypes.get_last_error()
        if not ok and last_err != 5:
            ctypes.set_last_error(0)
            ok = bool(_USER32.PrintWindow(hwnd, hdc_mem, 3))
            if not ok:
                last_err = ctypes.get_last_error()
        if not ok and last_err != 5:
            ctypes.set_last_error(0)
            ok = bool(_USER32.PrintWindow(hwnd, hdc_mem, 0))
            if not ok:
                last_err = ctypes.get_last_error()

        if ok:
            bmi = _BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.biWidth = w
            bmi.biHeight = -h  # top-down bitmap
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0  # BI_RGB

            buf = (ctypes.c_ubyte * (w * h * 4))()
            copied = _GDI32.GetDIBits(
                hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0
            )
            if copied:
                return _downscale_bgra_if_needed(bytes(buf), w, h, max_height=max_height), ""
    finally:
        if old_obj and hdc_mem:
            _GDI32.SelectObject(hdc_mem, old_obj)
        if hbmp:
            _GDI32.DeleteObject(hbmp)
        if hdc_mem:
            _GDI32.DeleteDC(hdc_mem)
        _USER32.ReleaseDC(hdc_owner, hdc_screen)

    if last_err == 5 or _is_window_process_elevated_blocked(hwnd):
        return None, "window_requires_admin"
    return None, "window_capture_blocked"


def grab_window_bgra(
    hwnd: int,
    max_height: int | None = None,
) -> tuple[bytes, int, int] | None:
    """Capture a window's isolated surface as (bgra_bytes, width, height) or None."""
    captured, _err = grab_window_bgra_ex(hwnd, max_height=max_height)
    return captured


def grab_window_bgr(hwnd: int, max_height: int | None = None) -> np.ndarray | None:
    """Capture a window as a contiguous HxWx3 BGR numpy array."""
    captured = grab_window_bgra(hwnd, max_height=max_height)
    if captured is None:
        return None
    bgra_bytes, w, h = captured
    arr = np.frombuffer(bgra_bytes, dtype=np.uint8).reshape((h, w, 4))
    return np.ascontiguousarray(arr[:, :, :3])


def _capture_source_key(source: MonitorInfo | WindowInfo | None) -> tuple[str, int] | None:
    if isinstance(source, MonitorInfo):
        return ("monitor", source.index)
    if isinstance(source, WindowInfo):
        return ("window", source.hwnd)
    return None


class ScreenCaptureThread(QThread):
    """Background capture thread emitting live frames at configurable FPS (default 60)."""

    frame_ready = pyqtSignal(QImage, int, int)
    capture_error = pyqtSignal(str)

    def __init__(
        self,
        source: MonitorInfo | WindowInfo | None = None,
        target_fps: float = DEFAULT_TARGET_FPS,
        max_stream_height: int | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._source: MonitorInfo | WindowInfo | None = source
        self._frame_interval = 1.0 / max(1.0, float(target_fps))
        self._max_stream_height: int | None = (
            int(max_stream_height) if max_stream_height is not None else None
        )
        self._paused = False
        self._frame_pending = False
        self._running = False
        self._latest_frame: tuple[tuple[str, int], bytes, int, int, float] | None = None

    def set_source(self, source: MonitorInfo | WindowInfo | None) -> None:
        """Switch or clear the active monitor or window capture source."""
        with self._lock:
            self._source = source
            self._frame_pending = False
            self._latest_frame = None

    set_monitor = set_source

    def get_latest_roi_bgr(
        self,
        source: MonitorInfo | WindowInfo,
        roi: tuple[int, int, int, int],
        max_age: float = 0.25,
    ) -> np.ndarray | None:
        """Slice ROI BGR directly from latest captured BGRA buffer if fresh and matching."""
        target_key = _capture_source_key(source)
        if target_key is None:
            return None

        with self._lock:
            latest = self._latest_frame

        if latest is None:
            return None

        src_key, bgra_bytes, fw, fh, ts = latest
        if (
            src_key != target_key
            or fw <= 0
            or fh <= 0
            or (time.perf_counter() - ts) > max_age
        ):
            return None

        rx, ry, rw, rh = roi
        cx = max(0, min(fw - 1, int(rx)))
        cy = max(0, min(fh - 1, int(ry)))
        cw = max(1, min(fw - cx, int(rw)))
        ch = max(1, min(fh - cy, int(rh)))
        arr = np.frombuffer(bgra_bytes, dtype=np.uint8).reshape((fh, fw, 4))
        return np.ascontiguousarray(arr[cy : cy + ch, cx : cx + cw, :3])

    def set_target_fps(self, fps: float) -> None:
        """Adjust target preview frame rate dynamically."""
        with self._lock:
            self._frame_interval = 1.0 / max(1.0, float(fps))

    def set_max_stream_height(self, max_height: int | None) -> None:
        """Adjust maximum stream height (None for Native resolution) dynamically."""
        clean_h = int(max_height) if max_height is not None else None
        with self._lock:
            self._max_stream_height = clean_h
            self._frame_pending = False
            self._latest_frame = None

    def set_paused(self, paused: bool) -> None:
        """Pause or resume screen capture while keeping the thread alive."""
        with self._lock:
            self._paused = bool(paused)
            if not self._paused:
                self._frame_pending = False

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def mark_frame_consumed(self) -> None:
        """Notify capture thread that UI finished receiving the previous frame."""
        with self._lock:
            self._frame_pending = False

    def stop(self) -> None:
        """Request thread shutdown and wait cleanly."""
        self._running = False
        self.wait(2000)

    def run(self) -> None:
        self._running = True
        last_error_msg = ""

        with mss.MSS() as sct:
            while self._running:
                tick_start = time.perf_counter()

                with self._lock:
                    source = self._source
                    paused = self._paused
                    frame_interval = self._frame_interval
                    frame_pending = self._frame_pending
                    max_height = self._max_stream_height

                if source is None or paused:
                    time.sleep(0.1)
                    continue

                if frame_pending:
                    time.sleep(min(0.008, frame_interval * 0.5))
                    continue

                try:
                    if isinstance(source, MonitorInfo):
                        raw = sct.grab(source.to_mss_dict())
                        bgra_bytes, w, h = _downscale_bgra_if_needed(
                            raw.bgra, raw.width, raw.height, max_height=max_height
                        )
                        # Copy immediately because raw.bgra is backed by mss's reusable buffer.
                        qimg = QImage(
                            bgra_bytes,
                            w,
                            h,
                            w * 4,
                            QImage.Format.Format_RGB32,
                        ).copy()
                    else:
                        captured, err_code = grab_window_bgra_ex(
                            source.hwnd, max_height=max_height
                        )
                        if captured is None:
                            code = err_code or "window_unavailable"
                            if last_error_msg != code:
                                last_error_msg = code
                                self.capture_error.emit(code)
                            time.sleep(0.25)
                            continue
                        bgra_bytes, w, h = captured
                        qimg = QImage(
                            bgra_bytes,
                            w,
                            h,
                            w * 4,
                            QImage.Format.Format_RGB32,
                        ).copy()

                    src_key = _capture_source_key(source)
                    with self._lock:
                        if src_key is not None:
                            self._latest_frame = (
                                src_key,
                                bgra_bytes,
                                w,
                                h,
                                time.perf_counter(),
                            )
                        self._frame_pending = True
                    self.frame_ready.emit(qimg, w, h)
                    last_error_msg = ""
                except Exception as exc:
                    msg = str(exc)
                    if msg != last_error_msg:
                        last_error_msg = msg
                        self.capture_error.emit(msg)

                elapsed = time.perf_counter() - tick_start
                sleep_time = frame_interval - elapsed
                # Yield briefly even when capture exceeds frame budget (e.g. 2K@60fps) to avoid 100% spin.
                time.sleep(sleep_time if sleep_time > 0.004 else 0.004)
