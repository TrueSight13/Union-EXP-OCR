"""Main application entry point and OBS-style toolbar window for Union EXP OCR."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import sys
import traceback

# Prevent NumPy/OpenBLAS from pre-allocating ~480MB of per-thread commit buffers on high-core CPUs.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")

from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QIcon,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QPushButton,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from src.capture import (
    MonitorInfo,
    ScreenCaptureThread,
    WindowInfo,
    enable_windows_dpi_awareness,
    get_live_source_native_dims,
    get_live_source_stream_dims,
    list_monitors,
    list_windows,
)
from src.glossary import GlossaryManager
from src.ocr_engine import OCREngine
from src.overlay_widget import LivePreviewWidget
from src.translator import (
    SOURCE_LANGUAGES,
    TARGET_LANGUAGES,
    TranslationWorker,
    TranslatorService,
)

_STATUS_COLORS: dict[str, tuple[str, str]] = {
    "ready": ("#94A3B8", "#CBD5E1"),
    "active": ("#34D399", "#6EE7B7"),
    "scanning": ("#38BDF8", "#7DD3FC"),
    "translating": ("#38BDF8", "#7DD3FC"),
    "paused": ("#FBBF24", "#FDE68A"),
    "error": ("#F87171", "#FCA5A5"),
}

APP_DISPLAY_NAME: str = "Union EXP OCR"
APP_VERSION: str = "1.0.2"
FPS_VALUES: list[int] = [60, 45, 30, 15]
RESOLUTION_PRESETS: tuple[int, ...] = (2160, 1440, 1080, 720, 480)
UNIFORM_CTRL_WIDTH: int = 104
FONT_SIZE_RANGE: range = range(12, 41)
OPACITY_VALUES: list[int] = list(range(0, 105, 5))


def _default_preferred_fps() -> int:
    """Pick 60 FPS on >=12-thread CPUs, else 30 FPS for lighter laptops."""
    return 60 if (os.cpu_count() or 4) >= 12 else 30


UI_STRINGS: dict[str, dict] = {
    "vi": {
        "source_type_monitor": "Màn hình",
        "source_type_window": "Cửa sổ",
        "source_type_tooltip": "Chọn nguồn chụp: toàn màn hình (Màn hình) hoặc cửa sổ ứng dụng (Cửa sổ)",
        "monitor_placeholder": "-- Màn hình --",
        "window_placeholder": "-- Cửa sổ --",
        "no_windows_found": "(Không có cửa sổ nào)",
        "source_tooltip": "Chọn màn hình hoặc cửa sổ hiển thị Live Preview",
        "refresh_tooltip": "Làm mới danh sách nguồn (Màn hình / Cửa sổ)",
        "resolution_label": "Resolution:",
        "resolution_tooltip": "Độ phân giải luồng Preview (tự nhận theo nguồn, tối đa native không giới hạn 1080p)",
        "fps_tooltip": "Tốc độ khung hình Preview (FPS thấp hơn sẽ nhẹ CPU hơn)",
        "lang_label": "Ngôn ngữ:",
        "src_tooltip": "Ngôn ngữ nguồn trong game",
        "src_auto": "Tự động",
        "lang_names": {
            "vi": "Tiếng Việt",
            "en": "Tiếng Anh",
            "zh-CN": "TQ (Giản)",
            "zh-TW": "TQ (Phồn)",
            "ja": "Tiếng Nhật",
            "ko": "Tiếng Hàn",
        },
        "tgt_tooltip": "Ngôn ngữ đích",
        "quicksave_tooltip": "Lưu preset region (Q) cho nguồn này",
        "q_tip_title": "Lưu preset region",
        "q_no_source": "Chưa chọn nguồn",
        "q_state_unsaved": "Chưa có mốc Q",
        "q_state_saved": "Đã khớp mốc Q",
        "q_state_dirty": "Đã chỉnh sửa, chưa lưu đè",
        "q_hint_unsaved": "Chuột trái: Lưu vùng xanh/đỏ · Chuột phải: Tùy chọn",
        "q_hint_saved": "Chuột trái: Lưu đè · Chuột phải: Nạp lại / Xóa",
        "q_menu_reload": "Nạp lại mốc Q đã lưu",
        "q_menu_save": "Lưu đè mốc Q",
        "q_menu_delete": "Xóa mốc Q của nguồn này",
        "ui_lang_tooltip": "Ngôn ngữ giao diện ứng dụng (Tiếng Việt / English)",
        "start": "Bắt đầu",
        "pause": "Tạm dừng",
        "start_tooltip": "Bắt đầu dịch (Enter/Space) — tự động chọn toàn màn hình nếu chưa khoanh vùng",
        "pause_tooltip": "Tạm dừng dịch & đóng băng khung hình (Enter/Space)",
        "clear_roi": "Xóa tất cả",
        "clear_roi_tooltip": "Xóa tất cả vùng dịch & vùng không dịch",
        "hide_overlay": "Ẩn lớp dịch",
        "show_overlay": "Hiện lớp dịch",
        "overlay_tooltip": "Ẩn / Hiện lớp chữ dịch (S)",
        "font_size_label": "Cỡ chữ:",
        "font_auto": "Tự động",
        "font_size_tooltip": "Chỉnh cỡ chữ hiển thị trên lớp dịch (cập nhật ngay lập tức)",
        "font_dec_tooltip": "Giảm cỡ chữ",
        "font_inc_tooltip": "Tăng cỡ chữ",
        "bold_tooltip": "In đậm chữ dịch (Bold)",
        "opacity_label": "Nền:",
        "bg_dark_tooltip": "Bật: Nền đen | Tắt: Nền làm mờ Gaussian Blur (chỉnh độ mờ bằng % bên cạnh)",
        "opacity_tooltip": "Độ mờ hộp nền phía dưới đoạn dịch (0% = trong suốt, 100% = đen đặc)",
        "opacity_dec_tooltip": "Giảm độ mờ nền",
        "opacity_inc_tooltip": "Tăng độ mờ nền",
        "translate_speaker": "Tên Nhân Vật",
        "translate_speaker_tooltip": "Tắt: giữ nguyên tên nhân vật tiếng Anh | Bật: dịch tên nhân vật theo bộ lọc",
        "fullscreen_enter": "Toàn màn hình",
        "fullscreen_exit": "Thoát toàn màn hình",
        "fullscreen_tooltip": "Phóng to toàn màn hình bản dịch (F/F11)",
        "banner_select_source": "Vui lòng chọn màn hình hoặc cửa sổ cần dịch ở danh sách trên trước.",
        "banner_default_fullscreen_roi": "Đang dịch toàn màn hình — nhấp chuột phải để chọn vùng riêng.",
        "banner_source_ready": "Bấm 'Bắt đầu' hoặc nhấn Enter/Space để bắt đầu chiếu & dịch.",
        "banner_preset_restored": "Đã nạp mốc Q — bấm 'Bắt đầu' hoặc nhấn Enter/Space để bắt đầu.",
        "banner_preset_reloaded": "Đã nạp lại mốc Q đã lưu (sẵn sàng kiểm tra vị trí).",
        "banner_no_preset": "Nguồn này chưa có mốc Q đã lưu.",
        "banner_quicksave_saved": "Đã lưu preset vùng chọn (Q) cho nguồn hiện tại!",
        "banner_quicksave_cleared": "Đã xóa mốc Quicksave (Q) của nguồn hiện tại.",
        "banner_fullscreen_hint": "Chế độ toàn màn hình — nhấn Esc hoặc nhấp đúp chuột để thoát (rê chuột lên/xuống mép để hiện thanh điều khiển).",
        "banner_translation_started": "Đã bắt đầu dịch (Enter/Space để tạm dừng)",
        "banner_translation_paused": "Đã tạm dừng dịch (Enter/Space để tiếp tục)",
        "banner_capture_err": "Lỗi chụp màn hình: {msg}",
        "banner_window_requires_admin": "Cửa sổ đang chạy quyền Admin — mở Union EXP OCR bằng Run as Administrator để chụp riêng cửa sổ, hoặc chuyển sang Monitor.",
        "banner_window_capture_blocked": "Không thể chụp riêng cửa sổ này (bị hệ thống/game chặn) — hãy chuyển sang chế độ Monitor.",
        "status": {
            "ready": "Sẵn sàng",
            "active": "Đang theo dõi",
            "scanning": "Đang quét...",
            "translating": "Đang dịch...",
            "paused": "Tạm dừng",
            "network_error": "Lỗi kết nối",
            "roi_error": "Lỗi chụp ROI",
            "capture_error": "Lỗi chụp màn hình",
            "window_unavailable": "Cửa sổ bị ẩn/đóng",
            "window_requires_admin": "Cần quyền Admin",
            "window_capture_blocked": "Bị chặn chụp cửa sổ",
        },
    },
    "en": {
        "source_type_monitor": "Monitor",
        "source_type_window": "Window",
        "source_type_tooltip": "Select capture source: physical Monitor or application Window",
        "monitor_placeholder": "-- Monitor --",
        "window_placeholder": "-- Window --",
        "no_windows_found": "(No windows found)",
        "source_tooltip": "Select monitor or window for Live Preview",
        "refresh_tooltip": "Refresh Monitor / Window list",
        "resolution_label": "Resolution:",
        "resolution_tooltip": "Preview stream resolution (matches native source by default, no 1080p cap)",
        "fps_tooltip": "Preview capture rate (lower FPS reduces CPU usage)",
        "lang_label": "Language:",
        "src_tooltip": "Source game language",
        "src_auto": "Auto Detect",
        "lang_names": {
            "vi": "Vietnamese",
            "en": "English",
            "zh-CN": "CN (Simp)",
            "zh-TW": "CN (Trad)",
            "ja": "Japanese",
            "ko": "Korean",
        },
        "tgt_tooltip": "Target translation language",
        "quicksave_tooltip": "Save Region Preset (Q) for this source",
        "q_tip_title": "Save Region Preset",
        "q_no_source": "No source selected",
        "q_state_unsaved": "No preset",
        "q_state_saved": "Synced with Q",
        "q_state_dirty": "Modified (unsaved)",
        "q_hint_unsaved": "Left-click: Save ROI/SKIP · Right-click: Options",
        "q_hint_saved": "Left-click: Overwrite · Right-click: Reload / Delete",
        "q_menu_reload": "Reload saved Q preset",
        "q_menu_save": "Overwrite Q preset",
        "q_menu_delete": "Delete Q preset",
        "ui_lang_tooltip": "Application UI language (Tiếng Việt / English)",
        "start": "Start",
        "pause": "Pause",
        "start_tooltip": "Start translation (Enter/Space) — automatically selects full screen if no region is set",
        "pause_tooltip": "Pause translation & freeze preview frame (Enter/Space)",
        "clear_roi": "Clear All",
        "clear_roi_tooltip": "Clear all translation regions & exclusion zones",
        "hide_overlay": "Hide Overlay",
        "show_overlay": "Show Overlay",
        "overlay_tooltip": "Hide / Show translated overlay (S)",
        "font_size_label": "Font Size:",
        "font_auto": "Auto",
        "font_size_tooltip": "Adjust AR overlay font size (updates immediately)",
        "font_dec_tooltip": "Decrease font size",
        "font_inc_tooltip": "Increase font size",
        "bold_tooltip": "Bold translated text",
        "opacity_label": "Background:",
        "bg_dark_tooltip": "On: Black background | Off: Gaussian Blur background (uses the same opacity % control)",
        "opacity_tooltip": "Background box opacity behind translated text (0% = transparent, 100% = solid)",
        "opacity_dec_tooltip": "Decrease background opacity",
        "opacity_inc_tooltip": "Increase background opacity",
        "translate_speaker": "Character Name",
        "translate_speaker_tooltip": "Off: keep character names in English | On: translate character names using glossary",
        "fullscreen_enter": "Fullscreen",
        "fullscreen_exit": "Exit Fullscreen",
        "fullscreen_tooltip": "Toggle fullscreen translation view (F/F11)",
        "banner_select_source": "Please select a monitor or window from the dropdown above first.",
        "banner_default_fullscreen_roi": "Translating full screen — right-click to select custom regions.",
        "banner_source_ready": "Click 'Start' or press Enter/Space to begin preview & translation.",
        "banner_preset_restored": "Loaded Q preset — click 'Start' or press Enter/Space to begin.",
        "banner_preset_reloaded": "Reloaded saved Q preset (Ready to verify alignment).",
        "banner_no_preset": "No saved Q preset for this source yet.",
        "banner_quicksave_saved": "Saved Region Preset (Q) for current source!",
        "banner_quicksave_cleared": "Cleared Quicksave (Q) checkpoint for current source.",
        "banner_fullscreen_hint": "Fullscreen mode — press Esc or double-click to exit (move cursor to top/bottom edge for controls).",
        "banner_translation_started": "Translation started (press Enter/Space to pause)",
        "banner_translation_paused": "Translation paused (press Enter/Space to resume)",
        "banner_capture_err": "Screen capture error: {msg}",
        "banner_window_requires_admin": "Target window is running as Administrator — launch Union EXP OCR as Administrator to capture it isolated, or switch to Monitor.",
        "banner_window_capture_blocked": "Isolated capture is blocked for this window — switch to Monitor mode instead.",
        "status": {
            "ready": "Ready",
            "active": "Monitoring",
            "scanning": "Scanning...",
            "translating": "Translating...",
            "paused": "Paused",
            "network_error": "Connection Error",
            "roi_error": "ROI Capture Error",
            "capture_error": "Capture Error",
            "window_unavailable": "Window Hidden/Closed",
            "window_requires_admin": "Requires Admin",
            "window_capture_blocked": "Capture Blocked",
        },
    },
}


def resource_path(relative_path: str) -> str:
    """Resolve bundled resource paths in both source mode and PyInstaller frozen builds."""
    base_dir = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return str(base_dir / relative_path)


def _get_app_icon_path() -> str | None:
    """Prefer assets/Union.PNG and fall back to assets/app_icon.ico when resolving the app icon."""
    for name in ("assets/Union.PNG", "assets/app_icon.ico"):
        candidate = resource_path(name)
        if Path(candidate).is_file():
            return candidate
    return None


def get_config_path() -> Path:
    """Store user config next to the .exe (frozen) or main.py (dev)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "config.json"
    return Path(__file__).resolve().parent / "config.json"


