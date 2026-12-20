# Đấu Thầu Spy (Phase 1)

Ứng dụng desktop chạy local (`127.0.0.1`) bằng Python + FastAPI + SQLite để quản lý từ khóa theo dõi thông tin đấu thầu từ:

- `taisancong.vn` — quét tự động trực tiếp qua RSS công khai (Bán đấu giá, Đấu thầu, Niêm yết giá)
- `muasamcong.mof.gov.vn` — mở nhanh trang tìm kiếm trên trình duyệt thật + Import CSV/Excel (do cổng áp dụng Google reCAPTCHA)
- `dauthau.info` — mở nhanh trang tìm kiếm theo từ khóa + Import CSV/Excel (do cổng áp dụng Cloudflare Challenge Managed)

## Cách chạy nhanh

Click đúp file `start-app.bat` hoặc chạy bằng lệnh:

```powershell
uv run dauthau-spy
```

Ứng dụng sẽ tự động khởi động server local trên `127.0.0.1` và mở cửa sổ Edge/Chrome ở chế độ `--app` (giao diện desktop).

Để chạy server không tự mở trình duyệt:

```powershell
uv run dauthau-spy --no-browser
```

## Kiểm thử

```powershell
uv run ruff check dauthau_spy tests
uv run pytest -v
```
