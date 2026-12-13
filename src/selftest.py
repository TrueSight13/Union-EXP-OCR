"""Automated end-to-end self-test suite invoked via `main.py --self-test`."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import tempfile
import traceback

import cv2
import numpy as np

from src.capture import list_monitors
from src.glossary import (
    GlossaryManager,
    decrypt_glossary_bytes,
    encrypt_glossary_payload,
    load_glossary_snapshot_file,
)
from src.ocr_engine import OCREngine, _clean_ocr_text
from src.overlay_widget import _OVERLAY_UI_TEXT
from src.translator import SOURCE_LANGUAGES, TARGET_LANGUAGES, TranslatorService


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


def run_self_test(log_path: str) -> int:
    """Verify bundled resources, OCR, SQLite cache, EN->VI .dat glossary, and integration."""
    try:
        import main as app_main

        assert app_main.APP_DISPLAY_NAME == "Union EXP OCR" and bool(
            re.fullmatch(r"\d+\.\d+\.\d+", app_main.APP_VERSION)
        ), app_main.APP_VERSION
        assert "(F/F11)" in app_main.UI_STRINGS["vi"]["fullscreen_tooltip"]
        assert "(F/F11)" in app_main.UI_STRINGS["en"]["fullscreen_tooltip"]
        assert "(F / F11)" not in str(app_main.UI_STRINGS)
        assert "(F / F11)" not in str(_OVERLAY_UI_TEXT)
        assert _OVERLAY_UI_TEXT["vi"]["menu_exit_fullscreen"] == "Thoát toàn màn hình (Esc)"
        assert _OVERLAY_UI_TEXT["en"]["menu_exit_fullscreen"] == "Exit Fullscreen (Esc)"
        png_file = Path(app_main.resource_path("assets/Union.PNG"))
        ico_file = Path(app_main.resource_path("assets/app_icon.ico"))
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

            assert [c for _l, c in SOURCE_LANGUAGES] == ["auto", "en", "zh-CN", "zh-TW", "ja", "ko"]
            assert [c for _l, c in TARGET_LANGUAGES] == ["vi", "en", "zh-CN", "zh-TW", "ja", "ko"]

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

            _, scare_map = static_gm.protect_text("she was scared near a td with pistols and rectifier.")
            assert len(scare_map) == 0, scare_map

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

                gsvc.set_translate_character_names(True)
                out_on, hit_on = gsvc.translate(test_line, "auto", "vi")
                assert hit_on is False and len(recorded_payloads) == 2, (out_on, hit_on)
                assert "Terminal" not in recorded_payloads[-1] and "Scar" not in recorded_payloads[-1]

                out_on2, hit_on2 = gsvc.translate(test_line, "auto", "vi")
                assert hit_on2 is True and out_on2 == out_on and len(recorded_payloads) == 2

                cjk_line = "これは Scar のテストです"
                _, cjk_hit = gsvc.translate(cjk_line, "auto", "vi")
                assert cjk_hit is False and "Scar" in recorded_payloads[-1]
            finally:
                gsvc.close()

            prot_terms = static_gm.all_terms()
            assert _clean_ocr_text("ArrogantStudent", prot_terms) == "Arrogant Student"
            assert _clean_ocr_text("life.Tell me,our dear audience", prot_terms) == "life. Tell me, our dear audience"
            assert _clean_ocr_text("thisfascinating?", prot_terms) == "this fascinating?"
            assert _clean_ocr_text("Shorekeeper Lord Arbiter", prot_terms) == "Shorekeeper Lord Arbiter"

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