def load_config(config_path: Path | None = None) -> dict:
    """Load persisted user preferences safely with defaults."""
    defaults = {
        "ignore_keywords": [],
        "font_size": None,
        "overlay_opacity": 100,
        "bg_dark": False,
        "text_bold": True,
        "translate_speaker": False,
        "ui_lang": "en",
        "preferred_fps": _default_preferred_fps(),
        "max_stream_height": None,
        "region_presets": {},
    }
    path = config_path or get_config_path()
    if not path.is_file():
        return defaults
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return defaults
        kws = raw.get("ignore_keywords", [])
        if isinstance(kws, list):
            defaults["ignore_keywords"] = [
                " ".join(str(k).split()).strip() for k in kws if str(k).strip()
            ]
        fs = raw.get("font_size", None)
        if isinstance(fs, int) and 12 <= fs <= 40:
            defaults["font_size"] = fs
        op = raw.get("overlay_opacity", 100)
        if isinstance(op, int) and not isinstance(op, bool):
            defaults["overlay_opacity"] = max(0, min(100, op))
        defaults["bg_dark"] = bool(raw.get("bg_dark", False))
        defaults["text_bold"] = bool(raw.get("text_bold", True))
        defaults["translate_speaker"] = bool(raw.get("translate_speaker", False))
        lang = raw.get("ui_lang", "en")
        defaults["ui_lang"] = "vi" if lang == "vi" else "en"
        fps_val = raw.get("preferred_fps")
        if isinstance(fps_val, int) and not isinstance(fps_val, bool) and fps_val in FPS_VALUES:
            defaults["preferred_fps"] = fps_val
        max_h = raw.get("max_stream_height")
        if isinstance(max_h, int) and not isinstance(max_h, bool) and max_h in RESOLUTION_PRESETS:
            defaults["max_stream_height"] = max_h

        def _clean_norm_rect(val) -> list[float] | None:
            if not isinstance(val, (list, tuple)) or len(val) != 4:
                return None
            try:
                nx, ny, nw, nh = (float(v) for v in val)
            except (TypeError, ValueError):
                return None
            nx = max(0.0, min(1.0, nx))
            ny = max(0.0, min(1.0, ny))
            nw = max(0.0, min(1.0 - nx, nw))
            nh = max(0.0, min(1.0 - ny, nh))
            if nw <= 0.0 or nh <= 0.0:
                return None
            return [round(nx, 6), round(ny, 6), round(nw, 6), round(nh, 6)]

        raw_presets = raw.get("region_presets", {})
        if isinstance(raw_presets, dict):
            clean_presets: dict[str, dict] = {}
            for key, entry in list(raw_presets.items())[-50:]:
                if not isinstance(key, str) or not key.strip() or not isinstance(entry, dict):
                    continue
                norm_rois: list[list[float]] = []
                raw_rois = entry.get("rois")
                if isinstance(raw_rois, list):
                    for r_item in raw_rois:
                        cleaned_r = _clean_norm_rect(r_item)
                        if cleaned_r is not None:
                            norm_rois.append(cleaned_r)
                if not norm_rois:
                    norm_roi = _clean_norm_rect(entry.get("roi"))
                    if norm_roi is not None:
                        norm_rois.append(norm_roi)
                raw_ex = entry.get("exclude_rois", [])
                norm_excludes: list[list[float]] = []
                if isinstance(raw_ex, list):
                    for ex_item in raw_ex:
                        cleaned_ex = _clean_norm_rect(ex_item)
                        if cleaned_ex is not None:
                            norm_excludes.append(cleaned_ex)
                if norm_rois or norm_excludes:
                    clean_presets[key] = {
                        "rois": norm_rois,
                        "roi": norm_rois[0] if norm_rois else None,
                        "exclude_rois": norm_excludes,
                    }
            defaults["region_presets"] = clean_presets
    except Exception:
        pass
    return defaults


