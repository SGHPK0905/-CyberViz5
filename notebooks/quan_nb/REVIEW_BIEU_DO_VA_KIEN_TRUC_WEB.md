# Review biểu đồ, User Stories và kiến trúc web

## Kết luận lựa chọn

**Dùng `GIAI_DOAN_4_Phuong_Hiu.ipynb` làm notebook phân tích chính.** Notebook này bao quát dữ liệu sạch, EDA, missing, biến thiên, chuỗi thời gian và các khoảng tin cậy. `remake.ipynb` nên dùng như nguồn tham khảo cho hai chi tiết: biểu đồ cột chu kỳ 7 ngày tương đối và cách ghi chú trung thực rằng dải ±1,96 SD phần dư không phải khoảng tin cậy.

Không nên chọn nguyên vẹn một notebook rồi đưa toàn bộ biểu đồ lên dashboard. Dashboard cần chia theo quyết định của từng vai trò; các biểu đồ kiểm tra phương pháp và EDA đầy đủ tiếp tục nằm trong notebook/báo cáo.

## Hai User Stories đã chuẩn hóa

### User Story 01 — Quản lý rủi ro

> Là Quản lý rủi ro, tôi muốn theo dõi tỷ lệ, số lượng và giá trị giao dịch gian lận theo thời gian và phân khúc để ưu tiên nguồn lực kiểm soát.

Biểu đồ cần có:

- KPI tổng giao dịch, số fraud, tỷ lệ fraud và giá trị giao dịch có nhãn fraud.
- Xu hướng tỷ lệ gian lận theo tuần tương đối, kèm Wilson CI 95% và mức nền.
- Chu kỳ 7 ngày tương đối để nhận diện nhịp lặp; chỉ ghi 0–6.
- So sánh ProductCD × trạng thái identity, kèm `n` và Wilson CI.

### User Story 02 — Chuyên viên điều tra gian lận

> Là Chuyên viên điều tra gian lận, tôi muốn lọc và so sánh giao dịch theo số tiền, sản phẩm, identity/device và dữ liệu thiếu để ưu tiên hồ sơ cần kiểm tra.

Biểu đồ/giao diện cần có:

- Phân phối số tiền trên trục log, chuẩn hóa riêng trong mỗi lớp fraud/legitimate.
- Tỷ lệ fraud theo khoảng số tiền, kèm mẫu số và Wilson CI.
- So sánh tỷ lệ fraud giữa nhóm thiếu/có dữ liệu theo từng biến.
- Bảng ProductCD × DeviceType, chỉ hiện nhóm đủ mẫu.
- Bảng giao dịch hồi cứu có bộ lọc và tìm kiếm TransactionID.

## Đánh giá `GIAI_DOAN_4_Phuong_Hiu.ipynb`

| Biểu đồ/phần | Phù hợp vai trò | Đánh giá | Cần sửa |
|---|---|---|---|
| LOESS theo ngày tương đối | Quản lý | Phù hợp theo dõi xu hướng | Nếu dải được tính bằng ±1,96 SD phần dư thì không gọi là CI. Trên dashboard thay bằng tỷ lệ theo tuần và Wilson CI thật. |
| Chu kỳ 7 ngày tương đối | Quản lý | Phù hợp làm tín hiệu phân bổ nguồn lực | Không đặt tên các ngày trong tuần; ghi rõ modulo của ngày tương đối. |
| Wilson CI ProductCD × Identity | Quản lý và điều tra viên | Rất phù hợp vì có bất định | Hiện mẫu số trong tooltip/bảng; không xếp hạng nhóm quá ít quan sát như kết luận chắc chắn. |
| LOESS số tiền × tỷ lệ fraud | Điều tra viên | Có giá trị khám phá | Đổi “xác suất gian lận” thành “tỷ lệ gian lận làm mượt”; bỏ các ngưỡng hành động gán sẵn nếu chưa kiểm định; thể hiện mật độ/mẫu số và hạn chế ngoại suy ở đuôi. |
| Histogram + boxplot số tiền | EDA/báo cáo | Tốt, trục log xử lý lệch phải hợp lý | Trên dashboard chỉ giữ histogram chuẩn hóa; boxplot đầy đủ để trong notebook. |
| So sánh fraud/legitimate | EDA/báo cáo | Tốt, có chuẩn hóa riêng theo lớp | Biểu đồ quy mô hai lớp chỉ chứng minh mất cân bằng, không tạo hành động nên không cần chiếm diện tích dashboard chính. |
| Missing toàn bộ cột và theo nhãn | EDA + điều tra viên | Rất cần theo rubric | Dashboard chỉ lấy các biến có chênh lệch đáng chú ý, luôn ghi đây là liên hệ mô tả, không phải nhân quả. |
| IQR ProductCD × nhãn | EDA | Tốt để mô tả biến thiên | Khá dày cho giao diện tác nghiệp; giữ ở notebook hoặc đặt phần phân tích mở rộng. |

