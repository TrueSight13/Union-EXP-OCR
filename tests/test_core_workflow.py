"""Fast unit tests for core Union EXP OCR glossary, translator, and OCR cleanup workflows."""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.glossary import (  # noqa: E402
    GlossaryManager,
    decrypt_glossary_bytes,
    load_glossary_snapshot_file,
)
from src.ocr_engine import _clean_ocr_text  # noqa: E402
from src.translator import TranslatorService  # noqa: E402


class TestCoreWorkflow(unittest.TestCase):
    def test_bundled_dat_integrity_and_tamper_rejection(self) -> None:
        gm = GlossaryManager(enabled=True)
        info = gm.info()
        snap_path = Path(info["snapshot_path"])
        self.assertTrue(snap_path.is_file())
        self.assertEqual(snap_path.suffix, ".dat")

        raw = snap_path.read_bytes()
        self.assertTrue(raw.startswith(b"LTG1"))

        payload = load_glossary_snapshot_file(snap_path)
        self.assertEqual(payload["schema_version"], 3)
        self.assertEqual(payload.get("source_label", ""), "")
        self.assertEqual(payload.get("source_mode"), "bundled")
        self.assertGreater(info["character_term_count"], 0)
        self.assertGreater(info["general_term_count"], 0)

        tampered = raw[:-1] + bytes([raw[-1] ^ 0xFF])
        with self.assertRaises(ValueError):
            decrypt_glossary_bytes(tampered)

    def test_character_name_toggle_protection_and_cs_ci(self) -> None:
        gm = GlossaryManager(enabled=True)

        for term in ("Tacet Field", "Terminal", "TD", "Rectifier"):
            protected, mapping = gm.protect_text(
                f"Check {term} now.", translate_character_names=False
            )
            self.assertEqual(len(mapping), 1, term)
            self.assertIn("ZXQ0ZXQ", protected)

        for char_term in ("Scar", "Jué", "Jue"):
            _p_off, map_off = gm.protect_text(
                f"Talk to {char_term} now.", translate_character_names=False
            )
            self.assertEqual(len(map_off), 1, char_term)
            self.assertEqual(map_off[0][1], char_term)

            p_on, map_on = gm.protect_text(
                f"Talk to {char_term} now.", translate_character_names=True
            )
            self.assertEqual(len(map_on), 1, char_term)
            self.assertIn("ZXQ0ZXQ", p_on)

        _, lowercase_map = gm.protect_text(
            "she was scared near a td with pistols and rectifier."
        )
        self.assertEqual(len(lowercase_map), 0)

    def test_translator_activation_and_cache_key_isolation(self) -> None:
        gm = GlossaryManager(enabled=True)
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "cache" / "glossary_cache.db"
            svc = TranslatorService(max_cache_size=100, db_path=db_path, glossary=gm)
            recorded_payloads: list[str] = []

            def _mock_remote_batch(payloads: list[str], _src: str, _tgt: str) -> list[str]:
                out_list: list[str] = []
                for payload in payloads:
                    recorded_payloads.append(payload)
                    out_list.append(payload.replace("near", "gần").replace("met", "đã gặp"))
                return out_list

            try:
                svc._translate_remote_batch = _mock_remote_batch  # type: ignore[method-assign]
                self.assertEqual(svc.glossary_version_hash("en", "en"), "off")
                self.assertEqual(svc.glossary_version_hash("vi", "ja"), "off")
                self.assertEqual(svc.glossary_version_hash("vi", "auto", "これは日本語です。"), "off")
                self.assertNotEqual(
                    svc.glossary_version_hash("vi", "auto", "Check Terminal now."), "off"
                )

                line = "Scar met Terminal near Tacet Field."
                svc.set_translate_character_names(False)
                out_off, hit_off = svc.translate(line, "auto", "vi")
                self.assertFalse(hit_off)
                self.assertEqual(len(recorded_payloads), 1)
                self.assertIn("Scar", out_off)
                self.assertNotIn("ZXQ", out_off)

                svc.set_translate_character_names(True)
                out_on, hit_on = svc.translate(line, "auto", "vi")
                self.assertFalse(hit_on)
                self.assertEqual(len(recorded_payloads), 2)

                out_on_cached, hit_on_cached = svc.translate(line, "auto", "vi")
                self.assertTrue(hit_on_cached)
                self.assertEqual(out_on_cached, out_on)
                self.assertEqual(len(recorded_payloads), 2)
            finally:
                svc.close()

    def test_ocr_text_cleanup_preserves_glossary_terms(self) -> None:
        gm = GlossaryManager(enabled=True)
        protected_terms = gm.all_terms()
        self.assertEqual(_clean_ocr_text("ArrogantStudent", protected_terms), "Arrogant Student")
        self.assertEqual(
            _clean_ocr_text("life.Tell me,our dear audience", protected_terms),
            "life. Tell me, our dear audience",
        )
        self.assertEqual(
            _clean_ocr_text("Shorekeeper Lord Arbiter", protected_terms),
            "Shorekeeper Lord Arbiter",
        )

    def test_default_config_and_user_persistence(self) -> None:
        from main import load_config, save_config

        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.json"

            # First run (no config.json): EN default, Font Size B ON, Background B OFF
            fresh = load_config(cfg_path)
            self.assertEqual(fresh["ui_lang"], "en")
            self.assertTrue(fresh["text_bold"])
            self.assertFalse(fresh["bg_dark"])

            # User switches to VI and toggles B buttons -> persisted on reload
            fresh["ui_lang"] = "vi"
            fresh["text_bold"] = False
            fresh["bg_dark"] = True
            save_config(fresh, cfg_path)
            reloaded_vi = load_config(cfg_path)
            self.assertEqual(reloaded_vi["ui_lang"], "vi")
            self.assertFalse(reloaded_vi["text_bold"])
            self.assertTrue(reloaded_vi["bg_dark"])

            # User switches back to EN -> persisted on reload
            reloaded_vi["ui_lang"] = "en"
            save_config(reloaded_vi, cfg_path)
            reloaded_en = load_config(cfg_path)
            self.assertEqual(reloaded_en["ui_lang"], "en")

    def test_overlay_draw_dashed_box_staticmethod(self) -> None:
        from PyQt6.QtGui import QColor, QImage, QPainter
        from PyQt6.QtWidgets import QApplication
        from src.overlay_widget import LivePreviewWidget

        _app = QApplication.instance() or QApplication([])
        img = QImage(320, 180, QImage.Format.Format_ARGB32)
        img.fill(QColor(0, 0, 0))
        painter = QPainter(img)
        try:
            LivePreviewWidget._draw_dashed_box(
                painter,
                (20, 20, 160, 80),
                0.0,
                0.0,
                1.0,
                QColor("#10B981"),
                QColor("#10B981"),
                "ROI",
                44.0,
                True,
            )
        finally:
            painter.end()

    def test_speaker_zone_does_not_swallow_single_line_dialogue(self) -> None:
        from src.ocr_engine import OCREngine, TextBlock

        # Case 1: Hsin + 1-line dialogue that both fall inside SPEAKER_BAND_CY (66%..79.5%)
        spk = TextBlock(x=900, y=740, w=80, h=30, text="Hsin", line_height=30.0)
        dlg_sentence = TextBlock(
            x=400, y=820, w=1100, h=32, text="Hello, traveler. Welcome back.", line_height=32.0
        )
        res1 = OCREngine.group_blocks([spk, dlg_sentence], frame_height=1080)
        self.assertEqual([(b.role, b.text) for b in res1], [
            ("speaker", "Hsin"),
            ("dialogue", "Hello, traveler. Welcome back."),
        ])

        # Case 2: Hsin + short unpunctuated 1-line reply stacked right below inside speaker band
        dlg_short = TextBlock(x=860, y=810, w=160, h=30, text="Wait here", line_height=30.0)
        res2 = OCREngine.group_blocks([spk, dlg_short], frame_height=1080)
        self.assertEqual([(b.role, b.text) for b in res2], [
            ("speaker", "Hsin"),
            ("dialogue", "Wait here"),
        ])

        # Case 3: Standalone 1-line dialogue sentence inside speaker band (no speaker visible)
        standalone = TextBlock(
            x=400, y=800, w=1100, h=32, text="We should head back now.", line_height=32.0
        )
        res3 = OCREngine.group_blocks([standalone], frame_height=1080)
        self.assertEqual([(b.role, b.text) for b in res3], [
            ("dialogue", "We should head back now."),
        ])

        # Case 4: Classic unknown speaker "???" and abbreviated title "Dr. Aalto" stay speakers
        for name in ("???", "Dr. Aalto"):
            b_name = TextBlock(x=900, y=800, w=120, h=30, text=name, line_height=30.0)
            b_dlg = TextBlock(x=400, y=900, w=1100, h=32, text="Who goes there?", line_height=32.0)
            res = OCREngine.group_blocks([b_name, b_dlg], frame_height=1080)
            self.assertEqual([(b.role, b.text) for b in res], [
                ("speaker", name),
                ("dialogue", "Who goes there?"),
            ])

    def test_multi_roi_and_locked_drag_rules(self) -> None:
        from PyQt6.QtCore import QPointF, Qt
        from PyQt6.QtGui import QMouseEvent
        from PyQt6.QtWidgets import QApplication
        from main import UI_STRINGS
        from src.overlay_widget import _OVERLAY_UI_TEXT, LivePreviewWidget

        _app = QApplication.instance() or QApplication([])
        self.assertEqual(_OVERLAY_UI_TEXT["vi"]["exclude_badge"], "SKIP")
        self.assertNotIn("menu_clear_excludes", _OVERLAY_UI_TEXT["vi"])
        self.assertNotIn("menu_clear_excludes", _OVERLAY_UI_TEXT["en"])
        self.assertEqual(UI_STRINGS["vi"]["source_type_monitor"], "Màn hình")
        self.assertEqual(UI_STRINGS["vi"]["source_type_window"], "Cửa sổ")
        self.assertEqual(UI_STRINGS["vi"]["clear_roi"], "Xóa tất cả")
        self.assertEqual(UI_STRINGS["en"]["clear_roi"], "Clear All")

        widget = LivePreviewWidget()
        widget.resize(960, 540)
        widget.set_source_dimensions(1920, 1080)

        def _drag(p1: QPointF, p2: QPointF) -> None:
            press = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                p1,
                p1,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            move = QMouseEvent(
                QMouseEvent.Type.MouseMove,
                p2,
                p2,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            release = QMouseEvent(
                QMouseEvent.Type.MouseButtonRelease,
                p2,
                p2,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            widget.mousePressEvent(press)
            widget.mouseMoveEvent(move)
            widget.mouseReleaseEvent(release)

        # Freehand drag without right-click menu arming must NOT create any ROI
        _drag(QPointF(50, 50), QPointF(250, 150))
        self.assertEqual(widget.get_rois(), [])

        # Full-screen ROI -> enter_draw_region_mode clears full-screen, then allows adding 2 ROIs
        widget.select_full_screen_roi()
        self.assertEqual(len(widget.get_rois()), 1)
        self.assertTrue(widget._is_full_screen_roi())

        widget.enter_draw_region_mode()
        self.assertEqual(widget.get_rois(), [])
        _drag(QPointF(50, 50), QPointF(250, 150))
        self.assertEqual(len(widget.get_rois()), 1)

        # Freehand drag again without arming keeps count at 1
        _drag(QPointF(300, 200), QPointF(500, 320))
        self.assertEqual(len(widget.get_rois()), 1)

        # Arm via menu -> draws second ROI alongside first
        widget.enter_draw_region_mode()
        _drag(QPointF(300, 200), QPointF(500, 320))
        self.assertEqual(len(widget.get_rois()), 2)

        # Selecting full-screen clears all custom ROIs and replaces with 1 full-screen ROI
        widget.select_full_screen_roi()
        self.assertEqual(len(widget.get_rois()), 1)
        self.assertTrue(widget._is_full_screen_roi())

    def test_preset_multi_roi_and_legacy_compat(self) -> None:
        import json
        from main import load_config

        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.json"
            cfg_path.write_text(
                json.dumps(
                    {
                        "region_presets": {
                            "legacy:src": {
                                "roi": [0.1, 0.7, 0.8, 0.2],
                                "exclude_rois": [[0.8, 0.9, 0.15, 0.08]],
                            },
                            "multi:src": {
                                "rois": [[0.1, 0.1, 0.3, 0.2], [0.1, 0.7, 0.8, 0.2]],
                                "exclude_rois": [],
                            },
                        }
                    }
                ),
                encoding="utf-8",
            )
            loaded = load_config(cfg_path)
            presets = loaded["region_presets"]
            self.assertEqual(len(presets["legacy:src"]["rois"]), 1)
            self.assertEqual(len(presets["legacy:src"]["exclude_rois"]), 1)
            self.assertEqual(len(presets["multi:src"]["rois"]), 2)

    def test_paused_region_edit_stays_paused_and_space_shortcut(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QColor, QImage, QKeySequence, QPainter
        from PyQt6.QtWidgets import QApplication, QCheckBox, QComboBox, QPushButton
        from main import MainWindow, UI_STRINGS
        from src.overlay_widget import _OVERLAY_UI_TEXT

        _app = QApplication.instance() or QApplication([])

        for lang in ("vi", "en"):
            self.assertIn("Enter/Space", UI_STRINGS[lang]["start_tooltip"])
            self.assertIn("Enter/Space", UI_STRINGS[lang]["pause_tooltip"])
            self.assertIn("Enter/Space", UI_STRINGS[lang]["banner_source_ready"])
            self.assertIn("Enter/Space", UI_STRINGS[lang]["banner_preset_restored"])
            self.assertIn("Enter/Space", UI_STRINGS[lang]["banner_translation_started"])
            self.assertIn("Enter/Space", UI_STRINGS[lang]["banner_translation_paused"])
            self.assertIn("Enter/Space", _OVERLAY_UI_TEXT[lang]["empty_hint"])
            self.assertIn("Enter/Space", _OVERLAY_UI_TEXT[lang]["standby_hint"])
            self.assertIn("Enter/Space", _OVERLAY_UI_TEXT[lang]["standby_hint_preset"])

        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.json"
            with (
                patch.object(MainWindow, "_start_threads", lambda self: None),
                patch.object(MainWindow, "_populate_sources", lambda self: None),
            ):
                win = MainWindow(config_path=cfg_path)
            try:
                # 1. Shortcut keys & NoFocus on toolbar controls
                self.assertEqual(
                    win._start_return_shortcut.key(), QKeySequence(Qt.Key.Key_Return)
                )
                self.assertEqual(
                    win._start_enter_shortcut.key(), QKeySequence(Qt.Key.Key_Enter)
                )
                self.assertEqual(
                    win._start_space_shortcut.key(), QKeySequence(Qt.Key.Key_Space)
                )
                for deck in (win._top_deck, win._bottom_deck):
                    for ctrl in deck.findChildren((QPushButton, QCheckBox, QComboBox)):
                        self.assertEqual(ctrl.focusPolicy(), Qt.FocusPolicy.NoFocus)

                # Simulate clicking Start -> triggers Space shortcut once -> switches between Start/Pause
                win._current_source = SimpleNamespace(index=0, width=1920, height=1080, name="Mock", label="Mock Monitor")
                win._capture_thread.set_paused(True)
                win.preview_widget.set_source_dimensions(1920, 1080)
                win.preview_widget._frame = object()

                # Paused with frozen frame -> draw_mode must NOT unpause capture
                win._is_translating = False
                win._on_draw_mode_requested()
                self.assertTrue(win._capture_thread.is_paused())
                self.assertFalse(win._is_translating)

                # Adding/editing ROI while paused must NOT auto-start translation
                win.preview_widget.set_rois([(100, 100, 400, 200)], emit_signal=False)
                win._on_rois_changed([(100, 100, 400, 200)])
                self.assertFalse(win._is_translating)
                self.assertTrue(win._capture_thread.is_paused())

                # Clearing ROIs and adding SKIP exclusion while paused seeds full_roi without starting
                win.preview_widget.set_rois([], emit_signal=False)
                win._on_exclude_rois_changed([(10, 10, 80, 40)])
                self.assertFalse(win._is_translating)
                self.assertTrue(win._capture_thread.is_paused())
                self.assertEqual(len(win.preview_widget.get_rois()), 1)

                # Standby with no frame -> draw_mode unpauses capture to grab initial frame
                win.preview_widget._frame = None
                win._on_draw_mode_requested()
                self.assertFalse(win._capture_thread.is_paused())

                # Space/Enter shortcut toggles translation on and back off + shows bottom banner
                win.preview_widget._frame = object()
                win._start_space_shortcut.activated.emit()
                self.assertTrue(win._is_translating)
                self.assertFalse(win._capture_thread.is_paused())
                self.assertEqual(
                    win.preview_widget._bottom_banner_text,
                    UI_STRINGS[win._ui_lang]["banner_translation_started"],
                )
                self.assertEqual(win.preview_widget._bottom_banner_tone, "start")

                # While already translating, ROI/SKIP updates keep translating active
                with patch.object(win, "_start_translation", wraps=win._start_translation) as spy_start:
                    win._on_rois_changed([(50, 50, 300, 150)])
                    win._on_exclude_rois_changed([(0, 0, 40, 40)])
                    self.assertEqual(spy_start.call_count, 2)
                self.assertTrue(win._is_translating)

                win._start_space_shortcut.activated.emit()
                self.assertFalse(win._is_translating)
                self.assertTrue(win._capture_thread.is_paused())
                self.assertEqual(
                    win.preview_widget._bottom_banner_text,
                    UI_STRINGS[win._ui_lang]["banner_translation_paused"],
                )
                self.assertEqual(win.preview_widget._bottom_banner_tone, "pause")

                # Bottom offset & painting check
                win.preview_widget.set_banner_bottom_offset(44)
                self.assertEqual(win.preview_widget._bottom_banner_offset, 44)
                img = QImage(640, 360, QImage.Format.Format_ARGB32)
                img.fill(QColor(0, 0, 0))
                painter = QPainter(img)
                try:
                    win.preview_widget._draw_bottom_banner(painter)
                finally:
                    painter.end()
            finally:
                win.close()

    def test_roi_and_skip_resize_move_and_esc_cancel(self) -> None:
        from PyQt6.QtCore import QEvent, QPointF, Qt
        from PyQt6.QtGui import QKeyEvent, QMouseEvent
        from PyQt6.QtWidgets import QApplication
        from src.overlay_widget import LivePreviewWidget

        _app = QApplication.instance() or QApplication([])
        widget = LivePreviewWidget()
        widget.resize(960, 540)  # scale = 0.5 for 1920x1080
        widget.set_source_dimensions(1920, 1080)

        roi_events: list[list[tuple[int, int, int, int]]] = []
        skip_events: list[list[tuple[int, int, int, int]]] = []
        widget.rois_changed.connect(roi_events.append)
        widget.exclude_rois_changed.connect(skip_events.append)

        def _press(pt: QPointF) -> None:
            widget.mousePressEvent(
                QMouseEvent(
                    QEvent.Type.MouseButtonPress,
                    pt,
                    pt,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
            )

        def _move(pt: QPointF, buttons=Qt.MouseButton.LeftButton) -> None:
            widget.mouseMoveEvent(
                QMouseEvent(
                    QEvent.Type.MouseMove,
                    pt,
                    pt,
                    Qt.MouseButton.NoButton,
                    buttons,
                    Qt.KeyboardModifier.NoModifier,
                )
            )

        def _release(pt: QPointF) -> None:
            widget.mouseReleaseEvent(
                QMouseEvent(
                    QEvent.Type.MouseButtonRelease,
                    pt,
                    pt,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                )
            )

        def _drag(p1: QPointF, p2: QPointF) -> None:
            _press(p1)
            _move(p2)
            _release(p2)

        # Seed 2 ROIs (in widget coords: [50..250, 50..150] and [300..500, 200..300])
        widget.set_rois([(100, 100, 400, 200), (600, 400, 400, 200)], emit_signal=False)
        roi_events.clear()

        # 1. Resize bottom-right corner of ROI #2 (+20px right, +10px down in widget -> +40, +20 src)
        _drag(QPointF(500, 300), QPointF(520, 310))
        self.assertEqual(widget.get_rois()[1], (600, 400, 440, 220))
        self.assertEqual(len(roi_events), 1)

        # 2. Resize left edge of ROI #2 (+20px right in widget -> x+40, w-40)
        _drag(QPointF(300, 250), QPointF(320, 250))
        self.assertEqual(widget.get_rois()[1], (640, 400, 400, 220))
        self.assertEqual(len(roi_events), 2)

        # 3. Move ROI #2 by dragging its interior (+10, -20 widget -> +20, -40 src)
        _drag(QPointF(420, 250), QPointF(430, 230))
        self.assertEqual(widget.get_rois()[1], (660, 360, 400, 220))
        self.assertEqual(len(roi_events), 3)

        # 4. Hovering overlapping SKIP box prioritizes SKIP over ROI and resizes/moves SKIP
        widget.set_exclude_rois([(680, 380, 120, 80)], emit_signal=False)
        skip_events.clear()
        # In widget coords: SKIP is [340..400, 190..230], overlapping ROI #2 [330..530, 180..290]
        _drag(QPointF(400, 210), QPointF(420, 210))  # right edge of SKIP
        self.assertEqual(widget.get_exclude_rois()[0], (680, 380, 160, 80))
        self.assertEqual(len(skip_events), 1)
        self.assertEqual(len(roi_events), 3)  # ROI untouched

        # 5. Pressing Esc mid-drag restores original coordinates without emitting signal
        _press(QPointF(370, 210))
        _move(QPointF(450, 260))
        self.assertNotEqual(widget.get_exclude_rois()[0], (680, 380, 160, 80))
        widget.keyPressEvent(
            QKeyEvent(
                QEvent.Type.KeyPress,
                Qt.Key.Key_Escape,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        self.assertEqual(widget.get_exclude_rois()[0], (680, 380, 160, 80))
        self.assertFalse(widget.is_dragging())
        self.assertEqual(len(skip_events), 1)

        # 6. Fullscreen ROI must NOT be movable or resizable
        widget.select_full_screen_roi()
        roi_events.clear()
        _drag(QPointF(100, 100), QPointF(200, 200))
        self.assertEqual(widget.get_rois(), [(0, 0, 1920, 1080)])
        self.assertEqual(roi_events, [])

    def test_roi_skip_edge_cases_and_shortcuts(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
        from PyQt6.QtGui import QContextMenuEvent, QFocusEvent, QMouseEvent
        from PyQt6.QtWidgets import QApplication, QMenu
        from main import MainWindow
        from src.ocr_engine import TextBlock
        from src.overlay_widget import LivePreviewWidget

        _app = QApplication.instance() or QApplication([])
        widget = LivePreviewWidget()
        widget.resize(960, 540)  # scale = 0.5 for 1920x1080
        widget.set_source_dimensions(1920, 1080)

        def _press(pt: QPointF) -> None:
            widget.mousePressEvent(
                QMouseEvent(
                    QEvent.Type.MouseButtonPress,
                    pt,
                    pt,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
            )

        def _move(pt: QPointF) -> None:
            widget.mouseMoveEvent(
                QMouseEvent(
                    QEvent.Type.MouseMove,
                    pt,
                    pt,
                    Qt.MouseButton.NoButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier,
                )
            )

        def _release(pt: QPointF) -> None:
            widget.mouseReleaseEvent(
                QMouseEvent(
                    QEvent.Type.MouseButtonRelease,
                    pt,
                    pt,
                    Qt.MouseButton.LeftButton,
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                )
            )

        # 5. Small SKIP box (40x40 -> 20x20 on widget): center is "move", BR is "resize_br"
        widget.set_exclude_rois([(200, 200, 40, 40)], emit_signal=False)  # widget [100..120, 100..120]
        self.assertEqual(widget._hit_test_single_rect(QPointF(110, 110), (200, 200, 40, 40)), "move")
        self.assertEqual(widget._hit_test_single_rect(QPointF(120, 120), (200, 200, 40, 40)), "resize_br")

        # 4. Custom ROI dragged to full edges (0, 0, 1920, 1080) must NOT lock into Fullscreen ROI
        widget.clear_exclude_rois(emit_signal=False)
        widget.set_rois([(100, 100, 400, 200)], emit_signal=False)  # widget [50..250, 50..150]
        _press(QPointF(50, 50))
        _move(QPointF(0, 0))
        _release(QPointF(0, 0))
        _press(QPointF(250, 150))
        _move(QPointF(960, 540))
        _release(QPointF(960, 540))
        self.assertEqual(widget.get_rois(), [(0, 0, 1920, 1080)])
        self.assertFalse(widget._is_full_screen_roi())
        # Still resizable back down
        _press(QPointF(960, 540))
        _move(QPointF(500, 300))
        _release(QPointF(500, 300))
        self.assertEqual(widget.get_rois(), [(0, 0, 1000, 600)])

        # 3. Double-click in fullscreen: ignore over ROI/SKIP, emit only on empty space
        fs_calls: list[bool] = []
        widget.fullscreen_toggle_requested.connect(lambda: fs_calls.append(True))
        widget.set_fullscreen_state(True)
        widget.mouseDoubleClickEvent(
            QMouseEvent(
                QEvent.Type.MouseButtonDblClick,
                QPointF(200, 200),
                QPointF(200, 200),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        self.assertEqual(fs_calls, [])
        widget.mouseDoubleClickEvent(
            QMouseEvent(
                QEvent.Type.MouseButtonDblClick,
                QPointF(700, 400),
                QPointF(700, 400),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
        )
        self.assertEqual(len(fs_calls), 1)
        widget.set_fullscreen_state(False)

        # 2 & 6. While dragging: contextMenuEvent blocked, set_overlay_blocks ignored,
        # focusOutEvent cancels & restores, and set_rois resets dragging state
        old_block = TextBlock(x=20, y=20, w=100, h=30, text="old")
        new_block = TextBlock(x=20, y=20, w=100, h=30, text="new")
        widget.set_overlay_blocks([old_block])
        _press(QPointF(200, 200))
        _move(QPointF(240, 220))
        self.assertTrue(widget.is_dragging())

        with patch.object(QMenu, "exec") as mock_menu_exec:
            widget.contextMenuEvent(
                QContextMenuEvent(
                    QContextMenuEvent.Reason.Mouse,
                    QPoint(240, 220),
                    QPoint(240, 220),
                )
            )
            mock_menu_exec.assert_not_called()

        widget.set_overlay_blocks([new_block])
        self.assertEqual(widget._blocks, [old_block])

        widget.focusOutEvent(QFocusEvent(QEvent.Type.FocusOut))
        self.assertFalse(widget.is_dragging())
        self.assertEqual(widget.get_rois(), [(0, 0, 1000, 600)])
        self.assertEqual(widget._blocks, [old_block])

        # 7. External set_rois / set_exclude_rois while dragging resets dragging & hover state
        _press(QPointF(200, 200))
        _move(QPointF(230, 210))
        self.assertTrue(widget.is_dragging())
        widget.set_rois([(100, 100, 300, 150)], emit_signal=False)
        self.assertFalse(widget.is_dragging())
        self.assertIsNone(widget._hover_target)
        self.assertEqual(widget._hover_index, -1)

        _press(QPointF(100, 100))
        _move(QPointF(120, 110))
        self.assertTrue(widget.is_dragging())
        widget.set_exclude_rois([(120, 120, 60, 40)], emit_signal=False)
        self.assertFalse(widget.is_dragging())
        self.assertIsNone(widget._hover_target)
        self.assertEqual(widget._hover_index, -1)

        # 1 & 2 (MainWindow integration): Esc cancels interaction before exiting fullscreen,
        # and Start/Fullscreen/Overlay shortcuts are blocked while dragging
        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.json"
            fake_monitor = SimpleNamespace(
                index=0,
                name="Display 1",
                left=0,
                top=0,
                width=1920,
                height=1080,
                is_primary=True,
                scale_factor=1.0,
            )
            with (
                patch("main.list_monitors", return_value=[fake_monitor]),
                patch("main.list_windows", return_value=[]),
                patch.object(MainWindow, "_start_threads", return_value=None),
            ):
                win = MainWindow(config_path=cfg_path)
            try:
                win.preview_widget.resize(960, 540)
                win.preview_widget.set_source_dimensions(1920, 1080)
                win.preview_widget.set_rois([(100, 100, 400, 200)], emit_signal=False)

                with (
                    patch.object(win, "isFullScreen", return_value=True),
                    patch.object(win, "_exit_fullscreen") as mock_exit_fs,
                    patch.object(win, "_on_toggle_translation") as mock_toggle_run,
                    patch.object(win, "_toggle_fullscreen") as mock_toggle_fs,
                    patch.object(win, "_on_toggle_overlay") as mock_toggle_ov,
                ):
                    win.preview_widget.mousePressEvent(
                        QMouseEvent(
                            QEvent.Type.MouseButtonPress,
                            QPointF(150, 100),
                            QPointF(150, 100),
                            Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier,
                        )
                    )
                    win.preview_widget.mouseMoveEvent(
                        QMouseEvent(
                            QEvent.Type.MouseMove,
                            QPointF(180, 120),
                            QPointF(180, 120),
                            Qt.MouseButton.NoButton,
                            Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier,
                        )
                    )
                    self.assertTrue(win.preview_widget.is_dragging())

                    win._on_enter_shortcut()
                    win._on_fullscreen_shortcut()
                    win._on_overlay_shortcut()
                    mock_toggle_run.assert_not_called()
                    mock_toggle_fs.assert_not_called()
                    mock_toggle_ov.assert_not_called()

                    # First Esc cancels drag and does NOT exit fullscreen
                    win._on_escape_shortcut()
                    self.assertFalse(win.preview_widget.is_dragging())
                    self.assertEqual(win.preview_widget.get_rois(), [(100, 100, 400, 200)])
                    mock_exit_fs.assert_not_called()

                    # Esc during draw mode exits draw mode and does NOT exit fullscreen
                    win.preview_widget.enter_draw_region_mode()
                    self.assertTrue(win.preview_widget._force_draw_mode)
                    win._on_escape_shortcut()
                    self.assertFalse(win.preview_widget._force_draw_mode)
                    mock_exit_fs.assert_not_called()

                    # Next Esc with no active interaction exits fullscreen
                    win._on_escape_shortcut()
                    mock_exit_fs.assert_called_once()
            finally:
                win.close()

    def test_story_scan_scheduler_and_debounce_helpers(self) -> None:
        from src.translator import (
            decide_ocr_scan,
            is_major_dialogue_change,
            should_confirm_dialogue,
        )

        # 1. Scheduler: initial scan always triggers
        self.assertTrue(
            decide_ocr_scan(
                has_anchor=False,
                frame_changed_from_anchor=False,
                since_last_ocr=0.0,
                has_pending=False,
                empty_streak=0,
                has_active_text=False,
                retry_due=False,
            )
        )

        # 2. Steady active text throttles rapid cutscene motion, but still triggers heartbeat
        self.assertFalse(
            decide_ocr_scan(
                has_anchor=True,
                frame_changed_from_anchor=True,
                since_last_ocr=0.20,
                has_pending=False,
                empty_streak=0,
                has_active_text=True,
                retry_due=False,
            )
        )
        self.assertTrue(
            decide_ocr_scan(
                has_anchor=True,
                frame_changed_from_anchor=True,
                since_last_ocr=0.29,
                has_pending=False,
                empty_streak=0,
                has_active_text=True,
                retry_due=False,
            )
        )
        self.assertTrue(
            decide_ocr_scan(
                has_anchor=True,
                frame_changed_from_anchor=False,
                since_last_ocr=0.41,
                has_pending=False,
                empty_streak=0,
                has_active_text=True,
                retry_due=False,
            )
        )

        # 3. Pending confirm / empty_streak==1 / retry_due force fast scan even on still frame
        for kwargs in (
            {"has_pending": True, "empty_streak": 0, "retry_due": False},
            {"has_pending": False, "empty_streak": 1, "retry_due": False},
            {"has_pending": False, "empty_streak": 0, "retry_due": True},
        ):
            self.assertTrue(
                decide_ocr_scan(
                    has_anchor=True,
                    frame_changed_from_anchor=False,
                    since_last_ocr=0.13,
                    has_active_text=True,
                    **kwargs,
                )
            )

        # 4. Idle empty state scans quickly on change AND periodically on still frame
        self.assertTrue(
            decide_ocr_scan(
                has_anchor=True,
                frame_changed_from_anchor=True,
                since_last_ocr=0.13,
                has_pending=False,
                empty_streak=2,
                has_active_text=False,
                retry_due=False,
            )
        )
        self.assertTrue(
            decide_ocr_scan(
                has_anchor=True,
                frame_changed_from_anchor=False,
                since_last_ocr=0.31,
                has_pending=False,
                empty_streak=2,
                has_active_text=False,
                retry_due=False,
            )
        )

        # 5. Bounded debounce: punctuation confirms immediately; growing text confirms at max_pending
        self.assertTrue(should_confirm_dialogue("Look out!", "", 0.0))
        self.assertFalse(should_confirm_dialogue("The resonator is", "", 0.0))
        self.assertTrue(
            should_confirm_dialogue("The resonator is", "The resonator is", 0.12)
        )
        self.assertTrue(
            should_confirm_dialogue(
                "The resonator is waking up", "The resonator is", 0.30, max_pending_seconds=0.28
            )
        )

        # 6. Major dialogue change distinguishes typewriter growth vs new sentence
        self.assertFalse(is_major_dialogue_change("Where are we going", "Where are"))
        self.assertTrue(
            is_major_dialogue_change(
                "The Tacet Field is collapsing", "Where are we going?"
            )
        )

    def test_story_worker_clears_stale_and_resumes_from_empty(self) -> None:
        import time
        from types import SimpleNamespace
        import numpy as np
        from PyQt6.QtWidgets import QApplication
        from src.ocr_engine import TextBlock
        from src.translator import TranslationWorker

        _app = QApplication.instance() or QApplication([])

        # Static blank BGR image proves heartbeat still drives OCR even with zero pixel diff!
        static_frame = np.zeros((180, 640, 3), dtype=np.uint8)
        state = {"text": "First dialogue without period"}

        class _FakeOCR:
            def initialize(self) -> None:
                return None

            def detect_and_group(self, *_args, **_kwargs):
                txt = state["text"]
                if not txt:
                    return []
                return [TextBlock(x=40, y=100, w=320, h=28, text=txt, line_height=28.0)]

        class _FakeTranslator:
            def glossary_version_hash(self, *_args, **_kwargs) -> str:
                return "test"

            def set_translate_character_names(self, _enabled: bool) -> None:
                return None

            def lookup_many_cached(self, texts, **_kwargs):
                return [None for _ in texts], False

            def translate_many(self, texts, **_kwargs):
                time.sleep(0.06)
                return [f"VI:{t}" for t in texts]

        emitted: list[list[str]] = []

        worker = TranslationWorker(
            ocr_engine=_FakeOCR(),  # type: ignore[arg-type]
            translator=_FakeTranslator(),  # type: ignore[arg-type]
            interval_seconds=0.04,
            frame_provider=lambda _src, _bbox: static_frame,
            fast_interval=0.06,
            idle_heartbeat=0.08,
            steady_min_interval=0.06,
            steady_heartbeat=0.09,
            max_pending_seconds=0.14,
        )
        worker.overlay_updated.connect(
            lambda blocks: emitted.append([b.translated_text for b in blocks])
        )
        fake_src = SimpleNamespace(width=640, height=180)
        worker.set_source(fake_src)  # type: ignore[arg-type]
        worker.set_rois([(0, 0, 640, 180)])
        worker.set_active(True)
        worker.start()

        def _wait_until(pred, timeout: float = 2.0) -> bool:
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                _app.processEvents()
                if pred():
                    return True
                time.sleep(0.02)
            return False

        try:
            # 1. Punctuation-free first line confirms and translates
            self.assertTrue(
                _wait_until(lambda: ["VI:First dialogue without period"] in emitted),
                f"Expected first line translation, got {emitted}",
            )

            # 2. Switching to a totally different line clears stale overlay BEFORE new HTTP finishes
            emitted.clear()
            state["text"] = "Completely new cutscene line."
            self.assertTrue(
                _wait_until(lambda: ["VI:Completely new cutscene line."] in emitted),
                f"Expected second line translation, got {emitted}",
            )
            self.assertEqual(emitted[0], [], f"Expected immediate clear before new translation, got {emitted}")

            # 3. Text disappears on STILL frame -> clears overlay reliably (no stale stuck box)
            emitted.clear()
            state["text"] = ""
            self.assertTrue(
                _wait_until(lambda: [] in emitted),
                f"Expected overlay clear when text disappears on still frame, got {emitted}",
            )

            # 4. New text appears after empty period on STILL frame -> resumes immediately via heartbeat
            emitted.clear()
            state["text"] = "Resumed seamlessly!"
            self.assertTrue(
                _wait_until(lambda: ["VI:Resumed seamlessly!"] in emitted),
                f"Expected immediate resume after empty period, got {emitted}",
            )
        finally:
            worker.stop()

    def test_story_worker_cancels_stale_http_and_backoff_skips_ocr(self) -> None:
        import threading
        import time
        from types import SimpleNamespace
        import numpy as np
        from PyQt6.QtWidgets import QApplication
        from src.ocr_engine import TextBlock
        from src.translator import TranslationNetworkError, TranslationWorker

        _app = QApplication.instance() or QApplication([])
        static_frame = np.zeros((180, 640, 3), dtype=np.uint8)
        state = {"text": "Line A old.", "ocr_calls": 0, "fail_once": False}
        line_a_started = threading.Event()
        release_line_a = threading.Event()

        class _FakeOCR:
            def initialize(self) -> None:
                return None

            def detect_and_group(self, *_args, **_kwargs):
                state["ocr_calls"] += 1
                txt = state["text"]
                return (
                    [TextBlock(x=40, y=100, w=320, h=28, text=txt, line_height=28.0)]
                    if txt
                    else []
                )

        class _FakeTranslator:
            def glossary_version_hash(self, *_args, **_kwargs) -> str:
                return "test"

            def set_translate_character_names(self, _enabled: bool) -> None:
                return None

            def lookup_many_cached(self, texts, **_kwargs):
                return [None for _ in texts], False

            def translate_many(self, texts, **_kwargs):
                if texts and "Line A" in texts[0]:
                    line_a_started.set()
                    release_line_a.wait(timeout=1.5)
                if state["fail_once"]:
                    state["fail_once"] = False
                    raise TranslationNetworkError("simulated")
                return [f"VI:{t}" for t in texts]

        emitted: list[list[str]] = []
        statuses: list[tuple[str, str]] = []
        worker = TranslationWorker(
            ocr_engine=_FakeOCR(),  # type: ignore[arg-type]
            translator=_FakeTranslator(),  # type: ignore[arg-type]
            interval_seconds=0.04,
            frame_provider=lambda _src, _bbox: static_frame,
            fast_interval=0.06,
            idle_heartbeat=0.08,
            steady_min_interval=0.06,
            steady_heartbeat=0.09,
            max_pending_seconds=0.14,
        )
        worker.overlay_updated.connect(
            lambda blocks: emitted.append([b.translated_text for b in blocks])
        )
        worker.status_changed.connect(lambda c, k: statuses.append((c, k)))
        worker.set_source(SimpleNamespace(width=640, height=180))  # type: ignore[arg-type]
        worker.set_rois([(0, 0, 640, 180)])
        worker.set_active(True)
        worker.start()

        def _wait_until(pred, timeout: float = 2.5) -> bool:
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                _app.processEvents()
                if pred():
                    return True
                time.sleep(0.02)
            return False

        try:
            # 1. Start slow HTTP for Line A, switch to pending Line B before A returns
            self.assertTrue(line_a_started.wait(timeout=2.0))
            state["text"] = "Line B new without dot"
            self.assertTrue(_wait_until(lambda: [] in emitted), f"Expected stale clear, got {emitted}")
            release_line_a.set()

            self.assertTrue(
                _wait_until(
                    lambda: ["VI:Line B new without dot"] in emitted
                    and bool(statuses)
                    and statuses[-1] == ("active", "active")
                ),
                f"Expected Line B active, emitted={emitted}, statuses={statuses}",
            )
            self.assertNotIn(["VI:Line A old."], emitted)

            # 2. Network error triggers backoff: skips OCR loops until retry_after, then recovers
            emitted.clear()
            statuses.clear()
            state["fail_once"] = True
            state["text"] = "Line C network retry."
            self.assertTrue(
                _wait_until(lambda: ("network_error", "error") in statuses),
                f"Expected network_error, got {statuses}",
            )
            calls_at_err = state["ocr_calls"]
            time.sleep(0.24)
            _app.processEvents()
            self.assertLessEqual(state["ocr_calls"] - calls_at_err, 1)

            self.assertTrue(
                _wait_until(
                    lambda: ["VI:Line C network retry."] in emitted
                    and bool(statuses)
                    and statuses[-1] == ("active", "active")
                ),
                f"Expected recovery for Line C, emitted={emitted}, statuses={statuses}",
            )
        finally:
            release_line_a.set()
            worker.stop()

    def test_monitor_mode_enables_capture_exclusion(self) -> None:
        from unittest.mock import patch
        from PyQt6.QtWidgets import QApplication
        from main import MainWindow
        from src.capture import MonitorInfo, WindowInfo

        _app = QApplication.instance() or QApplication([])
        mon = MonitorInfo(index=1, left=0, top=0, width=1920, height=1080, is_primary=True, label="Monitor 1")
        wnd = WindowInfo(hwnd=12345, title="Game", width=1920, height=1080, label="Game", process_name="game.exe")

        calls: list[bool] = []

        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.json"
            with (
                patch("main.list_monitors", return_value=[mon]),
                patch("main.list_windows", return_value=[wnd]),
                patch.object(MainWindow, "_start_threads", return_value=None),
                patch(
                    "main._set_window_capture_exclusion",
                    side_effect=lambda _hwnd, excl: calls.append(bool(excl)) or True,
                ),
            ):
                win = MainWindow(config_path=cfg_path)
                try:
                    calls.clear()
                    win._apply_source(mon)
                    self.assertTrue(calls and calls[-1] is True)

                    calls.clear()
                    win._start_translation()
                    self.assertTrue(calls and calls[-1] is True)

                    calls.clear()
                    win._apply_source(wnd)
                    self.assertTrue(calls and calls[-1] is False)

                    calls.clear()
                    win._apply_source(None)
                    self.assertTrue(calls and calls[-1] is False)
                finally:
                    win.close()

    def test_window_process_name_and_preset_key(self) -> None:
        from PyQt6.QtWidgets import QApplication, QWidget
        from main import MainWindow
        from src.capture import WindowInfo, _get_window_process_name

        _app = QApplication.instance() or QApplication([])
        widget = QWidget()
        widget.resize(64, 64)
        widget.show()
        try:
            proc_name = _get_window_process_name(int(widget.winId()))
            self.assertTrue(proc_name.lower().endswith(".exe"))
            self.assertEqual(_get_window_process_name(0), "")
        finally:
            widget.close()

        yt_wnd = WindowInfo(
            hwnd=123,
            title="Cutscene - YouTube",
            width=1920,
            height=1080,
            label="Cutscene - YouTube",
            process_name="chrome.exe",
        )
        self.assertEqual(
            MainWindow._preset_key_for_source(yt_wnd),
            "window:chrome.exe:youtube",
        )

    def test_save_config_atomic_and_paused_clear_reload(self) -> None:
        from unittest.mock import patch
        from PyQt6.QtGui import QImage
        from PyQt6.QtWidgets import QApplication
        from main import MainWindow, load_config, save_config
        from src.capture import MonitorInfo

        _app = QApplication.instance() or QApplication([])
        mon = MonitorInfo(
            index=1,
            left=0,
            top=0,
            width=1920,
            height=1080,
            is_primary=True,
            label="Monitor 1",
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.json"
            save_config({"ui_lang": "vi", "font_size": 24}, config_path=cfg_path)
            self.assertTrue(cfg_path.is_file())
            self.assertEqual(list(Path(tmp_dir).glob("*.tmp")), [])
            loaded = load_config(config_path=cfg_path)
            self.assertEqual(loaded["ui_lang"], "vi")
            self.assertEqual(loaded["font_size"], 24)

            with (
                patch("main.list_monitors", return_value=[mon]),
                patch("main.list_windows", return_value=[]),
                patch.object(MainWindow, "_start_threads", return_value=None),
            ):
                win = MainWindow(config_path=cfg_path)
                try:
                    win.preview_widget.update_frame(
                        QImage(320, 240, QImage.Format.Format_RGB888),
                        1920,
                        1080,
                    )
                    win._apply_source(mon)
                    win._region_presets["monitor:1"] = {
                        "rois": [[0.1, 0.7, 0.8, 0.2]],
                        "roi": [0.1, 0.7, 0.8, 0.2],
                        "exclude_rois": [],
                    }
                    win._capture_thread.set_paused(False)
                    win._on_quicksave_reload()
                    self.assertTrue(win._capture_thread.is_paused())

                    win._capture_thread.set_paused(False)
                    win._on_clear_roi()
                    self.assertTrue(win._capture_thread.is_paused())
                finally:
                    win.close()

    def test_fuzzy_cache_blocks_negation_flip(self) -> None:
        service = TranslatorService(persist_cache=False, fuzzy_threshold=0.90)
        try:
            pos = (
                "You should activate the resonance beacon inside the ancient ruins right now."
            )
            neg = (
                "You should not activate the resonance beacon inside the ancient ruins right now."
            )
            service._store_cache_entries("en", "vi", [(pos, "Ban nen kich hoat.")], "off")
            self.assertEqual(
                service._lookup_unlocked("en", "vi", pos, "off"),
                "Ban nen kich hoat.",
            )
            self.assertIsNone(service._lookup_unlocked("en", "vi", neg, "off"))
        finally:
            service.close()

    def test_split_batch_response_and_provider_429_failover(self) -> None:
        from unittest.mock import patch
        from src.translator import _BATCH_SEP, _ProviderRateLimitError, _split_batch_response

        self.assertEqual(
            _split_batch_response(f"Dong mot{_BATCH_SEP}Dong hai", 2, ["One", "Two"]),
            ["Dong mot", "Dong hai"],
        )
        self.assertIsNone(_split_batch_response("Chi co mot dong", 2, ["One", "Two"]))
        self.assertIsNone(
            _split_batch_response("A ||| B", 2, ["Value A ||| B", "Second"])
        )

        service = TranslatorService(persist_cache=False, min_request_interval=0.0)
        called_providers: list[str] = []

        def fake_invoke(provider: str, texts: list[str], _src: str, _tgt: str) -> list[str]:
            called_providers.append(provider)
            if provider == "clients5":
                raise _ProviderRateLimitError("429")
            return [f"[{provider}] {t}" for t in texts]

        with patch.object(service, "_invoke_provider_batch", side_effect=fake_invoke):
            res = service._translate_remote_batch(["Hello"], "en", "vi")

        self.assertEqual(res, ["[google_at] Hello"])
        self.assertEqual(called_providers, ["clients5", "google_at"])

        with patch.object(service._session, "close", wraps=service._session.close) as close_spy:
            service.close()
        close_spy.assert_called_once()

    def test_stale_frame_and_overlay_dropped_after_source_switch_or_pause(self) -> None:
        from unittest.mock import patch
        from PyQt6.QtGui import QImage
        from PyQt6.QtWidgets import QApplication
        from main import MainWindow
        from src.capture import MonitorInfo, WindowInfo
        from src.ocr_engine import TextBlock

        _app = QApplication.instance() or QApplication([])
        mon = MonitorInfo(
            index=1,
            left=0,
            top=0,
            width=2560,
            height=1440,
            is_primary=True,
            label="Monitor 1",
        )
        wnd = WindowInfo(
            hwnd=222,
            title="Game Window",
            width=1280,
            height=720,
            label="Game Window",
            process_name="game.exe",
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.json"
            with (
                patch("main.list_monitors", return_value=[mon]),
                patch("main.list_windows", return_value=[wnd]),
                patch.object(MainWindow, "_start_threads", return_value=None),
            ):
                win = MainWindow(config_path=cfg_path)
                try:
                    win._apply_source(wnd)
                    win.preview_widget.set_rois([(100, 500, 800, 140)], emit_signal=False)
                    stale_gen = win._capture_thread.source_gen() - 1
                    win._capture_thread.set_paused(False)
                    # Stale frame from previous source generation must not overwrite or rescale ROI.
                    win._on_frame_ready(
                        QImage(256, 144, QImage.Format.Format_RGB32),
                        2560,
                        1440,
                        stale_gen,
                    )
                    self.assertEqual((win.preview_widget._src_w, win.preview_widget._src_h), (1280, 720))
                    self.assertEqual(win.preview_widget.get_rois(), [(100, 500, 800, 140)])

                    # Paused window also drops late frames from active generation.
                    cur_gen = win._capture_thread.source_gen()
                    win._capture_thread.set_paused(True)
                    win._on_frame_ready(
                        QImage(256, 144, QImage.Format.Format_RGB32),
                        2560,
                        1440,
                        cur_gen,
                    )
                    self.assertIsNone(win.preview_widget._frame)

                    # Late overlay_updated when paused/stopped must be ignored.
                    win._set_translating_state(False)
                    win._on_overlay_updated(
                        [TextBlock(x=100, y=500, w=200, h=40, text="Hi", translated_text="Xin chao")]
                    )
                    self.assertEqual(win.preview_widget._blocks, [])
                finally:
                    win.close()

    def test_glossary_sync_reports_failure_when_save_fails(self) -> None:
        from unittest.mock import patch
        from src.selftest import _build_selftest_glossary_workbook

        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            snap_path = root / "glossaries" / "wuthering_waves.dat"
            xlsx_path = root / "test.xlsx"
            _build_selftest_glossary_workbook(xlsx_path)

            gm = GlossaryManager(snapshot_path=snap_path, enabled=True)
            ok_res = gm.sync_from_local(xlsx_path)
            self.assertTrue(ok_res.ok)
            before_count = gm.info()["concept_count"]

            empty_res = gm.sync_from_local("")
            self.assertFalse(empty_res.ok)
            self.assertEqual(gm.info()["concept_count"], before_count)

            # A valid .xlsx with no enabled glossary rows must NOT wipe the existing .dat file.
            import openpyxl

            before_bytes = snap_path.read_bytes()
            empty_xlsx = root / "empty_notes.xlsx"
            wb_empty = openpyxl.Workbook()
            ws_empty = wb_empty.active
            ws_empty.title = "Notes"
            ws_empty.append(["Random sheet without glossary headers"])
            wb_empty.save(str(empty_xlsx))
            wb_empty.close()
            blank_res = gm.sync_from_local(empty_xlsx)
            self.assertFalse(blank_res.ok)
            self.assertEqual(gm.info()["concept_count"], before_count)
            self.assertEqual(snap_path.read_bytes(), before_bytes)

            # Trailing notes sheet with non-empty D5 must NOT override global_mode="han_vi".
            mode_xlsx = root / "mode_with_notes.xlsx"
            _build_selftest_glossary_workbook(mode_xlsx, global_mode_label="Ép toàn bộ Hán–Việt")
            wb_mode = openpyxl.load_workbook(str(mode_xlsx))
            ws_notes = wb_mode.create_sheet("Changelog")
            ws_notes.cell(row=5, column=4, value="Updated notes")
            wb_mode.save(str(mode_xlsx))
            wb_mode.close()
            mode_res = gm.sync_from_local(mode_xlsx)
            self.assertTrue(mode_res.ok)
            self.assertEqual(gm.info()["global_mode"], "han_vi")

            with patch.object(gm, "save_snapshot", return_value=None):
                fail_res = gm.sync_from_local(xlsx_path)
            self.assertFalse(fail_res.ok)
            self.assertEqual(gm.info()["global_mode"], "han_vi")

    def test_esc_restores_fullscreen_roi_and_pauses_idle_capture(self) -> None:
        from unittest.mock import patch
        from PyQt6.QtCore import QEvent, QPointF, Qt
        from PyQt6.QtGui import QFocusEvent, QMouseEvent
        from PyQt6.QtWidgets import QApplication
        from main import MainWindow
        from src.capture import MonitorInfo

        _app = QApplication.instance() or QApplication([])
        mon = MonitorInfo(
            index=1,
            left=0,
            top=0,
            width=1920,
            height=1080,
            is_primary=True,
            label="Monitor 1",
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.json"
            with (
                patch("main.list_monitors", return_value=[mon]),
                patch("main.list_windows", return_value=[]),
                patch.object(MainWindow, "_start_threads", return_value=None),
            ):
                win = MainWindow(config_path=cfg_path)
                try:
                    win._source_mode = "monitor"
                    win._apply_source(mon)
                    win.preview_widget.select_full_screen_roi()
                    self.assertTrue(win.preview_widget._is_full_screen_roi())

                    win.preview_widget.enter_draw_region_mode()
                    self.assertFalse(win._capture_thread.is_paused())
                    self.assertEqual(win.preview_widget.get_rois(), [])

                    win._on_escape_shortcut()
                    self.assertTrue(win._capture_thread.is_paused())
                    self.assertTrue(win.preview_widget._is_full_screen_roi())
                    self.assertEqual(win.preview_widget.get_rois(), [(0, 0, 1920, 1080)])

                    # Tiny accidental click (< 10px) exits draw mode and pauses idle capture.
                    win.preview_widget.enter_draw_region_mode()
                    self.assertFalse(win._capture_thread.is_paused())
                    press = QMouseEvent(
                        QEvent.Type.MouseButtonPress,
                        QPointF(100, 100),
                        QPointF(100, 100),
                        Qt.MouseButton.LeftButton,
                        Qt.MouseButton.LeftButton,
                        Qt.KeyboardModifier.NoModifier,
                    )
                    release = QMouseEvent(
                        QEvent.Type.MouseButtonRelease,
                        QPointF(102, 102),
                        QPointF(102, 102),
                        Qt.MouseButton.LeftButton,
                        Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier,
                    )
                    win.preview_widget.mousePressEvent(press)
                    win.preview_widget.mouseReleaseEvent(release)
                    self.assertTrue(win._capture_thread.is_paused())
                    self.assertTrue(win.preview_widget._is_full_screen_roi())

                    # Alt+Tab / focusOutEvent during drag exits draw mode and pauses idle capture.
                    win.preview_widget.enter_draw_region_mode()
                    self.assertFalse(win._capture_thread.is_paused())
                    win.preview_widget.mousePressEvent(press)
                    win.preview_widget.focusOutEvent(
                        QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.ActiveWindowFocusReason)
                    )
                    self.assertTrue(win._capture_thread.is_paused())
                    self.assertTrue(win.preview_widget._is_full_screen_roi())
                finally:
                    win.close()

    def test_fuzzy_cache_cjk_negation_and_reset_redispatch(self) -> None:
        import time
        from unittest.mock import patch
        import numpy as np
        from PyQt6.QtWidgets import QApplication
        from src.capture import MonitorInfo
        from src.ocr_engine import TextBlock
        from src.translator import TranslationWorker, _BatchMismatchError

        # CJK negation flip must not hit fuzzy cache.
        svc = TranslatorService(persist_cache=False, fuzzy_threshold=0.90)
        try:
            pos_cjk = "我非常喜欢这个世界上的每一个人。"
            neg_cjk = "我非常不喜欢这个世界上的每一个人。"
            svc._store_cache_entries("zh-CN", "vi", [(pos_cjk, "Toi rat thich.")], "off")
            self.assertIsNone(svc._lookup_unlocked("zh-CN", "vi", neg_cjk, "off"))

            # Batch of 8 items with _BatchMismatchError falls back sequentially (<= 20).
            calls: list[int] = []

            def fake_invoke(_provider: str, texts: list[str], _s: str, _t: str) -> list[str]:
                calls.append(len(texts))
                if len(texts) > 1:
                    raise _BatchMismatchError("lost separator")
                return [f"VI:{texts[0]}"]

            with patch.object(svc, "_invoke_provider_batch", side_effect=fake_invoke):
                items = [f"Line {i}" for i in range(8)]
                out = svc._translate_remote_batch(items, "en", "vi")
            self.assertEqual(out, [f"VI:Line {i}" for i in range(8)])
            self.assertEqual(calls[0], 8)
            self.assertEqual(calls[1:], [1] * 8)
        finally:
            svc.close()

        # Worker reset with identical config_sig must clear last_dispatched_text and re-emit overlay.
        _app = QApplication.instance() or QApplication([])

        class _FakeOCR:
            def initialize(self) -> None:
                pass

            def detect_and_group(self, *_args, **_kwargs):
                return [TextBlock(x=10, y=10, w=120, h=30, text="Same line.")]

        svc_worker = TranslatorService(persist_cache=False)
        svc_worker._store_cache_entries("en", "vi", [("Same line.", "Cung mot dong.")], "off")
        mon = MonitorInfo(1, 0, 0, 320, 180, True, "Mon 1")
        worker = TranslationWorker(
            ocr_engine=_FakeOCR(),
            translator=svc_worker,
            interval_seconds=0.04,
            frame_provider=lambda _s, _b: np.full((60, 160, 3), 255, dtype=np.uint8),
        )
        emitted: list[list[str]] = []
        worker.overlay_updated.connect(lambda blks: emitted.append([b.translated_text for b in blks]))
        worker.set_source(mon)
        worker.set_rois([(0, 0, 160, 60)])
        worker.set_languages("en", "vi")
        worker.start()

        def _wait_for(pred, timeout=2.5):
            deadline = time.perf_counter() + timeout
            while time.perf_counter() < deadline:
                _app.processEvents()
                if pred():
                    return True
                time.sleep(0.02)
            return False

        try:
            worker.set_active(True)
            self.assertTrue(_wait_for(lambda: ["Cung mot dong."] in emitted))

            # Pause, reload identical ROI (same config_sig), then restart -> must re-emit overlay.
            emitted.clear()
            worker.set_active(False)
            worker.set_rois([(0, 0, 160, 60)])
            worker.set_active(True)
            self.assertTrue(_wait_for(lambda: ["Cung mot dong."] in emitted))
        finally:
            worker.stop()
            svc_worker.close()


if __name__ == "__main__":
    unittest.main()