def save_config(cfg: dict, config_path: Path | None = None) -> None:
    """Persist user preferences to config.json."""
    path = config_path or get_config_path()
    try:
        path.write_text(
            json.dumps(cfg, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass


def _apply_windows_dark_titlebar(hwnd: int) -> None:
    """Apply dark titlebar and OBS slate caption color (#14161B) on Windows 10/11."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        dark_val = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE
            if (
                dwmapi.DwmSetWindowAttribute(
                    hwnd, attr, ctypes.byref(dark_val), ctypes.sizeof(dark_val)
                )
                == 0
            ):
                break
        # Windows COLORREF uses BGR byte order: #14161B -> 0x001B1614, #E2E8F0 -> 0x00F0E8E2
        caption_bgr = ctypes.c_int(0x001B1614)
        dwmapi.DwmSetWindowAttribute(
            hwnd, 35, ctypes.byref(caption_bgr), ctypes.sizeof(caption_bgr)
        )
        text_bgr = ctypes.c_int(0x00F0E8E2)
        dwmapi.DwmSetWindowAttribute(
            hwnd, 36, ctypes.byref(text_bgr), ctypes.sizeof(text_bgr)
        )
    except Exception:
        pass


def _set_window_capture_exclusion(hwnd: int, exclude: bool) -> bool:
    """Exclude this window from Monitor screen capture (WDA_EXCLUDEFROMCAPTURE) on Windows 10/11."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        # WDA_EXCLUDEFROMCAPTURE (0x11) makes the window invisible to BitBlt/mss/DXGI capture
        # while remaining fully visible to the user, preventing black-screen / mirror feedback loops.
        affinity = 0x00000011 if exclude else 0x00000000
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(int(hwnd), int(affinity)))
    except Exception:
        return False


def _new_hidpi_pixmap(logical_size: int = 16) -> tuple[QPixmap, QPainter]:
    """Create a 2x device-pixel-ratio transparent pixmap and antialiased painter."""
    pm = QPixmap(logical_size * 2, logical_size * 2)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    return pm, painter


def _make_symbol_icon(symbol: str, color: str = "#F1F5F9") -> QIcon:
    """Draw a crisp 2x HiDPI vector '+' or '-' icon."""
    pm, painter = _new_hidpi_pixmap(16)
    pen = QPen(QColor(color), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawLine(QPointF(3.5, 8.0), QPointF(12.5, 8.0))
    if symbol == "+":
        painter.drawLine(QPointF(8.0, 3.5), QPointF(8.0, 12.5))
    painter.end()
    return QIcon(pm)


def _make_refresh_icon(color: str = "#E2E8F0") -> QIcon:
    """Draw a crisp circular refresh arrow icon matching the demo."""
    pm, painter = _new_hidpi_pixmap(16)
    pen = QPen(QColor(color), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawArc(QRectF(3.0, 3.0, 10.0, 10.0), 40 * 16, 285 * 16)
    painter.drawPolyline(
        QPolygonF([QPointF(10.0, 2.8), QPointF(13.2, 2.8), QPointF(13.2, 6.0)])
    )
    painter.end()
    return QIcon(pm)


def _make_play_icon(color: str = "#FFFFFF") -> QIcon:
    """Draw a crisp filled play triangle."""
    pm, painter = _new_hidpi_pixmap(14)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawPolygon(
        QPolygonF([QPointF(3.8, 2.5), QPointF(11.4, 7.0), QPointF(3.8, 11.5)])
    )
    painter.end()
    return QIcon(pm)


def _make_pause_icon(color: str = "#FFFFFF") -> QIcon:
    """Draw crisp rounded dual pause bars."""
    pm, painter = _new_hidpi_pixmap(14)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawRoundedRect(QRectF(3.4, 2.6, 2.6, 8.8), 0.9, 0.9)
    painter.drawRoundedRect(QRectF(8.0, 2.6, 2.6, 8.8), 0.9, 0.9)
    painter.end()
    return QIcon(pm)


def _make_eye_icon(crossed: bool = False, color: str = "#7DD3FC") -> QIcon:
    """Draw an overlay visibility eye icon (open or crossed)."""
    pm, painter = _new_hidpi_pixmap(16)
    pen = QPen(QColor(color), 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(1.8, 8.0)
    path.quadTo(8.0, 2.4, 14.2, 8.0)
    path.quadTo(8.0, 13.6, 1.8, 8.0)
    painter.drawPath(path)
    painter.drawEllipse(QRectF(6.1, 6.1, 3.8, 3.8))
    if crossed:
        painter.drawLine(QPointF(2.4, 2.4), QPointF(13.6, 13.6))
    painter.end()
    return QIcon(pm)


def _make_fullscreen_icon(exit_mode: bool = False, color: str = "#E2E8F0") -> QIcon:
    """Draw crisp diagonal corner brackets/arrows for fullscreen toggle."""
    pm, painter = _new_hidpi_pixmap(16)
    pen = QPen(QColor(color), 1.65, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    if not exit_mode:
        painter.drawPolyline(QPolygonF([QPointF(10.0, 2.6), QPointF(13.4, 2.6), QPointF(13.4, 6.0)]))
        painter.drawLine(QPointF(13.4, 2.6), QPointF(9.4, 6.6))
        painter.drawPolyline(QPolygonF([QPointF(6.0, 13.4), QPointF(2.6, 13.4), QPointF(2.6, 10.0)]))
        painter.drawLine(QPointF(2.6, 13.4), QPointF(6.6, 9.4))
    else:
        painter.drawPolyline(QPolygonF([QPointF(9.6, 3.0), QPointF(9.6, 6.4), QPointF(13.0, 6.4)]))
        painter.drawLine(QPointF(9.6, 6.4), QPointF(13.6, 2.4))
        painter.drawPolyline(QPolygonF([QPointF(6.4, 13.0), QPointF(6.4, 9.6), QPointF(3.0, 9.6)]))
        painter.drawLine(QPointF(6.4, 9.6), QPointF(2.4, 13.6))
    painter.end()
    return QIcon(pm)


def _make_dot_pixmap(color_hex: str, size: int = 8) -> QPixmap:
    """Create a 2x HiDPI antialiased status dot pixmap."""
    pm, painter = _new_hidpi_pixmap(size)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex))
    painter.drawEllipse(QRectF(0.6, 0.6, size - 1.2, size - 1.2))
    painter.end()
    return pm


def _make_dot_icon(color_hex: str) -> QIcon:
    """Create a small colored dot icon for menu items."""
    return QIcon(_make_dot_pixmap(color_hex, size=10))


def _draw_combo_chevron(
    painter: QPainter,
    rect: QRect,
    arrow_w: int,
    color: str = "#94A3B8",
) -> None:
    """Paint a subtle downward vector chevron on the right side of a QComboBox."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx = float(rect.right()) - arrow_w / 2.0
    cy = float(rect.center().y()) + 0.5
    pen = QPen(QColor(color), 1.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.drawPolyline(
        QPolygonF([QPointF(cx - 2.8, cy - 1.4), QPointF(cx, cy + 1.6), QPointF(cx + 2.8, cy - 1.4)])
    )
    painter.restore()


class StyledComboBox(QComboBox):
    """Left-aligned QComboBox with elided label and crisp vector downward chevron."""

    def __init__(self, parent=None, arrow_width: int = 16, pad_left: int = 7) -> None:
        super().__init__(parent)
        self._arrow_w = max(12, int(arrow_width))
        self._pad_left = max(4, int(pad_left))

    def paintEvent(self, event) -> None:
        painter = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        full_text = opt.currentText
        opt.currentText = ""
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, opt)
        _draw_combo_chevron(painter, self.rect(), self._arrow_w)
        if not full_text:
            return
        draw_rect = self.rect().adjusted(self._pad_left, 0, -self._arrow_w, 0)
        painter.setPen(opt.palette.color(self.foregroundRole()))
        elided = opt.fontMetrics.elidedText(
            full_text, Qt.TextElideMode.ElideRight, max(10, draw_rect.width())
        )
        painter.drawText(draw_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), elided)


class _CompactCenteredItemDelegate(QStyledItemDelegate):
    """Compact centered item delegate avoiding Win11 wide side padding in combo popups."""

    def sizeHint(self, option, index) -> QSize:
        base = super().sizeHint(option, index)
        return QSize(base.width(), 24)

    def paint(self, painter: QPainter, option, index) -> None:
        painter.save()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected or hovered:
            painter.fillRect(option.rect, QColor("#10B981" if selected else "#2D3140"))
            text_color = QColor("#FFFFFF")
        else:
            painter.fillRect(option.rect, QColor("#22252E"))
            text_color = QColor("#F1F5F9")

        painter.setFont(option.font)
        painter.setPen(text_color)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        painter.drawText(
            option.rect.adjusted(2, 0, -2, 0),
            int(Qt.AlignmentFlag.AlignCenter),
            text,
        )
        painter.restore()


class CenteredComboBox(QComboBox):
    """QComboBox subclass with centered text, crisp chevron, and exact-width centered popup."""

    def __init__(
        self,
        parent=None,
        arrow_width: int = 18,
        pad_left: int | None = None,
    ) -> None:
        super().__init__(parent)
        self._arrow_w = max(10, int(arrow_width))
        self._pad_left = pad_left
        self.setItemDelegate(_CompactCenteredItemDelegate(self))
        view = self.view()
        view.setTextElideMode(Qt.TextElideMode.ElideNone)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def showPopup(self) -> None:
        w = max(24, self.width())
        view = self.view()
        view.setMinimumWidth(w)
        view.setMaximumWidth(w)
        super().showPopup()

    def addItem(self, *args) -> None:
        super().addItem(*args)
        idx = self.count() - 1
        if idx >= 0:
            self.setItemData(
                idx,
                int(Qt.AlignmentFlag.AlignCenter),
                Qt.ItemDataRole.TextAlignmentRole,
            )

    def paintEvent(self, event) -> None:
        painter = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        full_text = opt.currentText
        opt.currentText = ""
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, opt)
        _draw_combo_chevron(painter, self.rect(), self._arrow_w)
        if not full_text:
            return
        if self._pad_left is not None:
            draw_rect = self.rect().adjusted(self._pad_left, 0, -self._arrow_w, 0)
        else:
            sym_rect = self.rect().adjusted(self._arrow_w, 0, -self._arrow_w, 0)
            text_w = opt.fontMetrics.horizontalAdvance(full_text)
            draw_rect = (
                sym_rect
                if text_w <= sym_rect.width()
                else self.rect().adjusted(6, 0, -self._arrow_w, 0)
            )
        painter.setPen(opt.palette.color(self.foregroundRole()))
        elided = opt.fontMetrics.elidedText(
            full_text, Qt.TextElideMode.ElideRight, max(10, draw_rect.width())
        )
        painter.drawText(draw_rect, int(Qt.AlignmentFlag.AlignCenter), elided)


class StyledCheckBox(QCheckBox):
    """Custom dark-slate checkbox rendering a rounded emerald box with a crisp vector checkmark."""

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        w = 14 + 5 + fm.horizontalAdvance(self.text()) + 4
        return QSize(max(24, w), 24)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        h = self.height()
        box_y = (h - 14.0) / 2.0
        box_rect = QRectF(0.5, box_y + 0.5, 13.0, 13.0)

        if self.isChecked():
            painter.setBrush(QColor("#059669"))
            painter.setPen(QPen(QColor("#10B981"), 1.0))
            painter.drawRoundedRect(box_rect, 3.0, 3.0)
            ck_pen = QPen(
                QColor("#FFFFFF"),
                1.8,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(ck_pen)
            painter.drawPolyline(
                QPolygonF(
                    [
                        QPointF(3.3, box_y + 7.2),
                        QPointF(5.9, box_y + 9.8),
                        QPointF(10.7, box_y + 4.4),
                    ]
                )
            )
        else:
            painter.setBrush(QColor("#22252E"))
            border_c = QColor("#64748B") if self.underMouse() else QColor("#475569")
            painter.setPen(QPen(border_c, 1.0))
            painter.drawRoundedRect(box_rect, 3.0, 3.0)

        painter.setPen(QColor("#E2E8F0"))
        text_rect = QRectF(19.0, 0.0, max(10.0, self.width() - 19.0), float(h))
        painter.drawText(
            text_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self.text(),
        )
        painter.end()


class MainWindow(QMainWindow):
    """Main desktop window combining live capture preview, ROI selection, and AR overlay."""

    def __init__(self, config_path: Path | None = None) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_DISPLAY_NAME} v{APP_VERSION}")
        screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(
                min(1240, max(960, avail.width() - 40)),
                min(750, max(540, avail.height() - 40)),
            )
        else:
            self.resize(1240, 740)
        self.setMinimumSize(960, 540)
        icon_path = _get_app_icon_path()
        if icon_path is not None:
            self.setWindowIcon(QIcon(icon_path))

        self._config_path = config_path or get_config_path()
        self._config = load_config(self._config_path)
        self._ui_lang: str = self._config["ui_lang"]
        self._ignore_keywords: list[str] = list(self._config["ignore_keywords"])
        self._font_size_px: int | None = self._config["font_size"]
        self._overlay_opacity: int = int(self._config["overlay_opacity"])
        self._bg_dark: bool = bool(self._config["bg_dark"])
        self._text_bold: bool = bool(self._config["text_bold"])
        self._translate_speaker: bool = bool(self._config["translate_speaker"])
        self._preferred_fps: int = int(self._config["preferred_fps"])
        self._max_stream_height: int | None = self._config["max_stream_height"]
        self._region_presets: dict[str, dict] = dict(self._config["region_presets"])

        self._source_mode: str = "window"
        self._monitors: list[MonitorInfo] = []
        self._windows: list[WindowInfo] = []
        self._current_source: MonitorInfo | WindowInfo | None = None
        self._is_translating = False
        self._was_maximized_before_fs = False
        self._paused_by_minimize = False
        self._current_status_code = "ready"
        self._current_status_kind = "ready"

        self._fs_hover_active: bool = False
        self._fs_edge_trigger_px: int = 16
        self._fs_deck_keep_pad_px: int = 12
        self._fs_poll_timer = QTimer(self)
        self._fs_poll_timer.setInterval(100)
        self._fs_poll_timer.timeout.connect(self._update_fullscreen_hover)
        self._fs_top_hide_timer = QTimer(self)
        self._fs_top_hide_timer.setSingleShot(True)
        self._fs_top_hide_timer.timeout.connect(self._hide_fullscreen_top_deck)
        self._fs_bottom_hide_timer = QTimer(self)
        self._fs_bottom_hide_timer.setSingleShot(True)
        self._fs_bottom_hide_timer.timeout.connect(self._hide_fullscreen_bottom_deck)

        self._glossary_manager = GlossaryManager(enabled=True)
        self._ocr_engine = OCREngine()
        self._ocr_engine.set_glossary(self._glossary_manager)
        self._translator_service = TranslatorService(
            max_cache_size=1000,
            timeout_seconds=5.0,
            min_request_interval=0.08,
            glossary=self._glossary_manager,
        )

        self._capture_thread = ScreenCaptureThread(
            target_fps=float(self._preferred_fps),
            max_stream_height=self._max_stream_height,
            parent=self,
        )
        self._translation_worker = TranslationWorker(
            ocr_engine=self._ocr_engine,
            translator=self._translator_service,
            interval_seconds=0.08,
            frame_provider=self._capture_thread.get_latest_roi_bgr,
            parent=self,
        )
        self._translation_worker.set_max_stream_height(self._max_stream_height)

        self._build_ui()
        self._apply_dark_theme()
        self._connect_signals()
        self._apply_saved_preferences()
        self._populate_sources()
        self._apply_ui_language(self._ui_lang)
        self._start_threads()
        if sys.platform == "win32":
            _apply_windows_dark_titlebar(int(self.winId()))

    def _tr(self, key: str) -> str:
        return UI_STRINGS.get(self._ui_lang, UI_STRINGS["vi"])[key]

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        self._central = central

        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)
        self._root_layout = root_layout

        # Top Deck: Sources, paired [Resolution][FPS], Languages, Q Preset, UI Lang, Status.
        top_deck = QFrame(central)
        top_deck.setObjectName("topDeck")
        self._top_deck = top_deck
        row1 = QHBoxLayout(top_deck)
        row1.setContentsMargins(6, 6, 6, 6)
        row1.setSpacing(5)

        self.source_type_combo = StyledComboBox(top_deck, arrow_width=15, pad_left=7)
        self.source_type_combo.addItem("Window", "window")
        self.source_type_combo.addItem("Monitor", "monitor")
        self.source_type_combo.setFixedSize(82, 28)
        row1.addWidget(self.source_type_combo)

        self.source_combo = StyledComboBox(top_deck, arrow_width=15, pad_left=7)
        self.source_combo.setFixedSize(UNIFORM_CTRL_WIDTH, 28)
        self.source_combo.view().setMinimumWidth(260)
        row1.addWidget(self.source_combo)

        self.refresh_btn = QPushButton("", top_deck)
        self.refresh_btn.setObjectName("iconBtn")
        self.refresh_btn.setIcon(_make_refresh_icon())
        self.refresh_btn.setIconSize(QSize(13, 13))
        self.refresh_btn.setFixedSize(26, 28)
        row1.addWidget(self.refresh_btn)

        sep_top1 = QFrame(top_deck)
        sep_top1.setFrameShape(QFrame.Shape.VLine)
        sep_top1.setObjectName("toolbarSep")
        sep_top1.setFixedWidth(1)
        row1.addWidget(sep_top1)

        self.resolution_label = QLabel("Resolution:", top_deck)
        self.resolution_label.setObjectName("controlLbl")
        row1.addWidget(self.resolution_label)

        reso_pair = QFrame(top_deck)
        reso_pair.setObjectName("resoPair")
        reso_pair.setFixedHeight(28)
        pair_layout = QHBoxLayout(reso_pair)
        pair_layout.setContentsMargins(1, 1, 1, 1)
        pair_layout.setSpacing(0)

        self.resolution_combo = CenteredComboBox(reso_pair, arrow_width=14, pad_left=3)
        self.resolution_combo.setObjectName("pairLeftCombo")
        self.resolution_combo.setFixedSize(62, 26)
        pair_layout.addWidget(self.resolution_combo)

        self.fps_combo = CenteredComboBox(reso_pair, arrow_width=14, pad_left=3)
        self.fps_combo.setObjectName("pairRightCombo")
        for fps_val in FPS_VALUES:
            self.fps_combo.addItem(f"{fps_val}FPS", fps_val)
        self.fps_combo.setFixedSize(62, 26)
        pair_layout.addWidget(self.fps_combo)
        row1.addWidget(reso_pair)

        sep_top2 = QFrame(top_deck)
        sep_top2.setFrameShape(QFrame.Shape.VLine)
        sep_top2.setObjectName("toolbarSep")
        sep_top2.setFixedWidth(1)
        row1.addWidget(sep_top2)

        self.lang_label = QLabel("", top_deck)
        self.lang_label.setObjectName("controlLbl")
        row1.addWidget(self.lang_label)

        self.src_lang_combo = CenteredComboBox(top_deck, arrow_width=15, pad_left=4)
        for label, code in SOURCE_LANGUAGES:
            self.src_lang_combo.addItem(label, code)
        self.src_lang_combo.setFixedSize(UNIFORM_CTRL_WIDTH, 28)
        row1.addWidget(self.src_lang_combo)

        arrow_lbl = QLabel("→", top_deck)
        arrow_lbl.setObjectName("arrowLbl")
        row1.addWidget(arrow_lbl)

        self.tgt_lang_combo = CenteredComboBox(top_deck, arrow_width=15, pad_left=4)
        for label, code in TARGET_LANGUAGES:
            self.tgt_lang_combo.addItem(label, code)
        self.tgt_lang_combo.setFixedSize(UNIFORM_CTRL_WIDTH, 28)
        row1.addWidget(self.tgt_lang_combo)

        row1.addStretch(1)

        self.quicksave_btn = QPushButton("Q", top_deck)
        self.quicksave_btn.setObjectName("quicksaveBtn")
        self.quicksave_btn.setProperty("qstate", "unsaved")
        self.quicksave_btn.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.quicksave_btn.setFixedSize(26, 28)
        row1.addWidget(self.quicksave_btn)

        self.ui_lang_combo = CenteredComboBox(top_deck, arrow_width=12, pad_left=3)
        self.ui_lang_combo.setObjectName("uiLangCombo")
        self.ui_lang_combo.addItem("VI", "vi")
        self.ui_lang_combo.addItem("EN", "en")
        self.ui_lang_combo.setFixedSize(38, 28)
        row1.addWidget(self.ui_lang_combo)

        status_pill = QFrame(top_deck)
        status_pill.setObjectName("statusPill")
        status_pill.setFixedHeight(28)
        pill_layout = QHBoxLayout(status_pill)
        pill_layout.setContentsMargins(7, 3, 8, 3)
        pill_layout.setSpacing(5)

        self.status_dot = QLabel("", status_pill)
        self.status_dot.setObjectName("statusDot")
        self.status_dot.setFixedSize(8, 8)
        self.status_dot.setPixmap(_make_dot_pixmap("#94A3B8", 8))
        self.status_label = QLabel("", status_pill)
        self.status_label.setObjectName("statusLabel")

        pill_layout.addWidget(self.status_dot)
        pill_layout.addWidget(self.status_label)
        row1.addWidget(status_pill)

        root_layout.addWidget(top_deck)

        # Center: Main live preview + AR overlay canvas.
        self.preview_widget = LivePreviewWidget(central)
        root_layout.addWidget(self.preview_widget, stretch=1)

        # Bottom Deck: Start/Pause, Clear Region, Hide/Show Overlay, Steppers, Character Name, Fullscreen.
        bottom_deck = QFrame(central)
        bottom_deck.setObjectName("bottomDeck")
        self._bottom_deck = bottom_deck
        row2 = QHBoxLayout(bottom_deck)
        row2.setContentsMargins(6, 6, 6, 6)
        row2.setSpacing(4)

        self.toggle_run_btn = QPushButton("", bottom_deck)
        self.toggle_run_btn.setObjectName("startBtn")
        self.toggle_run_btn.setIcon(_make_play_icon())
        self.toggle_run_btn.setIconSize(QSize(11, 11))
        self.toggle_run_btn.setFixedSize(UNIFORM_CTRL_WIDTH, 28)
        row2.addWidget(self.toggle_run_btn)

        self.clear_roi_btn = QPushButton("", bottom_deck)
        self.clear_roi_btn.setObjectName("secondaryBtn")
        self.clear_roi_btn.setFixedSize(UNIFORM_CTRL_WIDTH, 28)
        row2.addWidget(self.clear_roi_btn)

        self.toggle_overlay_btn = QPushButton("", bottom_deck)
        self.toggle_overlay_btn.setObjectName("overlayBtn")
        self.toggle_overlay_btn.setIcon(_make_eye_icon(crossed=True))
        self.toggle_overlay_btn.setIconSize(QSize(13, 13))
        self.toggle_overlay_btn.setFixedSize(UNIFORM_CTRL_WIDTH, 28)
        row2.addWidget(self.toggle_overlay_btn)

        sep_bot1 = QFrame(bottom_deck)
        sep_bot1.setFrameShape(QFrame.Shape.VLine)
        sep_bot1.setObjectName("toolbarSep")
        sep_bot1.setFixedWidth(1)
        row2.addWidget(sep_bot1)

        self.font_size_label = QLabel("", bottom_deck)
        self.font_size_label.setObjectName("controlLbl")
        row2.addWidget(self.font_size_label)

        font_stepper = QFrame(bottom_deck)
        font_stepper.setObjectName("hwStepper")
        font_stepper.setFixedHeight(28)
        self._font_stepper = font_stepper
        font_step_layout = QHBoxLayout(font_stepper)
        font_step_layout.setContentsMargins(0, 0, 0, 0)
        font_step_layout.setSpacing(0)

        self.bold_btn = QPushButton("B", font_stepper)
        self.bold_btn.setObjectName("stepLeftBtn")
        self.bold_btn.setCheckable(True)
        self.bold_btn.setFixedSize(24, 26)
        font_step_layout.addWidget(self.bold_btn)

        self.font_dec_btn = QPushButton("", font_stepper)
        self.font_dec_btn.setObjectName("stepMidBtn")
        self.font_dec_btn.setIcon(_make_symbol_icon("-"))
        self.font_dec_btn.setIconSize(QSize(12, 12))
        self.font_dec_btn.setFixedSize(22, 26)
        font_step_layout.addWidget(self.font_dec_btn)

        self.font_size_combo = CenteredComboBox(font_stepper, arrow_width=14, pad_left=3)
        self.font_size_combo.setObjectName("stepCombo")
        self.font_size_combo.addItem("", None)
        for px in FONT_SIZE_RANGE:
            self.font_size_combo.addItem(f"{px} px", px)
        font_step_layout.addWidget(self.font_size_combo)

        self.font_inc_btn = QPushButton("", font_stepper)
        self.font_inc_btn.setObjectName("stepRightBtn")
        self.font_inc_btn.setIcon(_make_symbol_icon("+"))
        self.font_inc_btn.setIconSize(QSize(12, 12))
        self.font_inc_btn.setFixedSize(22, 26)
        font_step_layout.addWidget(self.font_inc_btn)
        row2.addWidget(font_stepper)

        sep_bot2 = QFrame(bottom_deck)
        sep_bot2.setFrameShape(QFrame.Shape.VLine)
        sep_bot2.setObjectName("toolbarSep")
        sep_bot2.setFixedWidth(1)
        row2.addWidget(sep_bot2)

        self.opacity_label = QLabel("", bottom_deck)
        self.opacity_label.setObjectName("controlLbl")
        row2.addWidget(self.opacity_label)

        bg_stepper = QFrame(bottom_deck)
        bg_stepper.setObjectName("hwStepper")
        bg_stepper.setFixedHeight(28)
        self._bg_stepper = bg_stepper
        bg_step_layout = QHBoxLayout(bg_stepper)
        bg_step_layout.setContentsMargins(0, 0, 0, 0)
        bg_step_layout.setSpacing(0)

        self.bg_dark_btn = QPushButton("B", bg_stepper)
        self.bg_dark_btn.setObjectName("stepLeftBtn")
        self.bg_dark_btn.setCheckable(True)
        self.bg_dark_btn.setFixedSize(24, 26)
        bg_step_layout.addWidget(self.bg_dark_btn)

        self.opacity_dec_btn = QPushButton("", bg_stepper)
        self.opacity_dec_btn.setObjectName("stepMidBtn")
        self.opacity_dec_btn.setIcon(_make_symbol_icon("-"))
        self.opacity_dec_btn.setIconSize(QSize(12, 12))
        self.opacity_dec_btn.setFixedSize(22, 26)
        bg_step_layout.addWidget(self.opacity_dec_btn)

        self.opacity_combo = CenteredComboBox(bg_stepper, arrow_width=14, pad_left=3)
        self.opacity_combo.setObjectName("stepCombo")
        for pct in OPACITY_VALUES:
            self.opacity_combo.addItem(f"{pct}%", pct)
        bg_step_layout.addWidget(self.opacity_combo)

        self.opacity_inc_btn = QPushButton("", bg_stepper)
        self.opacity_inc_btn.setObjectName("stepRightBtn")
        self.opacity_inc_btn.setIcon(_make_symbol_icon("+"))
        self.opacity_inc_btn.setIconSize(QSize(12, 12))
        self.opacity_inc_btn.setFixedSize(22, 26)
        bg_step_layout.addWidget(self.opacity_inc_btn)
        row2.addWidget(bg_stepper)

        self.translate_speaker_chk = StyledCheckBox("", bottom_deck)
        self.translate_speaker_chk.setObjectName("speakerChk")
        row2.addWidget(self.translate_speaker_chk)

        row2.addStretch(1)

        self.fullscreen_btn = QPushButton("", bottom_deck)
        self.fullscreen_btn.setObjectName("fullscreenBtn")
        self.fullscreen_btn.setIcon(_make_fullscreen_icon(False))
        self.fullscreen_btn.setIconSize(QSize(13, 13))
        self.fullscreen_btn.setFixedHeight(28)
        row2.addWidget(self.fullscreen_btn)

        root_layout.addWidget(bottom_deck)
        for deck in (self._top_deck, self._bottom_deck):
            for ctrl in deck.findChildren((QPushButton, QCheckBox, QComboBox)):
                ctrl.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._refresh_resolution_options()
        self._sync_uniform_combo_sizes()

    def _sync_uniform_combo_sizes(self) -> None:
        """Keep main controls uniformly sized across VI and EN."""
        self.source_type_combo.setFixedSize(82, 28)
        for widget in (
            self.source_combo,
            self.src_lang_combo,
            self.tgt_lang_combo,
            self.toggle_run_btn,
            self.clear_roi_btn,
            self.toggle_overlay_btn,
        ):
            widget.setFixedSize(UNIFORM_CTRL_WIDTH, 28)

        self.resolution_combo.setFixedSize(62, 26)
        self.fps_combo.setFixedSize(62, 26)

        row2_w = 64 if self._ui_lang == "vi" else 52
        for combo in (self.font_size_combo, self.opacity_combo):
            combo.setFixedSize(row2_w, 26)
        self._font_stepper.updateGeometry()
        self._bg_stepper.updateGeometry()
        self._bottom_deck.updateGeometry()
        self._top_deck.updateGeometry()
        if getattr(self, "_fs_hover_active", False):
            self._layout_fullscreen_decks()

    def _apply_dark_theme(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow {
                background-color: #0B0B0F;
                color: #F1F5F9;
                font-family: "Segoe UI";
            }
            QToolTip {
                font-family: "Segoe UI";
                font-size: 14px;
            }
            #topDeck {
                background-color: #181A20;
                border-bottom: 1px solid #282B36;
            }
            #bottomDeck {
                background-color: #181A20;
                border-top: 1px solid #282B36;
            }
            #topDeck[fsOverlay="true"] {
                background-color: rgba(24, 26, 32, 242);
                border-bottom: 1px solid #383D4D;
            }
            #bottomDeck[fsOverlay="true"] {
                background-color: rgba(24, 26, 32, 242);
                border-top: 1px solid #383D4D;
            }
            #toolbarSep {
                color: #2B2F3C;
                background-color: #2B2F3C;
                max-width: 1px;
                margin: 3px 0px;
            }
            #controlLbl {
                color: #CBD5E1;
                font-size: 14px;
            }
            QComboBox {
                background-color: #22252E;
                color: #F1F5F9;
                border: 1px solid #343846;
                border-radius: 5px;
                padding: 3px 6px;
                font-size: 14px;
            }
            QComboBox:hover {
                border-color: #4B5563;
                background-color: #2D3140;
            }
            QComboBox::drop-down {
                border: none;
                width: 15px;
            }
            #uiLangCombo {
                padding: 2px 3px;
            }
            #uiLangCombo::drop-down {
                border: none;
                width: 12px;
            }
            #resoPair {
                background-color: #22252E;
                border: 1px solid #343846;
                border-radius: 5px;
            }
            #pairLeftCombo, #pairRightCombo {
                background-color: transparent;
                border: none;
                border-radius: 0px;
                padding: 2px 4px;
            }
            #pairLeftCombo {
                border-right: 1px solid #303544;
                border-top-left-radius: 4px;
                border-bottom-left-radius: 4px;
            }
            #pairRightCombo {
                border-top-right-radius: 4px;
                border-bottom-right-radius: 4px;
            }
            #pairLeftCombo:hover, #pairRightCombo:hover {
                background-color: #2D3140;
            }
            #pairLeftCombo::drop-down, #pairRightCombo::drop-down {
                border: none;
                width: 13px;
            }
            #hwStepper {
                background-color: #1D2028;
                border: 1px solid #343846;
                border-radius: 5px;
            }
            #stepLeftBtn, #stepMidBtn, #stepRightBtn {
                background-color: transparent;
                color: #F1F5F9;
                border: none;
                border-radius: 0px;
                padding: 0px;
                font-size: 14px;
                font-weight: 800;
            }
            #stepLeftBtn {
                border-top-left-radius: 4px;
                border-bottom-left-radius: 4px;
            }
            #stepRightBtn {
                border-top-right-radius: 4px;
                border-bottom-right-radius: 4px;
            }
            #stepLeftBtn, #stepMidBtn, #stepCombo {
                border-right: 1px solid #2E3240;
            }
            #stepCombo {
                background-color: transparent;
                border-top: none;
                border-bottom: none;
                border-left: none;
                border-radius: 0px;
                padding: 2px 3px;
            }
            #stepCombo::drop-down {
                border: none;
                width: 13px;
            }
            #stepLeftBtn:hover, #stepMidBtn:hover, #stepRightBtn:hover, #stepCombo:hover {
                background-color: #2D3140;
            }
            #stepLeftBtn:checked {
                background-color: #059669;
                color: #FFFFFF;
            }
            #stepLeftBtn:checked:hover {
                background-color: #10B981;
            }
            #quicksaveBtn {
                background-color: #22252E;
                color: #F1F5F9;
                border: 1px solid #343846;
                padding: 0px;
                font-weight: 800;
                font-size: 14px;
            }
            #quicksaveBtn:hover {
                background-color: #2D3140;
                border-color: #4B5563;
            }
            #quicksaveBtn[qstate="saved"] {
                background-color: #133A2E;
                color: #6EE7B7;
                border: 1px solid #10B981;
            }
            #quicksaveBtn[qstate="saved"]:hover {
                background-color: #059669;
                color: #FFFFFF;
            }
            #quicksaveBtn[qstate="dirty"] {
                background-color: #3B290B;
                color: #FCD34D;
                border: 1px solid #F59E0B;
            }
            #quicksaveBtn[qstate="dirty"]:hover {
                background-color: #D97706;
                color: #FFFFFF;
            }
            QComboBox QAbstractItemView {
                background-color: #22252E;
                color: #F1F5F9;
                selection-background-color: #10B981;
                selection-color: #FFFFFF;
                border: 1px solid #343846;
                padding: 2px 0px;
                outline: 0;
                font-size: 14px;
            }
            QComboBox QAbstractItemView QScrollBar:vertical {
                background: #181A20;
                width: 5px;
                margin: 2px 1px;
                border: none;
            }
            QComboBox QAbstractItemView QScrollBar::handle:vertical {
                background: #475569;
                min-height: 20px;
                border-radius: 2px;
            }
            QComboBox QAbstractItemView QScrollBar::add-line:vertical,
            QComboBox QAbstractItemView QScrollBar::sub-line:vertical {
                height: 0px;
            }
            #arrowLbl {
                color: #94A3B8;
                font-size: 14px;
                padding: 0px;
            }
            QPushButton {
                border-radius: 5px;
                padding: 4px 5px;
                font-size: 14px;
                font-weight: 500;
            }
            #startBtn {
                font-weight: 600;
            }
            #iconBtn, #secondaryBtn, #fullscreenBtn {
                background-color: #262934;
                color: #E2E8F0;
                border: 1px solid #383D4D;
            }
            #iconBtn {
                padding: 0px;
            }
            #fullscreenBtn {
                padding: 4px 8px;
            }
            #iconBtn:hover, #secondaryBtn:hover, #fullscreenBtn:hover {
                background-color: #313544;
            }
            #overlayBtn {
                background-color: #262934;
                color: #7DD3FC;
                border: 1px solid #383D4D;
            }
            #overlayBtn:hover {
                background-color: #313544;
            }
            #startBtn {
                background-color: #059669;
                color: #FFFFFF;
                border: 1px solid #10B981;
            }
            #startBtn:hover {
                background-color: #10B981;
            }
            #startBtn[running="true"] {
                background-color: #D97706;
                border: 1px solid #F59E0B;
            }
            #startBtn[running="true"]:hover {
                background-color: #F59E0B;
            }
            #speakerChk {
                color: #E2E8F0;
                font-size: 14px;
                spacing: 5px;
            }
            #speakerChk::indicator {
                width: 14px;
                height: 14px;
                border-radius: 3px;
                border: 1px solid #475569;
                background-color: #22252E;
            }
            #speakerChk::indicator:checked {
                background-color: #059669;
                border-color: #10B981;
            }
            #statusPill {
                background-color: #111318;
                border: 1px solid #2B2F3C;
                border-radius: 5px;
            }
            #statusDot {
                font-size: 12px;
            }
            #statusLabel {
                font-size: 14px;
                font-weight: 600;
            }
            """
        )

    def _connect_signals(self) -> None:
        self.source_type_combo.currentIndexChanged.connect(self._on_source_type_changed)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        self.refresh_btn.clicked.connect(self._populate_sources)
        self.resolution_combo.currentIndexChanged.connect(self._on_resolution_changed)
        self.fps_combo.currentIndexChanged.connect(self._on_fps_changed)
        self.src_lang_combo.currentIndexChanged.connect(self._on_languages_changed)
        self.tgt_lang_combo.currentIndexChanged.connect(self._on_languages_changed)
        self.quicksave_btn.clicked.connect(self._on_quicksave_clicked)
        self.quicksave_btn.customContextMenuRequested.connect(self._show_quicksave_menu)
        self.ui_lang_combo.currentIndexChanged.connect(self._on_ui_lang_changed)

        self.toggle_run_btn.clicked.connect(self._on_toggle_translation)
        self.clear_roi_btn.clicked.connect(self._on_clear_roi)
        self.toggle_overlay_btn.clicked.connect(self._on_toggle_overlay)

        self.font_size_combo.currentIndexChanged.connect(self._on_font_size_changed)
        self.font_dec_btn.clicked.connect(lambda: self._step_font_size(-2))
        self.font_inc_btn.clicked.connect(lambda: self._step_font_size(2))
        self.bold_btn.toggled.connect(self._on_text_bold_toggled)
        self.bg_dark_btn.toggled.connect(self._on_bg_dark_toggled)
        self.opacity_combo.currentIndexChanged.connect(self._on_opacity_changed)
        self.opacity_dec_btn.clicked.connect(lambda: self._step_opacity(-10))
        self.opacity_inc_btn.clicked.connect(lambda: self._step_opacity(10))
        self.translate_speaker_chk.toggled.connect(self._on_translate_speaker_toggled)
        self.fullscreen_btn.clicked.connect(self._toggle_fullscreen)

        self.preview_widget.rois_changed.connect(self._on_rois_changed)
        self.preview_widget.exclude_rois_changed.connect(self._on_exclude_rois_changed)
        self.preview_widget.clear_all_requested.connect(self._on_clear_roi)
        self.preview_widget.draw_mode_requested.connect(self._on_draw_mode_requested)
        self.preview_widget.fullscreen_toggle_requested.connect(self._toggle_fullscreen)
        self.preview_widget.installEventFilter(self)
        self._capture_thread.frame_ready.connect(
            self._on_frame_ready, Qt.ConnectionType.QueuedConnection
        )
        self._capture_thread.capture_error.connect(self._on_capture_error)

        self._translation_worker.overlay_updated.connect(
            self.preview_widget.set_overlay_blocks,
            Qt.ConnectionType.QueuedConnection,
        )
        self._translation_worker.status_changed.connect(
            self._on_worker_status,
            Qt.ConnectionType.QueuedConnection,
        )

        self._start_return_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Return), self)
        self._start_return_shortcut.activated.connect(self._on_enter_shortcut)
        self._start_enter_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Enter), self)
        self._start_enter_shortcut.activated.connect(self._on_enter_shortcut)
        self._start_space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self._start_space_shortcut.activated.connect(self._on_enter_shortcut)
        self._fs_f_shortcut = QShortcut(QKeySequence(Qt.Key.Key_F), self)
        self._fs_f_shortcut.activated.connect(self._on_fullscreen_shortcut)
        self._fs_shortcut = QShortcut(QKeySequence("F11"), self)
        self._fs_shortcut.activated.connect(self._on_fullscreen_shortcut)
        self._overlay_s_shortcut = QShortcut(QKeySequence(Qt.Key.Key_S), self)
        self._overlay_s_shortcut.activated.connect(self._on_overlay_shortcut)
        self._esc_shortcut = QShortcut(QKeySequence("Escape"), self)
        self._esc_shortcut.activated.connect(self._on_escape_shortcut)

    def _apply_saved_preferences(self) -> None:
        self.fps_combo.blockSignals(True)
        idx_fps = self.fps_combo.findData(self._preferred_fps)
        self.fps_combo.setCurrentIndex(max(0, idx_fps))
        self.fps_combo.blockSignals(False)
        self._capture_thread.set_target_fps(float(self._preferred_fps))

        self.ui_lang_combo.blockSignals(True)
        idx_lang = self.ui_lang_combo.findData(self._ui_lang)
        self.ui_lang_combo.setCurrentIndex(max(0, idx_lang))
        self.ui_lang_combo.blockSignals(False)

        self.font_size_combo.blockSignals(True)
        idx_font = self.font_size_combo.findData(self._font_size_px)
        self.font_size_combo.setCurrentIndex(max(0, idx_font))
        self.font_size_combo.blockSignals(False)
        self.preview_widget.set_font_size(self._font_size_px)

        self.bold_btn.blockSignals(True)
        self.bold_btn.setChecked(self._text_bold)
        self.bold_btn.blockSignals(False)
        self.preview_widget.set_text_bold(self._text_bold)

        snapped_opacity = max(0, min(100, int(round(self._overlay_opacity / 5.0) * 5)))
        self._overlay_opacity = snapped_opacity
        self.opacity_combo.blockSignals(True)
        idx_op = self.opacity_combo.findData(snapped_opacity)
        if idx_op < 0:
            idx_op = self.opacity_combo.findData(100)
        self.opacity_combo.setCurrentIndex(max(0, idx_op))
        self.opacity_combo.blockSignals(False)
        self.preview_widget.set_overlay_opacity(self._overlay_opacity)

        self.bg_dark_btn.blockSignals(True)
        self.bg_dark_btn.setChecked(self._bg_dark)
        self.bg_dark_btn.blockSignals(False)
        self.preview_widget.set_bg_dark(self._bg_dark)

        self.translate_speaker_chk.blockSignals(True)
        self.translate_speaker_chk.setChecked(self._translate_speaker)
        self.translate_speaker_chk.blockSignals(False)

        self._translation_worker.set_ignore_keywords(self._ignore_keywords)
        self._translator_service.set_translate_character_names(self._translate_speaker)
        self._translation_worker.set_translate_speaker(self._translate_speaker)

    def _save_current_config(self) -> None:
        save_config(
            {
                "ignore_keywords": self._ignore_keywords,
                "font_size": self._font_size_px,
                "overlay_opacity": self._overlay_opacity,
                "bg_dark": self._bg_dark,
                "text_bold": self._text_bold,
                "translate_speaker": self._translate_speaker,
                "ui_lang": self._ui_lang,
                "preferred_fps": self._preferred_fps,
                "max_stream_height": self._max_stream_height,
                "region_presets": self._region_presets,
            },
            self._config_path,
        )

    def _apply_ui_language(self, lang: str) -> None:
        self._ui_lang = "en" if lang == "en" else "vi"
        strings = UI_STRINGS[self._ui_lang]

        self.source_type_combo.setItemText(0, strings["source_type_window"])
        self.source_type_combo.setItemText(1, strings["source_type_monitor"])
        self.source_type_combo.setToolTip(strings["source_type_tooltip"])

        if self.source_combo.count() > 0:
            placeholder_key = (
                "monitor_placeholder"
                if self._source_mode == "monitor"
                else "window_placeholder"
            )
            self.source_combo.setItemText(0, strings[placeholder_key])
        self._update_source_combo_tooltip()
        self.refresh_btn.setToolTip(strings["refresh_tooltip"])

        self.resolution_label.setText(strings["resolution_label"])
        self.resolution_combo.setToolTip(strings["resolution_tooltip"])
        self.fps_combo.setToolTip(strings["fps_tooltip"])
        self.lang_label.setText(strings["lang_label"])

        lang_names = strings["lang_names"]
        for combo in (self.src_lang_combo, self.tgt_lang_combo):
            for idx in range(combo.count()):
                code = str(combo.itemData(idx) or "")
                if code == "auto":
                    combo.setItemText(idx, strings["src_auto"])
                elif code in lang_names:
                    combo.setItemText(idx, lang_names[code])
        self.src_lang_combo.setToolTip(strings["src_tooltip"])
        self.tgt_lang_combo.setToolTip(strings["tgt_tooltip"])
        self.ui_lang_combo.setToolTip(strings["ui_lang_tooltip"])

        self.toggle_run_btn.setText(
            strings["pause"] if self._is_translating else strings["start"]
        )
        self.toggle_run_btn.setIcon(
            _make_pause_icon() if self._is_translating else _make_play_icon()
        )
        self.toggle_run_btn.setToolTip(
            strings["pause_tooltip"] if self._is_translating else strings["start_tooltip"]
        )
        self.clear_roi_btn.setText(strings["clear_roi"])
        self.clear_roi_btn.setToolTip(strings["clear_roi_tooltip"])
        ov_visible = self.preview_widget.is_overlay_visible()
        self.toggle_overlay_btn.setText(
            strings["hide_overlay"] if ov_visible else strings["show_overlay"]
        )
        self.toggle_overlay_btn.setIcon(_make_eye_icon(crossed=ov_visible))
        self.toggle_overlay_btn.setToolTip(strings["overlay_tooltip"])

        self.font_size_label.setText(strings["font_size_label"])
        if self.font_size_combo.count() > 0:
            self.font_size_combo.setItemText(0, strings["font_auto"])
        self.font_size_combo.setToolTip(strings["font_size_tooltip"])
        self.font_dec_btn.setToolTip(strings["font_dec_tooltip"])
        self.font_inc_btn.setToolTip(strings["font_inc_tooltip"])

        self.bold_btn.setToolTip(strings["bold_tooltip"])
        self.opacity_label.setText(strings["opacity_label"])
        self.bg_dark_btn.setToolTip(strings["bg_dark_tooltip"])
        self.opacity_combo.setToolTip(strings["opacity_tooltip"])
        self.opacity_dec_btn.setToolTip(strings["opacity_dec_tooltip"])
        self.opacity_inc_btn.setToolTip(strings["opacity_inc_tooltip"])

        self.translate_speaker_chk.setText(strings["translate_speaker"])
        self.translate_speaker_chk.setToolTip(strings["translate_speaker_tooltip"])

        is_fs = self.isFullScreen()
        self.fullscreen_btn.setText(
            strings["fullscreen_exit"] if is_fs else strings["fullscreen_enter"]
        )
        self.fullscreen_btn.setIcon(_make_fullscreen_icon(is_fs))
        self.fullscreen_btn.setToolTip(strings["fullscreen_tooltip"])

        self.preview_widget.set_ui_lang(self._ui_lang)
        self._sync_uniform_combo_sizes()
        self._update_quicksave_indicator()
        self._set_status(self._current_status_code, self._current_status_kind)

    @staticmethod
    def _source_key(source: MonitorInfo | WindowInfo | None) -> tuple[str, int] | None:
        if isinstance(source, MonitorInfo):
            return ("monitor", source.index)
        if isinstance(source, WindowInfo):
            return ("window", source.hwnd)
        return None

    def _populate_sources(self) -> None:
        prev_key = self._source_key(self._current_source)

        self.source_combo.blockSignals(True)
        self.source_combo.clear()
        selected_combo_idx = 0

        if self._source_mode == "monitor":
            self.source_combo.addItem(self._tr("monitor_placeholder"), None)
            self._monitors = list_monitors()
            for i, mon in enumerate(self._monitors, start=1):
                self.source_combo.addItem(mon.label, mon)
                self.source_combo.setItemData(i, mon.label, Qt.ItemDataRole.ToolTipRole)
                if prev_key == ("monitor", mon.index):
                    selected_combo_idx = i
        else:
            self.source_combo.addItem(self._tr("window_placeholder"), None)
            try:
                self_hwnd = int(self.winId())
            except Exception:
                self_hwnd = None
            self._windows = list_windows(exclude_hwnd=self_hwnd)
            if not self._windows:
                self.source_combo.addItem(self._tr("no_windows_found"), None)
            else:
                for i, win_info in enumerate(self._windows, start=1):
                    self.source_combo.addItem(win_info.label, win_info)
                    tip = f"{win_info.title} ({win_info.width}x{win_info.height})"
                    self.source_combo.setItemData(i, tip, Qt.ItemDataRole.ToolTipRole)
                    if prev_key == ("window", win_info.hwnd):
                        selected_combo_idx = i

        self.source_combo.setCurrentIndex(selected_combo_idx)
        selected_src = self.source_combo.itemData(selected_combo_idx)
        self._apply_source(
            selected_src
            if isinstance(selected_src, (MonitorInfo, WindowInfo))
            else None
        )
        self.source_combo.blockSignals(False)

    @staticmethod
    def _preset_key_for_source(source: MonitorInfo | WindowInfo | None) -> str | None:
        if isinstance(source, MonitorInfo):
            return f"monitor:{source.index}"
        if isinstance(source, WindowInfo):
            proc = (source.process_name or "").strip().lower()
            if proc:
                if proc in (
                    "chrome.exe",
                    "msedge.exe",
                    "firefox.exe",
                    "brave.exe",
                    "opera.exe",
                    "coccoc.exe",
                ) and "youtube" in (source.title or "").lower():
                    return f"window:{proc}:youtube"
                return f"window:{proc}"
            norm_title = " ".join((source.title or "").lower().split())[:60]
            return f"window_title:{norm_title}" if norm_title else None
        return None

    def _resolve_native_height(self) -> int:
        if self._current_source is not None:
            _w, h = get_live_source_native_dims(self._current_source)
            if h > 0:
                return int(h)
        screen = QApplication.primaryScreen()
        if screen is not None:
            geom = screen.geometry()
            dpr = float(screen.devicePixelRatio() or 1.0)
            phys_h = int(round(geom.height() * dpr))
            if phys_h > 0:
                return phys_h
        return 1080

    def _effective_max_stream_height(self) -> int | None:
        if hasattr(self, "resolution_combo") and self.resolution_combo.count() > 0:
            val = self.resolution_combo.currentData()
            return int(val) if val is not None else None
        return self._max_stream_height

    def _refresh_resolution_options(self) -> None:
        nat_h = self._resolve_native_height()
        downscale_heights = [h for h in RESOLUTION_PRESETS if h < nat_h]
        self.resolution_combo.blockSignals(True)
        self.resolution_combo.clear()
        self.resolution_combo.addItem(f"{nat_h}p", None)
        for h in downscale_heights:
            self.resolution_combo.addItem(f"{h}p", h)

        target_idx = 0
        if self._max_stream_height is not None and self._max_stream_height < nat_h:
            idx = self.resolution_combo.findData(self._max_stream_height)
            if idx >= 0:
                target_idx = idx
        self.resolution_combo.setCurrentIndex(target_idx)
        self.resolution_combo.blockSignals(False)

        eff_max_h = self._effective_max_stream_height()
        self._capture_thread.set_max_stream_height(eff_max_h)
        self._translation_worker.set_max_stream_height(eff_max_h)

    def _update_source_combo_tooltip(self) -> None:
        if self._current_source is None:
            self.source_combo.setToolTip(self._tr("source_tooltip"))
        elif isinstance(self._current_source, WindowInfo):
            s = self._current_source
            self.source_combo.setToolTip(f"{s.title} ({s.width}×{s.height})")
        else:
            self.source_combo.setToolTip(self._current_source.label)

    def _current_source_dims(self) -> tuple[int, int]:
        if self.preview_widget._src_w > 0 and self.preview_widget._src_h > 0:
            return int(self.preview_widget._src_w), int(self.preview_widget._src_h)
        if self._current_source is not None:
            return get_live_source_stream_dims(
                self._current_source, max_height=self._effective_max_stream_height()
            )
        return 0, 0

    @staticmethod
    def _normalize_rect(
        rect: tuple[int, int, int, int], w: int, h: int
    ) -> list[float]:
        rx, ry, rw, rh = rect
        nx = max(0.0, min(1.0, float(rx) / float(w)))
        ny = max(0.0, min(1.0, float(ry) / float(h)))
        nw = max(0.0, min(1.0 - nx, float(rw) / float(w)))
        nh = max(0.0, min(1.0 - ny, float(rh) / float(h)))
        return [round(nx, 6), round(ny, 6), round(nw, 6), round(nh, 6)]

    @staticmethod
    def _denormalize_rect(
        vals: list[float], w: int, h: int, min_size: int = 12
    ) -> tuple[int, int, int, int] | None:
        if not isinstance(vals, (list, tuple)) or len(vals) != 4 or w <= 0 or h <= 0:
            return None
        nx, ny, nw, nh = vals
        rx = max(0, min(w - 1, int(round(float(nx) * w))))
        ry = max(0, min(h - 1, int(round(float(ny) * h))))
        rw = max(1, min(w - rx, max(min_size, int(round(float(nw) * w)))))
        rh = max(1, min(h - ry, max(min_size, int(round(float(nh) * h)))))
        return (rx, ry, rw, rh)

    def _save_source_preset(self) -> bool:
        key = self._preset_key_for_source(self._current_source)
        if key is None:
            return False
        w, h = self._current_source_dims()
        if w <= 0 or h <= 0:
            return False

        rois = self.preview_widget.get_rois()
        excludes = self.preview_widget.get_exclude_rois()
        if not rois and not excludes:
            if key in self._region_presets:
                self._region_presets.pop(key, None)
                self._save_current_config()
            return False

        norm_rois = [self._normalize_rect(r, w, h) for r in rois]
        entry = {
            "rois": norm_rois,
            "roi": norm_rois[0] if norm_rois else None,
            "exclude_rois": [self._normalize_rect(ex, w, h) for ex in excludes],
        }
        self._region_presets.pop(key, None)
        self._region_presets[key] = entry
        while len(self._region_presets) > 50:
            oldest = next(iter(self._region_presets))
            self._region_presets.pop(oldest, None)
        self._save_current_config()
        return True

    @staticmethod
    def _rects_nearly_equal(a: list[float] | None, b: list[float] | None, tol: float = 0.003) -> bool:
        if a is None and b is None:
            return True
        if a is None or b is None or len(a) != 4 or len(b) != 4:
            return False
        return all(abs(float(x) - float(y)) <= tol for x, y in zip(a, b))

    def _current_quicksave_state(self) -> str:
        """Return 'unsaved', 'saved', or 'dirty' comparing live ROI/SKIP vs saved preset."""
        if self._current_source is None:
            return "unsaved"
        key = self._preset_key_for_source(self._current_source)
        if not key or key not in self._region_presets:
            return "unsaved"
        w, h = self._current_source_dims()
        if w <= 0 or h <= 0:
            return "saved"

        preset = self._region_presets[key]
        rois = self.preview_widget.get_rois()
        excludes = self.preview_widget.get_exclude_rois()
        saved_rois = preset.get("rois")
        if not isinstance(saved_rois, list):
            saved_rois = [preset["roi"]] if preset.get("roi") is not None else []
        if len(rois) != len(saved_rois):
            return "dirty"
        for r, saved_r in zip(rois, saved_rois):
            if not self._rects_nearly_equal(self._normalize_rect(r, w, h), saved_r):
                return "dirty"

        saved_ex = preset.get("exclude_rois", [])
        if len(excludes) != len(saved_ex):
            return "dirty"
        for ex, saved_item in zip(excludes, saved_ex):
            if not self._rects_nearly_equal(self._normalize_rect(ex, w, h), saved_item):
                return "dirty"
        return "saved"

    def _update_quicksave_indicator(self) -> None:
        qstate = self._current_quicksave_state()
        self.quicksave_btn.setProperty("qstate", qstate)
        self.quicksave_btn.style().unpolish(self.quicksave_btn)
        self.quicksave_btn.style().polish(self.quicksave_btn)

        if self._current_source is None:
            src_name = self._tr("q_no_source")
        elif isinstance(self._current_source, WindowInfo):
            src_name = self._current_source.title
        else:
            src_name = self._current_source.label

        state_key = {
            "saved": "q_state_saved",
            "dirty": "q_state_dirty",
            "unsaved": "q_state_unsaved",
        }[qstate]
        hint_key = "q_hint_unsaved" if qstate == "unsaved" else "q_hint_saved"
        self.quicksave_btn.setToolTip(
            f"{self._tr('q_tip_title')} · {src_name} ({self._tr(state_key)}) · {self._tr(hint_key)}"
        )

    def _on_quicksave_clicked(self) -> None:
        if self._current_source is None:
            self.preview_widget.show_banner(
                self._tr("banner_select_source"),
                duration_ms=3000,
            )
            self.source_combo.setFocus()
            self.source_combo.showPopup()
            return

        saved = self._save_source_preset()
        self._update_quicksave_indicator()
        self.preview_widget.show_banner(
            self._tr("banner_quicksave_saved" if saved else "banner_quicksave_cleared"),
            duration_ms=2600,
        )

    def _on_quicksave_reload(self) -> None:
        if self._current_source is None:
            return
        w, h = self._current_source_dims()
        if self._restore_source_preset(self._current_source, w, h):
            self._set_translating_state(False)
            on_standby = self.preview_widget._frame is None
            self._capture_thread.set_paused(on_standby)
            if on_standby:
                self.preview_widget.set_standby_source(
                    self._source_display_name(self._current_source), has_preset=True
                )
            self._set_status("ready", "ready")
            self.preview_widget.show_banner(self._tr("banner_preset_reloaded"), duration_ms=2600)
        else:
            self.preview_widget.show_banner(self._tr("banner_no_preset"), duration_ms=2400)
        self._update_quicksave_indicator()

    def _on_quicksave_delete(self) -> None:
        if self._current_source is None:
            return
        key = self._preset_key_for_source(self._current_source)
        if key and key in self._region_presets:
            self._region_presets.pop(key, None)
            self._save_current_config()
            if self.preview_widget._frame is None:
                self.preview_widget.set_standby_source(
                    self._source_display_name(self._current_source), has_preset=False
                )
            self.preview_widget.show_banner(
                self._tr("banner_quicksave_cleared"),
                duration_ms=2600,
            )
        else:
            self.preview_widget.show_banner(self._tr("banner_no_preset"), duration_ms=2400)
        self._update_quicksave_indicator()

    def _show_quicksave_menu(self, pos: QPoint) -> None:
        menu = QMenu(self.quicksave_btn)
        menu.setStyleSheet(
            """
            QMenu {
                background-color: #181A20;
                color: #F1F5F9;
                border: 1px solid #343846;
                border-radius: 6px;
                padding: 4px;
                font-family: "Segoe UI";
                font-size: 14px;
            }
            QMenu::item {
                padding: 6px 14px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #059669;
                color: #FFFFFF;
            }
            QMenu::item:disabled {
                color: #64748B;
            }
            QMenu::separator {
                height: 1px;
                background-color: #2B2F3C;
                margin: 4px 6px;
            }
            """
        )
        key = self._preset_key_for_source(self._current_source)
        has_src = self._current_source is not None
        has_preset = bool(has_src and key and key in self._region_presets)

        reload_act = QAction(self._tr("q_menu_reload"), menu)
        reload_act.setIcon(_make_dot_icon("#10B981"))
        reload_act.setEnabled(has_preset)
        reload_act.triggered.connect(self._on_quicksave_reload)
        menu.addAction(reload_act)

        save_act = QAction(self._tr("q_menu_save"), menu)
        save_act.setIcon(_make_dot_icon("#F59E0B"))
        save_act.setEnabled(has_src)
        save_act.triggered.connect(self._on_quicksave_clicked)
        menu.addAction(save_act)

        menu.addSeparator()

        del_act = QAction(self._tr("q_menu_delete"), menu)
        del_act.setIcon(_make_dot_icon("#EF4444"))
        del_act.setEnabled(has_preset)
        del_act.triggered.connect(self._on_quicksave_delete)
        menu.addAction(del_act)

        menu.exec(self.quicksave_btn.mapToGlobal(pos))

    def _restore_source_preset(
        self,
        source: MonitorInfo | WindowInfo,
        stream_w: int = 0,
        stream_h: int = 0,
    ) -> bool:
        key = self._preset_key_for_source(source)
        if not key or key not in self._region_presets:
            return False
        preset = self._region_presets[key]
        if stream_w <= 0 or stream_h <= 0:
            stream_w, stream_h = get_live_source_stream_dims(
                source, max_height=self._effective_max_stream_height()
            )
        w = max(1, int(stream_w))
        h = max(1, int(stream_h))

        raw_rois = preset.get("rois")
        if not isinstance(raw_rois, list):
            raw_rois = [preset["roi"]] if preset.get("roi") is not None else []
        restored_rois: list[tuple[int, int, int, int]] = []
        for r_vals in raw_rois:
            r_rect = self._denormalize_rect(r_vals, w, h, min_size=20)
            if r_rect is not None:
                restored_rois.append(r_rect)

        restored_excludes: list[tuple[int, int, int, int]] = []
        for ex_vals in preset.get("exclude_rois", []):
            ex_rect = self._denormalize_rect(ex_vals, w, h, min_size=12)
            if ex_rect is not None:
                restored_excludes.append(ex_rect)

        if not restored_rois and not restored_excludes:
            return False

        self.preview_widget.set_rois(restored_rois, emit_signal=False)
        self.preview_widget.set_exclude_rois(restored_excludes, emit_signal=False)
        self._translation_worker.set_rois(restored_rois)
        self._translation_worker.set_exclude_rois(restored_excludes)
        return True

    @staticmethod
    def _source_display_name(source: MonitorInfo | WindowInfo | None) -> str:
        if isinstance(source, WindowInfo):
            return source.title
        if isinstance(source, MonitorInfo):
            return source.label
        return ""

    def _sync_capture_exclusion(self) -> None:
        """Exclude app window from screen capture in Monitor mode to prevent self-capture."""
        if sys.platform != "win32":
            return
        exclude = isinstance(self._current_source, MonitorInfo)
        _set_window_capture_exclusion(int(self.winId()), exclude)

    def _apply_source(self, source: MonitorInfo | WindowInfo | None) -> None:
        if source is None:
            self._current_source = None
            self._sync_capture_exclusion()
            self._update_source_combo_tooltip()
            self._refresh_resolution_options()
            self._capture_thread.set_paused(True)
            self._capture_thread.set_source(None)
            self._translation_worker.set_source(None)
            self._translation_worker.set_rois([])
            self._translation_worker.set_exclude_rois([])
            self._set_translating_state(False)
            self.preview_widget.clear_frame()
            self.preview_widget.set_standby_source("", False)
            self._update_quicksave_indicator()
            self._set_status("ready", "ready")
            return

        changed = self._source_key(self._current_source) != self._source_key(source)
        self._current_source = source
        self._sync_capture_exclusion()
        self._update_source_combo_tooltip()
        if changed:
            self._refresh_resolution_options()
            self._capture_thread.set_paused(True)
        self._capture_thread.set_source(source)
        self._translation_worker.set_source(source)

        if changed:
            if self._is_translating:
                self._set_translating_state(False)
            self._set_status("ready", "ready")
            eff_max_h = self._effective_max_stream_height()
            stream_w, stream_h = get_live_source_stream_dims(source, max_height=eff_max_h)
            self._translation_worker.set_frame_size(stream_w, stream_h)
            self.preview_widget.clear_frame()
            self.preview_widget.set_source_dimensions(stream_w, stream_h)
            restored = self._restore_source_preset(source, stream_w, stream_h)
            if not restored:
                # Clear stale ROI/overlays when switching to a source without saved presets.
                self.preview_widget.clear_roi(emit_signal=False)
                self.preview_widget.clear_exclude_rois(emit_signal=False)
                self._translation_worker.set_rois([])
                self._translation_worker.set_exclude_rois([])
            self.preview_widget.set_standby_source(
                self._source_display_name(source), has_preset=restored
            )
            self.preview_widget.show_banner(
                self._tr("banner_preset_restored" if restored else "banner_source_ready"),
                duration_ms=3200,
            )
            self.preview_widget.setFocus()
            self._update_quicksave_indicator()

    def _start_threads(self) -> None:
        self._on_languages_changed()
        self._capture_thread.start()
        self._translation_worker.start()

    def _set_status(self, code: str, kind: str) -> None:
        self._current_status_code = code
        self._current_status_kind = kind
        dot_color, text_color = _STATUS_COLORS.get(kind, _STATUS_COLORS["ready"])
        status_map = UI_STRINGS[self._ui_lang]["status"]
        text = status_map.get(code, code)
        self.status_dot.setPixmap(_make_dot_pixmap(dot_color, 8))
        self.status_label.setStyleSheet(f"color: {text_color};")
        self.status_label.setText(text)

    def _set_translating_state(self, active: bool) -> None:
        self._is_translating = active
        self._translation_worker.set_active(active)
        self.toggle_run_btn.setProperty("running", "true" if active else "false")
        self.toggle_run_btn.setText(
            self._tr("pause") if active else self._tr("start")
        )
        self.toggle_run_btn.setIcon(
            _make_pause_icon() if active else _make_play_icon()
        )
        self.toggle_run_btn.setToolTip(
            self._tr("pause_tooltip") if active else self._tr("start_tooltip")
        )
        self.toggle_run_btn.style().unpolish(self.toggle_run_btn)
        self.toggle_run_btn.style().polish(self.toggle_run_btn)

    def _on_source_type_changed(self, combo_idx: int) -> None:
        if combo_idx < 0:
            return
        mode = str(self.source_type_combo.itemData(combo_idx) or "window")
        if mode != self._source_mode:
            self._source_mode = mode
            self._current_source = None
            self._populate_sources()

    def _on_source_changed(self, combo_idx: int) -> None:
        if combo_idx < 0:
            return
        src = self.source_combo.itemData(combo_idx)
        self._apply_source(src if isinstance(src, (MonitorInfo, WindowInfo)) else None)

    def _on_resolution_changed(self, combo_idx: int) -> None:
        if combo_idx < 0:
            return
        val = self.resolution_combo.itemData(combo_idx)
        max_h = int(val) if val is not None else None
        self._max_stream_height = max_h
        self._capture_thread.set_max_stream_height(max_h)
        self._translation_worker.set_max_stream_height(max_h)

        if self._current_source is not None:
            new_w, new_h = get_live_source_stream_dims(self._current_source, max_height=max_h)
            prev_w = int(self.preview_widget._src_w)
            prev_h = int(self.preview_widget._src_h)
            cur_rois = self.preview_widget.get_rois()
            cur_excludes = self.preview_widget.get_exclude_rois()
            if prev_w > 0 and prev_h > 0 and new_w > 0 and new_h > 0 and (prev_w != new_w or prev_h != new_h):
                self.preview_widget.set_source_dimensions(new_w, new_h)
                self._translation_worker.set_frame_size(new_w, new_h)
                if cur_rois:
                    was_fs_lock = self.preview_widget._is_full_screen_roi()
                    scaled_rois = [
                        self._scale_rect_between_dims(r, prev_w, prev_h, new_w, new_h)
                        for r in cur_rois
                    ]
                    self.preview_widget.set_rois(
                        scaled_rois,
                        emit_signal=False,
                        fullscreen_lock=was_fs_lock,
                    )
                    self._translation_worker.set_rois(scaled_rois)
                if cur_excludes:
                    scaled_ex = [
                        self._scale_rect_between_dims(ex, prev_w, prev_h, new_w, new_h)
                        for ex in cur_excludes
                    ]
                    self.preview_widget.set_exclude_rois(scaled_ex, emit_signal=False)
                    self._translation_worker.set_exclude_rois(scaled_ex)
        self._save_current_config()

    def _on_fps_changed(self, combo_idx: int) -> None:
        if combo_idx < 0:
            return
        fps = self.fps_combo.itemData(combo_idx)
        if fps is not None:
            self._preferred_fps = int(fps)
            self._capture_thread.set_target_fps(float(self._preferred_fps))
            self._save_current_config()

    def _on_ui_lang_changed(self, combo_idx: int) -> None:
        if combo_idx < 0:
            return
        lang = str(self.ui_lang_combo.itemData(combo_idx) or "vi")
        self._apply_ui_language(lang)
        self._save_current_config()

    def _on_font_size_changed(self, combo_idx: int) -> None:
        if combo_idx < 0:
            return
        val = self.font_size_combo.itemData(combo_idx)
        self._font_size_px = int(val) if val is not None else None
        self.preview_widget.set_font_size(self._font_size_px)
        self._save_current_config()

    def _step_font_size(self, delta: int) -> None:
        if self._font_size_px is None:
            new_px = 18 if delta > 0 else 14
        else:
            new_px = max(12, min(40, self._font_size_px + delta))
        idx = self.font_size_combo.findData(new_px)
        if idx >= 0:
            self.font_size_combo.setCurrentIndex(idx)

    def _on_text_bold_toggled(self, checked: bool) -> None:
        self._text_bold = bool(checked)
        self.preview_widget.set_text_bold(self._text_bold)
        self._save_current_config()

    def _on_bg_dark_toggled(self, checked: bool) -> None:
        self._bg_dark = bool(checked)
        self.preview_widget.set_bg_dark(self._bg_dark)
        self._save_current_config()

    def _on_opacity_changed(self, combo_idx: int) -> None:
        if combo_idx < 0:
            return
        val = self.opacity_combo.itemData(combo_idx)
        if val is not None:
            self._overlay_opacity = max(0, min(100, int(val)))
            self.preview_widget.set_overlay_opacity(self._overlay_opacity)
            self._save_current_config()

    def _step_opacity(self, delta: int) -> None:
        target = max(0, min(100, self._overlay_opacity + delta))
        snapped = int(round(target / 5.0) * 5)
        idx = self.opacity_combo.findData(snapped)
        if idx >= 0:
            self.opacity_combo.setCurrentIndex(idx)

    def _on_translate_speaker_toggled(self, checked: bool) -> None:
        self._translate_speaker = bool(checked)
        self._translator_service.set_translate_character_names(self._translate_speaker)
        self._translation_worker.set_translate_speaker(self._translate_speaker)
        self._save_current_config()

    @staticmethod
    def _scale_rect_between_dims(
        rect: tuple[int, int, int, int],
        old_w: int,
        old_h: int,
        new_w: int,
        new_h: int,
    ) -> tuple[int, int, int, int]:
        rx, ry, rw, rh = rect
        nx = max(0, min(new_w - 1, int(round(rx * new_w / float(old_w)))))
        ny = max(0, min(new_h - 1, int(round(ry * new_h / float(old_h)))))
        nw = max(1, min(new_w - nx, int(round(rw * new_w / float(old_w)))))
        nh = max(1, min(new_h - ny, int(round(rh * new_h / float(old_h)))))
        return (nx, ny, nw, nh)

    def _on_frame_ready(self, image, src_w: int, src_h: int) -> None:
        prev_w = int(self.preview_widget._src_w)
        prev_h = int(self.preview_widget._src_h)
        cur_rois = self.preview_widget.get_rois()
        cur_excludes = self.preview_widget.get_exclude_rois()
        was_fs_lock = self.preview_widget._is_full_screen_roi()

        self.preview_widget.update_frame(image, src_w, src_h)
        self._translation_worker.set_frame_size(src_w, src_h)

        if (
            prev_w > 0
            and prev_h > 0
            and src_w > 0
            and src_h > 0
            and (prev_w != src_w or prev_h != src_h)
        ):
            if cur_rois:
                scaled_rois = [
                    self._scale_rect_between_dims(r, prev_w, prev_h, src_w, src_h)
                    for r in cur_rois
                ]
                self.preview_widget.set_rois(
                    scaled_rois,
                    emit_signal=False,
                    fullscreen_lock=was_fs_lock,
                )
                self._translation_worker.set_rois(scaled_rois)
            if cur_excludes:
                scaled_excludes = [
                    self._scale_rect_between_dims(ex, prev_w, prev_h, src_w, src_h)
                    for ex in cur_excludes
                ]
                self.preview_widget.set_exclude_rois(
                    scaled_excludes, emit_signal=False
                )
                self._translation_worker.set_exclude_rois(scaled_excludes)

        self._capture_thread.mark_frame_consumed()

    def _on_draw_mode_requested(self) -> None:
        if self._is_translating or self.preview_widget._frame is None:
            self._capture_thread.set_paused(False)

    def _on_languages_changed(self) -> None:
        src = str(self.src_lang_combo.currentData() or "auto")
        tgt = str(self.tgt_lang_combo.currentData() or "vi")
        self._translation_worker.set_languages(src, tgt)

    def _start_translation(self) -> None:
        if self._current_source is None:
            return
        self._sync_capture_exclusion()
        self._capture_thread.set_paused(False)
        self._set_translating_state(True)
        self._set_status("scanning", "scanning")
        self.preview_widget.reset_cursor()

    def _on_rois_changed(self, rois: list[tuple[int, int, int, int]]) -> None:
        self._translation_worker.set_rois(rois)
        if not rois:
            self._capture_thread.set_paused(True)
            if self._is_translating:
                self._set_translating_state(False)
                self._set_status("ready", "ready")
            self.preview_widget.reset_cursor()
        elif self._current_source is not None:
            if self._is_translating:
                self._start_translation()
            else:
                self._capture_thread.set_paused(True)
                self.preview_widget.reset_cursor()
        self._update_quicksave_indicator()

    def _on_exclude_rois_changed(
        self, exclude_rois: list[tuple[int, int, int, int]]
    ) -> None:
        self._translation_worker.set_exclude_rois(exclude_rois)
        if self._current_source is None:
            self._update_quicksave_indicator()
            return
        if exclude_rois and not self.preview_widget.get_rois():
            w, h = self._current_source_dims()
            full_roi = (0, 0, max(20, int(w)), max(20, int(h)))
            self.preview_widget.set_rois([full_roi], emit_signal=False)
            self._translation_worker.set_rois([full_roi])
        if self._is_translating:
            self._start_translation()
        else:
            self._capture_thread.set_paused(True)
            self.preview_widget.reset_cursor()
        self._update_quicksave_indicator()

    def _on_toggle_translation(self) -> None:
        if not self._is_translating:
            if self._current_source is None:
                self.preview_widget.show_banner(
                    self._tr("banner_select_source"),
                    duration_ms=3000,
                )
                self.source_combo.setFocus()
                self.source_combo.showPopup()
                return

            if not self.preview_widget.get_rois():
                w, h = self._current_source_dims()
                full_roi = (0, 0, max(20, int(w)), max(20, int(h)))
                self.preview_widget.set_rois([full_roi], emit_signal=False)
                self._translation_worker.set_rois([full_roi])
                self.preview_widget.show_banner(
                    self._tr("banner_default_fullscreen_roi"),
                    duration_ms=3200,
                )

            self._start_translation()
            self.preview_widget.show_bottom_banner(
                self._tr("banner_translation_started"),
                duration_ms=1800,
                tone="start",
            )
        else:
            self._set_translating_state(False)
            self._capture_thread.set_paused(True)
            self._set_status("paused", "paused")
            self.preview_widget.reset_cursor()
            self.preview_widget.show_bottom_banner(
                self._tr("banner_translation_paused"),
                duration_ms=2000,
                tone="pause",
            )

    def _on_enter_shortcut(self) -> None:
        if (
            QApplication.activePopupWidget() is not None
            or self.preview_widget.is_dragging()
        ):
            return
        self._on_toggle_translation()

    def _on_fullscreen_shortcut(self) -> None:
        if (
            QApplication.activePopupWidget() is not None
            or self.preview_widget.is_dragging()
        ):
            return
        self._toggle_fullscreen()

    def _on_overlay_shortcut(self) -> None:
        if (
            QApplication.activePopupWidget() is not None
            or self.preview_widget.is_dragging()
        ):
            return
        self._on_toggle_overlay()

    def _on_escape_shortcut(self) -> None:
        if QApplication.activePopupWidget() is not None:
            return
        if self.preview_widget.cancel_active_interaction():
            return
        self._exit_fullscreen()

    def _toggle_fullscreen(self) -> None:
        self._set_fullscreen(not self.isFullScreen())

    def _exit_fullscreen(self) -> None:
        if self.isFullScreen():
            self._set_fullscreen(False)

    @staticmethod
    def _is_popup_owned_by(deck: QWidget) -> bool:
        """Return True if an active dropdown/context popup belongs to deck."""
        w = QApplication.activePopupWidget()
        while w is not None:
            if w is deck:
                return True
            w = w.parentWidget()
        return False

    def _set_deck_overlay_style(self, enabled: bool) -> None:
        val = "true" if enabled else "false"
        for deck in (self._top_deck, self._bottom_deck):
            deck.setProperty("fsOverlay", val)
            deck.style().unpolish(deck)
            deck.style().polish(deck)

    def _layout_fullscreen_decks(self) -> None:
        if not self._fs_hover_active:
            return
        w = max(1, self._central.width())
        h = max(1, self._central.height())
        top_h = max(40, self._top_deck.sizeHint().height())
        bot_h = max(40, self._bottom_deck.sizeHint().height())
        self._top_deck.setGeometry(0, 0, w, top_h)
        self._bottom_deck.setGeometry(0, max(0, h - bot_h), w, bot_h)
        if self._top_deck.isVisible():
            self._top_deck.raise_()
            self.preview_widget.set_banner_top_offset(top_h)
        else:
            self.preview_widget.set_banner_top_offset(0)
        if self._bottom_deck.isVisible():
            self._bottom_deck.raise_()
            self.preview_widget.set_banner_bottom_offset(bot_h)
        else:
            self.preview_widget.set_banner_bottom_offset(0)

    def _show_fullscreen_deck(self, which: str) -> None:
        if not self._fs_hover_active:
            return
        self._layout_fullscreen_decks()
        if which == "top":
            self._fs_top_hide_timer.stop()
            if not self._top_deck.isVisible():
                self._top_deck.show()
            self._top_deck.raise_()
            self.preview_widget.set_banner_top_offset(self._top_deck.height())
        elif which == "bottom":
            self._fs_bottom_hide_timer.stop()
            if not self._bottom_deck.isVisible():
                self._bottom_deck.show()
            self._bottom_deck.raise_()
            self.preview_widget.set_banner_bottom_offset(self._bottom_deck.height())

    def _hide_fullscreen_top_deck(self) -> None:
        if not self._fs_hover_active or self._is_popup_owned_by(self._top_deck):
            return
        if self._top_deck.isVisible():
            self._top_deck.hide()
        self.preview_widget.set_banner_top_offset(0)

    def _hide_fullscreen_bottom_deck(self) -> None:
        if not self._fs_hover_active or self._is_popup_owned_by(self._bottom_deck):
            return
        if self._bottom_deck.isVisible():
            self._bottom_deck.hide()
        self.preview_widget.set_banner_bottom_offset(0)

    def _update_fullscreen_hover(self) -> None:
        if not self._fs_hover_active or not self.isFullScreen():
            return
        if self.preview_widget.is_dragging():
            self._fs_top_hide_timer.stop()
            self._fs_bottom_hide_timer.stop()
            if self._top_deck.isVisible():
                self._top_deck.hide()
            if self._bottom_deck.isVisible():
                self._bottom_deck.hide()
            self.preview_widget.set_banner_top_offset(0)
            self.preview_widget.set_banner_bottom_offset(0)
            return

        popup = QApplication.activePopupWidget()
        top_popup = self._is_popup_owned_by(self._top_deck)
        bot_popup = self._is_popup_owned_by(self._bottom_deck)
        if popup is not None and not top_popup and not bot_popup:
            return

        global_pos = QCursor.pos()
        local_pos = self._central.mapFromGlobal(global_pos)
        under = QApplication.widgetAt(global_pos)
        over_self = under is not None and under.window() is self
        w = self._central.width()
        h = self._central.height()
        in_x = 0 <= local_pos.x() < w
        top_h = max(40, self._top_deck.height() or self._top_deck.sizeHint().height())
        bot_h = max(40, self._bottom_deck.height() or self._bottom_deck.sizeHint().height())

        in_top_trigger = over_self and in_x and (0 <= local_pos.y() <= self._fs_edge_trigger_px)
        in_top_keep = over_self and in_x and (0 <= local_pos.y() <= top_h + self._fs_deck_keep_pad_px)
        in_bot_trigger = over_self and in_x and (h - self._fs_edge_trigger_px <= local_pos.y() <= h)
        in_bot_keep = over_self and in_x and (h - bot_h - self._fs_deck_keep_pad_px <= local_pos.y() <= h)

        top_visible = self._top_deck.isVisible()
        if top_popup or (top_visible and in_top_keep) or (not top_visible and in_top_trigger):
            self._show_fullscreen_deck("top")
            if in_top_trigger and not bot_popup and self._bottom_deck.isVisible():
                self._fs_bottom_hide_timer.stop()
                self._bottom_deck.hide()
                self.preview_widget.set_banner_bottom_offset(0)
        elif top_visible and not self._fs_top_hide_timer.isActive():
            self._fs_top_hide_timer.start(220)

        bot_visible = self._bottom_deck.isVisible()
        if bot_popup or (bot_visible and in_bot_keep) or (not bot_visible and in_bot_trigger):
            self._show_fullscreen_deck("bottom")
            if in_bot_trigger and not top_popup and self._top_deck.isVisible():
                self._fs_top_hide_timer.stop()
                self._top_deck.hide()
                self.preview_widget.set_banner_top_offset(0)
        elif bot_visible and not self._fs_bottom_hide_timer.isActive():
            self._fs_bottom_hide_timer.start(220)

    def _set_fullscreen(self, enabled: bool) -> None:
        if enabled and not self.isFullScreen():
            self._was_maximized_before_fs = self.isMaximized()
            self._fs_top_hide_timer.stop()
            self._fs_bottom_hide_timer.stop()
            self._root_layout.removeWidget(self._top_deck)
            self._root_layout.removeWidget(self._bottom_deck)
            self._set_deck_overlay_style(True)
            self._top_deck.hide()
            self._bottom_deck.hide()
            self._fs_hover_active = True
            self.preview_widget.set_banner_top_offset(0)
            self.preview_widget.set_banner_bottom_offset(0)
            self.showFullScreen()
            self._sync_capture_exclusion()
            self._layout_fullscreen_decks()
            self._fs_poll_timer.start()
            self.preview_widget.set_fullscreen_state(True)
            self.fullscreen_btn.setText(self._tr("fullscreen_exit"))
            self.fullscreen_btn.setIcon(_make_fullscreen_icon(True))
            self.preview_widget.show_banner(
                self._tr("banner_fullscreen_hint"),
                duration_ms=2600,
            )
        elif not enabled and self.isFullScreen():
            self._fs_hover_active = False
            self._fs_poll_timer.stop()
            self._fs_top_hide_timer.stop()
            self._fs_bottom_hide_timer.stop()
            self.preview_widget.set_banner_top_offset(0)
            self.preview_widget.set_banner_bottom_offset(0)
            self._set_deck_overlay_style(False)
            self._root_layout.insertWidget(0, self._top_deck)
            self._root_layout.addWidget(self._bottom_deck)
            self._top_deck.setVisible(True)
            self._bottom_deck.setVisible(True)
            if self._was_maximized_before_fs:
                self.showMaximized()
            else:
                self.showNormal()
            self._sync_capture_exclusion()
            self.preview_widget.set_fullscreen_state(False)
            self.fullscreen_btn.setText(self._tr("fullscreen_enter"))
            self.fullscreen_btn.setIcon(_make_fullscreen_icon(False))

    def _on_clear_roi(self) -> None:
        self._set_translating_state(False)
        self._capture_thread.set_paused(self.preview_widget._frame is None)
        self.preview_widget.clear_roi(emit_signal=False)
        self.preview_widget.clear_exclude_rois(emit_signal=False)
        self._translation_worker.set_rois([])
        self._translation_worker.set_exclude_rois([])
        self._set_status("ready", "ready")
        self._update_quicksave_indicator()

    def _on_toggle_overlay(self) -> None:
        next_visible = not self.preview_widget.is_overlay_visible()
        self.preview_widget.set_overlay_visible(next_visible)
        self.toggle_overlay_btn.setText(
            self._tr("hide_overlay") if next_visible else self._tr("show_overlay")
        )
        self.toggle_overlay_btn.setIcon(_make_eye_icon(crossed=next_visible))

    def _on_worker_status(self, code: str, kind: str) -> None:
        if self._is_translating:
            self._set_status(code, kind)

    def _on_capture_error(self, message: str) -> None:
        if message == "window_unavailable":
            self._set_status("window_unavailable", "error")
            return
        if message == "window_requires_admin":
            self._set_status("window_requires_admin", "error")
            self.preview_widget.show_banner(
                self._tr("banner_window_requires_admin"), 4500
            )
            return
        if message == "window_capture_blocked":
            self._set_status("window_capture_blocked", "error")
            self.preview_widget.show_banner(
                self._tr("banner_window_capture_blocked"), 4000
            )
            return
        self._set_status("capture_error", "error")
        self.preview_widget.show_banner(
            self._tr("banner_capture_err").format(msg=message), 3000
        )

    def eventFilter(self, obj, event) -> bool:
        if (
            obj is self.preview_widget
            and self._fs_hover_active
            and event.type() == QEvent.Type.MouseMove
        ):
            self._update_fullscreen_hover()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if getattr(self, "_fs_hover_active", False):
            self._layout_fullscreen_decks()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if sys.platform == "win32":
            _apply_windows_dark_titlebar(int(self.winId()))
            self._sync_capture_exclusion()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                if not self._capture_thread.is_paused():
                    self._paused_by_minimize = True
                    self._capture_thread.set_paused(True)
                    if self._is_translating:
                        self._translation_worker.set_active(False)
            elif self._paused_by_minimize:
                self._paused_by_minimize = False
                if self._current_source is not None and not (
                    not self._is_translating and self._current_status_code == "paused"
                ):
                    self._capture_thread.set_paused(False)
                    if self._is_translating:
                        self._translation_worker.set_active(True)
        super().changeEvent(event)

    def closeEvent(self, event) -> None:
        self._fs_poll_timer.stop()
        self._fs_top_hide_timer.stop()
        self._fs_bottom_hide_timer.stop()
        self._translation_worker.set_active(False)
        self._translation_worker.stop()
        self._capture_thread.stop()
        self._translator_service.close()
        super().closeEvent(event)