## Đánh giá `remake.ipynb`

| Biểu đồ/phần | Đánh giá | Quyết định |
|---|---|---|
| Mất cân bằng nhãn + phân phối số tiền | Đúng cho EDA nhập môn nhưng chưa gắn trực tiếp với quyết định của hai vai trò | Giữ trong báo cáo, không dùng làm màn hình chính. |
| Cột chu kỳ 7 ngày + Wilson CI | Trình bày rõ, thành thật về dữ liệu thời gian tương đối và có mẫu số | Dùng ý tưởng biểu đồ này trên tab Quản lý. |
| LOESS + ±1,96 SD phần dư | Ghi chú phương pháp đúng hơn vì không gọi dải là CI | Không dùng dải này như bằng chứng bất định thống kê; dashboard dùng Wilson CI trên tổng hợp tuần. |
| JSON/Parquet bàn giao | Hướng dữ liệu đúng nhưng đường dẫn tuyệt đối và schema giữa các bản chưa thống nhất | Thay bằng script đường dẫn tương đối và một JSON contract duy nhất. |

## Vấn đề của `web.html` ban đầu

1. Giao diện đã chia đúng hai vai trò nhưng dữ liệu được hard-code trong JavaScript.
2. Dòng chữ “dữ liệu thực từ Parquet” dễ gây hiểu nhầm vì trình duyệt không đọc Parquet và không có API.
3. Các bộ lọc chỉ thay một số bảng tra tĩnh, chưa truy vấn một hợp đồng dữ liệu thống nhất.
4. Một vài câu mô tả biến kết quả khám phá thành quy tắc vận hành, ví dụ ngưỡng tiền “bắt buộc OTP”, khi chưa có đánh giá mô hình hoặc thử nghiệm nghiệp vụ.
5. Hiệu ứng kính, bóng và màu nhấn được dùng dày, làm giảm tỷ lệ dữ liệu–mực.
6. “Tổng fraud amount” có chỗ được gọi là loss/thiệt hại. Dataset chỉ xác nhận số tiền của giao dịch mang nhãn fraud.
7. Giao diện chưa nêu rõ thời gian là tương đối và chu kỳ 7 ngày không phải lịch tuần.

## Thay đổi đã thực hiện trong bản Vercel

- Backend ETL chỉ đọc 17/437 cột, tránh lỗi out-of-memory đã gặp khi đọc toàn bộ CSV/Parquet.
- Tạo JSON tiền tổng hợp khoảng 73 KiB; Vercel Function chỉ trả JSON, không tải Parquet vào RAM.
- Frontend nạp dữ liệu thật qua `/api/dashboard` và có fallback file JSON khi chạy local.
- Mỗi biểu đồ được gắn với một câu hỏi của User Story; thông tin EDA phụ được lược bỏ khỏi màn hình chính.
- Dùng Wilson CI 95%, mẫu số, đường nền và ghi chú phạm vi để diễn giải bất định.
- Dùng màu kết hợp hình dạng/chữ; màu cam dành cho fraud/cảnh báo, màu xanh cho nhóm đối chiếu.
- Bỏ kết luận theo ngày lịch và không tạo bản đồ vì dataset không có biến không gian đủ căn cứ.
- Bảng điều tra ghi rõ là mẫu hồi cứu, không giả lập điểm rủi ro hay cảnh báo thời gian thực.

## Đáp ứng yêu cầu môn học

| Yêu cầu | Bằng chứng trong sản phẩm |
|---|---|
| Hai vai trò và mục tiêu khác nhau | Hai tab, hai User Stories và tập biểu đồ riêng |
| Chọn biểu đồ theo nhiệm vụ | Time series/CI cho quản lý; phân phối, missing, bảng truy vết cho điều tra viên |
| Thuộc tính tiền chú ý | Cam biểu thị fraud, xanh biểu thị đối chiếu; vị trí và độ dài là kênh chính |
| Gestalt | Nhóm KPI, nhóm chart theo vai trò, căn lề và khoảng trắng nhất quán |
| Tối ưu data–ink | Nền sáng, lưới nhẹ, ít hiệu ứng trang trí, nhãn trực tiếp |
| Màu và khả năng tiếp cận | Màu không phải tín hiệu duy nhất; có marker, chữ, CI và bảng số |
| Phân phối và biến thiên | Histogram chuẩn hóa, amount bins và các CI |
| Bất định | Wilson CI 95% trong chuỗi tuần, chu kỳ và phân khúc |
| Missing | So sánh nhóm thiếu/có dữ liệu, kèm tỷ lệ thiếu và mẫu số |
| Chuỗi thời gian | Tuần tương đối; ghi rõ giới hạn của TransactionDT |
| Dữ liệu không gian | Giải trình không áp dụng do không có tọa độ/địa danh đủ căn cứ |
| Đánh giá theo User Stories | Mỗi tab có nội dung và thao tác phục vụ trực tiếp vai trò tương ứng |

