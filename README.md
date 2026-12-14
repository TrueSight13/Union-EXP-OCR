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
  - Bộ lọc thuật ngữ EN ➔ VI mã hóa (`glossaries/wuthering_waves.dat`) kèm công tắc **Character Name** (tách cache riêng cho 2 trạng thái).
- **Giao diện song ngữ `EN` / `VI`** (mặc định `EN`).

---

### Cài đặt & Chạy từ mã nguồn (Windows PowerShell)

> **Gợi ý:** Bạn có thể tải bản `.exe` dựng sẵn tại [Releases](https://github.com/TrueSight13/Union-EXP-OCR/releases). Tuy nhiên, nếu Windows 11 báo chặn **Smart App Control** hoặc **SmartScreen** (do bản `.exe` chưa có chữ ký số thương mại), hãy dùng cách chạy trực tiếp từ mã nguồn dưới đây — chạy qua **Python 3.12 chính chủ**, an toàn và không cần tắt bảo mật Windows.

#### Bước 1 — Cài Python 3.12
- Mở **Microsoft Store** trên Windows, tìm và cài **Python 3.12** *(khuyên dùng để không gặp cảnh báo tải file)*.
- Hoặc tải bộ cài từ [python.org](https://www.python.org/downloads/windows/) và nhớ tích ô **Add python.exe to PATH** lúc cài.

#### Bước 2 — Tải mã nguồn
- Bấm nút **Code ➔ Download ZIP** trên GitHub rồi giải nén ra một thư mục (ví dụ `D:\Union-EXP-OCR`), hoặc chạy `git clone https://github.com/TrueSight13/Union-EXP-OCR.git`.

#### Bước 3 — Tạo môi trường ảo & cài thư viện (chỉ làm 1 lần đầu)
- Mở thư mục vừa giải nén ➔ chuột phải vào khoảng trống ➔ chọn **Open in Terminal** (PowerShell) và chạy:
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

#### Bước 4 — Mở ứng dụng (chọn 1 trong 2 cách)

**Cách A — Chạy trực tiếp bằng lệnh PowerShell:**
```powershell
# Mở thẳng cửa sổ ứng dụng (không hiện khung đen terminal)
.\.venv\Scripts\pythonw.exe main.py

# Hoặc mở kèm cửa sổ terminal để xem log khi cần
.\.venv\Scripts\python.exe main.py
```

**Cách B — Tạo Shortcut bấm đúp ngoài Desktop (giống file `.exe`, không cần gõ lệnh mỗi lần):**
1. Chuột phải ngoài **Desktop** ➔ **New** ➔ **Shortcut**.
2. Ở ô **Location**, nhập *(thay `D:\Union-EXP-OCR` bằng thư mục thực tế của bạn)*:
   ```text
   "D:\Union-EXP-OCR\.venv\Scripts\pythonw.exe" "D:\Union-EXP-OCR\main.py"
   ```
3. Đặt tên **`Union EXP OCR`** ➔ bấm **Finish**.
4. Chuột phải vào Shortcut vừa tạo ➔ **Properties**:
   - Ô **Start in**: nhập `"D:\Union-EXP-OCR"`
   - Bấm **Change Icon...** ➔ chọn `D:\Union-EXP-OCR\assets\app_icon.ico` ➔ **OK**.

> **Lưu ý:** Cách chạy từ mã nguồn (gồm cả Shortcut ngoài Desktop) vẫn cần giữ **Python 3.12** đã cài trên máy; không gỡ Python sau khi tạo Shortcut.

---

### Công nghệ sử dụng
- Python 3.12, PyQt6, `mss`, OpenCV, NumPy, `rapidocr-onnxruntime`, `requests`, SQLite, PyInstaller.

### Cấu trúc thư mục
```text
├── main.py                  # Điểm khởi chạy & cửa sổ chính PyQt6
├── src/                     # Các module lõi (capture, ocr_engine, translator, glossary, overlay_widget, selftest)
├── assets/                  # Biểu tượng ứng dụng
├── glossaries/              # Bộ lọc thuật ngữ mã hóa (.dat)
├── scripts/                 # Công cụ kiểm tra vệ sinh mã nguồn
├── tests/                   # Bộ kiểm thử đơn vị
├── build_exe.bat            # Đóng gói .exe Windows 5 bước (PyInstaller)
└── requirements.txt         # Thư viện Python
```

### Kiểm thử (Dành cho lập trình viên)
```powershell
# Kiểm tra nhanh vệ sinh mã nguồn + Unit test
.\.venv\Scripts\python.exe scripts\check_hygiene.py; .\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Tự kiểm tra toàn hệ thống
.\.venv\Scripts\python.exe main.py --self-test "$env:TEMP\union_exp_ocr_selftest.log"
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
  - Bundled encrypted EN ➔ VI glossary (`glossaries/wuthering_waves.dat`) with **Character Name** toggle and isolated cache keys.
- **Bilingual UI (`EN` / `VI`)** (defaults to `EN`).

---

### Setup & Run from Source (Windows PowerShell)

> **Tip:** Prebuilt `.exe` packages are available on [Releases](https://github.com/TrueSight13/Union-EXP-OCR/releases). However, if Windows 11 blocks the prebuilt `.exe` with **Smart App Control** or **SmartScreen** (because it is unsigned), run the app directly from source below using the official signed **Python 3.12** runtime—no need to disable Windows security.

#### Step 1 — Install Python 3.12
- Install **Python 3.12** from the **Microsoft Store** *(recommended, zero download prompts)*.
- Or download from [python.org](https://www.python.org/downloads/windows/) with **Add python.exe to PATH** checked.

#### Step 2 — Download Source Code
- Click **Code ➔ Download ZIP** on GitHub and extract it to a folder (e.g., `D:\Union-EXP-OCR`), or run `git clone https://github.com/TrueSight13/Union-EXP-OCR.git`.

#### Step 3 — Create Virtual Environment & Install Dependencies (first time only)
- Open the extracted folder ➔ right-click an empty area ➔ select **Open in Terminal** (PowerShell) and run:
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

#### Step 4 — Launch the App (choose Option A or B)

**Option A — Run via PowerShell:**
```powershell
# Launch directly without a console window
.\.venv\Scripts\pythonw.exe main.py

# Or launch with a console window to view logs
.\.venv\Scripts\python.exe main.py
```

**Option B — Create a Desktop Shortcut (double-click like an `.exe`):**
1. Right-click your **Desktop** ➔ **New** ➔ **Shortcut**.
2. Set **Location** to *(replace `D:\Union-EXP-OCR` with your actual folder path)*:
   ```text
   "D:\Union-EXP-OCR\.venv\Scripts\pythonw.exe" "D:\Union-EXP-OCR\main.py"
   ```
3. Name it **`Union EXP OCR`** ➔ click **Finish**.
4. Right-click the new shortcut ➔ **Properties**:
   - Set **Start in** to `"D:\Union-EXP-OCR"`
   - Click **Change Icon...** ➔ browse to `D:\Union-EXP-OCR\assets\app_icon.ico` ➔ **OK**.

> **Note:** Running from source (including the Desktop Shortcut) still requires **Python 3.12** to remain installed on your machine.

---

### Tech Stack
- Python 3.12, PyQt6, `mss`, OpenCV, NumPy, `rapidocr-onnxruntime`, `requests`, SQLite, PyInstaller.

### Project Structure
```text
├── main.py                  # PyQt6 entry point & main window
├── src/                     # Core modules (capture, ocr_engine, translator, glossary, overlay_widget, selftest)
├── assets/                  # Application icons
├── glossaries/              # Encrypted glossary (.dat)
├── scripts/                 # Source hygiene checks
├── tests/                   # Unit tests
├── build_exe.bat            # 5-step Windows .exe packager (PyInstaller)
└── requirements.txt         # Python dependencies
```

### Testing (Developers)
```powershell
# Hygiene check + Unit tests
.\.venv\Scripts\python.exe scripts\check_hygiene.py; .\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Full self-test
.\.venv\Scripts\python.exe main.py --self-test "$env:TEMP\union_exp_ocr_selftest.log"
```

## License
Distributed under the [MIT License](LICENSE).