def _build_selftest_glossary_workbook(
    xlsx_path: Path,
    *,
    global_mode_label: str = "Theo từng dòng (Toggle)",
) -> None:
    """Create a generic 6-sheet 12-column EN -> VI test workbook for self-test verification."""
    import openpyxl

    wb = openpyxl.Workbook()
    ws0 = wb.active
    ws0.title = "Summary"
    ws0.append(["SUMMARY", "EN_VI_GLOSSARY"])
    ws0.append([None, None, None, None])
    ws0.append([None, None, None, None])
    ws0.append([None, None, None, None])
    ws0.append(["Mode", None, None, global_mode_label])
    ws0.append([1, "SummaryOnlyTerm", "KhongDuocNap", "Anh–Việt", "KhongDuocNap", "KhongDuocNap", "Thuật ngữ chung", "Summary", "Không", "Bật", 0, ""])

    headers = [
        "STT",
        "Thuật ngữ gốc (EN)",
        "ĐÍCH CHÍNH THỨC (vi)",
        "Chọn bản dịch",
        "Bản Lai Anh–Việt",
        "Bản Hán–Việt",
        "Nhóm áp dụng",
        "Phân loại / Ghi chú",
        "Hoa/Thường (EN)",
        "Trạng thái",
        "Độ dài",
        "Cảnh báo",
    ]

    ws1 = wb.create_sheet("Group1")
    ws1.append(headers)
    ws1.append([1, "Scar", "Sẹo (Scar)", "Anh–Việt", "Scar", "Thương Ngân", "Tên nhân vật", "Char", "Có", "Bật", 4, ""])
    ws1.append([2, "Jué | Jue", "Giác (Jué)", "Hán–Việt", "Jue", "Giác (Jué)", "Tên nhân vật", "Char", "Có", "Bật", 3, ""])
    ws1.append([3, "DisabledChar", "DisabledChar", "Anh–Việt", "DisabledChar", "DisabledChar", "Tên nhân vật", "Char", "Có", "Tắt", 12, ""])

    ws2 = wb.create_sheet("Group2")
    ws2.append(headers)
    ws2.append([1, "Lord Arbiter", "Chúa Tể Trọng Tài (Lord Arbiter)", "Hán–Việt", "Lord Arbiter", "Chúa Tể Trọng Tài (Lord Arbiter)", "Thuật ngữ chung", "World", "Không", "Bật", 12, ""])

    ws3 = wb.create_sheet("Group3")
    ws3.append(headers)
    # Leave Col C = None on Tacet Field & Sword to verify D5 + D/E/F formula fallback.
    ws3.append([1, "Tacet Field", None, "Hán–Việt", "Trường Tacet", "Âm Minh Trường", "Thuật ngữ chung", "Place", "Không", "Bật", 11, ""])
    ws3.append([2, "Terminal", "Thiết Bị Đầu Cuối (Terminal)", "Anh–Việt", "Thiết Bị Đầu Cuối (Terminal)", "Đầu Cuối", "Thuật ngữ chung", "Device", "Không", "Bật", 8, ""])

    ws4 = wb.create_sheet("Group4")
    ws4.append(headers)
    ws4.append([1, "Sword", None, "Anh–Việt", "Kiếm (Sword)", "Trường Kiếm", "Thuật ngữ chung", "Weapon", "Có", "Bật", 5, ""])
    ws4.append([2, "TD | TDs", "Tacet Discord", "Anh–Việt", "Tacet Discord", "Tàn Tượng", "Thuật ngữ chung", "Enemy", "Có", "Bật", 2, ""])
    ws4.append([3, "Rectifier", "Pháp Khí", "Hán–Việt", "Rectifier", "Pháp Khí", "Thuật ngữ chung", "Weapon", "Có", "Bật", 9, ""])

    ws5 = wb.create_sheet("Group5")
    ws5.append(headers)
    ws5.append([1, "Mẫu: SampleTerm", "Mẫu: Thuật ngữ mới", "Anh–Việt", "Mẫu", "Mẫu", "Thuật ngữ chung", "Custom", "Không", "Bật", 3, ""])

    wb.save(str(xlsx_path))
    wb.close()


