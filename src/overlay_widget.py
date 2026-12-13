"""Live preview canvas with aspect-ratio scaling, ROI drawing, and AR translation overlay."""

from __future__ import annotations

from collections.abc import Callable

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt6.QtWidgets import QMenu, QSizePolicy, QWidget

from src.ocr_engine import TextBlock

_MULTILINGUAL_FONT_FAMILIES = [
    "Segoe UI",
    "Yu Gothic UI",
    "Malgun Gothic",
    "Microsoft YaHei UI",
    "Leelawadee UI",
    "Tahoma",
]

_OVERLAY_UI_TEXT: dict[str, dict[str, str]] = {
    "vi": {
        "draw_banner": "Kéo chuột trái trên màn hình Preview để khoanh vùng dịch.",
        "exclude_draw_banner": "Kéo chuột trái trên màn hình Preview để khoanh vùng KHÔNG dịch (viền đỏ).",
        "full_banner": "Đã chọn toàn màn hình.",
        "default_banner": "Đã chọn khung phụ đề mặc định.",
        "menu_add_exclude": "Chọn vùng không dịch (kéo chuột)",
        "menu_draw": "Chọn vùng dịch (kéo chuột)",
        "menu_full": "Chọn toàn màn hình",
        "menu_default": "Khung phụ đề mặc định",
        "menu_remove_this_exclude": "Xóa vùng không dịch này",
        "menu_remove_this_roi": "Xóa vùng dịch này",
        "menu_clear": "Xóa vùng dịch/vùng không dịch",
        "menu_fullscreen": "Toàn màn hình (F/F11)",
        "menu_exit_fullscreen": "Thoát toàn màn hình (Esc)",
        "exclude_badge": "SKIP",
        "empty_title": "Chọn màn hình hoặc cửa sổ cần dịch ở thanh công cụ phía trên",
        "empty_hint": "Sau đó bấm 'Bắt đầu' hoặc nhấn Enter/Space để bắt đầu (F/F11 toàn màn hình)",
        "standby_title": "Đã sẵn sàng: {source}",
        "standby_hint": "Bấm 'Bắt đầu' hoặc nhấn Enter/Space để bắt đầu chiếu & dịch (F/F11 toàn màn hình)",
        "standby_hint_preset": "Đã nạp mốc Q · Bấm 'Bắt đầu' hoặc nhấn Enter/Space để bắt đầu chiếu & dịch",
    },
    "en": {
        "draw_banner": "Drag left mouse button on the Preview to select a translation region.",
        "exclude_draw_banner": "Drag left mouse button on the Preview to add an exclusion zone (red border).",
        "full_banner": "Full screen region selected.",
        "default_banner": "Default subtitle region selected.",
        "menu_add_exclude": "Select exclusion zones (drag mouse)",
        "menu_draw": "Select region (drag mouse)",
        "menu_full": "Select full screen",
        "menu_default": "Default subtitle region",
        "menu_remove_this_exclude": "Remove this exclusion zone",
        "menu_remove_this_roi": "Remove this region",
        "menu_clear": "Clear Region/Exclusion zones",
        "menu_fullscreen": "Fullscreen (F/F11)",
        "menu_exit_fullscreen": "Exit Fullscreen (Esc)",
        "exclude_badge": "SKIP",
        "empty_title": "Select a monitor or window to translate from the toolbar above",
        "empty_hint": "Then click 'Start' or press Enter/Space to begin (F/F11 for fullscreen)",
        "standby_title": "Ready: {source}",
        "standby_hint": "Click 'Start' or press Enter/Space to begin preview & translation (F/F11 for fullscreen)",
        "standby_hint_preset": "Q preset loaded · Click 'Start' or press Enter/Space to begin preview & translation",
    },
}


def _make_menu_dot_icon(color_hex: str) -> QIcon:
    """Draw a crisp 2x HiDPI colored dot icon for preview context menu actions."""
    pm = QPixmap(24, 24)
    pm.setDevicePixelRatio(2.0)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex))
    painter.drawEllipse(QRectF(2.0, 2.0, 8.0, 8.0))
    painter.end()
    return QIcon(pm)


def _make_overlay_font(pixel_size: int, bold: bool = False) -> QFont:
    """Create a Segoe UI font with CJK/Thai/Cyrillic system fallbacks."""
    font = QFont()
    font.setFamilies(_MULTILINGUAL_FONT_FAMILIES)
    font.setPixelSize(max(8, int(pixel_size)))
    font.setBold(bold)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def compute_image_rect(
    widget_w: float,
    widget_h: float,
    src_w: int,
    src_h: int,
) -> tuple[float, float, float, float, float]:
    """Compute centered aspect-ratio-preserved rect inside the preview widget.

    Returns (offset_x, offset_y, draw_w, draw_h, scale).
    """
    if widget_w <= 0 or widget_h <= 0 or src_w <= 0 or src_h <= 0:
        return 0.0, 0.0, 0.0, 0.0, 1.0

    scale = min(widget_w / float(src_w), widget_h / float(src_h))
    draw_w = float(src_w) * scale
    draw_h = float(src_h) * scale
    offset_x = (widget_w - draw_w) / 2.0
    offset_y = (widget_h - draw_h) / 2.0
    return offset_x, offset_y, draw_w, draw_h, scale


def widget_point_to_monitor_pixel(
    wx: float,
    wy: float,
    offset_x: float,
    offset_y: float,
    draw_w: float,
    draw_h: float,
    scale: float,
    src_w: int,
    src_h: int,
) -> tuple[int, int]:
    """Map a widget coordinate (clamped to image_rect) to monitor physical pixels."""
    if draw_w <= 0 or draw_h <= 0 or scale <= 0 or src_w <= 0 or src_h <= 0:
        return 0, 0

    clamped_x = max(offset_x, min(offset_x + draw_w, wx))
    clamped_y = max(offset_y, min(offset_y + draw_h, wy))

    mx = int(round((clamped_x - offset_x) / scale))
    my = int(round((clamped_y - offset_y) / scale))

    mx = max(0, min(src_w, mx))
    my = max(0, min(src_h, my))
    return mx, my


def monitor_rect_to_widget_rect(
    mx: float,
    my: float,
    mw: float,
    mh: float,
    offset_x: float,
    offset_y: float,
    scale: float,
) -> QRectF:
    """Project a monitor physical-pixel rectangle onto the preview widget."""
    return QRectF(
        offset_x + mx * scale,
        offset_y + my * scale,
        mw * scale,
        mh * scale,
    )


