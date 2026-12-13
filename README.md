# Union EXP OCR

[Tiếng Việt](#tiếng-việt) | [English](#english)

---

## Tiếng Việt

**Union EXP OCR** là ứng dụng desktop Windows (PyQt6) giúp chụp màn hình / cửa sổ và dịch phụ đề, hội thoại cốt truyện, cutscene, phim theo thời gian thực với lớp phủ AR trực quan theo phong cách OBS.

### Tính năng chính
- **Chụp linh hoạt (`Window` / `Monitor`):** Tự động xử lý DPI Windows, phát hiện cửa sổ chạy quyền Admin, tùy chỉnh độ phân giải và FPS (`60` / `45` / `30` / `15 FPS`).
- **Luồng quét thích ứng cho Cốt truyện & Cutscene (*Adaptive Story Scan Engine*):**
  - Neo mốc ảnh lần OCR gần nhất (`anchor_gray`) kết hợp nhịp quét định kỳ thích ứng (`120–280ms`), bắt chữ liên tục cả khi phụ đề *fade-in* hoặc gõ từng chữ (*typewriter*).
  - Chốt dịch thông minh có trần chờ tối đa `280ms`, tự xóa ngay hộp dịch câu cũ khi chuyển sang câu thoại mới hẳn hoặc khi chữ biến mất.
  - Phục hồi nhanh khi mạng/dịch chập chờn.
- **Lớp phủ dịch AR & Điều khiển Multi-ROI / SKIP:**
  - Vẽ nhiều vùng dịch (**ROI**, khung xanh) và vùng loại trừ (**SKIP**, khung đỏ) từ menu chuột phải; kéo trực tiếp 4 góc + 4 cạnh để đổi kích thước hoặc kéo thân khung để di chuyển; khóa kéo vùng trống để tránh vẽ nhầm (`Esc` để hủy).
  - Hỗ trợ nền mờ **Gaussian Blur** (mặc định) và **Nền đen**, chỉnh cỡ chữ (`Auto` / `12–40 px`), in đậm **Bold**, độ mờ (`0–100%`), lưu mốc preset nhanh `Q` theo từng nguồn.
  - Toàn màn hình (`F` / `F11`, thoát `Esc` hoặc nhấp đúp vùng trống) với thanh công cụ nổi ở mép trên/dưới; phím `Enter`/`Space` Bắt đầu/Tạm dừng; phím `S` Ẩn/Hiện lớp dịch.
- **Dịch đa ngôn ngữ & Bộ lọc thuật ngữ mã hóa:**
  - Hỗ trợ 6 ngôn ngữ nguồn (`auto`, `en`, `zh-CN`, `zh-TW`, `ja`, `ko`) và 6 ngôn ngữ đích (`vi`, `en`, `zh-CN`, `zh-TW`, `ja`, `ko`).
  - Cache 2 tầng (LRU RAM + SQLite cục bộ) cho tốc độ tra cứu tức thì.
  - Hỗ trợ bộ lọc thuật ngữ EN ➔ VI mã hóa tùy chọn (`glossaries/wuthering_waves.dat`, không đính kèm trong repo công khai) kèm công tắc **Character Name** (tách cache riêng cho 2 trạng thái).
- **Giao diện song ngữ `EN` / `VI`** (mặc định `EN`).

### Công nghệ sử dụng
- Python 3.12, PyQt6, `mss`, OpenCV, NumPy, `rapidocr-onnxruntime`, `deep-translator`, SQLite, PyInstaller.

### Cấu trúc thư mục
```text
├── main.py                  # Điểm khởi chạy & cửa sổ chính PyQt6
├── src/                     # Các module lõi (capture, ocr_engine, translator, glossary, overlay_widget)
├── assets/                  # Biểu tượng ứng dụng
├── glossaries/              # Thư mục đặt bộ lọc thuật ngữ mã hóa (.dat, tùy chọn — không đẩy lên Git)
├── scripts/                 # Công cụ kiểm tra vệ sinh mã nguồn
├── tests/                   # Bộ kiểm thử đơn vị
├── build_exe.bat            # Đóng gói .exe Windows 5 bước (PyInstaller)
└── requirements.txt         # Thư viện Python
```

### Cài đặt & Chạy từ mã nguồn (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

### Kiểm thử & Đóng gói `.exe`
```powershell
# Kiểm tra nhanh + Unit test
.\.venv\Scripts\python.exe scripts\check_hygiene.py; .\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Tự kiểm tra toàn hệ thống
.\.venv\Scripts\python.exe main.py --self-test "$env:TEMP\union_exp_ocr_selftest.log"

# Đóng gói bản Windows .exe (tạo thư mục trong dist\)
.\build_exe.bat --no-pause
```

---

## English

**Union EXP OCR** is a Windows desktop application (PyQt6) for real-time screen/window OCR and AR subtitle translation, tailored for story dialogues, cutscenes, and movies in an OBS-style dark interface.

### Key Features
- **Flexible Capture (`Window` / `Monitor`):** Windows DPI awareness, elevated-window detection, configurable stream resolution and FPS (`60` / `45` / `30` / `15 FPS`).
- **Adaptive Story / Cutscene Scan Engine:**
  - Anchor-based frame diffing (`anchor_gray`) paired with adaptive periodic OCR (`120–280ms`) to catch fade-in and typewriter subtitles without drift blindness.
  - Bounded confirmation debounce (max `280ms`), instant stale-overlay clearing on scene/line switches, and fast network-error recovery.
- **AR Overlay & Interactive Multi-ROI / SKIP:**
  - Define multiple translation regions (**ROI**, green) and exclusion zones (**SKIP**, red) via right-click menu; resize via 4 corners + 4 edges and drag to move; freehand empty-area drag is locked to prevent accidental boxes (`Esc` to cancel).
  - **Gaussian Blur** (default) or **Black** background box, adjustable font size (`Auto` / `12–40 px`), **Bold**, opacity (`0–100%`), and per-source Quicksave presets (`Q`).
  - Fullscreen mode (`F` / `F11`, exit via `Esc` or empty-area double-click) with edge-hover floating decks; `Enter`/`Space` to Start/Pause; `S` to toggle overlay visibility.
- **Multilingual Translation & Encrypted Glossary:**
  - 6 source languages (`auto`, `en`, `zh-CN`, `zh-TW`, `ja`, `ko`) and 6 target languages (`vi`, `en`, `zh-CN`, `zh-TW`, `ja`, `ko`).
  - Two-tier cache (in-memory LRU + local SQLite) for instant repeat lookups.
  - Optional encrypted EN ➔ VI glossary (`glossaries/wuthering_waves.dat`, excluded from the public repo) with **Character Name** toggle and isolated cache keys.
- **Bilingual UI (`EN` / `VI`)** (defaults to `EN`).

### Tech Stack
- Python 3.12, PyQt6, `mss`, OpenCV, NumPy, `rapidocr-onnxruntime`, `deep-translator`, SQLite, PyInstaller.

### Setup & Run from Source (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

### Test & Build `.exe`
```powershell
# Hygiene check + Unit tests
.\.venv\Scripts\python.exe scripts\check_hygiene.py; .\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Self-test
.\.venv\Scripts\python.exe main.py --self-test "$env:TEMP\union_exp_ocr_selftest.log"

# Build Windows .exe (output under dist\)
.\build_exe.bat --no-pause
```

## License
Distributed under the [MIT License](LICENSE).