def _run_self_test(log_path: str) -> int:
    """Verify bundled resources, OCR, SQLite cache, EN->VI .dat glossary, and integration."""
    try:
        import importlib.util
        import re
        import tempfile
        import cv2
        import numpy as np
        from src.glossary import (
            decrypt_glossary_bytes,
            encrypt_glossary_payload,
            load_glossary_snapshot_file,
        )

        from src.overlay_widget import _OVERLAY_UI_TEXT

        assert APP_DISPLAY_NAME == "Union EXP OCR" and bool(
            re.fullmatch(r"\d+\.\d+\.\d+", APP_VERSION)
        ), APP_VERSION
        assert "(F/F11)" in UI_STRINGS["vi"]["fullscreen_tooltip"]
        assert "(F/F11)" in UI_STRINGS["en"]["fullscreen_tooltip"]
        assert "(F / F11)" not in str(UI_STRINGS)
        assert "(F / F11)" not in str(_OVERLAY_UI_TEXT)
        assert _OVERLAY_UI_TEXT["vi"]["menu_exit_fullscreen"] == "Thoát toàn màn hình (Esc)"
        assert _OVERLAY_UI_TEXT["en"]["menu_exit_fullscreen"] == "Exit Fullscreen (Esc)"
        png_file = Path(resource_path("assets/Union.PNG"))
        ico_file = Path(resource_path("assets/app_icon.ico"))
        assert png_file.is_file(), f"Missing bundled PNG icon: {png_file}"
        assert ico_file.is_file(), f"Missing bundled ICO icon: {ico_file}"

        monitors = list_monitors()
        assert len(monitors) >= 1, "No monitors detected"

        img = np.full((160, 480, 3), 255, dtype=np.uint8)
        cv2.putText(
            img,
            "UNION EXP OCR",
            (40, 95),
            cv2.FONT_HERSHEY_SIMPLEX,
            1.2,
            (0, 0, 0),
            3,
        )
        engine = OCREngine()
        blocks = engine.detect_and_group(img)
        assert len(blocks) >= 1, "OCR returned no text blocks"

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_root = Path(tmp_dir)
            test_db = tmp_root / "cache" / "translation_cache.db"
            svc1 = TranslatorService(max_cache_size=1000, db_path=test_db)
            svc1._store_cache_entries("en", "vi", [("Hello ZXQ0ZXQ", "Xin chào ZXQ0ZXQ")])
            assert svc1.cache_size() == 1 and svc1.db_count() == 1
            svc1.close()

            svc2 = TranslatorService(max_cache_size=1000, db_path=test_db)
            try:
                svc2._translate_remote_batch = lambda *_a, **_kw: (_ for _ in ()).throw(
                    AssertionError("Unexpected network call on SQLite cache hit")
                )
                out, hit = svc2.translate("Hello ZXQ0ZXQ", "en", "vi")
                assert hit is True and out == "Xin chào ZXQ0ZXQ", (out, hit)
                assert svc2.cache_size() == 1
                svc2.clear_cache()
                assert svc2.cache_size() == 0 and svc2.db_count() == 0
            finally:
                svc2.close()

            # Language dropdown check (6 sources, 6 targets retained in UI)
            assert [c for _l, c in SOURCE_LANGUAGES] == ["auto", "en", "zh-CN", "zh-TW", "ja", "ko"]
            assert [c for _l, c in TARGET_LANGUAGES] == ["vi", "en", "zh-CN", "zh-TW", "ja", "ko"]

            # Verify bundled static EN -> VI .dat glossary (schema_version=3, zero source leakage)
            static_gm = GlossaryManager(enabled=True)
            static_info = static_gm.info()
            assert static_info["concept_count"] > 0 and static_info["term_count"] > 0, static_info
            assert static_info["character_term_count"] > 0 and static_info["general_term_count"] > 0, static_info
            bundled_snap = Path(static_info["snapshot_path"])
            assert bundled_snap.is_file(), bundled_snap
            assert bundled_snap.suffix == ".dat", bundled_snap

            before_bytes = bundled_snap.read_bytes()
            assert before_bytes.startswith(b"LTG1"), before_bytes[:16]
            assert b"Lord Arbiter" not in before_bytes
            assert b"Shorekeeper" not in before_bytes
            assert b"docs.google.com" not in before_bytes
            assert b"spreadsheets" not in before_bytes

            snap_payload = load_glossary_snapshot_file(bundled_snap)
            assert snap_payload["schema_version"] == 3, snap_payload
            assert snap_payload.get("source_label", "") == ""
            assert snap_payload.get("source_mode") == "bundled"

            # Verify live bundled .dat terms + Case-Sensitive + Character Name ON/OFF split
            live_general_terms = ("Tacet Field", "Pistols", "Terminal", "TD", "Rectifier")
            live_char_terms = ("Scar", "Jué", "Jue", "Lord Arbiter")
            for term in live_general_terms:
                p_txt, p_map = static_gm.protect_text(f"Check {term} now.", translate_character_names=False)
                assert len(p_map) == 1 and "ZXQ0ZXQ" in p_txt, (term, p_txt, p_map)
            for term in live_char_terms:
                p_off, map_off = static_gm.protect_text(f"Talk to {term} now.", translate_character_names=False)
                assert len(map_off) == 1 and map_off[0][1] == term, (term, p_off, map_off)
                p_on, map_on = static_gm.protect_text(f"Talk to {term} now.", translate_character_names=True)
                assert len(map_on) == 1 and "ZXQ0ZXQ" in p_on, (term, p_on, map_on)

            # Verify strict Case-Sensitive matching on Scar / TD / Pistols / Rectifier
            _, scare_map = static_gm.protect_text("she was scared near a td with pistols and rectifier.")
            assert len(scare_map) == 0, scare_map

            # Copy bundled .dat to temp and test LTG1 HMAC tamper rejection + Drive HTML fallback
            snap_path = tmp_root / "glossaries" / bundled_snap.name
            snap_path.parent.mkdir(parents=True, exist_ok=True)
            snap_path.write_bytes(before_bytes)
            tampered = before_bytes[:-1] + bytes([before_bytes[-1] ^ 0xFF])
            try:
                decrypt_glossary_bytes(tampered)
                raise AssertionError("Tampered .dat must fail HMAC verification")
            except ValueError:
                pass

            gm = GlossaryManager(snapshot_path=snap_path, enabled=True)
            assert gm.effective_version_hash(translate_character_names=False).endswith(":char0")
            assert gm.effective_version_hash(translate_character_names=True).endswith(":char1")

            # Verify TranslatorService activation rules, Character Name split & SQLite key isolation
            gloss_db = tmp_root / "cache" / "glossary_cache.db"
            gsvc = TranslatorService(max_cache_size=100, db_path=gloss_db, glossary=gm)
            recorded_payloads: list[str] = []

            def _mock_remote_batch(payloads, _src, _tgt):
                out_list: list[str] = []
                for p in payloads:
                    recorded_payloads.append(p)
                    out_list.append(
                        p.replace("activated", "đã kích hoạt")
                        .replace("near", "gần")
                        .replace("met", "đã gặp")
                    )
                return out_list

            try:
                gsvc._translate_remote_batch = _mock_remote_batch
                assert gsvc.glossary_version_hash("en", "en") == "off"
                assert gsvc.glossary_version_hash("ja", "en") == "off"
                assert gsvc.glossary_version_hash("vi", "ja") == "off"
                assert gsvc.glossary_version_hash("vi", "auto", "これは日本語です。") == "off"
                assert gsvc.glossary_version_hash("vi", "auto", "Check Terminal now.") != "off"

                test_line = "Scar met Terminal near Tacet Field."
                gsvc.set_translate_character_names(False)
                out_off, hit_off = gsvc.translate(test_line, "auto", "vi")
                assert hit_off is False and len(recorded_payloads) == 1
                sent_off = recorded_payloads[0]
                assert "Scar" not in sent_off and "Terminal" not in sent_off and "Tacet Field" not in sent_off, sent_off
                assert "Scar" in out_off and "ZXQ" not in out_off, out_off

                # Toggling Character Name ON must miss cache (distinct :char1 key) and map Scar to Col C
                gsvc.set_translate_character_names(True)
                out_on, hit_on = gsvc.translate(test_line, "auto", "vi")
                assert hit_on is False and len(recorded_payloads) == 2, (out_on, hit_on)
                assert "Terminal" not in recorded_payloads[-1] and "Scar" not in recorded_payloads[-1]

                # Second call with ON must hit cache
                out_on2, hit_on2 = gsvc.translate(test_line, "auto", "vi")
                assert hit_on2 is True and out_on2 == out_on and len(recorded_payloads) == 2

                # CJK sentence on 'auto' must bypass EN glossary ('off')
                cjk_line = "これは Scar のテストです"
                _, cjk_hit = gsvc.translate(cjk_line, "auto", "vi")
                assert cjk_hit is False and "Scar" in recorded_payloads[-1]
            finally:
                gsvc.close()

            # Verify OCR English spacing cleanup & protected glossary term preservation
            from src.ocr_engine import _clean_ocr_text
            prot_terms = static_gm.all_terms()
            assert _clean_ocr_text("ArrogantStudent", prot_terms) == "Arrogant Student"
            assert _clean_ocr_text("life.Tell me,our dear audience", prot_terms) == "life. Tell me, our dear audience"
            assert _clean_ocr_text("thisfascinating?", prot_terms) == "this fascinating?"
            assert _clean_ocr_text("Shorekeeper Lord Arbiter", prot_terms) == "Shorekeeper Lord Arbiter"

            # Simulated restricted Drive HTML response must preserve local .dat intact
            class _FakeHtmlResp:
                status_code = 200
                content = b"<!DOCTYPE html><html><body>Sign in</body></html>"

            class _FakeSession:
                def get(self, *_args, **_kwargs):
                    return _FakeHtmlResp()

            fail_res = gm.sync_from_drive(
                "https://docs.google.com/spreadsheets/d/AbCdEfGhIjKlMnOpQrStUvWxYz12345/edit",
                session=_FakeSession(),
            )
            assert fail_res.ok is False and fail_res.used_fallback is True
            assert snap_path.read_bytes() == before_bytes
            assert gm.info()["concept_count"] == static_info["concept_count"]

            # Dev check: 6-sheet 12-col EN -> VI Excel parser + D5 Toggle fallback
            openpyxl_checked = importlib.util.find_spec("openpyxl") is not None
            if openpyxl_checked:
                xlsx_path = tmp_root / "test_glossary.xlsx"
                xlsx_snap_path = tmp_root / "glossaries" / "test_xlsx_glossary.dat"
                _build_selftest_glossary_workbook(xlsx_path, global_mode_label="Theo từng dòng (Toggle)")

                xlsx_gm = GlossaryManager(snapshot_path=xlsx_snap_path, enabled=True)
                sync_res = xlsx_gm.sync_from_local(xlsx_path)
                assert sync_res.ok is True, sync_res
                assert xlsx_snap_path.is_file()
                xlsx_raw = xlsx_snap_path.read_bytes()
                assert xlsx_raw.startswith(b"LTG1")
                assert b"Lord Arbiter" not in xlsx_raw
                decoded_xlsx = load_glossary_snapshot_file(xlsx_snap_path)
                assert decoded_xlsx["schema_version"] == 3
                assert decoded_xlsx["source_label"] == ""
                assert decoded_xlsx["source_mode"] == "bundled"
                assert decoded_xlsx["concept_count"] == 8, decoded_xlsx

                # Verify Character Name OFF vs ON & fallback formula computation on Tacet Field & Sword
                prot_off, map_off = xlsx_gm.protect_text(
                    "Scar saw Jué near Tacet Field using Sword and Rectifier with TD.",
                    translate_character_names=False,
                )
                assert [v for _t, v in map_off] == [
                    "Scar",
                    "Jué",
                    "Âm Minh Trường",
                    "Kiếm (Sword)",
                    "Pháp Khí",
                    "Tacet Discord",
                ], (prot_off, map_off)

                prot_on, map_on = xlsx_gm.protect_text(
                    "Scar saw Jue at Terminal of Lord Arbiter.",
                    translate_character_names=True,
                )
                assert [v for _t, v in map_on] == [
                    "Sẹo (Scar)",
                    "Giác (Jué)",
                    "Thiết Bị Đầu Cuối (Terminal)",
                    "Chúa Tể Trọng Tài (Lord Arbiter)",
                ], (prot_on, map_on)

                # Verify global D5 override modes when Col C is empty
                xlsx_en_vi = tmp_root / "test_glossary_envi.xlsx"
                xlsx_en_vi_dat = tmp_root / "glossaries" / "test_envi.dat"
                _build_selftest_glossary_workbook(xlsx_en_vi, global_mode_label="Ép toàn bộ Anh–Việt")
                envi_gm = GlossaryManager(snapshot_path=xlsx_en_vi_dat, enabled=True)
                assert envi_gm.sync_from_local(xlsx_en_vi).ok is True
                _, envi_map = envi_gm.protect_text("Enter the Tacet Field now.")
                assert [v for _t, v in envi_map] == ["Trường Tacet"], envi_map

                xlsx_han_vi = tmp_root / "test_glossary_hanvi.xlsx"
                xlsx_han_vi_dat = tmp_root / "glossaries" / "test_hanvi.dat"
                _build_selftest_glossary_workbook(xlsx_han_vi, global_mode_label="Ép toàn bộ Hán–Việt")
                hanvi_gm = GlossaryManager(snapshot_path=xlsx_han_vi_dat, enabled=True)
                assert hanvi_gm.sync_from_local(xlsx_han_vi).ok is True
                _, hanvi_map = hanvi_gm.protect_text("Draw the Sword now.")
                assert [v for _t, v in hanvi_map] == ["Trường Kiếm"], hanvi_map

                # Verify LTG1 encrypt/decrypt helper directly on dict
                re_blob = encrypt_glossary_payload(decoded_xlsx)
                assert decrypt_glossary_bytes(re_blob)["version_hash"] == decoded_xlsx["version_hash"]

        Path(log_path).write_text(
            f"SELF_TEST_OK\nicon={png_file}\nico={ico_file}\nmonitors={len(monitors)}\nocr={[b.text for b in blocks]}\nsqlite_cache=OK\nglossary=OK\nocr_spacing=OK\nglossary_format={bundled_snap.suffix}\nencrypted_dat=OK\nconcepts={static_info['concept_count']}\ncharacter_concepts={static_info['character_concept_count']}\ngeneral_concepts={static_info['general_concept_count']}\nterms={static_info['term_count']}\ncharacter_terms={static_info['character_term_count']}\ngeneral_terms={static_info['general_term_count']}\nopenpyxl_checked={openpyxl_checked}\n",
            encoding="utf-8",
        )
        return 0
    except Exception:
        Path(log_path).write_text(traceback.format_exc(), encoding="utf-8")
        return 1


def main() -> int:
    if "--self-test" in sys.argv:
        idx = sys.argv.index("--self-test")
        log_file = (
            sys.argv[idx + 1]
            if idx + 1 < len(sys.argv)
            else "union_exp_ocr_selftest.log"
        )
        return _run_self_test(log_file)

    enable_windows_dpi_awareness()
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "UnionEXPOCR.DesktopApp"
            )
        except (AttributeError, OSError):
            pass

    app = QApplication(sys.argv)
    app.setApplicationName(APP_DISPLAY_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setFont(QFont("Segoe UI", 12))
    icon_path = _get_app_icon_path()
    if icon_path is not None:
        app.setWindowIcon(QIcon(icon_path))

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