class LivePreviewWidget(QWidget):
    """Displays live monitor capture, interactive ROI rectangle, and AR text overlays."""

    roi_changed = pyqtSignal(object)
    rois_changed = pyqtSignal(object)
    exclude_rois_changed = pyqtSignal(object)
    clear_all_requested = pyqtSignal()
    draw_mode_requested = pyqtSignal()
    fullscreen_toggle_requested = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._frame: QImage | None = None
        self._scaled_pixmap: QPixmap | None = None
        self._scaled_image: QImage | None = None
        self._scaled_size: tuple[int, int] = (0, 0)
        self._blurred_pixmap: QPixmap | None = None
        self._blurred_size: tuple[int, int] = (0, 0)
        self._src_w = 0
        self._src_h = 0

        # ROIs stored in monitor-relative physical pixels: list of (rx, ry, rw, rh).
        self._rois_monitor: list[tuple[int, int, int, int]] = []
        self._exclude_rois: list[tuple[int, int, int, int]] = []
        self._drag_target: str = "roi"  # "roi" or "exclude"
        self._drag_index: int = -1
        self._drag_mode: str | None = None  # "draw", "move", "resize_tl/tr/bl/br/l/r/t/b"
        self._drag_start_px: tuple[int, int] | None = None
        self._drag_current_px: tuple[int, int] | None = None
        self._drag_orig_roi: tuple[int, int, int, int] | None = None
        self._is_dragging = False
        self._force_draw_target: str | None = None  # None, "roi", or "exclude"
        self._hover_target: str | None = None
        self._hover_index: int = -1
        self._fullscreen_roi_locked: bool = False

        # Translated blocks also stored in monitor-relative physical pixels.
        self._blocks: list[TextBlock] = []
        self._overlay_visible = True
        self._manual_font_px: int | None = None
        self._overlay_opacity: int = 100  # 0..100 %
        self._bg_dark: bool = False
        self._text_bold: bool = True
        self._ui_lang: str = "en"
        self._is_fullscreen = False
        self._standby_source_name: str = ""
        self._standby_has_preset: bool = False
        self._cache_size_provider: Callable[[], str] | None = None

        self._banner_text = ""
        self._banner_top_offset: int = 0
        self._banner_timer = QTimer(self)
        self._banner_timer.setSingleShot(True)
        self._banner_timer.timeout.connect(self._clear_banner)

        self._bottom_banner_text = ""
        self._bottom_banner_tone = "pause"  # "start" | "pause"
        self._bottom_banner_offset: int = 0
        self._bottom_banner_timer = QTimer(self)
        self._bottom_banner_timer.setSingleShot(True)
        self._bottom_banner_timer.timeout.connect(self._clear_bottom_banner)

    def update_frame(self, image: QImage, src_w: int, src_h: int) -> None:
        """Receive a new captured monitor frame and trigger repaint."""
        self._frame = image
        self._scaled_pixmap = None
        self._scaled_image = None
        self._scaled_size = (0, 0)
        self._blurred_pixmap = None
        self._blurred_size = (0, 0)
        self._src_w = src_w
        self._src_h = src_h
        self.update()

    def set_overlay_blocks(self, blocks: list[TextBlock]) -> None:
        """Update translated AR text blocks to draw over the preview."""
        if self._is_dragging and self._drag_mode != "draw":
            return
        self._blocks = list(blocks)
        self.update()

    def set_overlay_visible(self, visible: bool) -> None:
        """Show or hide the translated AR overlay without clearing blocks."""
        self._overlay_visible = visible
        self.update()

    def is_overlay_visible(self) -> bool:
        return self._overlay_visible

    def set_font_size(self, size_px: int | None) -> None:
        """Set manual AR font size (12..40 px) or None for Auto, repainting immediately."""
        if size_px is None:
            self._manual_font_px = None
        else:
            self._manual_font_px = max(12, min(40, int(size_px)))
        self.update()

    def set_overlay_opacity(self, opacity_pct: int) -> None:
        """Set translated box background opacity (0..100%), repainting immediately."""
        self._overlay_opacity = max(0, min(100, int(opacity_pct)))
        self.update()

    def set_bg_dark(self, enabled: bool) -> None:
        """Switch between dark black box (True) and Gaussian Blur box (False)."""
        self._bg_dark = bool(enabled)
        self.update()

    def set_text_bold(self, bold: bool) -> None:
        """Toggle bold font weight for translated dialogue text, repainting immediately."""
        self._text_bold = bool(bold)
        self.update()

    def set_ui_lang(self, lang: str) -> None:
        """Switch localized overlay prompts and context menu labels ('vi' or 'en')."""
        self._ui_lang = "en" if lang == "en" else "vi"
        self.update()

    def set_fullscreen_state(self, is_fullscreen: bool) -> None:
        """Track host window fullscreen state for double-click and context menu."""
        self._is_fullscreen = bool(is_fullscreen)

    def is_dragging(self) -> bool:
        """Return True while the user is actively drawing, moving, or resizing a box."""
        return bool(self._is_dragging)

    def set_banner_top_offset(self, offset_px: int) -> None:
        """Shift the top toast banner downward so floating fullscreen controls never cover it."""
        clamped = max(0, int(offset_px))
        if clamped != self._banner_top_offset:
            self._banner_top_offset = clamped
            if self._banner_text:
                self.update()

    def set_banner_bottom_offset(self, offset_px: int) -> None:
        """Shift the bottom toast banner upward so floating fullscreen controls never cover it."""
        clamped = max(0, int(offset_px))
        if clamped != self._bottom_banner_offset:
            self._bottom_banner_offset = clamped
            if self._bottom_banner_text:
                self.update()

    def set_standby_source(
        self,
        source_name: str = "",
        has_preset: bool = False,
    ) -> None:
        """Show a standby screen naming the selected source until Start/Enter is pressed."""
        clean = " ".join((source_name or "").split())
        if len(clean) > 52:
            clean = clean[:49] + "..."
        self._standby_source_name = clean
        self._standby_has_preset = bool(has_preset)
        self.update()

    def set_cache_size_provider(self, provider: Callable[[], str] | None) -> None:
        """Register a callable returning current cache disk usage text for the context menu."""
        self._cache_size_provider = provider

    @property
    def _force_draw_mode(self) -> bool:
        return self._force_draw_target is not None

    def _sync_cursor_to_mouse(self) -> None:
        """Align hover highlight and cursor shape with the current mouse position."""
        if self.isVisible() and self._src_w > 0 and self._src_h > 0 and not self._is_dragging:
            local_pos = self.mapFromGlobal(QCursor.pos())
            if self.rect().contains(local_pos):
                self._update_hover_cursor(QPointF(local_pos))
                return
        self._hover_target = None
        self._hover_index = -1
        self.setCursor(Qt.CursorShape.ArrowCursor)

    def reset_cursor(self) -> None:
        """Exit explicit draw mode and sync cursor to the current pointer location."""
        self._force_draw_target = None
        if not self._is_dragging:
            self._sync_cursor_to_mouse()
            self.update()

    def cancel_active_interaction(self) -> bool:
        """Cancel an active draw mode or in-progress drag, restoring original coordinates."""
        if self._force_draw_target is None and not self._is_dragging:
            return False
        if (
            self._is_dragging
            and self._drag_mode != "draw"
            and self._drag_orig_roi is not None
        ):
            if self._drag_target == "exclude" and 0 <= self._drag_index < len(
                self._exclude_rois
            ):
                self._exclude_rois[self._drag_index] = self._drag_orig_roi
            elif self._drag_target == "roi" and 0 <= self._drag_index < len(
                self._rois_monitor
            ):
                self._rois_monitor[self._drag_index] = self._drag_orig_roi
        self._force_draw_target = None
        self._is_dragging = False
        self._drag_target = "roi"
        self._drag_index = -1
        self._drag_mode = None
        self._drag_start_px = None
        self._drag_current_px = None
        self._drag_orig_roi = None
        self._sync_cursor_to_mouse()
        self.update()
        return True

    def _tr(self, key: str) -> str:
        return _OVERLAY_UI_TEXT.get(self._ui_lang, _OVERLAY_UI_TEXT["vi"])[key]

    def clear_frame(self) -> None:
        """Reset preview frame and ROI when no monitor is selected."""
        self._frame = None
        self._scaled_pixmap = None
        self._scaled_image = None
        self._scaled_size = (0, 0)
        self._blurred_pixmap = None
        self._blurred_size = (0, 0)
        self._src_w = 0
        self._src_h = 0
        self._rois_monitor = []
        self._exclude_rois = []
        self._drag_target = "roi"
        self._drag_index = -1
        self._drag_mode = None
        self._drag_start_px = None
        self._drag_current_px = None
        self._drag_orig_roi = None
        self._is_dragging = False
        self._force_draw_target = None
        self._hover_target = None
        self._hover_index = -1
        self._fullscreen_roi_locked = False
        self._blocks = []
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def set_source_dimensions(self, src_w: int, src_h: int) -> None:
        """Pre-seed expected source stream dimensions before the first frame arrives."""
        self._src_w = max(0, int(src_w))
        self._src_h = max(0, int(src_h))

    @property
    def _roi_monitor(self) -> tuple[int, int, int, int] | None:
        return self._rois_monitor[0] if self._rois_monitor else None

    def get_rois(self) -> list[tuple[int, int, int, int]]:
        return list(self._rois_monitor)

    def set_rois(
        self,
        rois: list[tuple[int, int, int, int]],
        emit_signal: bool = True,
        fullscreen_lock: bool | None = None,
    ) -> None:
        """Set or replace translation ROIs in monitor/window physical pixels."""
        self._force_draw_target = None
        self._is_dragging = False
        self._drag_target = "roi"
        self._drag_index = -1
        self._drag_mode = None
        self._drag_start_px = None
        self._drag_current_px = None
        self._drag_orig_roi = None
        self._hover_target = None
        self._hover_index = -1
        cleaned: list[tuple[int, int, int, int]] = []
        for item in rois or []:
            rx, ry, rw, rh = item
            if self._src_w > 0 and self._src_h > 0:
                cx = max(0, min(self._src_w - 1, int(rx)))
                cy = max(0, min(self._src_h - 1, int(ry)))
                cw = max(1, min(self._src_w - cx, int(rw)))
                ch = max(1, min(self._src_h - cy, int(rh)))
                cleaned.append((cx, cy, cw, ch))
            elif int(rw) > 0 and int(rh) > 0:
                cleaned.append((int(rx), int(ry), int(rw), int(rh)))
        self._rois_monitor = cleaned
        self._fullscreen_roi_locked = (
            bool(fullscreen_lock)
            if fullscreen_lock is not None
            else self._looks_like_full_screen(cleaned)
        )
        self._blocks = []
        self.reset_cursor()
        self.update()
        if emit_signal:
            self.rois_changed.emit(list(self._rois_monitor))
            self.roi_changed.emit(self._rois_monitor[0] if self._rois_monitor else None)

    def set_roi(
        self,
        roi: tuple[int, int, int, int] | None,
        emit_signal: bool = True,
    ) -> None:
        """Set a single ROI or clear all ROIs in monitor physical pixels."""
        self.set_rois([roi] if roi is not None else [], emit_signal=emit_signal)

    def remove_roi_at(self, index: int, emit_signal: bool = True) -> None:
        """Remove a specific custom translation ROI by index."""
        if 0 <= index < len(self._rois_monitor):
            self._rois_monitor.pop(index)
            if not self._rois_monitor:
                self._fullscreen_roi_locked = False
            self._blocks = []
            self._hover_target = None
            self._hover_index = -1
            self.reset_cursor()
            self.update()
            if emit_signal:
                self.rois_changed.emit(list(self._rois_monitor))
                self.roi_changed.emit(self._rois_monitor[0] if self._rois_monitor else None)

    def enter_draw_region_mode(self) -> None:
        """Enter left-drag drawing mode to add a green translation ROI (clears full-screen first)."""
        self._force_draw_target = "roi"
        if self._is_full_screen_roi():
            self._rois_monitor = []
        self._drag_target = "roi"
        self._drag_index = -1
        self._drag_mode = None
        self._drag_start_px = None
        self._drag_current_px = None
        self._drag_orig_roi = None
        self._is_dragging = False
        self._hover_target = None
        self._hover_index = -1
        self._blocks = []
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.show_banner(self._tr("draw_banner"), duration_ms=3000)
        self.draw_mode_requested.emit()
        self.update()

    def enter_add_exclude_mode(self) -> None:
        """Enter left-drag drawing mode to add a red exclusion zone."""
        self._force_draw_target = "exclude"
        self._drag_target = "exclude"
        self._drag_index = -1
        self._drag_mode = None
        self._drag_start_px = None
        self._drag_current_px = None
        self._drag_orig_roi = None
        self._is_dragging = False
        self._hover_target = None
        self._hover_index = -1
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.show_banner(self._tr("exclude_draw_banner"), duration_ms=3200)
        self.draw_mode_requested.emit()
        self.update()

    def get_exclude_rois(self) -> list[tuple[int, int, int, int]]:
        return list(self._exclude_rois)

    def set_exclude_rois(
        self,
        rois: list[tuple[int, int, int, int]],
        emit_signal: bool = True,
    ) -> None:
        """Restore or replace exclusion zones in monitor/window physical pixels."""
        self._force_draw_target = None
        self._is_dragging = False
        self._drag_target = "roi"
        self._drag_index = -1
        self._drag_mode = None
        self._drag_start_px = None
        self._drag_current_px = None
        self._drag_orig_roi = None
        self._hover_target = None
        self._hover_index = -1
        cleaned: list[tuple[int, int, int, int]] = []
        for rx, ry, rw, rh in rois or []:
            if self._src_w > 0 and self._src_h > 0:
                cx = max(0, min(self._src_w - 1, int(rx)))
                cy = max(0, min(self._src_h - 1, int(ry)))
                cw = max(1, min(self._src_w - cx, int(rw)))
                ch = max(1, min(self._src_h - cy, int(rh)))
                cleaned.append((cx, cy, cw, ch))
            elif int(rw) > 0 and int(rh) > 0:
                cleaned.append((int(rx), int(ry), int(rw), int(rh)))
        self._exclude_rois = cleaned
        self._blocks = []
        self.reset_cursor()
        self.update()
        if emit_signal:
            self.exclude_rois_changed.emit(list(self._exclude_rois))

    def remove_exclude_roi_at(self, index: int, emit_signal: bool = True) -> None:
        """Remove a specific exclusion zone by index."""
        if 0 <= index < len(self._exclude_rois):
            self._exclude_rois.pop(index)
            self._blocks = []
            self._hover_target = None
            self._hover_index = -1
            self.reset_cursor()
            self.update()
            if emit_signal:
                self.exclude_rois_changed.emit(list(self._exclude_rois))

    def clear_exclude_rois(self, emit_signal: bool = True) -> None:
        """Remove all red exclusion zones."""
        self._exclude_rois = []
        self._blocks = []
        self._hover_target = None
        self._hover_index = -1
        self.reset_cursor()
        self.update()
        if emit_signal:
            self.exclude_rois_changed.emit([])

    def select_full_screen_roi(self) -> None:
        """Clear all custom regions and set ROI to cover the entire captured source."""
        if self._src_w <= 0 or self._src_h <= 0:
            return
        self.set_rois(
            [(0, 0, self._src_w, self._src_h)],
            emit_signal=True,
            fullscreen_lock=True,
        )
        self.show_banner(self._tr("full_banner"), duration_ms=2200)

    def select_default_subtitle_roi(self) -> None:
        """Add or select the standard lower subtitle box area (turns off full-screen if active)."""
        if self._src_w <= 0 or self._src_h <= 0:
            return
        rx = int(self._src_w * 0.15)
        ry = int(self._src_h * 0.65)
        rw = max(20, int(self._src_w * 0.70))
        rh = max(20, int(self._src_h * 0.27))
        box = (rx, ry, rw, rh)
        if self._is_full_screen_roi() or not self._rois_monitor:
            next_rois = [box]
        else:
            next_rois = list(self._rois_monitor)
            if box not in next_rois:
                next_rois.append(box)
        self.set_rois(next_rois, emit_signal=True, fullscreen_lock=False)
        self.show_banner(self._tr("default_banner"), duration_ms=2200)

    def clear_roi(self, emit_signal: bool = True) -> None:
        """Clear all selected ROI boxes and any active overlay."""
        self._rois_monitor = []
        self._drag_target = "roi"
        self._drag_index = -1
        self._drag_mode = None
        self._drag_start_px = None
        self._drag_current_px = None
        self._drag_orig_roi = None
        self._is_dragging = False
        self._force_draw_target = None
        self._hover_target = None
        self._hover_index = -1
        self._fullscreen_roi_locked = False
        self._blocks = []
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()
        if emit_signal:
            self.rois_changed.emit([])
            self.roi_changed.emit(None)

    def get_roi(self) -> tuple[int, int, int, int] | None:
        return self._rois_monitor[0] if self._rois_monitor else None

    def show_banner(self, message: str, duration_ms: int = 3000) -> None:
        """Display a brief non-blocking reminder inside the preview area."""
        self._banner_text = message
        self._banner_timer.start(max(500, duration_ms))
        self.update()

    def _clear_banner(self) -> None:
        self._banner_text = ""
        self.update()

    def show_bottom_banner(
        self,
        message: str,
        duration_ms: int = 1800,
        tone: str = "pause",
    ) -> None:
        """Display a brief non-blocking Start/Pause toast near the bottom edge."""
        self._bottom_banner_text = message
        self._bottom_banner_tone = "start" if tone == "start" else "pause"
        self._bottom_banner_timer.start(max(500, duration_ms))
        self.update()

    def _clear_bottom_banner(self) -> None:
        self._bottom_banner_text = ""
        self.update()

    def _current_image_metrics(self) -> tuple[float, float, float, float, float]:
        return compute_image_rect(
            float(self.width()),
            float(self.height()),
            self._src_w,
            self._src_h,
        )

    def _pos_to_monitor_pixel(self, pos: QPointF) -> tuple[int, int]:
        ox, oy, dw, dh, scale = self._current_image_metrics()
        return widget_point_to_monitor_pixel(
            pos.x(),
            pos.y(),
            ox,
            oy,
            dw,
            dh,
            scale,
            self._src_w,
            self._src_h,
        )

    def _looks_like_full_screen(self, rois: list[tuple[int, int, int, int]]) -> bool:
        if len(rois) != 1 or self._src_w <= 0 or self._src_h <= 0:
            return False
        rx, ry, rw, rh = rois[0]
        return (
            rx <= 2
            and ry <= 2
            and rw >= self._src_w - 4
            and rh >= self._src_h - 4
        )

    def _is_full_screen_roi(self) -> bool:
        return bool(
            self._fullscreen_roi_locked
            and self._looks_like_full_screen(self._rois_monitor)
        )

    def _hit_test_single_rect(
        self, pos: QPointF, r_tuple: tuple[int, int, int, int]
    ) -> str | None:
        ox, oy, _dw, _dh, scale = self._current_image_metrics()
        rx, ry, rw, rh = r_tuple
        rect = monitor_rect_to_widget_rect(rx, ry, rw, rh, ox, oy, scale)
        corner_r = min(12.0, max(4.0, rect.width() * 0.28), max(4.0, rect.height() * 0.28))
        edge_r = min(8.0, max(3.0, rect.width() * 0.22), max(3.0, rect.height() * 0.22))

        corners = [
            ("resize_tl", rect.topLeft()),
            ("resize_tr", rect.topRight()),
            ("resize_bl", rect.bottomLeft()),
            ("resize_br", rect.bottomRight()),
        ]
        best_corner_mode: str | None = None
        best_corner_dist2: float | None = None
        for mode, pt in corners:
            dx = pos.x() - pt.x()
            dy = pos.y() - pt.y()
            if abs(dx) <= corner_r and abs(dy) <= corner_r:
                dist2 = dx * dx + dy * dy
                if best_corner_dist2 is None or dist2 < best_corner_dist2:
                    best_corner_dist2 = dist2
                    best_corner_mode = mode
        if best_corner_mode is not None:
            return best_corner_mode

        in_x_band = (rect.left() - edge_r) <= pos.x() <= (rect.right() + edge_r)
        in_y_band = (rect.top() - edge_r) <= pos.y() <= (rect.bottom() + edge_r)
        edge_candidates: list[tuple[float, str]] = []
        if in_y_band and abs(pos.x() - rect.left()) <= edge_r:
            edge_candidates.append((abs(pos.x() - rect.left()), "resize_l"))
        if in_y_band and abs(pos.x() - rect.right()) <= edge_r:
            edge_candidates.append((abs(pos.x() - rect.right()), "resize_r"))
        if in_x_band and abs(pos.y() - rect.top()) <= edge_r:
            edge_candidates.append((abs(pos.y() - rect.top()), "resize_t"))
        if in_x_band and abs(pos.y() - rect.bottom()) <= edge_r:
            edge_candidates.append((abs(pos.y() - rect.bottom()), "resize_b"))
        if edge_candidates:
            edge_candidates.sort(key=lambda item: item[0])
            return edge_candidates[0][1]

        if rect.contains(pos):
            return "move"
        return None

    def _hit_test_exclude_rois(self, pos: QPointF) -> tuple[int, str] | None:
        """Check top-most red exclusion zone under cursor first."""
        if self._src_w <= 0 or self._src_h <= 0:
            return None
        for idx in range(len(self._exclude_rois) - 1, -1, -1):
            hit = self._hit_test_single_rect(pos, self._exclude_rois[idx])
            if hit is not None:
                return idx, hit
        return None

    def _hit_test_rois(self, pos: QPointF) -> int | None:
        """Return index of top-most non-fullscreen green ROI containing pos."""
        if self._src_w <= 0 or self._src_h <= 0 or self._is_full_screen_roi():
            return None
        for idx in range(len(self._rois_monitor) - 1, -1, -1):
            if self._hit_test_single_rect(pos, self._rois_monitor[idx]) is not None:
                return idx
        return None

    def _hit_test_editable_box(self, pos: QPointF) -> tuple[str, int, str] | None:
        """Return (target, index, mode) prioritizing top-most SKIP over custom ROI."""
        if self._src_w <= 0 or self._src_h <= 0:
            return None
        ex_hit = self._hit_test_exclude_rois(pos)
        if ex_hit is not None:
            return "exclude", ex_hit[0], ex_hit[1]
        if not self._is_full_screen_roi():
            for idx in range(len(self._rois_monitor) - 1, -1, -1):
                hit = self._hit_test_single_rect(pos, self._rois_monitor[idx])
                if hit is not None:
                    return "roi", idx, hit
        return None

    @staticmethod
    def _cursor_for_drag_mode(mode: str | None) -> Qt.CursorShape:
        if mode in ("resize_tl", "resize_br"):
            return Qt.CursorShape.SizeFDiagCursor
        if mode in ("resize_tr", "resize_bl"):
            return Qt.CursorShape.SizeBDiagCursor
        if mode in ("resize_l", "resize_r"):
            return Qt.CursorShape.SizeHorCursor
        if mode in ("resize_t", "resize_b"):
            return Qt.CursorShape.SizeVerCursor
        if mode == "move":
            return Qt.CursorShape.SizeAllCursor
        return Qt.CursorShape.ArrowCursor

    def _update_hover_cursor(self, pos: QPointF) -> None:
        if self._src_w > 0 and self._src_h > 0 and self._force_draw_mode:
            if self._hover_target is not None or self._hover_index != -1:
                self._hover_target = None
                self._hover_index = -1
                self.update()
            self.setCursor(Qt.CursorShape.CrossCursor)
            return

        hit = self._hit_test_editable_box(pos)
        if hit is not None:
            target, idx, mode = hit
            if self._hover_target != target or self._hover_index != idx:
                self._hover_target = target
                self._hover_index = idx
                self.update()
            self.setCursor(self._cursor_for_drag_mode(mode))
        else:
            if self._hover_target is not None or self._hover_index != -1:
                self._hover_target = None
                self._hover_index = -1
                self.update()
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def _apply_roi_drag(self, cur_px: tuple[int, int]) -> None:
        if not self._drag_start_px or not self._drag_orig_roi:
            return
        ox, oy, ow, oh = self._drag_orig_roi
        dx = cur_px[0] - self._drag_start_px[0]
        dy = cur_px[1] - self._drag_start_px[1]
        min_size = 12 if self._drag_target == "exclude" else 20

        if self._drag_mode == "move":
            nx = max(0, min(self._src_w - ow, ox + dx))
            ny = max(0, min(self._src_h - oh, oy + dy))
            updated = (nx, ny, ow, oh)
        else:
            left, top, right, bottom = ox, oy, ox + ow, oy + oh
            if self._drag_mode in ("resize_tl", "resize_bl", "resize_l"):
                left = max(0, min(right - min_size, ox + dx))
            if self._drag_mode in ("resize_tr", "resize_br", "resize_r"):
                right = min(self._src_w, max(left + min_size, right + dx))
            if self._drag_mode in ("resize_tl", "resize_tr", "resize_t"):
                top = max(0, min(bottom - min_size, oy + dy))
            if self._drag_mode in ("resize_bl", "resize_br", "resize_b"):
                bottom = min(self._src_h, max(top + min_size, bottom + dy))
            updated = (
                left,
                top,
                max(min_size, right - left),
                max(min_size, bottom - top),
            )

        if self._drag_target == "exclude":
            if 0 <= self._drag_index < len(self._exclude_rois):
                self._exclude_rois[self._drag_index] = updated
        else:
            if 0 <= self._drag_index < len(self._rois_monitor):
                self._rois_monitor[self._drag_index] = updated

    def mousePressEvent(self, event) -> None:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._src_w > 0
            and self._src_h > 0
        ):
            if self._force_draw_target in ("roi", "exclude"):
                px = self._pos_to_monitor_pixel(event.position())
                self._drag_start_px = px
                self._drag_current_px = px
                self._is_dragging = True
                self._banner_text = ""
                self._drag_target = self._force_draw_target
                self._drag_index = -1
                self._drag_mode = "draw"
                self._drag_orig_roi = None
                self.setCursor(Qt.CursorShape.CrossCursor)
                self.update()
            else:
                hit = self._hit_test_editable_box(event.position())
                if hit is not None:
                    target, idx, mode = hit
                    orig = (
                        self._exclude_rois[idx]
                        if target == "exclude"
                        else self._rois_monitor[idx]
                    )
                    px = self._pos_to_monitor_pixel(event.position())
                    self._drag_start_px = px
                    self._drag_current_px = px
                    self._is_dragging = True
                    self._banner_text = ""
                    self._drag_target = target
                    self._drag_index = idx
                    self._drag_mode = mode
                    self._drag_orig_roi = orig
                    self._hover_target = target
                    self._hover_index = idx
                    self.setCursor(self._cursor_for_drag_mode(mode))
                    self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._is_dragging:
            cur_px = self._pos_to_monitor_pixel(event.position())
            self._drag_current_px = cur_px
            if self._drag_mode == "draw":
                self.setCursor(Qt.CursorShape.CrossCursor)
            else:
                self._apply_roi_drag(cur_px)
                self.setCursor(self._cursor_for_drag_mode(self._drag_mode))
            self.update()
        else:
            self._update_hover_cursor(event.position())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._is_dragging:
            self._is_dragging = False
            end_px = self._pos_to_monitor_pixel(event.position())
            target = self._drag_target
            mode = self._drag_mode
            idx = self._drag_index
            orig_roi = self._drag_orig_roi
            start_px = self._drag_start_px or end_px

            emit_exclude = False
            emit_roi = False

            if mode == "draw":
                self._force_draw_target = None
                x1 = min(start_px[0], end_px[0])
                y1 = min(start_px[1], end_px[1])
                x2 = max(start_px[0], end_px[0])
                y2 = max(start_px[1], end_px[1])
                rw = x2 - x1
                rh = y2 - y1
                if rw >= 10 and rh >= 10:
                    if target == "exclude":
                        self._exclude_rois.append((x1, y1, rw, rh))
                        self._blocks = []
                        emit_exclude = True
                    else:
                        if self._is_full_screen_roi():
                            self._rois_monitor = []
                        self._fullscreen_roi_locked = False
                        self._rois_monitor.append((x1, y1, rw, rh))
                        self._blocks = []
                        emit_roi = True
            elif mode is not None and orig_roi is not None:
                self._apply_roi_drag(end_px)
                if target == "exclude" and 0 <= idx < len(self._exclude_rois):
                    if self._exclude_rois[idx] != orig_roi:
                        self._blocks = []
                        emit_exclude = True
                elif target == "roi" and 0 <= idx < len(self._rois_monitor):
                    if self._rois_monitor[idx] != orig_roi:
                        self._fullscreen_roi_locked = False
                        self._blocks = []
                        emit_roi = True

            self._drag_target = "roi"
            self._drag_index = -1
            self._drag_mode = None
            self._drag_start_px = None
            self._drag_current_px = None
            self._drag_orig_roi = None

            if emit_exclude:
                self.exclude_rois_changed.emit(list(self._exclude_rois))
            if emit_roi:
                self.rois_changed.emit(list(self._rois_monitor))
                if self._rois_monitor:
                    self.roi_changed.emit(self._rois_monitor[0])

            self._update_hover_cursor(event.position())
            self.update()
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event) -> None:
        if not self._is_dragging and (
            self._hover_target is not None or self._hover_index != -1
        ):
            self._hover_target = None
            self._hover_index = -1
            if not self._force_draw_mode:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def focusOutEvent(self, event) -> None:
        if self._is_dragging:
            self.cancel_active_interaction()
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self.cancel_active_interaction():
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if (
                self._is_fullscreen
                and not self._force_draw_mode
                and not self._is_dragging
                and self._hit_test_editable_box(event.position()) is None
            ):
                self.fullscreen_toggle_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        """Show right-click menu to draw regions or toggle fullscreen."""
        if self._is_dragging:
            event.accept()
            return
        has_source = self._src_w > 0 and self._src_h > 0
        if not has_source and not self._is_fullscreen:
            return

        menu = QMenu(self)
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
                padding: 6px 16px;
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

        add_ex_act = QAction(self._tr("menu_add_exclude"), menu)
        add_ex_act.setIcon(_make_menu_dot_icon("#EF4444"))
        add_ex_act.setEnabled(has_source)
        add_ex_act.triggered.connect(self.enter_add_exclude_mode)
        menu.addAction(add_ex_act)

        draw_act = QAction(self._tr("menu_draw"), menu)
        draw_act.setIcon(_make_menu_dot_icon("#10B981"))
        draw_act.setEnabled(has_source)
        draw_act.triggered.connect(self.enter_draw_region_mode)
        menu.addAction(draw_act)

        full_act = QAction(self._tr("menu_full"), menu)
        full_act.setEnabled(has_source)
        full_act.triggered.connect(self.select_full_screen_roi)
        menu.addAction(full_act)

        default_act = QAction(self._tr("menu_default"), menu)
        default_act.setEnabled(has_source)
        default_act.triggered.connect(self.select_default_subtitle_roi)
        menu.addAction(default_act)

        menu.addSeparator()

        clicked_ex = self._hit_test_exclude_rois(QPointF(event.pos()))
        if has_source and clicked_ex is not None:
            rm_ex_act = QAction(self._tr("menu_remove_this_exclude"), menu)
            rm_ex_act.triggered.connect(
                lambda _checked=False, idx=clicked_ex[0]: self.remove_exclude_roi_at(
                    idx, emit_signal=True
                )
            )
            menu.addAction(rm_ex_act)

        clicked_roi = self._hit_test_rois(QPointF(event.pos()))
        if has_source and clicked_roi is not None:
            rm_roi_act = QAction(self._tr("menu_remove_this_roi"), menu)
            rm_roi_act.triggered.connect(
                lambda _checked=False, idx=clicked_roi: self.remove_roi_at(
                    idx, emit_signal=True
                )
            )
            menu.addAction(rm_roi_act)

        clear_act = QAction(self._tr("menu_clear"), menu)
        clear_act.setEnabled(
            has_source and (len(self._rois_monitor) > 0 or len(self._exclude_rois) > 0)
        )
        clear_act.triggered.connect(self._on_context_clear_all)
        menu.addAction(clear_act)

        menu.addSeparator()

        fs_label = self._tr(
            "menu_exit_fullscreen" if self._is_fullscreen else "menu_fullscreen"
        )
        fs_act = QAction(fs_label, menu)
        fs_act.triggered.connect(self.fullscreen_toggle_requested.emit)
        menu.addAction(fs_act)

        menu.exec(event.globalPos())

    def _on_context_clear_all(self) -> None:
        self.clear_roi(emit_signal=False)
        self.clear_exclude_rois(emit_signal=False)
        self.clear_all_requested.emit()

    @staticmethod
    def _measure_block_content(
        speaker: str,
        dialogue: str,
        avail_w: float,
        px: int,
        dialogue_bold: bool = False,
    ) -> tuple[QFont, QFont, float, float]:
        """Compute speaker & dialogue fonts and heights at a candidate pixel size."""
        flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignHCenter)
        dlg_font = _make_overlay_font(px, bold=dialogue_bold)
        dlg_h = 0.0
        if dialogue:
            dlg_metrics = QFontMetricsF(dlg_font)
            dlg_bound = dlg_metrics.boundingRect(
                QRectF(0.0, 0.0, avail_w, 10000.0), flags, dialogue
            )
            dlg_h = dlg_bound.height()

        spk_font = _make_overlay_font(px, bold=dialogue_bold)
        spk_h = 0.0
        if speaker:
            spk_metrics = QFontMetricsF(spk_font)
            spk_bound = spk_metrics.boundingRect(
                QRectF(0.0, 0.0, avail_w, 10000.0), flags, speaker
            )
            spk_h = spk_bound.height()

        return spk_font, dlg_font, spk_h, dlg_h

    @classmethod
    def _fit_block_layout(
        cls,
        speaker: str,
        dialogue: str,
        target_rect: QRectF,
        image_rect: QRectF,
        initial_px: int,
        manual_px: int | None,
        dialogue_bold: bool = False,
    ) -> tuple[QFont, QFont, float, QRectF]:
        """Compute fonts, speaker height, and expanded AR box rect without clipping."""
        pad_x = 10.0
        pad_y = 6.0
        spk_gap = 4.0 if (speaker and dialogue) else 0.0

        min_box_w = min(image_rect.width(), max(target_rect.width(), 64.0))
        if manual_px is not None and (speaker or dialogue):
            # Give manual large fonts enough horizontal room while staying inside preview.
            min_box_w = min(image_rect.width(), max(min_box_w, 160.0))

        box_x = max(
            image_rect.left(),
            min(target_rect.left(), image_rect.right() - min_box_w),
        )
        box_w = min(min_box_w, image_rect.right() - box_x)
        box_y = max(image_rect.top(), target_rect.top())
        orig_h = max(target_rect.height(), 24.0)
        avail_w = max(16.0, box_w - pad_x * 2.0)

        if manual_px is not None:
            px = max(12, min(40, int(manual_px)))
            spk_font, dlg_font, spk_h, dlg_h = cls._measure_block_content(
                speaker, dialogue, avail_w, px, dialogue_bold=dialogue_bold
            )
            needed_h = spk_h + spk_gap + dlg_h + pad_y * 2.0
        else:
            min_px = 11
            max_px = 26
            px = max(min_px, min(max_px, int(initial_px)))
            spk_font, dlg_font, spk_h, dlg_h = cls._measure_block_content(
                speaker, dialogue, avail_w, px, dialogue_bold=dialogue_bold
            )
            needed_h = spk_h + spk_gap + dlg_h + pad_y * 2.0
            while px > min_px and needed_h > orig_h:
                px -= 1
                spk_font, dlg_font, spk_h, dlg_h = cls._measure_block_content(
                    speaker, dialogue, avail_w, px, dialogue_bold=dialogue_bold
                )
                needed_h = spk_h + spk_gap + dlg_h + pad_y * 2.0

        final_h = max(orig_h, needed_h)
        max_avail_h = max(24.0, image_rect.bottom() - box_y)
        if final_h > max_avail_h:
            overflow = final_h - max_avail_h
            shift_up = min(overflow, max(0.0, box_y - image_rect.top()))
            box_y -= shift_up
            final_h = min(final_h, image_rect.bottom() - box_y)

        return spk_font, dlg_font, spk_h, QRectF(box_x, box_y, box_w, final_h)

    @staticmethod
    def _build_blurred_pixmap(scaled_img: QImage) -> QPixmap:
        """Build a lightweight 1/4-scale Gaussian-blurred QPixmap without CPU upscaling."""
        img = (
            scaled_img
            if scaled_img.format() == QImage.Format.Format_RGB32
            else scaled_img.convertToFormat(QImage.Format.Format_RGB32)
        )
        w, h = img.width(), img.height()
        if w <= 0 or h <= 0:
            return QPixmap()
        bpl = img.bytesPerLine()
        ptr = img.constBits()
        ptr.setsize(h * bpl)
        arr = np.frombuffer(ptr, dtype=np.uint8).reshape((h, bpl // 4, 4))[:, :w, :]
        sw = max(1, w // 4)
        sh = max(1, h // 4)
        small = cv2.resize(arr, (sw, sh), interpolation=cv2.INTER_AREA)
        blurred_small = np.ascontiguousarray(cv2.GaussianBlur(small, (11, 11), 0))
        blurred_small[:, :, 3] = 255
        qblur = QImage(
            blurred_small.data, sw, sh, sw * 4, QImage.Format.Format_RGB32
        ).copy()
        return QPixmap.fromImage(qblur)

    def _draw_ar_overlays(
        self,
        painter: QPainter,
        offset_x: float,
        offset_y: float,
        draw_w: float,
        draw_h: float,
        scale: float,
    ) -> None:
        if (
            not self._overlay_visible
            or not self._blocks
            or (self._is_dragging and self._drag_mode != "draw")
        ):
            return

        image_rect = QRectF(offset_x, offset_y, draw_w, draw_h)
        opacity_ratio = max(0.0, min(1.0, self._overlay_opacity / 100.0))
        use_outline = (not self._bg_dark) or (self._overlay_opacity <= 35)
        if self._bg_dark:
            bg_alpha = int(round(255.0 * opacity_ratio))
            border_alpha = int(round(38.0 * opacity_ratio))
            bg_color = QColor(15, 15, 20, bg_alpha)
            border_pen = QPen(QColor(255, 255, 255, border_alpha), 1.0)
        else:
            veil_alpha = int(round(42.0 * opacity_ratio))
            border_alpha = int(round(45.0 * opacity_ratio))
            bg_color = QColor(12, 14, 20, veil_alpha)
            border_pen = QPen(QColor(255, 255, 255, border_alpha), 1.0)
            if opacity_ratio > 0.0 and self._scaled_image is not None:
                if (
                    self._blurred_pixmap is None
                    or self._blurred_size != self._scaled_size
                ):
                    self._blurred_pixmap = self._build_blurred_pixmap(
                        self._scaled_image
                    )
                    self._blurred_size = self._scaled_size

        shadow_pen = QPen(QColor(0, 0, 0, 210))
        text_pen = QPen(QColor(255, 255, 255))

        def _draw_text(
            rect: QRectF, text: str, font: QFont, pen: QPen, flags: int
        ) -> None:
            painter.setFont(font)
            if use_outline:
                painter.setPen(shadow_pen)
                for dx, dy in (
                    (-1.0, 0.0),
                    (1.0, 0.0),
                    (0.0, -1.0),
                    (0.0, 1.0),
                    (1.0, 1.0),
                ):
                    painter.drawText(rect.translated(dx, dy), flags, text)
            painter.setPen(pen)
            painter.drawText(rect, flags, text)

        for blk in self._blocks:
            dialogue = (blk.translated_text or blk.dialogue or "").strip()
            speaker = (blk.translated_speaker or blk.speaker or "").strip()
            if not dialogue and not speaker:
                continue

            raw_rect = monitor_rect_to_widget_rect(
                blk.x - 4,
                blk.y - 2,
                blk.w + 8,
                blk.h + 4,
                offset_x,
                offset_y,
                scale,
            )

            line_px = max(12.0, (blk.line_height or float(blk.h)) * scale)
            initial_px = max(12, min(26, int(round(line_px * 0.85))))
            spk_font, dlg_font, spk_h, box_rect = self._fit_block_layout(
                speaker,
                dialogue,
                raw_rect,
                image_rect,
                initial_px,
                self._manual_font_px,
                dialogue_bold=self._text_bold,
            )

            if opacity_ratio > 0.0:
                path = QPainterPath()
                path.addRoundedRect(box_rect, 6.0, 6.0)
                if self._bg_dark:
                    painter.fillPath(path, QBrush(bg_color))
                else:
                    if (
                        self._blurred_pixmap is not None
                        and not self._blurred_pixmap.isNull()
                    ):
                        painter.save()
                        painter.setRenderHint(
                            QPainter.RenderHint.SmoothPixmapTransform, True
                        )
                        painter.setClipPath(path)
                        painter.setOpacity(opacity_ratio)
                        painter.drawPixmap(
                            QRectF(offset_x, offset_y, draw_w, draw_h),
                            self._blurred_pixmap,
                            QRectF(self._blurred_pixmap.rect()),
                        )
                        painter.restore()
                    painter.fillPath(path, QBrush(bg_color))
                painter.setPen(border_pen)
                painter.drawPath(path)

            inner_rect = box_rect.adjusted(10.0, 6.0, -10.0, -6.0)
            flags_top = int(
                Qt.TextFlag.TextWordWrap
                | Qt.AlignmentFlag.AlignHCenter
                | Qt.AlignmentFlag.AlignTop
            )
            flags_center = int(
                Qt.TextFlag.TextWordWrap
                | Qt.AlignmentFlag.AlignHCenter
                | Qt.AlignmentFlag.AlignVCenter
            )

            if speaker and dialogue:
                spk_rect = QRectF(
                    inner_rect.left(),
                    inner_rect.top(),
                    inner_rect.width(),
                    spk_h + 2.0,
                )
                _draw_text(spk_rect, speaker, spk_font, text_pen, flags_top)

                dlg_top = inner_rect.top() + spk_h + 4.0
                dlg_rect = QRectF(
                    inner_rect.left(),
                    dlg_top,
                    inner_rect.width(),
                    max(10.0, inner_rect.bottom() - dlg_top),
                )
                _draw_text(dlg_rect, dialogue, dlg_font, text_pen, flags_top)
            elif speaker:
                _draw_text(inner_rect, speaker, spk_font, text_pen, flags_center)
            else:
                _draw_text(inner_rect, dialogue, dlg_font, text_pen, flags_center)

    @staticmethod
    def _draw_dashed_box(
        painter: QPainter,
        r_tuple: tuple[int, int, int, int],
        offset_x: float,
        offset_y: float,
        scale: float,
        border_color: QColor,
        badge_bg: QColor,
        badge_text: str,
        badge_w: float,
        draw_handles: bool,
    ) -> None:
        rx, ry, rw, rh = r_tuple
        if rw <= 0 or rh <= 0:
            return
        rect = monitor_rect_to_widget_rect(rx, ry, rw, rh, offset_x, offset_y, scale)
        painter.setPen(QPen(border_color, 2.0, Qt.PenStyle.DashLine))
        painter.drawRect(rect)

        badge_font = QFont("Segoe UI", 11, QFont.Weight.DemiBold)
        painter.setFont(badge_font)
        badge_rect = QRectF(rect.left(), max(4.0, rect.top() - 20.0), badge_w, 18.0)
        painter.fillRect(badge_rect, badge_bg)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(badge_rect, int(Qt.AlignmentFlag.AlignCenter), badge_text)

        if draw_handles:
            corner_size = 10.0
            edge_size = 9.0
            handle_border = QPen(QColor(255, 255, 255, 235), 1.5)
            corner_points: list[QPointF] = [
                rect.topLeft(),
                rect.topRight(),
                rect.bottomLeft(),
                rect.bottomRight(),
            ]
            edge_points: list[QPointF] = []
            if rect.width() >= 30.0:
                mid_x = rect.center().x()
                edge_points.append(QPointF(mid_x, rect.top()))
                edge_points.append(QPointF(mid_x, rect.bottom()))
            if rect.height() >= 30.0:
                mid_y = rect.center().y()
                edge_points.append(QPointF(rect.left(), mid_y))
                edge_points.append(QPointF(rect.right(), mid_y))
            for pts, size in ((corner_points, corner_size), (edge_points, edge_size)):
                half = size / 2.0
                for pt in pts:
                    h_rect = QRectF(pt.x() - half, pt.y() - half, size, size)
                    painter.fillRect(h_rect, border_color)
                    painter.setPen(handle_border)
                    painter.drawRect(h_rect)

    def _is_box_highlighted(self, target: str, idx: int) -> bool:
        if target == "roi" and self._is_full_screen_roi():
            return False
        if (
            self._is_dragging
            and self._drag_mode != "draw"
            and self._drag_target == target
            and self._drag_index == idx
        ):
            return True
        return (
            not self._force_draw_mode
            and self._hover_target == target
            and self._hover_index == idx
        )

    def _draw_roi_box(
        self,
        painter: QPainter,
        offset_x: float,
        offset_y: float,
        scale: float,
    ) -> None:
        green_color = QColor(34, 197, 94)
        badge_bg = QColor(22, 163, 74, 220)
        total_rois = len(self._rois_monitor)
        for idx, roi_tuple in enumerate(self._rois_monitor):
            label = "ROI" if total_rois == 1 else f"ROI {idx + 1}"
            b_width = 34.0 if total_rois == 1 else 46.0
            self._draw_dashed_box(
                painter,
                roi_tuple,
                offset_x,
                offset_y,
                scale,
                border_color=green_color,
                badge_bg=badge_bg,
                badge_text=label,
                badge_w=b_width,
                draw_handles=self._is_box_highlighted("roi", idx),
            )

        is_drawing_roi = (
            self._is_dragging
            and self._drag_target == "roi"
            and self._drag_mode == "draw"
            and self._drag_start_px
            and self._drag_current_px
        )
        if is_drawing_roi and self._drag_start_px and self._drag_current_px:
            x1 = min(self._drag_start_px[0], self._drag_current_px[0])
            y1 = min(self._drag_start_px[1], self._drag_current_px[1])
            x2 = max(self._drag_start_px[0], self._drag_current_px[0])
            y2 = max(self._drag_start_px[1], self._drag_current_px[1])
            self._draw_dashed_box(
                painter,
                (x1, y1, x2 - x1, y2 - y1),
                offset_x,
                offset_y,
                scale,
                border_color=green_color,
                badge_bg=badge_bg,
                badge_text="ROI" if total_rois == 0 else f"ROI {total_rois + 1}",
                badge_w=34.0 if total_rois == 0 else 46.0,
                draw_handles=False,
            )

    def _draw_exclude_boxes(
        self,
        painter: QPainter,
        offset_x: float,
        offset_y: float,
        scale: float,
    ) -> None:
        """Draw red exclusion boxes on top of green ROIs so they remain clearly visible."""
        red_color = QColor("#EF4444")
        badge_bg = QColor(220, 38, 38, 225)
        badge_txt = self._tr("exclude_badge")
        for idx, r_tuple in enumerate(self._exclude_rois):
            self._draw_dashed_box(
                painter,
                r_tuple,
                offset_x,
                offset_y,
                scale,
                border_color=red_color,
                badge_bg=badge_bg,
                badge_text=badge_txt,
                badge_w=56.0,
                draw_handles=self._is_box_highlighted("exclude", idx),
            )

        if (
            self._is_dragging
            and self._drag_target == "exclude"
            and self._drag_mode == "draw"
            and self._drag_start_px
            and self._drag_current_px
        ):
            x1 = min(self._drag_start_px[0], self._drag_current_px[0])
            y1 = min(self._drag_start_px[1], self._drag_current_px[1])
            x2 = max(self._drag_start_px[0], self._drag_current_px[0])
            y2 = max(self._drag_start_px[1], self._drag_current_px[1])
            self._draw_dashed_box(
                painter,
                (x1, y1, x2 - x1, y2 - y1),
                offset_x,
                offset_y,
                scale,
                border_color=red_color,
                badge_bg=badge_bg,
                badge_text=badge_txt,
                badge_w=56.0,
                draw_handles=False,
            )

    def _draw_banner(self, painter: QPainter) -> None:
        if not self._banner_text:
            return

        font = QFont("Segoe UI", 12, QFont.Weight.Medium)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        text_w = metrics.horizontalAdvance(self._banner_text)
        box_w = min(self.width() - 32.0, text_w + 28.0)
        box_h = 34.0
        box_rect = QRectF((self.width() - box_w) / 2.0, 14.0 + float(self._banner_top_offset), box_w, box_h)

        path = QPainterPath()
        path.addRoundedRect(box_rect, 6.0, 6.0)
        painter.fillPath(path, QBrush(QColor(120, 53, 15, 235)))
        painter.setPen(QPen(QColor(251, 191, 36, 200), 1.0))
        painter.drawPath(path)

        painter.setPen(QColor(254, 243, 199))
        painter.drawText(box_rect, int(Qt.AlignmentFlag.AlignCenter), self._banner_text)

    def _draw_bottom_banner(self, painter: QPainter) -> None:
        if not self._bottom_banner_text:
            return

        font = QFont("Segoe UI", 12, QFont.Weight.Medium)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        text_w = metrics.horizontalAdvance(self._bottom_banner_text)
        box_w = min(self.width() - 32.0, text_w + 28.0)
        box_h = 34.0
        y = max(14.0, self.height() - 14.0 - box_h - float(self._bottom_banner_offset))
        box_rect = QRectF((self.width() - box_w) / 2.0, y, box_w, box_h)

        if self._bottom_banner_tone == "start":
            fill_color = QColor(6, 78, 59, 235)
            border_color = QColor(16, 185, 129, 210)
            text_color = QColor(209, 250, 229)
        else:
            fill_color = QColor(120, 53, 15, 235)
            border_color = QColor(251, 191, 36, 200)
            text_color = QColor(254, 243, 199)

        path = QPainterPath()
        path.addRoundedRect(box_rect, 6.0, 6.0)
        painter.fillPath(path, QBrush(fill_color))
        painter.setPen(QPen(border_color, 1.0))
        painter.drawPath(path)

        painter.setPen(text_color)
        painter.drawText(
            box_rect, int(Qt.AlignmentFlag.AlignCenter), self._bottom_banner_text
        )

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)

        # Dark letterbox background (#0B0B0F).
        painter.fillRect(self.rect(), QColor(11, 11, 15))

        if self._frame is not None and not self._frame.isNull() and self._src_w > 0:
            ox, oy, dw, dh, scale = self._current_image_metrics()
            target_w = max(1, int(round(dw)))
            target_h = max(1, int(round(dh)))
            if self._scaled_pixmap is None or self._scaled_size != (target_w, target_h):
                scaled_img = self._frame.scaled(
                    target_w,
                    target_h,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.FastTransformation,
                )
                self._scaled_image = scaled_img
                self._scaled_pixmap = QPixmap.fromImage(scaled_img)
                self._scaled_size = (target_w, target_h)
                self._blurred_pixmap = None
                self._blurred_size = (0, 0)
            painter.drawPixmap(int(round(ox)), int(round(oy)), self._scaled_pixmap)

            self._draw_roi_box(painter, ox, oy, scale)
            self._draw_exclude_boxes(painter, ox, oy, scale)
            self._draw_ar_overlays(painter, ox, oy, dw, dh, scale)
        else:
            center_x = self.width() / 2.0
            center_y = self.height() / 2.0

            badge_rect = QRectF(center_x - 22.0, center_y - 78.0, 44.0, 44.0)
            badge_path = QPainterPath()
            badge_path.addRoundedRect(badge_rect, 10.0, 10.0)
            painter.fillPath(badge_path, QBrush(QColor(24, 26, 32)))
            painter.setPen(QPen(QColor(43, 47, 60), 1.2))
            painter.drawPath(badge_path)

            # Minimal monitor + translate crosshair glyph inside idle studio badge.
            painter.setPen(QPen(QColor("#10B981"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(center_x - 11.0, center_y - 66.0, 22.0, 15.0), 2.5, 2.5)
            painter.drawLine(QPointF(center_x - 5.0, center_y - 47.0), QPointF(center_x + 5.0, center_y - 47.0))
            painter.drawLine(QPointF(center_x, center_y - 51.0), QPointF(center_x, center_y - 47.0))

            title_text = (
                self._tr("standby_title").format(source=self._standby_source_name)
                if self._standby_source_name
                else self._tr("empty_title")
            )
            hint_text = (
                self._tr("standby_hint_preset" if self._standby_has_preset else "standby_hint")
                if self._standby_source_name
                else self._tr("empty_hint")
            )
            painter.setPen(QColor(226, 232, 240))
            painter.setFont(QFont("Segoe UI", 15, QFont.Weight.DemiBold))
            painter.drawText(
                QRectF(24.0, center_y - 22.0, max(100.0, self.width() - 48.0), 34.0),
                int(Qt.AlignmentFlag.AlignCenter),
                title_text,
            )
            painter.setPen(QColor(148, 163, 184))
            painter.setFont(QFont("Segoe UI", 12))
            painter.drawText(
                QRectF(24.0, center_y + 16.0, max(100.0, self.width() - 48.0), 30.0),
                int(Qt.AlignmentFlag.AlignCenter),
                hint_text,
            )

        self._draw_banner(painter)
        self._draw_bottom_banner(painter)
        painter.end()
