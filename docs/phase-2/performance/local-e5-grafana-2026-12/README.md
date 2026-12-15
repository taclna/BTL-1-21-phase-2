# Minh chứng E5 trên Grafana local: tranh một ghế

Ngày 16/12/2026, 00:15:27–00:16:11 (UTC+7), chạy lại `load-test/contention.js` qua nginx tới hai API. Mỗi lượt có 10 VU là 10 user khác nhau cùng đặt một ghế, mỗi VU gửi đúng một request; chạy 9 lượt với `CONTENTION_RUN_INDEX=1..9`, mỗi lượt dùng một ghế mới. Nghỉ 5 giây giữa các lượt để Prometheus lấy mẫu mỗi 5 giây; không warm-up. Đây là ca kiểm chứng tranh ghế, không phải phép đo throughput liên tục.

**Cấu hình xác nhận:** hai API cùng image `ffff1284ff58`, profile `local,observability`, Caffeine bật (5.000 mục/cache, TTL 60 giây), throttling bật (32 request đồng thời/instance, chờ tối đa 50 ms). Fixture mới có scope `all`, 1 phim, 0 phim bị xóa, 1 phòng 29 ghế, 2 suất và 30 user. Volume DB hiện có được dùng lại, nhưng các ghế thử thuộc suất mới; không chạy workload khác đồng thời. Cấu hình này khác lượt minh chứng S6 đã chủ động tắt cache/throttling.

| Nguồn | Booking thành công | Tranh ghế dự kiến | Kết quả bất thường |
|---|---:|---:|---:|
| k6, tổng [9 lượt](runs.csv) | 9 | 81 | 0 |
| Counter API trước → sau, cộng hai instance | `booking_creation_total`: 9 → 18 | `booking_seat_conflict_total`: 81 → 162 | 0 phản hồi khác 201/409 |
| PostgreSQL sau lượt thử | 9 booking `CONFIRMED` | — | Mỗi ghế chỉ có 1 claim đang giữ |

Cả 9 lượt đạt 1 response `201`, 9 response `409` với mã `SEAT_ALREADY_BOOKED`; tổng 270 checks đạt, 0 checks thất bại. Không có `429`, `5xx` hoặc lỗi kết nối trong các lượt đo. Counter trước/sau được đọc trực tiếp từ `/actuator/prometheus` của từng API; số tổng là hiệu hai lần đọc, không lấy từ tích phân đường rate. Truy vấn DB xác nhận cả 9 ghế đều có đúng một claim chưa giải phóng và một booking `CONFIRMED`. [Metadata, cấu hình, counter và kết quả DB](booking-contention-audit-2026-12-16.json) được lưu để đối chiếu.

Grafana hiển thị booking thành công và xung đột ghế tương ứng với các phản hồi `201` và `409`; không ghi nhận `429` hoặc lỗi kỹ thuật.

![Grafana Booking: Booking outcomes và API requests by status](booking-contention-dashboard-2026-12-16-v2.png)

Ảnh chụp trực tiếp từ dashboard [Cinema Booking - Contention evidence](../../../../load-test/observability/grafana/dashboards/cinema-booking-contention.json), chọn cả hai instance và khoảng cố định 00:15:17–00:16:36 ngày 16/12/2026 (UTC+7). Hai panel đặt cạnh nhau:

- **Booking outcomes:** tốc độ tạo booking và xung đột ghế từ hai business counter.
- **API requests by status:** tốc độ response theo status, chỉ lọc `POST /api/v1/bookings`; loại các request GET hồ sơ ở bước setup.

Biểu đồ hiển thị **request/s**, nên tổng 9/81 phải đối chiếu từ counter và k6. `Last` bằng 0 ở cuối ảnh vì traffic đã kết thúc. `409` là xung đột nghiệp vụ được dự kiến. Phép thử chứng minh metrics phân biệt được kết quả tranh ghế với lỗi kỹ thuật; chưa đo thời gian chẩn đoán hoặc overhead của E5. Ảnh và số liệu mới thay cho minh chứng ngày 10/12.

## Chạy lại

Từ thư mục gốc repository, khởi động stack mặc định; không thêm overlay S6:

```powershell
.\load-test\local\start-scale.ps1 -Observability
$env:BASE_URL = 'http://127.0.0.1:8080'
$env:ADMIN_USERNAME = 'admin'
$env:ADMIN_PASSWORD = '<mật khẩu Admin local>'
$env:SEED_SCOPE = 'all'
$env:MOVIE_COUNT = '1'
$env:DELETED_COUNT = '0'
$env:VUS = '10'
$env:FIXTURES = Join-Path (Get-Location) 'load-test/results/booking-evidence-fixtures.json'
$env:GIT_COMMIT = (git rev-parse HEAD)
node load-test/seed.mjs
1..9 | ForEach-Object {
    $env:CONTENTION_RUN_INDEX = [string]$_
    k6 run --include-system-env-vars load-test/contention.js
    if ($LASTEXITCODE -ne 0) { throw "Contention run $_ failed" }
    if ($_ -lt 9) { Start-Sleep -Seconds 5 }
}
```

Tạo fixture mới trước mỗi loạt, vì booking thắng được giữ lại để kiểm tra DB. Mở `http://127.0.0.1:3000/d/cinema-booking-contention`, chọn cả hai API và thời gian tương ứng với lượt chạy. Fixture chứa JWT, log và summary chi tiết nằm trong `load-test/results/`, được Git ignore.
