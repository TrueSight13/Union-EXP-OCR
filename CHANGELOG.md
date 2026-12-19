# Lịch sử Thay đổi — Union EXP OCR

Mọi thay đổi đáng chú ý của dự án được ghi nhận tại đây.

## [Unreleased]

## [1.0.5] - 2026-12-19
- **Đồng bộ bộ lọc từ điển (`src/glossary.py`, `update_glossary.bat`, `build_exe.bat`):**
  - Bỏ 2 luồng cập nhật cũ (tải Google Drive / `source_url.txt` / cờ `--sync` và tự quét file trong thư mục gốc), chỉ giữ một luồng ngoại tuyến nhận đường dẫn file bảng tính cục bộ truyền trực tiếp mỗi lần cập nhật.
  - Cập nhật bộ lọc mã hóa `glossaries/wuthering_waves.dat` lên **461 khái niệm / 543 biến thể** (`130 character`, `331 general`, hash `f51c9dc7e1ee`).
- **Sửa lỗi vẽ vùng & dọn vệ sinh (`src/overlay_widget.py`, `main.py`, `scripts/check_hygiene.py`, `src/translator.py`):**
  - Bổ sung tín hiệu `draw_mode_ended` để luôn tạm dừng luồng chụp khi hủy hoặc kết thúc thao tác vẽ vùng không hợp lệ lúc chưa dịch, đồng thời gỡ bỏ import `QBrush` dư thừa và tham số `source_lang` không còn dùng.
  - Siết chặt `scripts/check_hygiene.py` (bỏ ngoại lệ dummy Drive ID để chặn mọi URL Google Drive/Sheets xuất hiện trong mã nguồn).

## [1.0.4] - 2026-12-15
- **Sửa lỗi ổn định & đồng bộ luồng (`translator.py`, `main.py`, `overlay_widget.py`, `capture.py`, `glossary.py`):**
  - Xóa `last_dispatched_text` vô điều kiện khi reset luồng dịch để bản dịch hiển thị lại ngay sau khi nạp mốc `Q` hoặc đổi cửa sổ có cùng tọa độ ROI.
  - Gắn mã thế hệ nguồn (`source_gen`) cho `frame_ready` và lọc `overlay_updated` theo trạng thái đang dịch để chặn khung hình/hộp dịch cũ lọt vào sau khi đổi nguồn, đổi độ phân giải hoặc tạm dừng.
  - Khai báo đầy đủ `argtypes`/`restype` 64-bit cho các Win32 API (`SetWindowDisplayAffinity`, `DwmSetWindowAttribute`, `GetMonitorInfoW`, `EnumDisplayMonitors`).
  - Trả về `ok=False` kèm thông báo lỗi khi `sync_from_drive()` / `sync_from_local()` ghi file `.dat` thất bại; khôi phục ROI toàn màn hình và tạm dừng capture khi nhấn `Esc` hủy vẽ vùng ở trạng thái chờ.
