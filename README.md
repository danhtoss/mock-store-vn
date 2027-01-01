# MockStore VN — Siêu thị giả lập 1.000 sản phẩm

Web bán hàng giả lập độc lập phục vụ demo & kiểm thử cho hệ thống **PriceTracker VN** (`https://github.com/danhtoss/price-tracker-vn`).

## Tính năng
- **1.000 sản phẩm** (5 danh mục × 4 hãng × 5 mẫu × 2 cấu hình × 5 cửa hàng: TechZone, MegaMart, DigiStore, SmartBuy, VNShop) kèm ảnh vector SVG nội bộ.
- **Quản trị Flash Sale (`/admin`)**:
  - Giảm giá từng sản phẩm (`-15%`, `-30%`) kèm **số lượng suất sale** & **thời gian (phút)** đếm ngược trực tiếp.
  - Mô phỏng lượt mua (`+1 bán`, tự khôi phục giá gốc khi hết suất hoặc hết giờ).
  - **Sale ngẫu nhiên hàng loạt** nhiều sản phẩm chỉ bằng 1 nút bấm, bộ lọc **Đang Sale** và nút **Khôi phục tất cả**.
- **REST API** (tự sinh URL tuyệt đối theo domain đang chạy):
  - `GET /api/products`
  - `GET /api/products/<id>`
  - `GET /api/products/changes?since=<ISO>`

## Chạy local
```bash
pip install -r requirements.txt
python mock_store/app.py
```
Mở `http://127.0.0.1:5001` (cửa hàng) và `http://127.0.0.1:5001/admin` (quản trị sale).

## Biến môi trường tùy chọn (Vercel)
- `DATABASE_URL` / `POSTGRES_URL`: chuỗi kết nối Neon Postgres dùng chung để đồng bộ trạng thái Flash Sale giữa mọi worker Vercel.
- `MOCK_ADMIN_USERNAME` / `MOCK_ADMIN_PASSWORD`: tài khoản & mật khẩu chủ shop để truy cập `/admin` (mặc định `admin` / đổi mật khẩu trên Vercel).
- `MOCK_SECRET_KEY`: khóa ký session Flask cho trang quản trị `/admin`.
- `MAIN_APP_URL`: link trang PriceTracker VN (mặc định `https://price-tracker-vn-seven.vercel.app`).
