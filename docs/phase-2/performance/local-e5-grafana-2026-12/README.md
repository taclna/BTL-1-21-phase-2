# Minh chứng E5 trên Grafana local: tranh một ghế

Ngày 10/12/2026, 15:09–15:11 (UTC+7). Stack local gồm hai API sau nginx, Prometheus scrape từng API mỗi 5 giây và dashboard Grafana `cinema-phase2`. Chạy kịch bản có sẵn `load-test/contention.js` với 10 VU, 9 lượt dùng `CONTENTION_RUN_INDEX=1..9` để mỗi lượt tranh một ghế mới. Fixture được seed riêng với `SEED_SCOPE=all`, `VUS=10`, một phim và không có phim bị xóa.

Để chạy lại từ thư mục gốc repository bằng PowerShell, khởi động stack theo [hướng dẫn chạy hạ tầng local](../../../../load-test/README.md), rồi seed fixture mới trước mỗi loạt chín lượt:

```powershell
.\load-test\local\start-scale.ps1 -Observability
$env:BASE_URL = 'http://127.0.0.1:8080'
$env:ADMIN_USERNAME = 'admin'
$env:ADMIN_PASSWORD = '<mật khẩu Admin local>'
$env:SEED_SCOPE = 'all'
$env:MOVIE_COUNT = '1'
$env:DELETED_COUNT = '0'
$env:VUS = '10'
node load-test/seed.mjs
$env:FIXTURES = (Resolve-Path 'load-test/fixtures.local.json').Path
1..9 | ForEach-Object {
    $env:CONTENTION_RUN_INDEX = [string]$_
    k6 run --include-system-env-vars load-test/contention.js
}
```

Mở dashboard Grafana tại `http://127.0.0.1:3000/d/cinema-phase2`, chọn hai panel **Booking outcomes** và **API requests by status** cùng khoảng thời gian của lượt chạy.

| Nguồn | Booking thành công | Tranh ghế dự kiến | Kết quả bất thường |
|---|---:|---:|---:|
| k6, tổng [9 lượt](runs.csv) | 9 | 81 | 0 |
| Prometheus, counter trước → sau | `booking_creation_total`: 0 → 9 | `booking_seat_conflict_total`: 0 → 81 | — |

Mỗi lượt k6 đạt 1 response `201`, 9 response `409` với mã `SEAT_ALREADY_BOOKED`, không có check thất bại. Đây là xung đột nghiệp vụ được dự kiến khi nhiều người đặt cùng một ghế, không phải lỗi máy chủ. Các request `200` trong biểu đồ status gồm request lấy hồ sơ ở bước setup của k6.

Ảnh chụp trực tiếp từ dashboard Grafana, chọn cả hai instance và khoảng thời gian cố định 15:09:31–15:10:53 (UTC+7):

- [Booking outcomes](booking-outcomes.png): tốc độ tạo booking và xung đột ghế.
- [API requests by status](requests-by-status.png): các phản hồi `200`, `201`, `409`.

Biểu đồ Grafana hiển thị **tốc độ theo giây**, còn tổng 9 và 81 được đối chiếu từ counter Prometheus và summary k6. Phép thử chứng minh metrics giúp nhận diện xung đột ghế và tách nó khỏi lỗi kỹ thuật; chưa đo thời gian chẩn đoán sự cố hoặc overhead của E5. Fixture chứa JWT ở `load-test/fixtures.local.json`; log và summary k6 chi tiết ở `load-test/results/`. Các file này được Git ignore và không đưa vào minh chứng.
