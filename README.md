# FraudScope · Phân tích giao dịch IEEE-CIS

Đồ án trực quan hóa dữ liệu giao dịch cho hai vai trò. Người quản lý rủi ro theo dõi tỷ lệ và giá trị giao dịch gian lận theo thời gian. Chuyên viên điều tra xem phân phối số tiền, mức thiếu dữ liệu, phân khúc giao dịch và một số bản ghi mẫu.

## Mở dashboard trên máy

Từ thư mục gốc, chạy `python -m http.server 8000 --directory VERCEL/fraud-dashboard-vercel`, rồi mở [localhost:8000](http://localhost:8000/). Bản chạy cục bộ đọc tệp JSON tổng hợp đã lưu trong repo.

## Theo dõi luồng dữ liệu

1. [Các notebook](notebooks/) ghi lại quá trình khám phá dữ liệu và chuẩn bị thành phần biểu đồ.
2. [Script tổng hợp](VERCEL/fraud-dashboard-vercel/scripts/build_data.py) chuyển dữ liệu Parquet thành [dashboard.json](VERCEL/fraud-dashboard-vercel/data/dashboard.json).
3. [Thư mục ứng dụng](VERCEL/fraud-dashboard-vercel/) chứa giao diện và các hàm API dùng khi triển khai trên Vercel. Xem [hướng dẫn ứng dụng](VERCEL/fraud-dashboard-vercel/README.md) để tạo lại tệp dữ liệu và triển khai.
