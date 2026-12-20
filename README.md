# Đấu Thầu Spy — muasamcong.mof.gov.vn

Ứng dụng desktop chạy local (`127.0.0.1`) bằng Python + FastAPI + SQLite + Chrome/Edge Extension nội bộ để quản lý từ khóa, lọc và tổng hợp thông tin đấu thầu (`TBMT`, `KHLCNT`) từ **muasamcong.mof.gov.vn**.

## 1. Khởi chạy ứng dụng desktop

Click đúp file `start-app.bat` hoặc chạy:

```powershell
uv run dauthau-spy
```

Ứng dụng sẽ chạy tại `http://127.0.0.1:8765` và tự mở cửa sổ Edge/Chrome ở chế độ `--app`.

## 2. Cài Chrome / Edge Extension nội bộ (đồng bộ 1 cú bấm)

1. Mở `edge://extensions` (hoặc `chrome://extensions`).
2. Bật **Developer mode** (Chế độ dành cho nhà phát triển).
3. Bấm **Load unpacked** (Tải tiện ích đã giải nén) và chọn thư mục `extension/` trong repo này.
4. Mở `muasamcong.mof.gov.vn`, tìm kiếm TBMT / KHLCNT như bình thường, sau đó bấm icon **Đấu Thầu Spy** → **Đồng bộ trang này** để gửi danh sách đang hiển thị về app local tự lọc từ khóa & chống trùng lặp.

## 3. Kiểm thử

```powershell
uv run ruff check dauthau_spy tests
uv run pytest -v
```