- **Kiểm tra, hiệu năng & gọn hóa:**
  - Nâng giới hạn fallback tách batch dịch lên `20` dòng (tránh `Connection Error` giả khi dịch toàn màn hình nhiều dòng), chặn đảo nghĩa phủ định CJK/Hàn trong fuzzy cache, bỏ qua 1 lượt OCR thừa khi chờ backoff mạng và bỏ scale/copy 1:1 ở chế độ Toàn màn hình.
  - Mở rộng `scripts/check_hygiene.py` quét thêm `README.md`, `*.bat` và khớp `APP_VER` trong `build_exe.bat`; loại bỏ mã kiểm tra `dist\` lặp lại, `_ocr_busy_lock` và các wrapper dư thừa, đồng thời bổ sung unit test cho các ca mới vá.

## [1.0.3] - 2026-12-14
- **Sửa lỗi đúng đắn & ổn định (`capture.py`, `main.py`, `translator.py`):**
  - Khôi phục hàm `_get_window_process_name()` trong `src/capture.py` (gỡ 3 định nghĩa trùng lặp bị lỗi cú pháp) giúp nhận diện đúng tên file `.exe` của cửa sổ đích cho preset theo ứng dụng (`window:<proc>:<title>`).
  - Ghi `config.json` an toàn theo cơ chế nguyên tử (`.tmp` + `os.replace()`) tránh hỏng file cấu hình khi mất điện/tắt app đột ngột.
  - Giữ đúng trạng thái **Tạm dừng** khi nhấn **Xóa ROI** hoặc nạp lại **Quicksave (`Q`)** mà không tự bật quét ngoài ý muốn.
  - Chặn khớp nhầm bản dịch khi đổi từ phủ định (`not`, `never`, `no`, `n't`, `without`...) hoặc lệch độ dài quá `3` ký tự trong bộ nhớ đệm fuzzy cache.
  - Siết chặt tách kết quả batch dịch (`_split_batch_response`) bằng dấu phân cách và chỉ số từng dòng, fallback dịch đơn khi câu gốc chứa `|||` hoặc trả thiếu dòng, đồng thời xoay vòng provider khi gặp HTTP `429` / rate limit.
- **Gọn hóa, kiến trúc & hiệu năng:**
  - Gỡ bỏ hoàn toàn phụ thuộc `deep-translator` (cùng `beautifulsoup4`/`soupsieve`) và các phương thức/tùy chọn dư thừa không còn dùng (`protect_keywords`, `ignore_keywords`, dead aliases/properties); gộp dùng chung `is_rect_excluded` từ `src/ocr_engine.py`.
  - Tách quy trình `--self-test` từ `main.py` sang `src/selftest.py`.
  - Đóng `requests.Session` khi dừng `TranslatorService.close()` và truyền `memoryview` trước khi thu nhỏ khung hình BGRA trong `grab_window_bgra_ex()`.

## [1.0.2] - 2026-12-13
- Sửa lỗi chụp trùng chính cửa sổ ứng dụng (màn hình đen hoặc ảnh đóng băng vừa tạm dừng) khi chọn chế độ **Monitor** trên cùng màn hình và bấm `F` toàn màn hình rồi `Start`, bằng cách tự động bật `WDA_EXCLUDEFROMCAPTURE` trên Windows 10/11 khi ở chế độ `Monitor`.

## [1.0.1] - 2026-12-13
- **Tối ưu hiệu năng chụp màn hình (`src/capture.py`):** Chuyển sang `mss.MSS()` (bỏ cảnh báo deprecated), loại bỏ bước sao chép thừa `bytes(raw.bgra)` và bổ sung nghỉ tối thiểu `4ms` chống quá tải 100% CPU ở độ phân giải 2K@60fps.
- **Tối ưu hiệu năng lớp phủ AR (`src/overlay_widget.py`):** Bổ sung bộ đệm theo thời gian cho nền mờ Gaussian Blur (`_blurred_ts`) để tránh làm mờ lại trên mọi khung hình 60fps; dọn bỏ signal và biến không còn sử dụng.
- **Sửa lỗi đồng bộ luồng dịch (`src/translator.py`):** Thay biến đếm thủ công bằng `is_http_busy()` chính xác hơn, hủy ngay tác vụ HTTP cũ khi xóa hộp dịch câu cũ để tránh hiện đè bản dịch cũ, bỏ qua OCR dư thừa khi đang chờ backoff lỗi mạng và bổ sung unit test xác nhận.
- **Cập nhật theo dõi Git:** Bật lại theo dõi `glossaries/wuthering_waves.dat` trong `.gitignore` và đồng bộ tài liệu `README.md`.

