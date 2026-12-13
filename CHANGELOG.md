# Lịch sử Thay đổi — Union EXP OCR

Mọi thay đổi đáng chú ý của dự án được ghi nhận tại đây.

## [Unreleased]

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