## [1.0.0] - 2026-12-13
- Phát hành khởi đầu **Union EXP OCR v1.0.0** với cấu trúc dự án gọn gàng (`main.py`, `src/`, `assets/`, `glossaries/`, `scripts/`, `tests/`).
- **Chụp màn hình & Cửa sổ:** Hỗ trợ chọn nguồn `Window` hoặc `Monitor`, tự động xử lý DPI Windows, phát hiện cửa sổ chạy quyền Admin, tùy chỉnh độ phân giải và FPS (`60`/`45`/`30`/`15 FPS`).
- **Luồng quét Adaptive Story / Cutscene Scan Engine & Dịch thời gian thực:**
  - Neo mốc ảnh lần OCR gần nhất (`anchor_gray`, hết mù fade-in/typewriter) kết hợp nhịp quét định kỳ thích ứng (`120–280ms`), không mất đà khởi động lại sau đoạn trống và tiết kiệm CPU trên nền cutscene động.
  - Chốt câu thông minh có trần chờ tối đa `280ms`, xóa ngay hộp dịch câu cũ khi đổi sang câu thoại mới hẳn hoặc khi chữ biến mất, rút gọn thời gian phục hồi khi mạng/dịch chập chờn (backoff tối đa `3.5s`, cooldown nguồn dịch `20s`).
  - RapidOCR (ONNX Runtime) 1-pass `DET(960)` + batched `REC` ở độ phân giải gốc, làm sạch văn bản bảo toàn thuật ngữ, cache dịch 2 tầng (LRU RAM + SQLite `cache/translation_cache.db`), hỗ trợ 6 ngôn ngữ nguồn (`auto`, `en`, `zh-CN`, `zh-TW`, `ja`, `ko`) và 6 ngôn ngữ đích (`vi`, `en`, `zh-CN`, `zh-TW`, `ja`, `ko`).
- **Bộ lọc thuật ngữ mã hóa EN ➔ VI (`glossaries/wuthering_waves.dat`):** Định dạng mã hóa `LTG1` (`schema_version = 3`), **416 khái niệm / 488 biến thể** (`129 character`, `287 general`), phân tách rõ trạng thái công tắc **Character Name** (`:char0` / `:char1`), ưu tiên khớp dài nhất trước (`CS > CI`).
- **Giao diện OBS-Style Dark Slate & AR Overlay:**
  - Song ngữ giao diện `EN` / `VI` (mặc định `EN`), cỡ chữ giao diện `+2px` (`14px`), kích thước cửa sổ tối thiểu `960 × 540`.
  - Hỗ trợ chọn **nhiều vùng dịch (Multi-ROI)** và **vùng không dịch (SKIP)** từ menu chuột phải; kéo trực tiếp 4 góc (`10×10`, viền trắng mảnh) + 4 cạnh (`9×9`) để chỉnh kích thước và kéo thân khung để di chuyển (tự thích ứng khung nhỏ), khóa kéo vùng trống để tránh vẽ nhầm, ưu tiên `Esc` hủy vẽ/kéo trước khi thoát toàn màn hình, tạm ẩn lớp dịch AR trong lúc kéo chỉnh, lưu mốc preset nhanh `Q` theo từng nguồn.
  - Lớp dịch AR hỗ trợ **Gaussian Blur** (mặc định) và **Nền đen**, bật sẵn **Bold**, tùy chỉnh cỡ chữ (`Auto` / `12–40 px`) và độ mờ (`0–100%`).
  - Điều khiển tiện lợi: phím tắt `Enter`/`Space` Bắt đầu/Tạm dừng kèm thông báo phía dưới khung Preview, giữ nguyên Tạm dừng khi chỉnh vùng, phím `S` ẩn/hiện lớp dịch, chế độ toàn màn hình (`F`/`F11`, thoát `Esc` hoặc nhấp đúp vùng trống) với thanh công cụ nổi ở mép trên/dưới.
- **Kiểm chứng & Đóng gói tự động:** Cổng kiểm tra nhanh `scripts/check_hygiene.py`, bộ unit test `tests/test_core_workflow.py`, chế độ `--self-test`, và pipeline đóng gói `build_exe.bat` 5 bước.
